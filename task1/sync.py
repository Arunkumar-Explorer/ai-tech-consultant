"""A one-at-a-time, resumable Brilliant Directories importer."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import sqlite3
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from pydantic import BaseModel

import core
from core import db

SITE = "https://support.brilliantdirectories.com"
MAP = SITE + "/support/sitemap.xml"


def put(
    c: sqlite3.Connection,
    url: str,
    title: str,
    body: str,
    stamp: str = "",
    section: str = "",
    folder: str = "",
    images: list[dict[str, Any]] | None = None,
    origin: str = "web",
) -> None:
    images = images or []
    c.execute(
        "insert or replace into docs values(?,?,?,?,?,?,?,?)",
        (url, title, body, stamp, section, folder, json.dumps(images), origin),
    )
    c.execute("delete from search where url=?", (url,))
    text = body + "\n" + "\n".join(im["caption"] for im in images if im.get("caption"))
    c.execute("insert into search values(?,?,?)", (url, title, text))


def seed() -> None:
    with db() as c:
        if c.execute("select count(*) from docs").fetchone()[0]:
            return
        path = core.DATA / "import.json"
        if path.exists():
            for d in json.loads(path.read_text(encoding="utf8")):
                put(c, d["url"], d["title"], d["body_text"], origin="import")
        else:
            for slug, title, body in json.loads(
                Path(__file__).with_name("starter.json").read_text(encoding="utf8")
            ):
                put(
                    c,
                    SITE + "/support/solutions/articles/" + slug,
                    title,
                    body,
                    origin="starter",
                )


class Article(HTMLParser):
    def __init__(self, url: str):
        super().__init__()
        self.url = url
        self.inside = self.h1 = self.skip = self.crumb = self.link = False
        self.title = ""
        self.parts: list[str] = []
        self.images: list[dict] = []
        self.embedded_video = False
        self.trail: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if "breadcrumb" in (a.get("class") or "").split():
            self.crumb = True
        if tag == "a" and self.crumb:
            self.link = True
        if tag == "article":
            self.inside = True
        if not self.inside:
            return
        if tag == "h1":
            self.h1 = True
        if tag == "iframe" and "youtube.com/embed/" in (a.get("src") or ""):
            self.embedded_video = True
        if tag in ("style", "script"):
            self.skip = True
        if tag in ("h2", "h3", "h4", "p", "li", "tr", "br", "div"):
            self.parts.append("\n")
        if tag == "img":
            url = urljoin(self.url, a.get("data-src") or a.get("src") or "")
            if url.startswith("https://") and not any(
                x["url"] == url for x in self.images
            ):
                self.images.append(
                    {"url": url, "alt": a.get("alt") or "", "caption": ""}
                )

    def handle_endtag(self, tag: str) -> None:
        if tag == "div":
            self.crumb = False
        if tag == "a":
            self.link = False
        if tag == "article":
            self.inside = False
        if tag == "h1":
            self.h1 = False
        if tag in ("style", "script"):
            self.skip = False

    def handle_data(self, data: str) -> None:
        text = " ".join(data.split())
        if self.link and self.crumb and text:
            self.trail.append(text)
        if self.inside and not self.skip and text:
            if self.h1:
                self.title += text
            else:
                self.parts.append(text + " ")

    def result(self) -> tuple[str, str, str, str, list[dict]]:
        lines = [s.strip() for s in "".join(self.parts).splitlines() if s.strip()]
        body = "\n".join(s for s in lines if not s.startswith("Link:"))
        if not body and self.embedded_video:
            body = "Embedded video only. Open the source to watch it. No verified transcript is available."
        if not body and self.images:
            body = "Image-only guide. Review the source screenshots before using these instructions."
        if not self.title or len(body) < 15:
            raise ValueError("No readable article")
        trail = self.trail + [""] * 3
        return self.title, body, trail[1], trail[2], self.images


def entries(xml: bytes) -> dict[str, str]:
    root = ET.fromstring(xml)
    rows = {}
    for item in root.findall("{*}url"):
        url = item.findtext("{*}loc", "").strip()
        if url.startswith(SITE + "/support/solutions/articles/"):
            rows[url] = item.findtext("{*}lastmod", "").strip()
    if not rows:
        raise ValueError("Empty or invalid sitemap")
    return rows


def reconcile(rows: dict[str, str]) -> tuple[list[tuple[str, str]], int]:
    if not rows:
        raise ValueError("Refusing to reconcile an empty sitemap.")
    with db() as c:
        c.execute("begin immediate")
        # The small starter collection uses stable numeric URLs. The sitemap
        # appends a slug. Keep starters usable until the corresponding fetch succeeds.
        aliases = {}
        for url in rows:
            prefix, separator, slug = url.rpartition("/")
            aliases[prefix + separator + slug.partition("-")[0]] = url
        for doc in c.execute("select url from docs where origin='starter'").fetchall():
            old = doc["url"]
            new = aliases.get(old)
            if (
                new
                and old != new
                and not c.execute("select 1 from docs where url=?", (new,)).fetchone()
            ):
                c.execute("update docs set url=? where url=?", (new, old))
                c.execute("update search set url=? where url=?", (new, old))
        saved = dict(
            c.execute("select url,stamp from docs where origin!='expert'").fetchall()
        )
        gone = set(saved) - set(rows)
        if len(saved) > 10 and len(gone) > len(saved) * 0.4:
            raise ValueError(
                "Unexpected sitemap shrinkage. Review before removing articles."
            )
        for url in gone:
            for table in ("docs", "search"):
                c.execute(f"delete from {table} where url=?", (url,))
        return [(u, v) for u, v in rows.items() if not v or saved.get(u) != v], len(
            gone
        )


class Caption(BaseModel):
    description: str
    legible: bool


async def read(client: httpx.AsyncClient, url: str) -> httpx.Response:
    for retry in range(3):
        try:
            r = await client.get(url)
            if r.status_code == 404:
                return r
            r.raise_for_status()
            return r
        except httpx.HTTPError as exc:
            if retry == 2:
                raise
            delay = 3 * 2**retry
            if isinstance(exc, httpx.HTTPStatusError):
                status = exc.response.status_code
                if status < 500 and status not in (408, 429):
                    raise
                retry_after = exc.response.headers.get("retry-after", "")
                if retry_after.isdigit():
                    delay = max(delay, min(300, int(retry_after)))
            await asyncio.sleep(delay)
    raise RuntimeError


async def vision(client: httpx.AsyncClient, limit: int) -> int:
    count = 0
    local = os.getenv("LOCAL_OCR") == "yes"
    if (not core.LIVE and not local) or limit <= 0:
        return 0
    with db() as c:
        docs = c.execute(
            "select * from docs where images!='[]' order by url"
        ).fetchall()
    for d in docs:
        images = json.loads(d["images"])
        for im in images:
            if count >= limit:
                return count
            host = urlsplit(im["url"]).hostname or ""
            trusted = host.endswith(
                (
                    ".freshdesk.com",
                    ".freshdeskusercontent.com",
                    ".brilliantdirectories.com",
                    ".freshworks.com",
                )
            ) or im["url"].startswith("https://s3.amazonaws.com/cdn.freshdesk.com/")
            if im.get("caption") or im.get("checked") or not trusted:
                continue
            count += 1
            await asyncio.sleep(1)
            try:
                img = await read(client, im["url"])
            except httpx.HTTPError:
                continue
            mime = img.headers.get("content-type", "").split(";")[0]
            if (
                img.status_code == 404
                or mime not in ("image/jpeg", "image/png", "image/gif", "image/webp")
                or len(img.content) > 3700000
            ):
                # Persist non-actionable images, or a small batch will keep
                # selecting the very same unsupported file on every pass.
                result = Caption(description="", legible=False)
            elif local:
                from task1.ocr import recognize

                try:
                    text = await recognize(img.content)
                except (ValueError, OSError):
                    text = ""
                result = Caption(
                    description="Screenshot text (OCR): " + text, legible=len(text) > 10
                )
            else:
                result = await core.ask(
                    "vision",
                    "Describe visible controls, exact menu labels and settings. Flag illegible or decorative images.",
                    d["title"],
                    Caption,
                    image=dict(
                        type="base64",
                        media_type=mime,
                        data=base64.b64encode(img.content).decode(),
                    ),
                    limit=250,
                )
            im.update(
                checked=True, caption=result.description if result.legible else ""
            )
            with db() as c:
                c.execute("begin immediate")
                current = c.execute(
                    "select stamp from docs where url=?", (d["url"],)
                ).fetchone()
                if not current or current["stamp"] != d["stamp"]:
                    break
                put(
                    c,
                    d["url"],
                    d["title"],
                    d["body"],
                    d["stamp"],
                    d["section"],
                    d["folder"],
                    images,
                    origin=d["origin"],
                )
    return count


def retain_captions(c, url, images):
    """Retain processed public attachments when only the surrounding text changes."""
    previous = c.execute(
        "select images from docs where url=? and origin='web'", (url,)
    ).fetchone()
    if not previous:
        return
    old = {im["url"]: im for im in json.loads(previous[0])}
    for im in images:
        prior = old.get(im["url"], {})
        if (
            im["url"].startswith(
                "https://s3.amazonaws.com/cdn.freshdesk.com/data/helpdesk/attachments/"
            )
            and prior.get("caption")
            and not im.get("caption")
        ):
            im.update(checked=True, caption=prior["caption"])


def begin() -> int:
    with db() as c:
        c.execute("begin immediate")
        c.execute(
            "update sync set status='interrupted' where status='running' and started<datetime('now','-4 hours')"
        )
        if c.execute("select id from sync where status='running'").fetchone():
            return 0
        return c.execute("insert into sync(status) values('running')").lastrowid


async def sync(job: int, batch: int | None = None) -> None:
    detail, status = "", "interrupted"
    try:
        async with httpx.AsyncClient(
            timeout=18,
            follow_redirects=True,
            headers={
                "User-Agent": "ConsultDesk/1.0 (training project, sequential indexer)"
            },
        ) as client:
            rows = entries((await read(client, MAP)).content)
            pending, removed = reconcile(rows)
            with db() as c:
                c.execute(
                    "update sync set total=?,removed=? where id=?",
                    (len(pending), removed, job),
                )
            errors = 0
            for url, stamp in pending[:batch]:
                await asyncio.sleep(1)
                try:
                    r = await read(client, url)
                    if r.status_code == 404:
                        with db() as c:
                            c.execute("delete from docs where url=?", (url,))
                            c.execute("delete from search where url=?", (url,))
                            c.execute(
                                "update sync set removed=removed+1,detail=? where id=?",
                                ("HTTP 404: " + url, job),
                            )
                        detail = "HTTP 404: " + url
                        continue
                    page = Article(url)
                    page.feed(r.text)
                    page.close()
                    title, body, section, folder, images = page.result()
                    with db() as c:
                        c.execute("begin immediate")
                        retain_captions(c, url, images)
                        put(c, url, title, body, stamp, section, folder, images)
                        c.execute("update sync set done=done+1 where id=?", (job,))
                except (ValueError, httpx.HTTPError) as exc:
                    errors += 1
                    detail = f"{type(exc).__name__} on {url}"
                    with db() as c:
                        c.execute(
                            "update sync set errors=?,detail=? where id=?",
                            (errors, detail, job),
                        )
                    if errors >= 10:
                        break
            await vision(client, int(os.getenv("VISION_LIMIT", "0")))
            status = (
                "partial" if errors or (batch and len(pending) > batch) else "complete"
            )
    except Exception as exc:
        detail = type(exc).__name__ + ": " + str(exc)[:180]
        status = "failed"
    finally:
        with db() as c:
            c.execute(
                "update sync set status=?,detail=? where id=?", (status, detail, job)
            )


async def daily() -> None:
    while True:
        with db() as c:
            due = not c.execute(
                "select id from sync where started>datetime('now','-1 day') and status='complete'"
            ).fetchone()
        if due and (job := begin()):
            await sync(job)
        await asyncio.sleep(3600)


if __name__ == "__main__":
    core.init()
    seed()
    if job := begin():
        asyncio.run(sync(job))
        with db() as c:
            print(dict(c.execute("select * from sync where id=?", (job,)).fetchone()))
