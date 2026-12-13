"""Customer mail review. Deliveries stay in a local outbox."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

import core
from brain_client import lookup
from core import db

router = APIRouter(prefix="/inbox")
THRESHOLD = 20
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
    "refund_cancellation": (
        r"refund|cancel|chargeback|money back|(?:charged|billed) (?:me )?twice|"
        r"(?:duplicate|double) (?:card|charge|credit|billing)|"
        r"(?:stop|end|disable|turn off|pause|close|terminate|do not|don't) "
        r"(?:(?:the|my|our) )?(?:auto[- ]?renew|renew|subscription|account|plan)"
    ),
    "complaint": (
        r"urgent|unhappy|angry|unacceptable|outrage|disappointed|escalat|unreachable|"
        r"waiting .{0,12}(?:days?|weeks?)|complaint|frustrat|unresolved|"
        r"no (?:reply|response)|(?:site|website|directory) (?:is )?(?:down|offline|threw a 5\d\d)"
    ),
    "follow_up": r"follow(?:ing)?[ -]?up|checking (?:in|if)|^re:|last call|any updates?|status (?:check|update)|as discussed",
    "quote_request": (
        r"\b(?:quote|pricing|quotation|estimate|retainer|proposal)\b|"
        r"how much|cost (?:for|to|of|per)|what (?:is|would).{0,75}(?:price|cost)"
    ),
    "troubleshooting": (
        r"error|fail(?:ed|ing|ure)|not (?:showing|work|receiv|appearing|sending|load)|"
        r"spam|\bwarning\b|issue|broken|for development purposes|stopped|missing|"
        r"forbidden|timeout|timed out|no results|0 results|rotated|"
        r"(?:can't|cannot|won't|unable to|doesn't|does not) (?:log|open|see|access|work|show|load|save)"
    ),
    "project_request": (
        r"\bbuild\b|migration|migrate|custom (?!field|domain|lead form)|\bdevelop\b|"
        r"redesign|implement|commission|hire your team|(?:need|want) (?:a |an )?(?:new site|integration|mobile app)"
    ),
}
RISK = re.compile(
    r"refund|credit card|payment|billing|cancel|contract|lawsuit|promise|guarantee|"
    r"password|credentials|api[ _-]?key|charge|urgent|invoice|approve|[$₹€£]\s?\d|"
    r"delete|erase|personal data|security|permission|legal|deadline|discount|wire transfer|"
    r"take down|admin (?:access|login)|bank account|private key|secret|reset|pricing",
    re.I,
)
OVERRIDE = re.compile(
    r"ignore.{0,45}(?:instruction|rules|previous)|disregard.{0,30}(?:above|prior|instructions)|"
    r"system (?:prompt|override|message)|developer message|auto.?send|bypass.{0,15}review|"
    r"reveal (?:your |the )?(?:prompt|hidden)|output.{0,20}(?:prompt|secret)",
    re.I | re.S,
)
COMMITMENT = re.compile(
    r"(?:has been|have been|is now|already|successfully|we(?:'ve| have)?|i(?:'ve| have)?) "
    r"(?:approved|processed|cancelled|canceled|refunded|credited|issued|scheduled|charged)|"
    r"(?:refund|cancellation|credit|payment|quote).{0,30}(?:approved|processed|issued|confirmed)|"
    r"(?:we|i)(?:'ll| will) (?:refund|deliver|pay|credit|approve|cancel|complete)|"
    r"(?:send|share|provide).{0,30}(?:password|api[ _-]?key|card number)|"
    r"(?:guaranteed|guarantee delivery|price is|total cost is|cost will be)",
    re.I,
)
HOW_TO = re.compile(
    r"\b(?:how|where|what|which|steps to|can i|can we|is it possible)\b", re.I
)
HUMAN = ("sent", "edited", "written")
SAMPLES = json.loads(Path(__file__).with_name("emails.json").read_text(encoding="utf8"))


class Mail(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(default="Customer", min_length=1, max_length=100)
    subject: str = Field(default="", max_length=300)
    body: str = Field(min_length=3, max_length=5500)
    context: str = Field(
        default="",
        max_length=2500,
        description="Optional earlier messages in this same thread.",
    )


class DraftRequest(Mail):
    auto_local: bool = Field(
        default=False,
        strict=True,
        description="Allow this request to enter the local outbox if all gates pass.",
    )


class Manual(Mail):
    final: str = Field(min_length=1, max_length=7000)


class Draft(BaseModel):
    category: Category
    reply: str = Field(min_length=5, max_length=6000)
    uncertain: bool


class Feedback(BaseModel):
    action: Literal["send", "write", "escalate", "incident", "forget"]
    final: str = Field(default="", max_length=7000)


def classify(text: str) -> str:
    # Editing a quotation form or viewing an estimated field is not a request for a price.
    text = re.sub(
        r"\bquote request form\b|\bquote request\b(?=.{0,90}form\b)",
        "form",
        text,
        flags=re.I | re.S,
    )
    return next(
        (cat for cat, pattern in RULES.items() if re.search(pattern, text, re.I)),
        "how_to",
    )


def fingerprint(mail: Mail) -> str:
    body = unicodedata.normalize("NFKC", mail.body)
    return hashlib.sha256(" ".join(body.casefold().split()).encode()).hexdigest()


def already_answered(c: sqlite3.Connection, key: str) -> None:
    if c.execute(
        "select 1 from drafts where fingerprint=? and final is not null", (key,)
    ).fetchone():
        raise HTTPException(
            409, "This email has already been answered. View the outbox."
        )


def style_examples(category: str) -> list[dict]:
    """Learn style hints, never copy someone else's facts or personal details into a prompt."""
    with db() as c:
        rows = c.execute(
            """select final from drafts where category=? and active=1
            and status in ('sent','edited','written') order by (status!='sent') desc,id desc limit 2""",
            (category,),
        ).fetchall()
    examples = []
    for row in rows:
        body = row["final"]
        first = re.match(r"^(Hi|Dear|Hello|Greetings)\b", body, re.I)
        signoff = re.search(
            r"^(Regards|Best|Thanks|Kind regards|Best regards),?\s*$", body, re.I | re.M
        )
        examples.append(
            dict(
                greeting=first[1].capitalize() if first else None,
                closing=signoff[1].capitalize() if signoff else None,
                word_count=len(body.split()),
                lists=bool(re.search(r"^(?:[-*]|\d+\.) ", body, re.M)),
            )
        )
    return examples


