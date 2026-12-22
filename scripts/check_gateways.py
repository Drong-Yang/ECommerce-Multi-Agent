"""End-to-end check using commerce_fusion_test only. Default is offline (no provider calls)."""
import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
import multiprocessing as mp
import os
from pathlib import Path
import socket
import sys
import time
from uuid import uuid4

from dotenv import dotenv_values
import httpx
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'backend'
RUN = ROOT / '.runtime/gateway-smoke'
APPS = {8015: 'app.main:app', 9115: 'app.fusion.knowledge_node:app', 8115: 'app.fusion.http_bridge:app'}


def serve(port):
    import uvicorn
    os.chdir(BACKEND)
    sys.path.insert(0, str(BACKEND))
    sys.stdout = sys.stderr = (RUN / f'{port}.log').open('w', encoding='utf8', buffering=1)
    if sys.platform == 'win32':
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    uvicorn.run(APPS[port], host='127.0.0.1', port=port, loop='asyncio:SelectorEventLoop')


def check_concurrency(db):
    from app.fusion import usage
    from app.fusion.repository import Repository
    assert db.database == "commerce_fusion_test"
    repo = Repository(db.render_as_string(hide_password=False))
    try:
        ctx = usage.Scope(repo, "check_" + uuid4().hex, uuid4().hex, "child", 1000)
        def attempt(role):
            try:
                return usage.reserve(ctx, role, "deepseek-flash", "low", 650)
            except usage.BudgetExceeded:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            tickets = list(pool.map(attempt, ["research_product", "research_policy"]))
        assert tickets.count(None) == 1
        accepted = next(t for t in tickets if t)
        usage.settle(ctx, accepted, dict(prompt_tokens=100, completion_tokens=50), "ok", 20)
        data = usage.recent(repo, ctx.owner)[0]
        assert data["total_tokens"] == 150 and data["remaining"] == 850 and data["blocked"] == 1
        assert usage.summary(repo, "another", ctx.trace)["calls"] == []
        print("PostgreSQL: two concurrent 650-token requests share 1,000; one blocked, 850 remaining after receipt")
    finally:
        repo.close()


