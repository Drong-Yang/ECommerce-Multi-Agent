"""Deterministic planning, two-round peer review and graph recovery checks."""
import asyncio
import json
import os
import unittest
from unittest.mock import AsyncMock, patch

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.fusion.debate import deliberate, wants_decision
from app.fusion.facts import build_fact_bundle
from app.fusion.operation_plan import plan_operation
from app.fusion.operations import history
from app.fusion.replanning import assess, next_research
from app.fusion.repository import Invalid
from app.fusion.workflow import GroundedMockService, build_fusion_graph, initial_fusion_state


class Knowledge:
    def __init__(self, refs):
        self.retrieve = AsyncMock(return_value={'knowledge_snapshot_id':'v1', 'sources':refs})

    @staticmethod
    def fact_bundle(sid, refs):
        return build_fact_bundle(sid, refs)


class ReplanTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, MOCK_MODE='false'))
        self.refs = [{'kind':'product','chunk_id':'p','sku':'SC-PB10','content':'SC-PB10 重量 150g'},
                     {'kind':'rule','chunk_id':'r','content':'退货条件'}]
        self.kb = Knowledge([*self.refs, {'kind':'rule','chunk_id':'r2','content':'退货运费规则'}])
        self.state = initial_fusion_state(task_id='t', owner_id='o', topic='SC-PB10 重量和退货运费',
                                          content_type='faq', snapshot_id='v1', evidence=self.refs)
        self.cfg = {'configurable':{'thread_id':'replan'}}
        self.enterContext(patch('app.fusion.workflow.provider_for',
                                return_value=GroundedMockService(self.refs,'faq')))
        self.calls = self.enterContext(patch('app.fusion.supervisor.operations_json',side_effect=self.model))
        self.queries = self.enterContext(patch('app.fusion.replanning.operations_json',
            return_value='{"queries":[{"role":"policy","query":"退货运费适用范围"}]}'))

    async def model(self, system, data, **kwargs):
        if '资料' not in data:
            return json.dumps({'tasks':[{'role':r,'goal':r}
                for r in ('product','policy','editor','writer','reviewer')]})
        if data['分工'] == 'product':
            return '{"ids":[1],"missing":false}'
        if len(data['资料']) == 1:
            return '{"ids":[1],"missing":true,"conflict":true,"gap":"运费依据有冲突"}'
        return '{"ids":[2],"missing":false}'

    async def test_retry_only_open_role_rejoins_on_same_snapshot(self):
        graph = build_fusion_graph(InMemorySaver(), self.kb)
        await graph.ainvoke(self.state,self.cfg)
        paused = await graph.aget_state(self.cfg)
        self.assertEqual(paused.next, ('select_topic',))
        self.assertEqual(paused.values['product_notes']['ids'], ['p'])
        self.assertEqual(paused.values['policy_notes']['ids'], ['r2'])
        log = paused.values['replan_log']
        self.assertEqual(log[0]['retry'], ['policy'])
        self.assertEqual(log[0]['gaps']['policy'], '运费依据有冲突')
        self.assertEqual(paused.values['replan_reserved'], 24576)
        self.assertEqual(self.calls.await_count,4)
        self.kb.retrieve.assert_awaited_once_with('退货运费适用范围', snapshot_id='v1',
                                                   product_scope=['SC-PB10'], purpose='writing')
        self.assertEqual(self.queries.await_args.kwargs['max_tokens'], 16384)

    async def test_repeat_hits_pause_at_two_and_manual_resume_keeps_results(self):
        self.kb = Knowledge(self.refs)
        graph = build_fusion_graph(InMemorySaver(),self.kb)
        await graph.ainvoke(self.state,self.cfg)
        paused = await graph.aget_state(self.cfg)
        self.assertEqual(paused.next,('review_research',))
        self.assertEqual(len(paused.values['replan_log']),2)
        self.assertEqual(self.kb.retrieve.await_count,2)
        self.assertEqual(self.calls.await_count,3)
        await graph.ainvoke(Command(resume={'action':'acknowledge_gaps'}),self.cfg)
        resumed = await graph.aget_state(self.cfg)
        self.assertTrue(resumed.values['gaps_acknowledged'])
        self.assertEqual(resumed.next, ('select_topic',))
        self.assertEqual(self.calls.await_count,3)

    async def test_reject_expansion_wrong_role_budget_and_snapshot_drift(self):
        self.state.update(team_plan={'source':'deepseek','effort':'high','tasks':[{'role':'policy','goal':'退货'}]},
                          product_scope=['SC-PB10'])
        for role,query,budget in [('policy','SC-PB99',0), ('product','退货',0), ('policy','退货',65000)]:
            self.queries.return_value = json.dumps({'queries':[{'role':role,'query':query}]})
            response = await assess({**self.state,'replan_reserved':budget}, self.kb)
            self.assertEqual(next_research(response),'review_research')
        self.kb.retrieve.assert_not_awaited()
        self.kb.retrieve.return_value['knowledge_snapshot_id'] = 'v2'
        result = await assess(self.state,self.kb)
        self.assertEqual(next_research(result),'review_research')
        self.assertNotIn('evidence_refs',result)


class DebateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.topic = '出差主推 SC-PB10 还是 SC-PB27'
        self.kb = Knowledge([{'kind':'product','chunk_id':sku,'sku':sku,'content':sku + ' 重量 ' + g}
                            for sku,g in [('SC-PB10','120g'),('SC-PB27','250g')]])

    async def test_rounds_are_simultaneous_and_see_only_previous_peers(self):
        barrier = asyncio.Barrier(3)
        ballots = []

        async def vote(system,data,**kwargs):
            prior = data['上一轮其他观点']
            ballots.append(prior)
            await asyncio.wait_for(barrier.wait(), timeout=2)
            if prior:
                self.assertEqual(len(prior),2)
                self.assertTrue(all(type(v['ids'][0]) is int for v in prior))
            index = 2 if not prior and '商品专家' in system else 1
            return json.dumps({'choice':data['候选'][index-1], 'reason':'按重量取舍',
                               'ids':[index],'reply':'认可出差用户重视随身重量' if prior else ''})

        with patch('app.fusion.debate.operations_json', side_effect=vote):
            result = await deliberate(self.kb,self.topic,'v1',mock=False)
        self.assertEqual([len(p) for p in ballots],[0,0,0,2,2,2])
        self.assertEqual(result['resolution'],'consensus')
        self.assertEqual(result['winner'],'SC-PB10')
        self.assertEqual(result['rounds'][0][0]['choice'],'SC-PB27')

    async def test_unanimous_exits_early_invalid_reference_never_wins(self):
        result = await deliberate(self.kb,'轻便'+self.topic,'v1',mock=True)
        self.assertEqual(len(result['rounds']),1)
        self.assertEqual(result['winner'],'SC-PB10')
        for data in [{'choice':'SC-PB10','ids':[2]}, {'choice':'SC-PB10','ids':[100]},
                     {'choice':'SC-PB99','ids':[1]}, {'choice':'SC-PB10','ids':[True]}]:
            with patch('app.fusion.debate.operations_json',return_value=json.dumps({**data,'reason':'试验'})):
                result = await deliberate(self.kb,self.topic,'v1',mock=False)
                self.assertEqual(result['resolution'],'pending')
                self.assertFalse(result['winner'])

    async def test_policy_requires_rule_and_unknown_product_stops(self):
        basic = await deliberate(self.kb, '行李有重量限制，'+self.topic, 'v1', mock=True)
        self.assertEqual(len(basic['rounds'][0]), 3)
        with patch('app.fusion.debate.operations_json',return_value='{"choice":"SC-PB10","ids":[1],"reason":"有依据"}'):
            result = await deliberate(self.kb,'考虑退货条件'+self.topic,'v1',mock=False)
        self.assertEqual(result['resolution'],'pending')
        self.assertFalse(result['rounds'][0][-1]['valid'])
        self.assertEqual(result['rounds'][0][-1]['role'],'policy')
        with self.assertRaises(Invalid):
            await deliberate(self.kb,self.topic+' 还是 SC-PB99','v1',mock=True)

    async def test_decision_gate_and_invalid_global_plan(self):
        for topic in ['SC-PB10 和 SC-PB27 比较参数，不要推荐','推荐 SC-PB10','对比 SC-PB10 和 SC-PB27']:
            self.assertFalse(wants_decision(topic))
        with patch('app.fusion.operation_plan.operations_json',
                   return_value='{"tasks":[{"role":"publish","goal":"直接发布"}]}'):
            plan = await plan_operation('耳机退货 FAQ',mock=False)
        self.assertEqual(plan['source'],'fallback')
        self.assertEqual([s['role'] for s in plan['tasks']],['faq'])

    def test_local_history_counts_without_answers_or_identifiers(self):
        turns = [{'turn_id':str(i), 'question':q, 'answer':'仅属于这次会话'}
                 for i,q in enumerate(['耳机拆封能退吗？','耳机拆封能退吗?','耳机联系方式 13800138000','别的事情'])]
        result = history([{'id':'session','payload':{'turns':turns}}],['耳机'])
        self.assertEqual((result['count'],result['unique']),(3,2))
        self.assertEqual(result['questions'][0]['count'],2)
        self.assertEqual(result['questions'][0]['turn_id'],'1')
        self.assertNotIn('13800138000', str(result))
        self.assertNotIn('仅属于这次会话', str(result))
