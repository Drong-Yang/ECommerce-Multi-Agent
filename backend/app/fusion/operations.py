"""Operator-confirmed cross-workflow scheduling. Child approvals stay in the original workflows."""
import asyncio
import uuid
from weakref import WeakValueDictionary
import re
from types import SimpleNamespace
from typing import Literal

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.v1.workflow import StartWorkflowRequest, get_workflow_state, start_workflow
from app.dependencies.auth import get_current_user
from . import usage
from .api import (InsightInput, TaskInput, active_id, answer_chunks, key_required,
                  runtime, save_confirmed_insight, submit_task)
from .debate import candidates, deliberate, wants_decision
from .deepseek_support import _redact
from .operation_plan import plan_operation
from .repository import Conflict, Invalid
from .runtime import mode
from .support_wiki import WikiDraftInput, candidate_question
from .wiki_drafts import create_wiki_draft

router = APIRouter(prefix='/api/v1/operations', tags=['Operations'])


class Brief(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    brief: str = Field(min_length=2, max_length=600)
    token_budget: int | None = Field(default=None, ge=1, le=100_000_000, strict=True)


class Confirmation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    expected_state_version: int = Field(ge=1)
    confirmed: Literal[True]
    turn_id: str = Field(default='', max_length=100)
    choice: str = Field(default='', max_length=50)


def history(sessions, keywords):
    """Count normalized repeated questions locally, keeping only the latest matching example."""
    groups, count = {}, 0
    keys = {k.casefold() for k in keywords if k}
    for session in sessions:
        for turn in reversed(session['payload'].get('turns', [])):
            raw = turn['question']
            question = _redact(raw)
            key = re.sub(r'[\s?？!！。,.，]', '', question.casefold())
            score = sum(k in key for k in keys)
            if not key or (keys and not score) or turn.get('answer_route') in (
                    'safety_incident', 'assistant_intro', 'business_boundary'):
                continue
            count += 1
            eligible = bool('REDACTED]' not in question and candidate_question(raw)
                            and turn.get('wiki_candidate', turn.get('answer_route') != 'model_assist'))
            if key not in groups or (eligible and not groups[key]['wiki_eligible']):
                groups[key] = {'turn_id':turn['turn_id'], 'session_id':session['id'],
                               'question':question[:200], 'wiki_eligible':eligible, 'matches':score,
                               'count':groups.get(key, {}).get('count', 0)}
            groups[key]['count'] += 1
    ranked = sorted(groups.values(), key=lambda q: (-q['matches'], -q['count']))
    return {'sessions':len(sessions), 'count':count, 'unique':len(groups), 'questions':ranked[:8]}


def view(record):
    return {**record['payload'], 'operation_id':record['id'], 'state_version':record['state_version'],
            'updated_at':record['updated_at']}


# Coalesce duplicate clicks/retries before a paid preview in the single API worker.
_preview_locks = WeakValueDictionary()


@router.post('')
async def preview(body: Brief, request: Request, user=Depends(get_current_user),
                  idem: str | None = Header(None, alias='Idempotency-Key')):
    rt, owner = runtime(request), str(user.id)
    brief = _redact(body.brief)
    if not brief or (wants_decision(brief) and len(candidates(brief)) > 4):
        raise Invalid('请输入运营需求，主推讨论最多支持 4 个候选型号')
    params = {'brief': brief}
    if body.token_budget is not None:
        if body.token_budget > usage.limit():
            raise Invalid(f'计划预算不能超过 {usage.limit()} Token')
        params['token_budget'] = body.token_budget
    args = (owner, 'operations_preview', key_required(idem), params)
    async with _preview_locks.setdefault((owner, args[2]), asyncio.Lock()):
        return await _plan_once(rt, owner, brief, body.token_budget, args)


async def _plan_once(rt, owner, brief, cap, args):
    replay = await rt.db('lookup_operation', *args)
    if replay:
        return view(await rt.db('get', replay['operation_id'], owner, 'operation'))
    sid = await active_id(rt)
    identity = uuid.uuid4().hex
    with usage.scope(rt.repo, owner, identity, cap=cap):
        plan = await plan_operation(brief, mock=mode() == 'mock')
    payload = {'brief':brief, 'token_budget':cap or usage.limit(), 'plan':plan, 'mode':mode(), 'status':'preview', 'children':{},
               'knowledge_snapshot_id':sid}
    if any(s['role'] == 'history' for s in plan['tasks']):
        sessions = await rt.db('recent', 'consultation', owner)
        payload['history'] = history(sessions, plan['keywords'])

    def save(tx):
        # Persist the selected cap even when a local plan needed no model call.
        usage.ensure_budget(tx, owner, identity, payload['token_budget'])
        return {'operation_id':tx.create('operation', owner, payload, record_id=identity)['id']}

    saved = await rt.db('idempotent', *args, save)
    return view(await rt.db('get', saved['operation_id'], owner, 'operation'))


@router.get('')
async def recent(request: Request, user=Depends(get_current_user)):
    records = await runtime(request).db('recent', 'operation', str(user.id))
    return {'operations':[{'operation_id':r['id'], 'brief':r['payload']['brief'],
                           'status':r['payload']['status'], 'updated_at':r['updated_at']} for r in records]}


@router.get('/{operation_id}')
async def detail(operation_id: str, request: Request, user=Depends(get_current_user)):
    rt, owner = runtime(request), str(user.id)
    data = view(await rt.db('get', operation_id, owner, 'operation'))
    for child in data['children'].values():
        if child.get('task_id'):
            task = (await rt.db('get', child['task_id'], owner, 'task'))['payload']
            child['status'] = task['status']
            child['action'] = (task.get('interrupt_info') or {}).get('action_required', '')
            if task.get('wiki_draft'):
                child['draft_ready'] = True
                child.pop('warning', None)
        if child.get('thread_id'):
            try:
                child['status'] = (await get_workflow_state(child['thread_id'], user)).status
            except Exception:
                child['warning'] = '暂时无法读取自由创作进度'
    return data


def selected_source(payload, turn_id):
    questions = payload.get('history', {}).get('questions', [])
    selected = next((q for q in questions if q['turn_id'] == turn_id), None)
    if turn_id and not selected:
        raise Invalid('请选择本次分析中的咨询')
    if any(s['role'] == 'wiki' for s in payload['plan']['tasks']) and not (
            selected and selected['wiki_eligible']):
        raise Invalid('请先选定一条可用的售后咨询，再确认 Wiki 来源')
    return selected


@router.post('/{operation_id}/execute', status_code=202)
async def execute(operation_id: str, body: Confirmation, request: Request, user=Depends(get_current_user)):
    rt, owner = runtime(request), str(user.id)
    row = await rt.db('get', operation_id, owner, 'operation')
    data = row['payload']
    if data['status'] not in ('preview', 'waiting_decision') or row['state_version'] != body.expected_state_version:
        raise Conflict('计划已变化或已执行，请刷新')
    if data['mode'] != mode() or data['knowledge_snapshot_id'] != await active_id(rt):
        raise Conflict('运行模式或知识版本已更新，请重新规划')
    if data['status'] == 'preview':
        if body.choice:
            raise Invalid('尚未进行评议')
        data['source'] = selected_source(data, body.turn_id)
    else:
        if body.turn_id or body.choice not in data['debate']['options']:
            raise Invalid('只能从原有候选中裁决，不能更换咨询来源')
        data['debate'].update(winner=body.choice, resolution='manual')
    claimed = await rt.db('update_cas', operation_id, owner, body.expected_state_version,
                          {**data, 'status':'running'})
    job = asyncio.create_task(dispatch(rt, claimed), name='operation-' + operation_id)
    rt.operation_jobs.add(job)
    job.add_done_callback(rt.operation_jobs.discard)
    return view(claimed)


async def launch(rt, owner, parent_id, data, step, insight_id):
    role, goal = step['role'], step['goal']
    winner = data.get('debate', {}).get('winner')
    if winner:
        goal = f'主推方向 {winner}（需独立核实事实）。' + goal
    if role == 'support':
        session = await rt.db('create', 'consultation', owner, {
            'channel':'text', 'turns':[], 'mode':mode(), 'operation_id':parent_id})
        try:
            async for item in answer_chunks(rt, session, goal):
                if item['kind'] == 'done':
                    return {'session_id':session['id'], 'status':'completed',
                            'answer':item['turn']['answer'], 'turn_id':item['turn']['turn_id']}
        except usage.BudgetExceeded as exc:
            return {'session_id':session['id'], 'status':'failed', 'warning':str(exc)}
        except Exception:
            return {'session_id':session['id'], 'status':'failed', 'warning':'客服未完成，请打开会话核对'}
        raise Invalid('未完成客服答复')
    if role == 'creative':
        result = await start_workflow(StartWorkflowRequest(topic_direction=goal[:200]), SimpleNamespace(id=owner))
        return {'thread_id':result.thread_id, 'status':result.status}
    if role not in ('faq', 'article', 'wiki'):
        raise Invalid('未登记的工作流')
    source = data.get('source')
    if source:
        goal = source['question'] if role == 'wiki' else goal + '。参考咨询：' + source['question']
    # Retain the entire confirmed handoff internally, even when the public form is capped at 200.
    task = await submit_task(rt, owner, TaskInput(
        topic_direction=goal[:200], content_type=role, insight_id=insight_id,
        product_scope=data.get('debate', {}).get('options', []) if role != 'wiki' else []),
        f'operation-{parent_id}-{role}', parent_id=parent_id, expected_sid=data['knowledge_snapshot_id'],
        confirmed_topic=goal)
    result = {'task_id':task['task_id'], 'status':task['status']}
    if role == 'wiki':
        ids = [ref['chunk_id'] for ref in task['evidence_refs']][:8]
        if not ids:
            result['warning'] = '请在 Wiki 任务中补充独立来源后生成草稿'
        else:
            try:
                await create_wiki_draft(rt, owner, task['task_id'], WikiDraftInput(evidence_ids=ids))
                result['draft_ready'] = True
            except usage.BudgetExceeded as exc:
                result['warning'] = str(exc)
            except Exception:
                result['warning'] = '已创建 Wiki 任务，请打开核对依据或重试草稿'
    return result


async def dispatch(rt, row):
    with usage.scope(rt.repo, row['owner_id'], row['id']):
        await _dispatch(rt, row)


async def _dispatch(rt, row):
    owner, identity, data = row['owner_id'], row['id'], row['payload']
    version = row['state_version']
    steps = {s['role']:s for s in data['plan']['tasks']}
    lock = asyncio.Lock()

    async def persist(*, child_result=None, **fields):
        nonlocal version
        async with lock:
            if child_result:
                data['children'].update(child_result)
            data.update(fields)
            saved = await rt.db('update_cas', identity, owner, version, data)
            version = saved['state_version']

    async def child(role, insight_id):
        try:
            result = await launch(rt, owner, identity, data, steps[role], insight_id)
        except Exception:
            result = {'status':'failed', 'warning':'未完成，请检查资料和服务状态后单独处理'}
        await persist(child_result={role:result})

    try:
        if 'decision' in steps and 'debate' not in data:
            debate = await deliberate(rt.knowledge, data['brief'], data['knowledge_snapshot_id'],
                                      mock=data['mode'] == 'mock')
            if not debate['winner']:
                await persist(status='waiting_decision', debate=debate)
                return
            await persist(debate=debate)
        if data['knowledge_snapshot_id'] != await active_id(rt):
            raise Conflict('知识版本已更新，请重新规划')
        source = data.get('source')
        insight_id = None
        if source and {'wiki', 'faq', 'article'} & steps.keys():
            saved = await save_confirmed_insight(rt, owner, InsightInput(
                session_id=source['session_id'], turn_id=source['turn_id'],
                summary=source['question'], confirmed=True), f'operation-{identity}-source')
            insight_id = saved['insight_id']
            await persist(insight_id=insight_id)
        roles = [role for role in steps if role not in ('history', 'decision')]
        await asyncio.gather(*(child(role, insight_id) for role in roles))
        failed = any(c['status'] == 'failed' for c in data['children'].values())
        await persist(status='partial' if failed else 'dispatched' if roles else 'completed')
    except Exception as exc:
        try:
            await persist(status='failed', error=str(exc) if isinstance(exc, (Invalid, Conflict, usage.BudgetExceeded))
                          else '调度未完成，请检查知识与服务状态，核对已创建的任务')
        except Exception:
            rt.last_worker_error = 'operation_persistence_failed'