def check(http, live):
    api = 'http://127.0.0.1:8015/api/v1'
    bridge = 'http://127.0.0.1:8115/api/v1/tools'
    body = {'username': 'check_' + uuid4().hex[:12], 'password': uuid4().hex}
    http.post(api + '/auth/register', json=body).raise_for_status()
    token = http.post(api + '/auth/login', json=body).raise_for_status().json()['access_token']
    auth = {'Authorization': 'Bearer ' + token}

    def post(path, data):
        response = http.post(api + path, headers={**auth, 'Idempotency-Key': uuid4().hex}, json=data)
        return response.raise_for_status().json()

    def get(path):
        return http.get(api + path, headers=auth).raise_for_status().json()

    def key(scope):
        return {'Authorization': 'Bearer ' + post('/mcp/token', {'scope': scope})['access_token']}

    knowledge, operations = key('knowledge'), key('operations')
    assert http.get(bridge).status_code == http.get(bridge, headers=auth).status_code == 401
    assert http.get(bridge, headers=knowledge).raise_for_status().json()['tools'] == ['search_knowledge']
    assert http.get(bridge, headers=operations).raise_for_status().json()['tools'] == ['create_wiki_draft']
    query = {'query': 'SC-PB27 多重？'}
    url = bridge + '/search_knowledge'
    assert http.post(url, headers=operations, json=query).status_code == 403
    assert http.post(url, headers=knowledge, json={**query, 'owner_id':'no'}).status_code == 422
    result = http.post(url, headers=knowledge, json=query).raise_for_status()
    assert '568' in result.text and result.headers['X-Trace-ID']
    print('REST -> MCP: scope checks, tool discovery, verified SC-PB27 568g')
    if not live:
        from contextlib import redirect_stdout
        import io
        from mcp_client import run
        with redirect_stdout(io.StringIO()) as output:
            options = argparse.Namespace(command="search", bridge=True, url=api.removesuffix("/api/v1"), username=body["username"],
                                         query=query["query"], sku="SC-PB27")
            assert asyncio.run(run(options, body["password"])) == 0
        assert "568" in output.getvalue()
        print("CLI --bridge verified")
    if live:
        # Deliberately stop at preview. No dispatch, approval, publishing or image requests.
        plan = post('/operations', {'brief':'只为 SC-PB27 重量问题规划一个消费者 FAQ。'})
        assert plan['plan']['source'] == 'deepseek'
        data = get('/llm/usage?trace_id=' + plan['operation_id'])['reports'][0]
        assert data['total_tokens'] and len(data['calls']) == 1 and not data['reserved']
        print('DeepSeek plan:', data['calls'][0]['effort'], data['total_tokens'], data['estimated_cny'])
        return
    sid = post('/consultations', {})['session_id']
    response = http.post(api + '/consultations/' + sid + '/messages',
                         headers=auth, json={'message':query['query']}).raise_for_status()
    assert '568' in response.text and 'answer_completed' in response.text
    print('Business -> private snapshot MCP: OK')
    # A second example exercises Wiki and FAQ handoff with no paid generations.
    res = http.post(api + '/consultations/' + sid + '/messages',
                    headers=auth, json={'message':'耳机拆封后能退吗？'}).raise_for_status()
    assert 'answer_completed' in res.text
    plan = post('/operations', {'brief':'分析最近耳机拆封退货的咨询，整理售后 Wiki 和消费者 FAQ。'})
    path = '/operations/' + plan['operation_id']
    post(path+'/execute', {'confirmed':True, 'expected_state_version':plan['state_version'],
                           'turn_id':plan['history']['questions'][0]['turn_id']})
    for _ in range(100):
        state = get(path)
        if state['status'] != 'running' and not any(c['status'] in ('running','queued') for c in state['children'].values()):
            break
        time.sleep(.25)
    assert state['status']=='dispatched' and state['children']['faq']['status']=='waiting_human', state['status']
    task = get('/content-tasks/' + state['children']['wiki']['task_id'])
    draft = {'task_id':task['task_id'], 'evidence_ids':[r['chunk_id'] for r in task['evidence_refs']][:8]}
    response = http.post(bridge+'/create_wiki_draft',headers=operations,json=draft).raise_for_status()
    assert response.json()['answer'] and get('/content-tasks/'+task['task_id'])['status']=='waiting_human'
    assert not get('/llm/usage')['reports']
    print('Wiki + FAQ: waiting for review, mock usage empty')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--live-preview', action='store_true', help='one paid DeepSeek planning request')
    args = parser.parse_args()
    for port in APPS:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', port))
    source = make_url(dotenv_values(BACKEND/'.env')['POSTGRES_URI'])
    if source.host not in ('localhost','127.0.0.1') or source.port != 55435:
        raise SystemExit('Expected project 15 local test database')
    db = source.set(database='commerce_fusion_test')
    RUN.mkdir(exist_ok=True, parents=True)
    os.environ.update(POSTGRES_URI=db.render_as_string(hide_password=False),
        DATABASE_URL=db.set(drivername='postgresql+asyncpg').render_as_string(hide_password=False),
        FUSION_PORT='8015', FUSION_KNOWLEDGE_MCP='1', MOCK_MODE='false' if args.live_preview else 'true',
        FUSION_KB_MODE='sample', FUSION_KNOWLEDGE_DIR=str(RUN/'snapshots'),
        FUSION_ACTIVATE_RETRIEVAL='sample', FUSION_MCP_INDEX_OPERATORS='', FUSION_TOKEN_BUDGET='36000')
    workers = []
    try:
        for port in APPS:
            proc = mp.get_context('spawn').Process(target=serve, args=(port,))
            proc.start()
            workers.append(proc)
        with httpx.Client(timeout=100, trust_env=False) as http:
            for _ in range(100):
                if not all(p.is_alive() for p in workers):
                    raise RuntimeError('Startup failed, check .runtime/gateway-smoke logs')
                try:
                    r = http.get('http://127.0.0.1:8115/health', timeout=4)
                    if r.status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(.5)
            else:
                raise TimeoutError('Startup timed out')
            sys.path.insert(0, str(BACKEND))
            check_concurrency(db)
            check(http, args.live_preview)
    finally:
        for proc in reversed(workers):
            if proc.is_alive():
                proc.terminate()
            proc.join(timeout=5)


if __name__ == '__main__':
    main()
