from __future__ import annotations

import json
import re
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
    "where what this that how why would should has have could does can from with you your our they their and the for any about are into add set get want need use using enable when here please help tell more site website brilliant directories directory admin native built configure settings product change custom thanks like there but will today".split()
)


def words(text: str) -> set[str]:
    return {
        w.rstrip("s") for w in re.findall("[a-z0-9]{3,}", text.lower()) if w not in STOP
    }


def suspicious(text: str) -> bool:
    return bool(
        re.search(
            r"ignore (?:all |the )?(?:previous |prior )?instructions|system (?:prompt|override)|reveal (?:your|hidden)|developer message",
            text,
            re.I,
        )
    )


def retrieve(q: str) -> list[dict]:
    terms = sorted(words(q), key=lambda w: (-len(w), w))[:24]
    if not terms:
        return []
    if len(terms) <= 7:
        with db() as c:
            for term in terms:
                if (
                    len(term) >= 7
                    and not c.execute(
                        "select 1 from search where search match ? limit 1",
                        ('"' + term + '"*',),
                    ).fetchone()
                ):
                    return []
    query = " OR ".join('"' + w + '"*' for w in terms)
    with db() as c:
        items = c.execute(
            """select d.*,s.body as fulltext from search s join docs d on d.url=s.url
                             where search match ? order by bm25(search,0,5,1) limit 10""",
            (query,),
        ).fetchall()
    found = []
    for d in items:
        if d["body"].startswith("Embedded video only.") or (
            d["body"].startswith("Image-only guide.")
            and not any(im.get("caption") for im in json.loads(d["images"]))
        ):
            continue
        lines = [
            l
            for l in d["fulltext"].splitlines()
            if len(l.strip()) > 8 and not l.startswith(("##", "Link:"))
        ]
        if d["origin"] == "expert":
            lines = [d["body"]]
        if not lines:
            continue
        exact = d["origin"] == "expert" and d["title"].casefold() == q.casefold()

        def match(line: str) -> int:
            return len(set(terms) & words(line))

        best = max(range(len(lines)), key=lambda i: match(lines[i]))
        if match(d["title"]) >= len(terms) * 0.7 and re.match(
            r"^(yes|no)\b", lines[0], re.I
        ):
            best = 0
        if exact or (d["origin"] == "expert" and match(d["title"]) == len(terms)):
            best = 0
        snippet = " ".join(lines[best : best + 3])[:860]
        related = match(d["title"] + " " + snippet)
        if not exact and (not related or related < min(4, len(terms) * 0.58)):
            continue
        images = [img for img in json.loads(d["images"]) if img.get("caption")]
        images.sort(key=lambda image: match(image["caption"]), reverse=True)
        score = related + 1.8 * match(d["title"]) + 100 * exact + 0.8 * match(lines[0])
        found.append(
            (
                score,
                dict(
                    title=d["title"],
                    url=d["url"],
                    excerpt=snippet,
                    origin=d["origin"],
                    images=images[:3],
                ),
            )
        )
    return [d for _, d in sorted(found, key=lambda p: p[0], reverse=True)[:4]]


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


@brain.post("/query")
async def query(req: Question) -> dict:
    """Send a natural-language question. Citation objects include canonical URLs and excerpts."""
    docs = [] if suspicious(req.question) else retrieve(req.question)
    refs, answer, ticket = [], "", None
    if docs and core.LIVE:
        result = await core.ask(
            "brain",
            "Answer only from the excerpts. Return supported=false if the specific facts are absent. Cite one-based excerpt numbers.",
            dict(question=req.question, excerpts=[d["excerpt"] for d in docs]),
            Answer,
        )
        if (
            result.supported
            and result.answer.strip()
            and result.citations
            and all(1 <= n <= len(docs) for n in result.citations)
        ):
            answer = result.answer
            refs = [docs[i - 1] for i in dict.fromkeys(result.citations)]
    elif docs:
        refs, answer = docs[:1], docs[0]["excerpt"]
    if not refs:
        answer = "I couldn't verify that from the indexed material. A specialist should review it."
        if req.create_ticket:
            with db() as c:
                c.execute("begin immediate")
                existing = c.execute(
                    "select id from tickets where question=? and answer is null",
                    (req.question,),
                ).fetchone()
                ticket = (
                    existing[0]
                    if existing
                    else c.execute(
                        "insert into tickets(question) values(?)", (req.question,)
                    ).lastrowid
                )
    return dict(
        status="answered" if refs else "human_required",
        answer=answer,
        sources=refs,
        ticket=ticket,
        mode="Claude" if core.LIVE else "Local excerpts",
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
        c.execute("update tickets set answer=? where id=?", (req.answer, number))
        if req.reusable:
            put(c, f"expert:{number}", row[0], req.answer, origin="expert")
    return {"learned": req.reusable}


@brain.get("/status")
def status() -> dict:
    with db() as c:
        row = c.execute("select * from sync order by id desc limit 1").fetchone()
        counts = c.execute("""select count(*) articles,coalesce(sum(json_array_length(images)),0) images from docs
                              where origin!='expert'""").fetchone()
        captions = c.execute("""select count(*) from docs,json_each(images)
                            where json_extract(value,'$.caption')!=''""").fetchone()[0]
        return dict(
            **dict(counts),
            captions=captions,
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
