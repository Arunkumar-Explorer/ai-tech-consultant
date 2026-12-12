import json
import re
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

import core
from brain_client import lookup
from core import db

router = APIRouter(prefix="/scope")


class Meeting(BaseModel):
    project: str = Field(min_length=2, max_length=90, pattern=r".*\S.*")
    transcript: str = Field(min_length=10, max_length=160000, pattern=r"(?s).*\S.*")
    rate: int = Field(default=75, ge=1, le=10000)
    baseline: int | None = None


class Need(BaseModel):
    key: str = Field(min_length=1, max_length=100)
    title: str
    quote: str
    remove: bool = False


class Analysis(BaseModel):
    needs: list[Need]


class Estimate(BaseModel):
    approach: Literal["Configuration", "Custom", "Clarify"]
    hours: int = Field(ge=0, le=10000)
    acceptance: str
    question: str


# Offline demo heuristics only. All billable estimates need human review.
TOPICS = [
    ("search", "Search filters", r"search|radius|dropdown", 8),
    ("mobile", "Mobile layout", r"mobile|responsive", 6),
    ("domains", "Domain settings and SSL", r"domain|\bdns\b|\bssl\b", 3),
    (
        "reviews",
        "Member ratings and reviews",
        r"star ratings|member reviews|review widget",
        4,
    ),
    ("maps", "Maps and location settings", r"google maps|geocod|autocomplete", 4),
    ("exports", "Member data export", r"export|download.*csv", 3),
    ("badges", "Verified member sorting", r"verified|badge", 4),
    ("checkout", "Checkout flow", r"checkout", 10),
    ("billing", "Subscription billing", r"stripe|payment|renewal", 6),
    ("notifications", "Email notifications", r"notification|dunning|welcome email", 4),
    ("integration", "External integration", r"netsuite|erp|salesforce|integration", 24),
    ("timeline", "Launch date", r"launch|deadline|january|weeks", 0),
    ("performance", "Performance targets", r"faster|engaging|better", 0),
]


async def analyst(text: str, base: dict) -> list[Need]:
    needs = {}
    if core.LIVE:
        for i in range(0, len(text), 7500):
            chunk = text[max(0, i - 350) : i + 7500]
            result = await core.ask(
                "analyst",
                "Extract explicit client changes and unclear requests. Reuse matching baseline keys. Quote the client exactly. Mark removals only when explicitly requested. Preserve dates and constraints.",
                dict(
                    transcript=chunk, baseline={k: v["title"] for k, v in base.items()}
                ),
                Analysis,
                "smart",
                limit=3000,
            )
            for n in result.needs:
                if not n.quote.strip() or n.quote not in chunk:
                    raise HTTPException(
                        502,
                        "A requirement lacked a verifiable quote. Retry with a shorter transcript.",
                    )
                needs[n.key] = n
    else:
        lines = [
            s.strip()
            for s in text.splitlines()
            if s.strip() and not re.search(r"^(?:\[.*?\] )?Consultant\b", s, re.I)
        ]
        for index, line in enumerate(lines):
            if not any(re.search(p, line, re.I) for _, _, p, _ in TOPICS) and re.search(
                r"\b(build|custom|integrate|implement|develop)\b", line, re.I
            ):
                key = f"discovery-{index}"
                needs[key] = Need(key=key, title=line[:80], quote=line[:800])
            for key, title, pattern, _ in TOPICS:
                if re.search(pattern, line, re.I):
                    remove = bool(
                        re.search(r"\b(drop|remove|cancel|no longer)\b", line, re.I)
                    )
                    if key == "search" and "radius" in line.lower():
                        title = "Radius and specialty filters"
                    needs[key] = Need(
                        key=key, title=title, quote=line[:800], remove=remove
                    )
        if not needs:
            needs["review"] = Need(
                key="review", title="Confirm client requirements", quote=text[:500]
            )
    return list(needs.values())


