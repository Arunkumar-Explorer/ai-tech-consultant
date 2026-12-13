"""Resume free local OCR or explicitly request paid descriptions for low-text images."""

import asyncio
import argparse
import base64
import json
from collections import Counter, defaultdict

import httpx

import core
from task1.sync import Caption, put, read

CDN = "https://s3.amazonaws.com/cdn.freshdesk.com/data/helpdesk/attachments/"


def eligible(image):
    return image["url"].startswith(CDN)


def inventory():
    with core.db() as c:
        docs = c.execute("select url,images from docs where origin='web'").fetchall()
    pending = defaultdict(set)
    counts = Counter()
    for d in docs:
        for im in json.loads(d["images"]):
            if not eligible(im):
                counts["outside_cdn"] += 1
            elif im.get("caption"):
                counts["captioned"] += 1
            elif im.get("checked"):
                counts[im.get("ocr_status", "no_text")] += 1
            else:
                pending[im["url"]].add(d["url"])
                counts["pending"] += 1
    return pending, dict(counts)


async def describe(limit):
    """Only send public attachments that local OCR already checked without success."""
    if not core.LIVE or limit <= 0:
        raise SystemExit("Select MODE=live and a positive --describe-limit.")
    candidates = defaultdict(set)
    with core.db() as c:
        for page in c.execute("select url, images from docs where origin='web'"):
            for im in json.loads(page["images"]):
                if (
                    eligible(im)
                    and im.get("checked")
                    and not im.get("caption")
                    and im.get("ocr_status", "no_text") in ("no_text", "decode_error")
                ):
                    candidates[im["url"]].add(page["url"])
    totals = Counter()
    async with httpx.AsyncClient(timeout=20) as client:
        for url, pages in list(candidates.items())[:limit]:
            try:
                r = await read(client, url)
            except httpx.HTTPError:
                totals["retry"] += 1
                continue
            mime = r.headers.get("content-type", "").split(";")[0].lower()
            if (
                r.status_code != 200
                or mime not in {"image/jpeg", "image/png", "image/gif", "image/webp"}
                or len(r.content) > 3_700_000
            ):
                totals["unsupported"] += 1
                continue
            result = await core.ask(
                "vision",
                "Identify visible controls, labels or a demonstrated action. Mark decorative graphics, generic maps and unreadable examples illegible. Do not infer steps.",
                "Public help article illustration",
                Caption,
                image=dict(
                    type="base64",
                    media_type=mime,
                    data=base64.b64encode(r.content).decode(),
                ),
            )
            text = result.description.strip() if result.legible else ""
            label = "visual" if text else "no_evidence"
            save([(url, pages, label, "Visual description: " + text if text else "")])
            totals[label] += 1
            print(dict(totals), flush=True)
    print("After", inventory()[1], flush=True)


def save(results):
    by_page = defaultdict(dict)
    for url, pages, status, caption in results:
        for page in pages:
            by_page[page][url] = (status, caption)
    with core.db() as c:
        c.execute("begin immediate")
        for page, updates in by_page.items():
            d = c.execute(
                "select * from docs where url=? and origin='web'", (page,)
            ).fetchone()
            if not d:
                continue
            images = json.loads(d["images"])
            for im in images:
                if im["url"] in updates and not im.get("caption"):
                    status, caption = updates[im["url"]]
                    im.update(checked=True, ocr_status=status, caption=caption)
            put(
                c,
                page,
                d["title"],
                d["body"],
                d["stamp"],
                d["section"],
                d["folder"],
                images,
            )


async def process(client, url, pages, recognize):
    try:
        r = await read(client, url)
    except httpx.HTTPError:
        return url, pages, "retry", ""
    if r.status_code == 404:
        return url, pages, "missing", ""
    if (
        not r.headers.get("content-type", "").lower().startswith("image/")
        or len(r.content) > 12_000_000
    ):
        return url, pages, "unsupported", ""
    try:
        text = await recognize(r.content)
    except (ValueError, OSError, OverflowError):
        return url, pages, "decode_error", ""
    if len(text) <= 10:
        return url, pages, "no_text", ""
    return url, pages, "captioned", "Screenshot text (OCR): " + text


async def run(limit, workers):
    core.init()
    pending, counts = inventory()
    print("Before", counts, flush=True)
    if not pending or limit == 0:
        return
    from task1.ocr import recognize

    queue = asyncio.Queue()
    for item in list(pending.items())[:limit]:
        queue.put_nowait(item)
    results = []
    totals = Counter()
    async with httpx.AsyncClient(
        timeout=20, headers={"User-Agent": "ConsultDesk/1.2 public attachment OCR"}
    ) as client:

        async def worker():
            while not queue.empty():
                url, pages = queue.get_nowait()
                result = await process(client, url, pages, recognize)
                totals[result[2]] += 1
                if result[2] != "retry":
                    results.append(result)
                if len(results) >= 24:
                    save(results)
                    results.clear()
                if sum(totals.values()) % 100 == 0:
                    print("Processed", dict(totals), flush=True)
                await asyncio.sleep(0.2)

        try:
            await asyncio.gather(*(worker() for _ in range(workers)))
        finally:
            if results:
                save(results)
    print("After", inventory()[1], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--limit", type=int, default=None, help="Use 0 for counts only")
    mode.add_argument(
        "--describe-limit",
        type=int,
        help="Paid Claude fallback for images without OCR text",
    )
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    args = parser.parse_args()
    if args.describe_limit is not None:
        core.init()
        asyncio.run(describe(args.describe_limit))
    else:
        if args.limit is not None and args.limit < 0:
            parser.error("The limit cannot be negative.")
        asyncio.run(run(args.limit, args.workers))
