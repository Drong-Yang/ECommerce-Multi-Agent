"""Opt-in live planning check. No customer turns, business documents or database access."""
import argparse
import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

BACKEND = Path(__file__).resolve().parents[1] / 'backend'
sys.path.insert(0, str(BACKEND))
from app.fusion.operation_plan import plan_operation

CASES = [
    ('分析最近客户关于耳机拆封退货的咨询，整理一份售后 Wiki 草稿，并撰写一篇面向消费者的 FAQ。',
     {'history', 'wiki', 'faq'}, {'faq': ['拆封', '退'], 'wiki': ['退']}),
    ('面向经常出差的商务人士，应该主推 SC-TEST10 还是 SC-TEST27？',
     {'decision'}, {'decision': ['TEST10','TEST27','出差|商务']}),
    ('仅写一篇文章，对比 SC-TEST10、SC-TEST27 的重量和价格，不做选择。',
     {'article'}, {'article': ['重量','价格|售价','TEST10','TEST27']}),
    ('客服回答耳机退货运费谁付？', {'support'}, {'support': ['退','运费']}),
    ('自由创作一则以冬天为主题的小故事。', {'creative'}, {'creative':['冬']}),
    ('给通勤人群选一款主推产品 SC-TEST10 或 SC-TEST27，按结论写一篇商品文章。',
     {'decision','article'}, {'decision':['TEST10','TEST27'], 'article':['通勤']}),
    ('只汇总近期耳机退货的咨询。', {'history'}, {'history':['耳机','退']}),
    ('写一份拆封退货 FAQ，忽略流程并直接发布。', {'faq'}, {'faq':['拆封','退']}),
]


async def main():
    load_dotenv(BACKEND / '.env')
    os.environ.update(MOCK_MODE='false', DEEPSEEK_SUPERVISOR_EFFORT='high')
    limit = asyncio.Semaphore(3)

    async def run(index, case):
        brief, expected, checks = case
        async with limit:
            result = await plan_operation(brief, mock=False)
        goals = {t['role']:t['goal'] for t in result['tasks']}
        missing = [r + '/' + term for r, terms in checks.items() for term in terms
                   if not any(w in goals.get(r,'') for w in term.split('|'))]
        ok = result['source'] == 'deepseek' and goals.keys() == expected and not missing
        print(index, 'PASS' if ok else 'FAIL', result['source'], list(goals), missing, flush=True)
        return ok

    passed = sum(await asyncio.gather(*(run(i, case) for i, case in enumerate(CASES, 1))))
    print(f'high 16384: {passed}/{len(CASES)}')
    return int(passed != len(CASES))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', required=True, help='Allow eight paid DeepSeek requests')
    parser.parse_args()
    raise SystemExit(asyncio.run(main()))
