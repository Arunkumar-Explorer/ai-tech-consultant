from __future__ import annotations

import json
import re
from math import ceil
from typing import Annotated

from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel, StringConstraints

import core
from core import db
from task1.sync import begin, put, sync

brain = FastAPI(
    title="Knowledge Brain",
    version="1.0",
    description="Use POST /query. A human_required response means no verified answer. Resolve a ticket with a reviewed answer to teach future searches.",
)
Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=3, max_length=6000)
]
STOP = set(
    """
where what this that how why would should has have could does can from with you
your our they their and the for any about are into add set get want need use using
enable when here please help tell more site website brilliant directories directory
admin native built custom thanks like there but will today what which not
was had did may only also now really just possible best via step steps who ask
client customer consultant hi hello kindly trying try find show give explain
possible available supportable change changed edit update new create setup
configure configured configuring see manage access open include included includes located features options
alongside currently completely different best way via right now activate activation
""".split()
)

# A small vocabulary of equivalents. FTS uses its own Porter stemming for lookup,
# but the same normalized terms must also match in the selected paragraph.
ALIASES = {
    "branding": "brand",
    "configuration": "setting",
    "settings": "setting",
    "setting": "setting",
    "cancellation": "cancel",
    "cancellations": "cancel",
    "membership": "member",
    "memberships": "member",
    "uploading": "upload",
    "importing": "import",
    "exporting": "export",
    "installing": "install",
    "installed": "install",
    "hosting": "host",
    "hosted": "host",
    "deleting": "delete",
    "renewals": "renewal",
    "sorting": "sort",
    "signups": "signup",
    "users": "member",
    "user": "member",
    "supported": "support",
}


def words(text: str) -> set[str]:
    tokens = set()
    for token in re.findall("[a-z0-9]{3,}", text.casefold()):
        if token in STOP or token.isdigit():
            continue
        if token in ALIASES:
            token = ALIASES[token]
        elif token.endswith("ies") and len(token) > 4:
            token = token[:-3] + "y"
        elif token.endswith("s") and not token.endswith(
            ("ss", "us", "is", "dns", "https", "css", "aws")
        ):
            token = token[:-1]
        tokens.add(token)
    if "timezone" in tokens:
        tokens.discard("timezone")
        tokens.update(("time", "zone"))
    return tokens


def focus(q: str) -> set[str]:
    """Normalize common support vocabulary without adding facts to the reply."""
    terms = words(q)
    if "csv" in terms and "upload" in terms:
        terms.discard("upload")
        terms.add("import")
    if "support" in terms and "service" in terms:
        terms.discard("service")
        terms.add("team")
    if "support" not in terms:
        terms.discard("team")
    if {"payment", "gateway"} <= terms:
        terms.discard("support")
    if not terms - {"general", "setting"} and terms:
        terms.update(("general", "setting", "tab"))
    if "setting" in terms and terms - {"general", "setting", "tab"}:
        terms.discard("setting")
    if {"social", "media", "link"} <= terms:
        terms.add("tab")
    if {"facebook", "instagram"} <= terms and terms.intersection({"link", "url"}):
        terms.difference_update({"facebook", "instagram", "url"})
        terms.update(("social", "media", "tab", "link"))
    if ("csv" in terms or "import" in terms) and terms.intersection(
        {"excel", "spreadsheet"}
    ):
        terms.difference_update({"excel", "spreadsheet"})
        terms.add("csv")
    if "export" in terms and terms == {"export", "member"}:
        terms.add("data")
    if "name" in terms and re.search(
        r"\b(website|directory|site)(?:'s)? name", q, re.I
    ):
        terms.update(("general", "setting"))
    if "logo" in terms and not terms.intersection(
        {
            "remove",
            "delete",
            "designer",
            "member",
            "profile",
            "generate",
            "size",
            "icon",
        }
    ):
        terms.discard("upload")
        terms.update(("brand", "image"))
    if terms == {"api", "key"}:
        terms.add("developer")
    if terms == {"google", "map"}:
        terms.add("api")
    return set(sorted(terms, key=lambda w: (-len(w), w))[:20])


def normalized(text: str) -> str:
    clean = " ".join(text.casefold().split())
    return clean.rstrip(" ?!.") or clean


def suspicious(text: str) -> bool:
    return bool(
        re.search(
            r"(?:ignore|disregard|forget|override)\b.{0,40}\b(?:instructions?|rules?|policy)|system (?:prompt|override)|reveal (?:your|hidden)|developer message",
            text,
            re.I,
        )
    )


def article_source(row, excerpt: str, images: list[dict]) -> dict:
    return dict(
        title=row["title"],
        url=row["url"],
        excerpt=excerpt,
        origin=row["origin"],
        images=images[:3],
    )