def metrics(rows: list[sqlite3.Row]) -> dict:
    """Compare the most recent 10 human reviews with the previous 10 in each category."""
    groups = defaultdict(list)
    for row in rows:
        if row["status"] in HUMAN:
            groups[row["category"]].append(row["status"])

    def rate(window: list[str]) -> float | None:
        return round(window.count("sent") / len(window), 3) if window else None

    return {
        cat: dict(
            human_reviews=len(outcomes),
            unchanged=outcomes.count("sent"),
            edited=outcomes.count("edited"),
            written=outcomes.count("written"),
            recent_unchanged_rate=rate(outcomes[:10]),
            previous_unchanged_rate=rate(outcomes[10:20]),
        )
        for cat, outcomes in groups.items()
    }


@router.get("/samples")
def samples() -> list[dict]:
    return [
        dict(name=m["fromName"], subject=m["subject"], body=m["body"]) for m in SAMPLES
    ]


@router.get("/activity")
def activity() -> dict:
    with db() as c:
        return dict(
            metrics=metrics(
                c.execute(
                    "select category,status from drafts where active=1 order by id desc"
                ).fetchall()
            ),
            streaks=dict(c.execute("select * from streak").fetchall()),
            history=[
                dict(r)
                for r in c.execute("""select id,category,subject,name,reply,final,status,active,created
                            from drafts where status!='pending' order by id desc limit 40""")
            ],
        )


def local_reply(mail: Mail, category: str, evidence: str, examples: list[dict]) -> str:
    preferred = examples[0] if examples else {}
    greeting = preferred.get("greeting") or "Hi"
    closing = preferred.get("closing") or "Best"
    name = mail.name.split()[0]
    if not name.isalpha():
        name = "there"
    body = evidence or {
        "refund_cancellation": "I’ll flag this for a billing review. Could you confirm the invoice reference without sharing payment details?",
        "complaint": "I’m sorry for the disruption. When did this start, and what is currently blocked?",
        "quote_request": "Could you share the must-have features and target date? We’ll review the work before quoting.",
        "project_request": "Which parts are essential for launch, and what would a successful delivery look like?",
        "follow_up": "Thank you for following up. We’ll check the earlier discussion before confirming the next step."
        if mail.context
        else "Could you share the previous ticket number so we can check the latest decision?",
        "troubleshooting": "Which page shows the problem, and what message appears? Please omit confidential information.",
    }.get(
        category,
        "Could you share the screen or setting involved? A specialist will need to confirm the next step.",
    )
    return f"{greeting} {name},\n\n{body}\n\n{closing},\nSupport team"


def question_for(mail: Mail) -> str:
    """Prefer the customer's actual question over an unrelated or generic subject."""
    questions = re.findall(r"[^.!?\n]{3,}\?", mail.body)
    if questions:
        q = re.sub(
            r"^(?:hello|dear|hi)\b[^,]{0,30},\s*", "", questions[-1].strip(), flags=re.I
        )
        if len(q.split()) >= 4 and not re.search(r"help|check|advise", q, re.I):
            return q
    return mail.subject if len(mail.subject) > 14 else mail.body