async def estimator(n: Need) -> dict:
    kb = await lookup(n.title + " " + n.quote[:220])
    if core.LIVE:
        est = await core.ask(
            "estimator",
            "Assess built-in settings before custom work. If unclear, ask a question and use zero hours. Include implementation and verification in hours. Give a testable acceptance condition.",
            dict(request=n.model_dump(), evidence=kb["answer"]),
            Estimate,
            "smart",
        )
        if est.approach == "Configuration" and not kb["sources"]:
            est.approach = "Clarify"
            est.question = "Which product setting supports this?"
    else:
        hours = next((h for key, _, _, h in TOPICS if key == n.key), 0)
        custom = bool(
            re.search(
                r"radius|custom (?!domain|landing)|netsuite|multi-select", n.quote, re.I
            )
        )
        if n.key.startswith("discovery-"):
            custom, hours = True, 8
        if custom and hours:
            hours = max(16, hours)
        approach = (
            "Clarify"
            if not hours
            else "Custom"
            if custom
            else "Configuration"
            if kb["sources"]
            else "Clarify"
        )
        est = Estimate(
            approach=approach,
            hours=hours,
            acceptance={
                "search": "Verify matching and empty results for each filter combination.",
                "mobile": "Verify cards fit at 360px with no horizontal scrolling.",
                "billing": "Check a successful and a failed test payment.",
                "integration": "Reconcile the exported order count with the source.",
            }.get(
                n.key,
                "Run a client walkthrough and record sign-off for "
                + n.title.lower()
                + ".",
            ),
            question="What exact outcome and deadline should we verify?"
            if approach == "Clarify"
            else "",
        )
    if est.approach == "Clarify":
        est.hours = 0
    return {**n.model_dump(), **est.model_dump(), "sources": kb["sources"][:1]}


def fetch(number: int) -> dict:
    with db() as c:
        r = c.execute("select * from scopes where id=?", (number,)).fetchone()
    if not r:
        raise HTTPException(404, "Scope missing")
    d = dict(r)
    payload = json.loads(d.pop("payload"))
    return {**d, **payload}


@router.get("/samples")
def samples() -> list:
    return [
        p.read_text(encoding="utf8")
        for p in sorted(Path(__file__).parent.glob("meeting*.txt"))
    ]


@router.get("")
def history() -> list:
    with db() as c:
        return [
            dict(r)
            for r in c.execute(
                "select id,project,version,approved from scopes order by id desc"
            )
        ]


@router.post("")
async def generate(m: Meeting) -> dict:
    base = fetch(m.baseline) if m.baseline else {}
    if base and (not base["approved"] or base["project"] != m.project):
        raise HTTPException(409, "Choose an approved baseline for the same project.")
    items = {i["key"]: {**i, "change": "Unchanged"} for i in base.get("items", [])}
    removed = []
    needs = await analyst(m.transcript, items)
    if not needs:
        raise HTTPException(422, "No requirements identified.")
    for n in needs:
        if n.remove and n.key in items:
            removed.append(items.pop(n.key)["title"])
            continue
        result = await estimator(n)
        if n.remove:
            result.update(
                approach="Clarify",
                question="Which existing item should be removed?",
                hours=0,
            )
        result["change"] = (
            ("Changed" if n.key in items else "Added") if base else "Initial"
        )
        items[n.key] = result
    hours = sum(i["hours"] for i in items.values())
    price = hours * m.rate
    lines = [f"# {m.project}", "We propose the following work for your review.", ""]
    for i in items.values():
        extra = bool(base and i["change"] != "Unchanged")
        i["extra"] = extra
        lines.extend(
            [
                f"## {i['title']}" + (" (separate approval required)" if extra else ""),
                i["quote"],
                f"{i['approach']} · {i['hours']} hours",
                i["acceptance"],
                i["question"],
                "",
            ]
        )
    if removed:
        lines.append("Removed from scope: " + ", ".join(removed))
    lines.extend(
        [
            f"Estimate: {hours} hours at USD {m.rate}/hour = USD {price:,}.",
            "Open questions are excluded from pricing. Delivery dates depend on access and confirmation of requirements.",
            "Please confirm the scope and any separately quoted changes in writing before work begins.",
        ]
    )
    payload = dict(
        items=list(items.values()),
        removed=removed,
        hours=hours,
        rate=m.rate,
        price=price,
        delta=hours - base.get("hours", 0),
        cost_delta=price - base.get("price", 0),
        proposal="\n".join(lines),
    )
    with db() as c:
        c.execute("begin immediate")
        v = c.execute(
            "select coalesce(max(version),0)+1 from scopes where project=?",
            (m.project,),
        ).fetchone()[0]
        number = c.execute(
            "insert into scopes(project,version,baseline,payload) values(?,?,?,?)",
            (m.project, v, m.baseline, json.dumps(payload)),
        ).lastrowid
    return fetch(number)


@router.get("/{number}")
def get(number: int) -> dict:
    return fetch(number)


@router.post("/{number}/approve")
def approve(number: int) -> dict:
    with db() as c:
        c.execute(
            "update scopes set approved=CURRENT_TIMESTAMP where id=? and approved is null",
            (number,),
        )
    return fetch(number)


@router.get("/{number}/export")
def export(number: int) -> PlainTextResponse:
    d = fetch(number)
    if not d["approved"]:
        raise HTTPException(403, "Review and approve this version first.")
    return PlainTextResponse(
        d["proposal"],
        headers={"Content-Disposition": f"attachment; filename=proposal-{number}.md"},
    )
