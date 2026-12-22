"""Check Wiki routing and compare duplicate previews locally without running a server.

No database server, embedding credentials or model requests are required.
The preview comparison uses the previous implementation from Git history.
"""
import argparse
import asyncio
from collections import Counter
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, patch

import replay_wiki_drill as drill
from app.fusion import api, operations

BASELINE = "c80d49933c906df611b392b3744013581710a1c9"
PAIRS = 20


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


async def wiki_routes():
    _, pages, links = drill.load_packet()
    with tempfile.TemporaryDirectory() as folder:
        knowledge = drill.KnowledgeService(Path(folder) / "snapshots", mode="sample")
        repo = drill.Repository("sqlite:///:memory:")
        try:
            with (
                patch.object(api, "LLMService", side_effect=AssertionError("model call")),
                patch.object(api, "answer_knowledge_gap", side_effect=AssertionError("gap call")),
                patch.object(api, "classify_dialogue_intent", side_effect=AssertionError("intent call")),
                patch.object(knowledge, "retrieve", AsyncMock(wraps=knowledge.retrieve)),
            ):
                results, _ = await drill.replay(repo, knowledge, pages, links)
        finally:
            repo.close()
    cases = results["cases"]
    routes = Counter((c["before"]["answer_route"], c["final_check"]["answer_route"]) for c in cases)
    for (before, after), count in sorted(routes.items()):
        print(f"Wiki: {before} -> {after}: {count}")
    check(len(cases) == 80 and sum(n for (b, _), n in routes.items() if b == "no_evidence") == 71,
          "The initial Wiki fixture has changed")
    check(results["final_replay"]["wiki_hits"] == 75 and results["final_replay"]["held_out"] == 5,
          "Unexpected final Wiki routing")


def previous_preview():
    path = "backend/app/fusion/operations.py"
    try:
        code = subprocess.check_output(["git", "-C", str(drill.ROOT), "show", f"{BASELINE}:{path}"])
    except (FileNotFoundError, subprocess.CalledProcessError) as exc:
        raise SystemExit("Preview comparison needs a full Git clone. Use --wiki-only for Wiki replay.") from exc
    module = ModuleType("app.fusion.preview_baseline")
    module.__package__ = "app.fusion"
    sys.modules[module.__name__] = module
    exec(compile(code, f"{BASELINE[:7]}:{path}", "exec"), module.__dict__)
    return module


async def preview_calls(version, ops):
    with tempfile.TemporaryDirectory() as folder:
        repo = drill.Repository("sqlite:///" + str(Path(folder) / "ledger.db"))
        try:
            repo.initialize()

            async def db(name, *args):
                return await asyncio.to_thread(getattr(repo, name), *args)

            async def fake_planner(*args, **kwargs):
                await asyncio.sleep(0.075)
                return {"tasks": [{"role": "faq"}]}

            runtime = SimpleNamespace(repo=repo, db=db)
            request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(fusion=runtime)))
            user = SimpleNamespace(id="synthetic-account")
            with (
                patch.object(ops, "active_id", return_value="fixture"),
                patch.object(ops, "plan_operation", side_effect=fake_planner) as called,
            ):
                for index in range(PAIRS):
                    brief = ops.Brief(brief=f"整理 FAQ {index}")
                    key = f"same-key-{index}"
                    first, second = await asyncio.gather(
                        ops.preview(brief, request, user, key),
                        ops.preview(brief, request, user, key),
                    )
                    check(first["operation_id"] == second["operation_id"], "Duplicate plan")
                plans = len(repo.list("operation", user.id))
                print(f"{version}: {PAIRS} pairs, {called.await_count} planner calls, {plans} plans")
                check(plans == PAIRS, "Unexpected plan count")
                return called.await_count
        finally:
            repo.close()


async def main():
    # Windows asyncio creates an internal loopback pair when it starts.
    sys.addaudithook(drill.deny_network)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wiki-only", action="store_true")
    args = parser.parse_args()
    await wiki_routes()
    if not args.wiki_only:
        before = await preview_calls(BASELINE[:7], previous_preview())
        after = await preview_calls("working tree", operations)
        check(after == PAIRS, "Current preview did not coalesce a pair")
        print(f"Planner call reduction for paired duplicates: {1 - after / before:.1%}")


if __name__ == "__main__":
    os.chdir(drill.ROOT)
    asyncio.run(main())