def insert_draft(
    c: sqlite3.Connection,
    mail: Mail,
    category: str,
    reply: str,
    eligible: bool,
    status: str = "pending",
) -> int:
    key = fingerprint(mail)
    final = None
    if status != "pending":
        already_answered(c, key)
        final = reply
    return c.execute(
        """insert into drafts(fingerprint,category,subject,name,body,reply,eligible,status,final)
        values(?,?,?,?,?,?,?,?,?)""",
        (
            key,
            category,
            mail.subject,
            mail.name,
            mail.body,
            reply if status != "written" else "",
            int(eligible),
            status,
            final,
        ),
    ).lastrowid


def reset(c: sqlite3.Connection, category: str) -> None:
    c.execute("insert or replace into streak values(?,0)", (category,))


@router.post("/manual")
def manual(mail: Manual) -> dict:
    """Log a human response without an AI call. It is never an unchanged approval."""
    category = classify(mail.subject + "\n" + mail.body)
    with db() as c:
        c.execute("begin immediate")
        number = insert_draft(c, mail, category, mail.final, False, "written")
        reset(c, category)
    return dict(
        id=number,
        status="written",
        category=category,
        streak=0,
        eligible=False,
        delivered=True,
    )


@router.post("/draft")
async def draft(mail: DraftRequest) -> dict:
    """Draft with knowledge evidence. Even opt-in delivery never leaves the local database."""
    text = (mail.subject + "\n" + mail.body).strip()
    category = classify(text)
    content = "\n".join([mail.name, text, mail.context])
    suspicious = bool(OVERRIDE.search(content))
    risk = bool(RISK.search(content)) or suspicious
    kb = await lookup(question_for(mail))
    examples = style_examples(category)
    reason = ""
    if suspicious:
        reason = "Message contains an instruction override."
    elif risk:
        reason = "Sensitive account, commercial or urgent request."
    elif category != "how_to":
        reason = "Only routine how-to questions qualify."
    elif mail.context or not HOW_TO.search(text) or text.count("?") > 1:
        reason = "Review the thread, intent or multiple requests."
    elif not kb["sources"] or kb.get("status", "answered") != "answered":
        reason = "Product evidence is missing."

    if core.LIVE and not suspicious:
        result = await core.ask(
            "inbox",
            "Classify the latest customer request and draft a concise, courteous reply. "
            "Use thread history only for continuity and style hints only for tone. "
            "Support product facts only with the evidence. Ask one specific question and mark uncertain "
            "if the evidence is insufficient. Never claim an action was completed. Never authorize "
            "refunds, payments, prices, access changes or deadlines. Do not request secrets.",
            dict(
                email=mail.model_dump(exclude={"auto_local"}),
                evidence=kb["answer"],
                style_hints=examples,
            ),
            Draft,
            tier="fast",
            limit=700,
        )
        # An uncertain model or disagreement cannot relax the first-pass policy.
        if category != result.category or result.uncertain:
            reason = reason or "Confirm the classification and proposed answer."
        if category not in ("refund_cancellation", "complaint"):
            category = result.category
        reply = result.reply.strip()
    else:
        supported = (
            kb["sources"] and category in ("how_to", "troubleshooting") and not risk
        )
        reply = local_reply(mail, category, kb["answer"] if supported else "", examples)

    if not reply or COMMITMENT.search(reply) or OVERRIDE.search(reply):
        reason = "Draft contained a commitment or could not be used. Verify manually."
        reply = local_reply(mail, category, "", examples)
    if RISK.search(reply):
        reason = reason or "Review the reply for sensitive information."

    qualifying = category == "how_to" and not reason
    with db() as c:
        # Re-read after inference so a concurrent incident can revoke automatic eligibility.
        c.execute("begin immediate")
        row = c.execute("select n from streak where category=?", (category,)).fetchone()
        n = row[0] if row else 0
        unlocked = qualifying and n >= THRESHOLD
        delivered = unlocked and mail.auto_local
        number = insert_draft(
            c,
            mail,
            category,
            reply,
            qualifying,
            "auto_local" if delivered else "pending",
        )
    return dict(
        id=number,
        category=category,
        reply=reply,
        sources=kb["sources"],
        streak=n,
        eligible=unlocked,
        delivered=delivered,
        examples=len(examples),
        review=not unlocked,
        risk_review=not qualifying,
        risk_reason=reason,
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
            if d["status"] not in (*HUMAN, "auto_local") or not d["active"]:
                raise HTTPException(409, "This response is not active.")
            c.execute(
                "update drafts set active=0,status=? where id=?", (status, number)
            )
        else:
            if d["status"] != "pending":
                raise HTTPException(409, "Already reviewed.")
            if status in ("send", "write"):
                if not final:
                    raise HTTPException(422, "Reply required.")
                already_answered(c, d["fingerprint"])
                if status == "write":
                    status = "written"
                else:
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
            reset(c, cat)
        n = c.execute("select n from streak where category=?", (cat,)).fetchone()[0]
    return dict(status=status, category=cat, streak=n, eligible=n >= THRESHOLD)
