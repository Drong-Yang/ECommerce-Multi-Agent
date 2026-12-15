"""Opt-in high-effort DeepSeek probes with invented documents, no application database."""
import argparse
import asyncio
import os
from pathlib import Path
import sys

from dotenv import load_dotenv

BACKEND = Path(__file__).resolve().parents[1] / 'backend'
sys.path.insert(0, str(BACKEND))

from app.fusion.debate import deliberate
from app.fusion.facts import build_fact_bundle
from app.fusion.replanning import assess, next_research
from app.fusion.supervisor import supervise, research

SID = 'synthetic'
A = {'chunk_id':'a','kind':'product','sku':'SC-TEST10','content':'虚构练习品 SC-TEST10，重量 110g，标价 70 元。'}
B = {'chunk_id':'b','kind':'product','sku':'SC-TEST27','content':'虚构练习品 SC-TEST27，重量 300g，标价 140 元。'}
R = {'chunk_id':'r','kind':'rule','content':'虚构练习店规则，普通退货由买家支付退货运费。'}


class SyntheticKnowledge:
    fact_bundle = staticmethod(build_fact_bundle)

    async def retrieve(self, query, **kwargs):
        return {'knowledge_snapshot_id':SID,'sources':[A,B,R]}


async def run_research():
    kb = SyntheticKnowledge()
    state = {'topic_direction':'请说明 SC-TEST10 的重量、普通退货运费应由谁承担。',
             'content_type':'faq','content_brief':{},'knowledge_snapshot_id':SID,
             'product_scope':['SC-TEST10'],'evidence_refs':[A],'fact_bundle':kb.fact_bundle(SID,[A])}
    state.update(await supervise(state))
    if state['team_plan']['source'] != 'deepseek':
        return False
    for role in ('product','policy'):
        state.update(await research(state,role))
    state.update(await assess(state,kb))
    if state.get('retry_roles') != ['policy']:
        print('replan: unexpected route', state.get('retry_roles'))
        return False
    state.update(await research(state,'policy'))
    state.update(await assess(state,kb))
    print('replan:',state['replan_log'][0]['retry'],state['product_notes']['status'],
          state['policy_notes']['status'],next_research(state))
    for role in ('product', 'policy'):
        if state[role+'_notes'].get('gap'):
            print(role, state[role+'_notes']['gap'])
    return (next_research(state) == 'plan_topics' and state['product_notes']['ids'] == ['a']
            and state['policy_notes']['ids'] == ['r'])


async def run_peer():
    result = await deliberate(SyntheticKnowledge(),
        '主推 SC-TEST10 还是 SC-TEST27？用户行李有重量限制，必须轻于 150g，且预算不超过 100 元。',
        SID, mock=False)
    print('debate:',len(result['rounds']),result['resolution'],result['winner'],
          [[v['valid'] for v in votes] for votes in result['rounds']])
    return result['winner'] == 'SC-TEST10'


async def main():
    load_dotenv(BACKEND / '.env')
    os.environ.update(MOCK_MODE='false',DEEPSEEK_SUPERVISOR_EFFORT='high')
    return int(not all(await asyncio.gather(run_research(),run_peer())))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', required=True, help='Allow paid synthetic DeepSeek probes')
    parser.parse_args()
    raise SystemExit(asyncio.run(main()))