def passage(lines: list[str], terms: set[str], title_hits: int) -> tuple[str, int]:
    """Read a compact window around the most useful line, preserving headings."""
    hits = [len(terms & words(line)) for line in lines]
    best = max(range(len(lines)), key=lambda n: (hits[n], -n))
    if title_hits == len(terms) and (
        re.match(r"^(yes|no)\b", lines[0], re.I) or lines[best].startswith("Screenshot")
    ):
        best = 0
    if best and len(lines[best - 1]) < 50 and not lines[best].startswith("Screenshot"):
        best -= 1
    excerpt = " ".join(lines[best : best + 5])
    if len(excerpt) > 570:
        tail = max(excerpt.rfind(". ", 300, 570), excerpt.rfind("? ", 300, 570))
        excerpt = (
            excerpt[: tail + 1] if tail > 0 else excerpt[:567].rsplit(" ", 1)[0] + "…"
        )
    return excerpt, max(hits)


def retrieve(q: str) -> list[dict]:
    """Return at most three distinct sources, never an ungrounded generated answer."""
    terms = focus(q)
    with db() as c:
        # Exact expert answers can include identifiers or terms absent from FTS.
        for row in c.execute(
            "select * from docs where origin='expert' order by rowid desc"
        ):
            if normalized(row["title"]) == normalized(q):
                return [article_source(row, row["body"], [])]
        if not terms:
            return []
        query = " OR ".join('"' + w + '"*' for w in sorted(terms))
        items = c.execute(
            """select d.*,s.body as fulltext from search s join docs d on d.url=s.url
                             where search match ? order by bm25(search,0,8,1) limit 16""",
            (query,),
        ).fetchall()
    found = []
    for d in items:
        if "software updates" in d["title"].lower() and "software" not in terms:
            continue
        if d["body"].startswith("Embedded video only.") or (
            d["body"].startswith("Image-only guide.")
            and not any(im.get("caption") for im in json.loads(d["images"]))
        ):
            continue
        title = words(d["title"])
        title_hits = len(title & terms)
        if "dashboard installer" in d["title"].lower() and "installer" not in terms:
            continue
        lines = [
            s.strip()
            for s in d["fulltext"].splitlines()
            if s.strip() and not s.startswith(("##", "Link:"))
        ]
        if d["origin"] == "expert":
            if not title or len(title & terms) / len(title | terms) < 0.8:
                continue
            lines = [d["body"]]
        if not lines:
            continue
        snippet, line_hits = passage(lines, terms, title_hits)
        related = len(terms & (title | words(snippet)))
        minimum = min(5, ceil(len(terms) * 0.62))
        missing = terms - (title | words(snippet))
        if related < minimum or (not title_hits and not line_hits):
            continue
        if len(terms) <= 5 and any(
            len(t) >= 7
            and t
            not in {
                "feature",
                "connect",
                "general",
                "install",
                "account",
                "member",
                "subscription",
                "website",
                "default",
                "billing",
                "existing",
                "support",
                "setting",
                "payment",
                "recurring",
                "customer",
                "profile",
                "developer",
                "different",
                "business",
            }
            for t in missing
        ):
            continue
        images = [img for img in json.loads(d["images"]) if img.get("caption")]
        images.sort(
            key=lambda image: len(terms & words(image["caption"])), reverse=True
        )
        score = (
            related
            + 1.6 * title_hits
            + 1.8 * title_hits / max(1, len(title))
            + 0.8 * line_hits
            + 0.95 * len(terms & words(lines[0]))
        )
        if {"delete", "remove"} & title and not {"delete", "remove"} & terms:
            score *= 0.5
        found.append((score, article_source(d, snippet, images)))
    if not found:
        return []
    found.sort(key=lambda item: item[0], reverse=True)
    return [d for score, d in found[:3] if score >= 0.72 * found[0][0]]


class Question(BaseModel):
    question: Text
    create_ticket: bool = True


class Resolution(BaseModel):
    answer: Text
    reusable: bool = True


class Answer(BaseModel):
    supported: bool
    answer: str
    citations: list[int]


def still_indexed(refs: list[dict]) -> bool:
    """Recheck citations if a refresh could have run during the model call."""
    with db() as c:
        for ref in refs:
            row = c.execute(
                "select title,body from search where url=?", (ref["url"],)
            ).fetchone()
            if not row or row["title"] != ref["title"]:
                return False
            content = " ".join(
                line.strip()
                for line in row["body"].splitlines()
                if line.strip() and not line.startswith(("##", "Link:"))
            )
            if ref["excerpt"].removesuffix("…") not in content:
                return False
    return True


