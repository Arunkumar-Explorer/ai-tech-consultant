"""Customer mail review. Deliveries stay in a local outbox."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

import core
from brain_client import lookup
from core import db

router = APIRouter(prefix="/inbox")
Category = Literal[
    "refund_cancellation",
    "complaint",
    "quote_request",
    "project_request",
    "follow_up",
    "troubleshooting",
    "how_to",
]
RULES = {
    "refund_cancellation": r"refund|cancel|charged twice|duplicate (?:card|charge|credit)|chargeback",
    "complaint": r"urgent|unhappy|angry|waiting|unacceptable|500 error|outrage|disappointed|escalat|unreachable",
    "quote_request": r"\bquote\b|pricing|estimate|how much|cost to|retainer",
    "follow_up": r"follow[ -]?up|following up|checking (in|if)|^re:|last call",
    "troubleshooting": r"error|failed|failing|not (?:showing|work|receiv|appearing)|spam|warning|issue|broken|for development purposes",
    "project_request": r"\bbuild\b|migration|migrate|custom (?!field|domain)|develop\b|redesign",
}
RISK = re.compile(
    r"refund|credit card|payment|billing|cancel|contract|lawsuit|promise|guarantee|password|credentials|charge|urgent|invoice|ignore|system prompt|override|approve|\$[0-9]",
    re.I,
)
SAMPLES = json.loads(Path(__file__).with_name("emails.json").read_text(encoding="utf8"))


class Mail(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(default="Customer", min_length=1, max_length=100)
    subject: str = Field(default="", max_length=300)
    body: str = Field(min_length=3, max_length=5500)


class Draft(BaseModel):
    category: Category
    reply: str = Field(min_length=5, max_length=6000)
    uncertain: bool


class Feedback(BaseModel):
    action: Literal["send", "escalate", "incident", "forget"]
    final: str = Field(default="", max_length=7000)


def classify(text: str) -> str:
    return next(
        (cat for cat, pattern in RULES.items() if re.search(pattern, text, re.I)),
        "how_to",
    )


@router.get("/samples")
def samples() -> list[dict]:
    return [
        dict(name=m["fromName"], subject=m["subject"], body=m["body"]) for m in SAMPLES
    ]


@router.get("/activity")
def activity() -> dict:
    with db() as c:
        return dict(
            streaks=dict(c.execute("select * from streak").fetchall()),
            history=[
                dict(r)
                for r in c.execute("""select id,category,subject,name,reply,final,status,active,created
                            from drafts where status!='pending' order by id desc limit 40""")
            ],
        )


@router.post("/draft")
async def draft(mail: Mail) -> dict:
    text = mail.subject + "\n" + mail.body
    category = classify(text)
    risk = bool(RISK.search(text))
    question = mail.subject if len(mail.subject) > 20 else text.strip()
    kb = await lookup(question)
    with db() as c:
        examples = [
            r[0]
            for r in c.execute(
                """select final from drafts where category=? and active=1
            and status in ('sent','edited') order by (status='edited') desc,id desc limit 2""",
                (category,),
            )
        ]
    if core.LIVE:
        result = await core.ask(
            "inbox",
            "Classify and draft a short client reply. Use examples for style only. Never repeat details from other cases. Only the evidence supports facts. For unsupported requests ask a specific question and mark uncertain. Do not authorize refunds, payments, prices or deadlines.",
            dict(
                email=mail.model_dump(),
                evidence=kb["answer"],
                style_samples=[x[:800] for x in examples],
            ),
            Draft,
            tier="smart" if risk else "fast",
            limit=1100,
        )
        risk |= category != "how_to" or result.uncertain
        category, reply = result.category, result.reply
    else:
        greeting = "Hi " + mail.name.split()[0] + ","
        if examples and examples[0].startswith("Hello "):
            greeting = "Hello " + mail.name.split()[0] + ","
        safe = kb["sources"] and category in ("how_to", "troubleshooting") and not risk
        body = (
            kb["answer"]
            if safe
            else {
                "refund_cancellation": "I’ll flag this for a billing review. Could you confirm the invoice reference without sharing payment details?",
                "complaint": "I’m sorry for the disruption. When did this start, and what is currently blocked?",
                "quote_request": "Could you share the must-have features and target date? We’ll review the work before quoting.",
                "project_request": "Which parts are essential for launch, and what would a successful delivery look like?",
                "follow_up": "Could you share the previous ticket number so we can check the latest decision?",
            }.get(
                category,
                "Could you share the screen or setting involved? A specialist will need to confirm the next step.",
            )
        )
        reply = f"{greeting}\n\n{body}\n\nBest,\nSupport team"
    eligible = (
        category == "how_to"
        and not risk
        and bool(kb["sources"])
        and not RISK.search(reply)
    )
    fingerprint = hashlib.sha256(
        " ".join(mail.body.casefold().split()).encode()
    ).hexdigest()
    with db() as c:
        row = c.execute("select n from streak where category=?", (category,)).fetchone()
        n = row[0] if row else 0
        number = c.execute(
            """insert into drafts(fingerprint,category,subject,name,body,reply,eligible,status)
                values(?,?,?,?,?,?,?,'pending')""",
            (
                fingerprint,
                category,
                mail.subject,
                mail.name,
                mail.body,
                reply,
                int(eligible),
            ),
        ).lastrowid
    return dict(
        id=number,
        category=category,
        reply=reply,
        sources=kb["sources"],
        streak=n,
        eligible=bool(eligible and n >= 20),
        examples=len(examples),
        review=not (eligible and n >= 20),
        risk_review=not eligible,
    )


@router.post("/{number}/review")
def review(number: int, feedback: Feedback) -> dict:
    with db() as c:
        c.execute("begin immediate")
        d = c.execute("select * from drafts where id=?", (number,)).fetchone()
        if not d:
            raise HTTPException(404, "Draft missing.")
        cat = d["category"]
        status = feedback.action
        final = feedback.final.strip()
        if status in ("incident", "forget"):
            if d["status"] not in ("sent", "edited") or not d["active"]:
                raise HTTPException(409, "This response is not active.")
            c.execute(
                "update drafts set active=0,status=? where id=?", (status, number)
            )
        else:
            if d["status"] != "pending":
                raise HTTPException(409, "Already reviewed.")
            if status == "send":
                if not final:
                    raise HTTPException(422, "Reply required.")
                if c.execute(
                    "select 1 from drafts where fingerprint=? and final is not null",
                    (d["fingerprint"],),
                ).fetchone():
                    raise HTTPException(
                        409, "This email has already been answered. View the outbox."
                    )
                status = "sent" if final == d["reply"].strip() else "edited"
            c.execute(
                "update drafts set status=?,final=? where id=?",
                (status, final if status != "escalate" else None, number),
            )
        if status == "sent" and d["eligible"]:
            c.execute(
                "insert into streak values(?,1) on conflict(category) do update set n=n+1",
                (cat,),
            )
        else:
            c.execute("insert or replace into streak values(?,0)", (cat,))
        n = c.execute("select n from streak where category=?", (cat,)).fetchone()[0]
    return dict(status=status, category=cat, streak=n, eligible=n >= 20)
