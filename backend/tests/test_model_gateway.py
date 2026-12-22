"""Budget admission, settlement, scope propagation, streaming and retrieval contracts."""
import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import httpx
from langchain_core.messages import AIMessage, HumanMessage
from app.fusion import usage
from app.fusion.knowledge import KnowledgeService
from app.fusion.repository import Repository
from app.services import llm_gateway as gateway


class ModelGatewayTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = self.enterContext(TemporaryDirectory())
        self.db = 'sqlite:///' + str(Path(self.tmp)/'ledger.db')
        self.repo = Repository(self.db)
        self.addCleanup(self.repo.close)
        self.repo.initialize()
        self.enterContext(patch.dict(os.environ, MOCK_MODE='false', DEEPSEEK_API_KEY='fixture',
            FUSION_PRICE_HIT='0.04', FUSION_PRICE_MISS='2', FUSION_PRICE_OUTPUT='8',
            FUSION_TOKEN_BUDGET='120000', DEEPSEEK_MODEL='deepseek-flash'))

    async def test_parallel_admission_and_persistent_account_boundary(self):
        ctx = usage.Scope(self.repo, 'alice', 'operation', 'child', 1000)
        def book():
            return usage.reserve(ctx, 'research_policy', 'deepseek-flash', 'low', 650)
        results = await asyncio.gather(asyncio.to_thread(book), asyncio.to_thread(book), return_exceptions=True)
        self.assertEqual(sum(isinstance(r,usage.BudgetExceeded) for r in results),1)
        ticket = next(r for r in results if isinstance(r,str))
        self.assertEqual(usage.summary(self.repo,'alice','operation')['reserved'],650)
        for _ in range(2):  # duplicate settlement cannot double bill
            usage.settle(ctx,ticket,{'prompt_tokens':100,'completion_tokens':50,'prompt_cache_hit_tokens':70},'ok',120)
        self.assertEqual(usage.summary(self.repo,'bob','operation')['calls'],[])
        other = Repository(self.db)
        self.addCleanup(other.close)
        report = usage.summary(other,'alice','operation')
        self.assertEqual((report['blocked'],report['remaining'],report['total_tokens']),(1,850,150))
        self.assertAlmostEqual(report['estimated_cny'],.0004628)
        self.assertEqual(usage.recent(other,'alice')[0]['trace_id'],'operation')

    async def test_budget_stops_provider_before_dispatch(self):
        with usage.scope(self.repo,'alice','plan',cap=1), patch.object(httpx,'AsyncClient') as request:
            with self.assertRaises(usage.BudgetExceeded):
                await gateway.complete('operation_plan',{'max_tokens':10,'messages':[]},deadline=1,read_timeout=1)
            request.assert_not_called()
        data = usage.summary(self.repo,'alice','plan')
        self.assertEqual((data['blocked'],data['charged'],data['reserved']),(1,0,0))

    async def test_timeout_and_missing_usage_never_refund_unknown_amounts(self):
        with usage.scope(self.repo,'a','t'):
            with self.assertRaises(TimeoutError):
                async with usage.meter('writer',gateway.MODEL,'off',[],50):
                    raise TimeoutError()
            async with usage.meter('writer',gateway.MODEL,'off',[],50):
                pass
        data = usage.summary(self.repo,'a','t')
        self.assertEqual((data['unknown'],data['charged'],data['reserved'],data['total_tokens']),(2,356,0,0))
        self.assertEqual([r['status'] for r in data['calls']],['failed','ok'])

    async def test_resume_uses_parent_root_and_no_content_stored(self):
        token = usage.request_repo.set(self.repo)
        self.addCleanup(usage.request_repo.reset,token)
        with usage.scope(self.repo, 'u', 'parent',cap=900):
            async with usage.meter('operation_plan',gateway.MODEL,'high',[],150) as u:
                u.update(input_tokens=30,output_tokens=10)
            async with usage.creative_scope('u','free-1'):
                async with usage.meter('topics',gateway.MODEL,'off',[HumanMessage(content='PRIVATE')],80) as u:
                    u.update(input_tokens=40,output_tokens=5)
        async with usage.creative_scope('u','free-1'):
            self.assertEqual(usage.current.get().trace,'parent')
            with self.assertRaises(usage.BudgetExceeded):
                async with usage.meter('writer',gateway.MODEL,'off',[],900):
                    self.fail('should not call provider')
        data = usage.summary(self.repo,'u','parent')
        self.assertEqual(data['total_tokens'],85)
        self.assertEqual(data['token_limit'],900)
        self.assertNotIn('PRIVATE',str(data))

    async def test_concurrent_same_preview_generates_once_and_keeps_cap_without_receipt(self):
        from app.fusion import operations
        async def db(name, *args):
            return await asyncio.to_thread(getattr(self.repo, name), *args)
        rt = SimpleNamespace(repo=self.repo, db=db)
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(fusion=rt)))
        user = SimpleNamespace(id="alice")
        body = operations.Brief(brief="整理 FAQ", token_budget=2000)
        async def plan(*args, **kwargs):
            await asyncio.sleep(.03)
            return {"tasks":[{"role":"faq"}]}
        with patch.object(operations, "active_id", return_value="fixture"), \
                patch.object(operations, "plan_operation", side_effect=plan) as generate:
            first, second = await asyncio.gather(*(operations.preview(body, request, user, "idem") for _ in range(2)))
        generate.assert_awaited_once()
        self.assertEqual(first["operation_id"], second["operation_id"])
        data = usage.summary(self.repo, user.id, first["operation_id"])
        self.assertEqual(data["remaining"], 2000)
        self.assertFalse(data["calls"])
        with self.assertRaises(usage.BudgetExceeded):
            usage.reserve(usage.Scope(self.repo, user.id, first["operation_id"], "faq"),
                          "reviewer", gateway.MODEL, "low", 2100)

    async def test_chat_budget_failure_sends_terminal_event(self):
        from app.fusion import api
        rt = SimpleNamespace(repo=self.repo, db=AsyncMock(return_value={"owner_id":"alice","id":"c","payload":{}}))
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(fusion=rt)))
        with patch.object(api, "prepare_answer", side_effect=usage.BudgetExceeded()):
            response = await api.consultation_message("c", api.MessageInput(message="商品多重"), request,
                                                       SimpleNamespace(id="alice"))
            events = [event async for event in response.body_iterator]
        self.assertEqual(len(events), 1)
        self.assertIn("run_failed", str(events))
        self.assertIn("token_budget", str(events))

    async def test_json_mode_roles_and_normalized_usage(self):
        class Fake:
            def bind(self, **kwargs):
                self.bound = kwargs
                return self
            async def ainvoke(self,messages):
                return AIMessage(content='{}', usage_metadata={'input_tokens':10,'output_tokens':9,'total_tokens':19,
                    'input_token_details':{'cache_read':3}})
        with usage.scope(self.repo,'a','t'):
            client = Fake()
            await gateway.invoke(client,'reviewer',[HumanMessage(content='abc')],500,json_mode=True)
            self.assertEqual(client.bound['extra_body']['reasoning_effort'],'low')
            self.assertEqual(client.bound['response_format']['type'],'json_object')
            self.assertEqual(gateway.policy('writer'),'off')
            self.assertEqual(gateway.policy('debate_customer'),'high')
        self.assertEqual(usage.summary(self.repo,'a','t')['cached_tokens'],3)

    async def test_stream_only_final_answer_and_final_usage(self):
        def respond(req):
            payload=json.loads(req.content)
            self.assertEqual(payload['thinking']['type'],'disabled')
            self.assertEqual(req.url.host,'api.deepseek.com')
            events = [{'choices':[{'delta':{'reasoning_content':'HIDDEN'}}]},
                      {'choices':[{'delta':{'content':'OK'}}]},
                      {'choices':[], 'usage':{'prompt_tokens':6,'completion_tokens':3,'total_tokens':9}}]
            return httpx.Response(200,text=''.join('data: '+json.dumps(e)+'\n\n' for e in events)+'data: [DONE]\n\n')
        http = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        with usage.scope(self.repo,'a','chat'), patch.object(httpx,'AsyncClient',return_value=http):
            chunks = [chunk async for chunk in gateway.support_stream([{'role':'user','content':'Hi'}])]
        self.assertNotIn('HIDDEN',str(chunks))
        self.assertIn('OK',str(chunks))
        self.assertEqual(usage.summary(self.repo,'a','chat')['total_tokens'],9)

    async def test_truncated_stream_is_billed_but_not_completed(self):
        def respond(req):
            events = [{"choices": [{"finish_reason": "length", "delta": {}}]},
                      {"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 6}}]
            return httpx.Response(200, text="".join("data: "+json.dumps(e)+"\n\n" for e in events)+"data: [DONE]\n\n")
        http = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        with usage.scope(self.repo, "a", "partial"), patch.object(httpx, "AsyncClient", return_value=http):
            with self.assertRaisesRegex(ValueError, "超出输出上限"):
                async for _ in gateway.support_stream([{"role":"user", "content":"Hi"}]):
                    self.fail("no content")
        report = usage.summary(self.repo, "a", "partial")
        self.assertEqual(report["total_tokens"], 13)
        self.assertEqual(report["calls"][0]["status"], "failed")

    async def test_remote_evidence_rejects_wrong_snapshot_and_bad_digest(self):
        kb = KnowledgeService(Path(self.tmp)/'snapshots',mode='sample')
        local = await kb.retrieve('SC-PB27 多重？')
        kb.remote=True
        with patch('app.fusion.remote_knowledge.mcp_request',new_callable=AsyncMock) as req:
            req.return_value = {**local,'context':'UNTRUSTED'}
            result=await kb.retrieve('SC-PB27 多重？')
            self.assertNotIn('UNTRUSTED',result['context'])
            self.assertIn('568',result['context'])
            for patch_data in ({'knowledge_snapshot_id':'different'},
                               {'sources':[{**local['sources'][0],'content_sha256':'wrong'}]}):
                req.return_value={**local,**patch_data}
                with self.assertRaises(RuntimeError):
                    await kb.retrieve('SC-PB27 多重？')
            req.side_effect=RuntimeError('offline')
            with self.assertRaises(RuntimeError):
                await kb.retrieve('SC-PB27 多重？')
