"""Offline contracts for bounded delegation, including graph joins and resume."""
import asyncio
import json
import os
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.fusion.supervisor import draft_evidence, research, research_routes, supervise
from app.fusion.workflow import (
    GroundedLLMService, GroundedMockService, build_fusion_graph, initial_fusion_state,
)
from app.services.llm_service import LLMService


def tasks(*roles):
    return json.dumps({'tasks': [{'role': r, 'goal': '核对-' + r} for r in roles]})


TAIL = ('editor', 'writer', 'reviewer')
MODEL = 'app.fusion.supervisor.operations_json'


class SupervisorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            'MOCK_MODE': 'false', 'DEEPSEEK_API_KEY': 'sk-test-fake-only',
            'DEEPSEEK_MODEL': 'deepseek-flash', 'DEEPSEEK_REASONING_EFFORT': 'low',
        }))
        os.environ.pop('DEEPSEEK_SUPERVISOR_EFFORT', None)
        self.state = initial_fusion_state(
            task_id='internal-task', owner_id='private-id', topic='SC-PB27 重量、退货运费',
            content_type='faq', snapshot_id='fixture', evidence=[
                {'chunk_id': 'p', 'sku': 'SC-PB27', 'content': 'SC-PB27 重量568g。'},
                {'chunk_id': 'r', 'kind': 'rule', 'content': '退货运费请参考平台规则。'},
            ])

    async def test_high_separate_from_support_and_minimal_redacted_input(self):
        self.state['topic_direction'] += ' 联系13800138000'
        self.state['content_brief']['audience'] = '邮箱 user@example.com'

        def respond(request):
            body = json.loads(request.content)
            self.assertEqual(body['reasoning_effort'], 'high')
            self.assertEqual(body['thinking'], {'type': 'enabled'})
            self.assertEqual(body['max_tokens'], 16384)
            self.assertEqual(body['response_format'], {'type': 'json_object'})
            for private in ('private-id', '568g', '13800138000', 'user@example.com', 'sk-test-fake-only'):
                self.assertNotIn(private, body['messages'][1]['content'])
            return httpx.Response(200, json={'choices': [{'finish_reason': 'stop', 'message': {
                'content': tasks('product', 'policy', *TAIL), 'reasoning_content': 'PRIVATE'}}]})

        client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        with patch('app.fusion.deepseek_support.httpx.AsyncClient', return_value=client):
            result = await supervise(self.state)
        self.assertEqual(research_routes(result), ['product', 'policy'])
        self.assertNotIn('PRIVATE', str(result))

    async def test_invalid_plan_cannot_replace_approval_or_omit_required_stages(self):
        for raw in ('not-json', tasks('policy', 'editor', 'writer'), tasks('product', 'publish', *TAIL),
                    tasks('product', 'product', *TAIL), tasks('policy', 'writer', 'editor', 'reviewer')):
            with self.subTest(raw=raw), patch(MODEL, return_value=raw):
                result = await supervise(self.state)
                self.assertEqual(result['team_plan']['reason'], 'invalid')
                self.assertEqual(research_routes(result), ['plan_topics'])

    async def test_mock_or_missing_key_never_calls_provider(self):
        with patch('app.fusion.deepseek_support.httpx.AsyncClient') as client:
            with patch.dict(os.environ, DEEPSEEK_API_KEY=''):
                result = await supervise(self.state)
                self.assertEqual(result['team_plan']['source'], 'fallback')
                self.assertEqual(research_routes(result), ['plan_topics'])
            with patch.dict(os.environ, MOCK_MODE='true'):
                result = await supervise(self.state)
                self.assertEqual(result['team_plan']['source'], 'mock')
                self.assertEqual(research_routes(result), ['product', 'policy'])
            client.assert_not_called()

    async def test_approved_role_subset_and_effort_override(self):
        for effort, role in [('low', 'product'), ('max', 'policy')]:
            with patch.dict(os.environ, DEEPSEEK_SUPERVISOR_EFFORT=effort), patch(
                    MODEL, return_value=tasks(role, *TAIL)) as call:
                self.assertEqual(research_routes(await supervise(self.state)), [role])
                self.assertEqual(call.await_args.kwargs['effort'], effort)

    async def test_bad_research_cannot_add_sources_or_claim_coverage(self):
        self.state.update(team_plan={'source': 'deepseek', 'effort': 'high', 'tasks': []})
        for reply in ('{"ids":[2],"missing":false}', '{"ids":[0],"missing":false}',
                      '{"ids":[true],"missing":false}', '{"ids":[1],"missing":false,"facts":"fake"}'):
            with patch(MODEL, return_value=reply):
                notes = (await research(self.state, 'product'))['product_notes']
                self.assertEqual(notes, {'ids': [], 'status': 'unavailable'})
        self.state['fact_bundle']['evidence'] = []
        with patch(MODEL) as call:
            self.assertEqual((await research(self.state, 'policy'))['policy_notes']['status'], 'missing')
            call.assert_not_called()

    async def test_writer_consumes_selection_without_mutating_verified_evidence(self):
        refs = self.state['evidence_refs']
        self.state['evidence_refs'] = refs + [{'chunk_id': 'irrelevant'}]
        self.state.update(team_plan=json.loads(tasks('product', 'policy', *TAIL)),
                          product_notes={'status': 'selected', 'ids': ['p']},
                          policy_notes={'status': 'selected', 'ids': ['r']})
        self.assertEqual(draft_evidence(self.state), refs)
        self.assertEqual(len(self.state['evidence_refs']), 3)
        self.state['policy_notes']['status'] = 'missing'
        self.assertEqual(len(draft_evidence(self.state)), 3)

    async def test_parallel_research_joins_once_and_rejection_does_not_replan(self):
        barrier = asyncio.Barrier(2)

        async def fake(system, data, **kwargs):
            if '资料' not in data:
                return tasks('product', 'policy', *TAIL)
            self.assertEqual(len(data['资料']), 1)
            is_product = data['分工'] == '核对-product'
            self.assertEqual(is_product, '568g' in data['资料'][0]['原文'])
            await asyncio.wait_for(barrier.wait(), timeout=2)
            return '{"ids":[1],"missing":false}'

        service = GroundedMockService(self.state['evidence_refs'], 'faq')
        cfg = {'configurable': {'thread_id': 'parallel'}}
        with patch(MODEL, side_effect=fake) as calls, patch('app.fusion.workflow.provider_for', return_value=service):
            graph = build_fusion_graph(InMemorySaver())
            events = [event async for event in graph.astream(self.state, cfg, stream_mode='updates')]
            self.assertEqual(sum('plan_topics' in event for event in events), 1)
            snap = await graph.aget_state(cfg)
            self.assertEqual(snap.next, ('select_topic',))
            self.assertEqual(snap.values['product_notes']['ids'], ['p'])
            self.assertEqual(snap.values['policy_notes']['ids'], ['r'])
            await graph.ainvoke(Command(resume={'selected_topic': snap.values['generated_topics'][0]}), cfg)
            await graph.ainvoke(Command(resume={'action': 'reject', 'feedback': '写清依据'}), cfg)
            after = await graph.aget_state(cfg)
            self.assertEqual(after.next, ('human_review',))
            self.assertEqual(after.values['team_plan'], snap.values['team_plan'])
            self.assertEqual(calls.await_count, 3)

        live = GroundedLLMService(self.state['evidence_refs'], 'faq', state=snap.values)
        with patch.object(LLMService, 'plan_topics', new_callable=AsyncMock) as planner:
            await live.plan_topics('标题')
            editor = planner.await_args.args[0]
        writer = live._build_article_prompt('标题', '', 0)
        review = live.build_quality_messages('正文', '原需求', '标题', {}, '')[-1].content
        for role, prompt in zip(TAIL, [editor, writer, review]):
            self.assertIn('核对-' + role, prompt)
            self.assertIn('核对-product', prompt)
            self.assertIn('核对-policy', prompt)
        self.assertIn('"ids": ["p"]', writer)
        self.assertIn('"ids": ["r"]', writer)
