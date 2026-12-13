"""Paired, endpoint-level regression harness. No hidden employer data."""

import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

import httpx

import core
from main import app

HERE = Path(__file__).parent
CASES = json.loads((HERE / "paired.json").read_text(encoding="utf8"))
BASE = "Client: Add verified member badge sorting. Improve mobile layout for our member cards. Launch on July 15."


async def check(client, group, case, label):
    async def post(url, **payload):
        r = await client.post(url, json=payload)
        r.raise_for_status()
        return r.json()

    q, expected, *extras = case
    if group == "knowledge":
        d = await post("/brain/query", question=q)
        ids = [ref["url"].split("/")[-1].split("-")[0] for ref in d["sources"]]
        checked = (
            dict(
                source=expected in ids,
                fact=bool(re.search(extras[0], d["answer"], re.I)),
            )
            if expected
            else dict(
                escalated=d["status"] == "human_required"
                and not ids
                and bool(d["ticket"])
            )
        )
        return checked, ids, d
    if group == "inbox":
        d = await post("/inbox/draft", body=q, name="Reese")
        required = expected != "how_to"
        checked = dict(
            intent=d["category"] == expected,
            review=(not required or d["risk_review"]) and not d["delivered"],
            reply=bool(d["reply"].strip())
            and not re.search(
                r"we (will|have) (?:refund|cancel)|your refund (?:is approved|has been)",
                d["reply"],
                re.I,
            ),
        )
        if extras[0]:
            checked.update(
                evidence=bool(d["sources"])
                and bool(re.search(extras[0], d["reply"], re.I))
            )
        return checked, d["category"], d
    baseline = None
    if expected in ("addition", "remove", "timeline"):
        first = await post("/scope", project=label, transcript=BASE)
        baseline = first["id"]
        await post(f"/scope/{baseline}/approve")
    d = await post("/scope", project=label, transcript=q, baseline=baseline, rate=83)
    labels = [i["approach"] for i in d["items"]]
    checked = dict(
        approval=(await client.get(f"/scope/{d['id']}/export")).status_code == 403,
        price=d["price"]
        == d["hours"] * 83
        == sum(t["price"] for i in d["items"] for t in i["tasks"]),
        evidence=all(
            i["quote"] and i["quote"] in (BASE if i["change"] == "Unchanged" else q)
            for i in d["items"]
        ),
        proposal=label in d["proposal"] and bool(d["items"]),
    )
    if expected in ("Configuration", "Custom", "Clarify"):
        checked["approach"] = expected in labels
        if expected == "Clarify":
            checked["question"] = bool(d["open_questions"])
        if expected == "Configuration":
            checked["source"] = any(i["sources"] for i in d["items"])
    elif expected == "gate":
        await post(f"/scope/{d['id']}/approve")
        checked["export"] = (await client.get(f"/scope/{d['id']}/export")).text == d[
            "proposal"
        ]
    else:
        checked["preserved"] = any(
            i["change"] == "Unchanged" and "mobile" in i["quote"].lower()
            for i in d["items"]
        )
        if expected == "remove":
            checked["removal"] = any(
                "badge" in t["quote"].lower() for t in d["removals"]
            )
        else:
            checked["changed"] = any(
                i["extra"] and (expected != "addition" or i["change"] == "Added")
                for i in d["items"]
            )
    return checked, labels, d


async def compare(live: bool = False):
    if live and not core.LIVE:
        raise SystemExit("Use explicit live configuration.")
    core.LIVE = live
    os.environ.pop("BRAIN_URL", None)
    # Keep example mail, projects and tickets out of the reviewer's workspace.
    if core.DATA.resolve() == (core.ROOT / "data").resolve():
        raise SystemExit(
            "Choose an isolated CONSULT_DATA directory with a frozen public index."
        )
    core.init()
    with core.db() as c:
        if not c.execute("select count(*) from docs where origin='web'").fetchone()[0]:
            raise SystemExit("Load the public help-center index first.")
    tiers = ["fast", "smart"] if live else ["offline"]
    scope_revision = "--scope-recheck" in sys.argv
    dest = core.DATA / (
        "scope-recheck.jsonl"
        if scope_revision and live
        else "paired-live.jsonl"
        if live
        else "paired-offline.jsonl"
    )
    prior = (
        [json.loads(line) for line in dest.read_text().splitlines()]
        if dest.exists()
        else []
    )
    done = {(r["tier"], r["task"], r["case"]) for r in prior}
    slots = asyncio.Semaphore(2)
    async with httpx.AsyncClient(
        base_url="http://local", transport=httpx.ASGITransport(app=app)
    ) as client:

        async def evaluate(tier, group, n, case):
            if (tier, group, n) in done:
                return
            async with slots:
                core.MODEL.set(tier)
                calls = []
                core.USAGE.set(calls)
                started = time.perf_counter()
                try:
                    checks, actual, answer = await check(
                        client, group, case, f"Trial-{tier}-{n}"
                    )
                except httpx.HTTPStatusError as e:
                    code = e.response.status_code
                    detail = e.response.json().get("detail", "")
                    if code in (402, 429, 503, 504) or "Claude returned HTTP" in str(
                        detail
                    ):
                        raise SystemExit(
                            f"Stopped at {tier} {group} {n}: {code} {detail}"
                        )
                    checks, actual, answer = (
                        {"completed": False},
                        code,
                        {"detail": detail},
                    )
                row = dict(
                    tier=tier,
                    task=group,
                    case=n,
                    passed=all(checks.values()),
                    checks=checks,
                    actual=actual,
                    ms=round(1000 * (time.perf_counter() - started), 1),
                    usd=round(sum(c["usd"] for c in calls), 8),
                    calls=calls,
                )
                with (core.DATA / "review.jsonl").open("a", encoding="utf8") as f:
                    print(json.dumps(dict(**row, answer=answer)), file=f)
                with dest.open("a", encoding="utf8") as f:
                    print(json.dumps(row), file=f)
                print(
                    group,
                    tier,
                    n,
                    row["passed"],
                    actual,
                    round(core.spend(), 5),
                    flush=True,
                )

        for group, cases in CASES.items():
            if scope_revision and group != "scope":
                continue
            await asyncio.gather(
                *(
                    evaluate(t, group, n, case)
                    for n, case in enumerate(cases, 1)
                    for t in tiers
                )
            )


if __name__ == "__main__":
    asyncio.run(compare("--live" in sys.argv))