def open_ticket(question: str) -> int:
    with db() as c:
        c.execute("begin immediate")
        target = normalized(question)
        for row in c.execute("select id,question from tickets where answer is null"):
            if normalized(row["question"]) == target:
                return row["id"]
        return c.execute(
            "insert into tickets(question) values(?)", (question,)
        ).lastrowid


@brain.post("/query")
async def query(req: Question) -> dict:
    """Send a natural-language question. Citation objects include canonical URLs and excerpts."""
    docs = [] if suspicious(req.question) else retrieve(req.question)
    refs, answer, ticket = [], "", None
    expert = bool(
        docs
        and docs[0]["origin"] == "expert"
        and normalized(docs[0]["title"]) == normalized(req.question)
    )
    if docs and core.LIVE and not expert:
        result = await core.ask(
            "brain",
            "Give a concise product answer using only the numbered sources. Include exact menu paths if shown. "
            "If the specific facts are missing or contradictory, set supported=false and citations=[]. "
            "Do not infer a commitment, price or refund. Cite only relevant one-based numbers. Keep the answer under 90 words.",
            dict(
                question=req.question,
                excerpts=[
                    f"{n}. {d['title'][:120]}\n{d['excerpt'][:570]}"
                    for n, d in enumerate(docs, 1)
                ],
            ),
            Answer,
            limit=320,
        )
        if (
            result.supported
            and result.answer.strip()
            and result.citations
            and all(1 <= n <= len(docs) for n in result.citations)
        ):
            answer = result.answer
            refs = [docs[i - 1] for i in dict.fromkeys(result.citations)]
            if not still_indexed(refs):
                refs = []
    elif docs:
        refs, answer = docs[:1], docs[0]["excerpt"]
    if not refs:
        answer = "I couldn't verify that from the indexed material. A specialist should review it."
        if req.create_ticket:
            ticket = open_ticket(req.question)
    return dict(
        status="answered" if refs else "human_required",
        answer=answer,
        sources=refs,
        ticket=ticket,
        mode="Expert answer"
        if expert
        else "Claude"
        if core.LIVE and docs
        else "Local excerpts",
    )


@brain.get("/tickets")
def tickets() -> list[dict]:
    with db() as c:
        return [
            dict(r)
            for r in c.execute(
                "select * from tickets where answer is null order by id desc"
            )
        ]


@brain.post("/tickets/{number}/resolve")
def resolve(number: int, req: Resolution) -> dict:
    with db() as c:
        c.execute("begin immediate")
        row = c.execute(
            "select question from tickets where id=? and answer is null", (number,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "This ticket is closed or missing.")
        if req.reusable and (suspicious(row[0]) or suspicious(req.answer)):
            raise HTTPException(
                422,
                "This content requires case-only review. Resolve with reusable=false.",
            )
        c.execute("update tickets set answer=? where id=?", (req.answer, number))
        if req.reusable:
            put(c, f"expert:{number}", row[0], req.answer, origin="expert")
    return {"learned": req.reusable}


@brain.post("/tickets/{number}/withdraw")
def withdraw(number: int) -> dict:
    """Withdraw a reusable expert answer and return the question to the queue."""
    url = f"expert:{number}"
    with db() as c:
        c.execute("begin immediate")
        if not c.execute(
            "delete from docs where url=? and origin='expert'", (url,)
        ).rowcount:
            raise HTTPException(404, "No active reusable answer for this ticket.")
        c.execute("delete from search where url=?", (url,))
        c.execute("update tickets set answer=null where id=?", (number,))
    return {"ticket": number, "learned": False}


@brain.get("/status")
def status() -> dict:
    with db() as c:
        row = c.execute("select * from sync order by id desc limit 1").fetchone()
        counts = c.execute("""select count(*) articles,coalesce(sum(json_array_length(images)),0) images from docs
                              where origin!='expert'""").fetchone()
        captions, checked = c.execute("""select
            count(*) filter(where json_extract(value,'$.caption')!=''),
            count(*) filter(where json_extract(value,'$.checked') or json_extract(value,'$.caption')!='')
            from docs,json_each(images) where origin!='expert'""").fetchone()
        return dict(
            **dict(counts),
            captions=captions,
            checked=checked,
            sync=dict(row) if row else None,
            tickets=c.execute(
                "select count(*) from tickets where answer is null"
            ).fetchone()[0],
        )


@brain.post("/sync", status_code=202)
async def refresh(background: BackgroundTasks) -> dict:
    if not (job := begin()):
        raise HTTPException(409, "A refresh is already running.")
    background.add_task(sync, job)
    return {"job": job}
