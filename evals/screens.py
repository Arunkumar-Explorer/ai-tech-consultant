"""Paired screenshot caption benchmark using the existing local OCR sample."""

import asyncio
import base64
import hashlib
import json
import re
import time


import httpx
import core
from task1.sync import Caption, read


def words(s):
    return set(re.findall(r"[a-z]{4,}", s.lower())) - {
        "screenshot",
        "text",
        "with",
        "from",
        "this",
        "that",
        "your",
        "brilliant",
        "directories",
        "site",
        "page",
        "website",
    }


async def run():
    if not core.LIVE:
        raise RuntimeError("Explicit MODE=live required")
    root = core.DATA
    raw = core.DATA / "captions.jsonl"
    manifest = root / "screens.jsonl"
    done = (
        {
            (r["sha"], r["tier"])
            for r in map(json.loads, manifest.read_text().splitlines())
        }
        if manifest.exists()
        else set()
    )
    complete = {
        sha for sha, _ in done if (sha, "fast") in done and (sha, "smart") in done
    }
    with core.db() as c:
        docs = c.execute(
            "select title,images,url from docs where origin='web' and images like '%Screenshot text (OCR)%' order by url"
        ).fetchall()
    async with httpx.AsyncClient(timeout=25, follow_redirects=True) as client:
        for d in docs:
            for im in json.loads(d["images"]):
                if len(complete) >= 20:
                    return
                expected = words(im.get("caption", ""))
                if len(expected) < 4 or not im["url"].startswith(
                    "https://s3.amazonaws.com/cdn.freshdesk.com/"
                ):
                    continue
                await asyncio.sleep(1)
                resp = await read(client, im["url"])
                mime = resp.headers.get("content-type", "").split(";")[0]
                if (
                    mime not in ("image/jpeg", "image/png", "image/gif", "image/webp")
                    or len(resp.content) > 3700000
                ):
                    continue
                key = hashlib.sha256(resp.content).hexdigest()
                if key in complete:
                    continue
                image = dict(
                    type="base64",
                    media_type=mime,
                    data=base64.b64encode(resp.content).decode(),
                )
                for tier in ["fast", "smart"]:
                    if (key, tier) in done:
                        continue
                    calls = []
                    core.USAGE.set(calls)
                    started = time.monotonic()
                    result = await core.ask(
                        "vision",
                        "Describe visible controls, exact menu labels and settings. Flag illegible or decorative images.",
                        d["title"],
                        Caption,
                        tier=tier,
                        image=image,
                        limit=250,
                    )
                    hit = len(words(result.description) & expected)
                    record = dict(
                        case=len(complete) + 1,
                        sha=key,
                        article=d["url"].split("/")[-1].split("-")[0],
                        tier=tier,
                        overlap=hit,
                        passed=result.legible and hit >= 2,
                        ms=round(1000 * (time.monotonic() - started)),
                        calls=calls,
                        usd=sum(i["usd"] for i in calls),
                    )
                    with manifest.open("a", encoding="utf8") as f:
                        print(json.dumps(record), file=f)
                    with raw.open("a", encoding="utf8") as f:
                        print(
                            json.dumps(dict(**record, description=result.description)),
                            file=f,
                        )
                complete.add(key)
                print(
                    "Pairs", len(complete), "ledger", round(core.spend(), 5), flush=True
                )


if __name__ == "__main__":
    asyncio.run(run())
