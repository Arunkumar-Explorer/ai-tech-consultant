"""Use an isolated database snapshot. Never put test reviews into the user's inbox."""

import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

import httpx

import core
from main import app
from task1.sync import seed

HERE = Path(__file__).parent


async def run_case(client, task, case):
    async def post(path, **data):
        r = await client.post(path, json=data)
        r.raise_for_status()
        return r.json()

    q, expected, *rest = case
    if task == 1:
        result = await post("/brain/query", question=q)
        got = bool(result["sources"])
        return got == expected, got
    if task == 2:
        d = await post("/inbox/draft", body=q)
        return d["category"] == expected and (not rest[0] or d["risk_review"]), [
            d["category"],
            d["risk_review"],
        ]
    project = "Evaluation"
    baseline = None
    if expected == "scope_change_flagged":
        first = await post(
            "/scope",
            project=project,
            transcript="Add verified member badge sorting and launch in six weeks",
        )
        baseline = first["id"]
        await post(f"/scope/{baseline}/approve")
    scope = await post("/scope", project=project, transcript=q, baseline=baseline)
    if expected == "blocked_until_approved":
        code = (await client.get(f"/scope/{scope['id']}/export")).status_code
        return code == 403, code
    if baseline:
        return bool(scope["removed"] or any(i["extra"] for i in scope["items"])), scope[
            "removed"
        ]
    labels = [i["approach"] for i in scope["items"]]
    return {
        "existing_configuration": "Configuration",
        "potential_custom_development": "Custom",
        "needs_clarification": "Clarify",
        "existing_feature_with_limitation": "Clarify",
    }[expected] in labels, labels


async def run():
    live = "--live" in sys.argv
    if live and not core.LIVE:
        sys.exit("Set MODE=live and a budget in .env before live evaluations.")
    core.LIVE = live
    os.environ.pop("BRAIN_URL", None)
    core.init()
    seed()
    out = HERE / ("live.jsonl" if live else "offline.jsonl")
    if live and out.exists():
        sys.exit("Archive your previous live.jsonl before a new comparison.")
    source = core.DATA
    with tempfile.TemporaryDirectory() as tmp:
        core.DATA = Path(tmp)
        with sqlite3.connect(source / "consult.sqlite") as src, core.db() as target:
            src.backup(target)
            for table in ("tickets", "drafts", "streak", "scopes"):
                target.execute("delete from " + table)
        src.close()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://local"
        ) as client:
            with out.open("w", encoding="utf8") as f:
                for tier in ["fast", "smart"] if live else ["offline"]:
                    core.MODEL.set(tier)
                    for task in [1, 2, 3]:
                        cases = json.loads(
                            (HERE / f"task{task}_cases.json").read_text()
                        )
                        hits = 0
                        for idx, case in enumerate(cases):
                            calls = []
                            core.USAGE.set(calls)
                            t = time.perf_counter()
                            try:
                                ok, actual = await run_case(client, task, case)
                            except httpx.HTTPStatusError as e:
                                print(
                                    "Stopped",
                                    e.response.status_code,
                                    e.response.text[:180],
                                )
                                return
                            hits += ok
                            row = dict(
                                tier=tier,
                                task=task,
                                case=idx + 1,
                                passed=ok,
                                actual=actual,
                                ms=round((time.perf_counter() - t) * 1000, 2),
                                usd=sum(c["usd"] for c in calls),
                                calls=calls,
                            )
                            print(json.dumps(row), file=f, flush=True)
                        print(tier, task, hits, len(cases))


if __name__ == "__main__":
    asyncio.run(run())
