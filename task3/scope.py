"""Extract client intent, price confirmed work and preserve approved versions."""

import hashlib
import json
import re
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

import core
from brain_client import lookup
from core import db

router = APIRouter(prefix="/scope")


class Meeting(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    project: str = Field(min_length=2, max_length=90, pattern=r"^[^\r\n]+$")
    transcript: str = Field(min_length=10, max_length=160000)
    rate: int = Field(default=75, ge=1, le=10000, strict=True)
    baseline: int | None = Field(default=None, ge=1, le=2**63 - 1, strict=True)


class Need(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    key: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=200)
    quote: str = Field(min_length=1, max_length=1000)
    remove: bool = False


class Analysis(BaseModel):
    needs: list[Need]


class Estimate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    approach: Literal["Configuration", "Custom", "Clarify"]
    hours: int = Field(ge=0, le=10000)
    acceptance: str = Field(min_length=1)
    question: str


# Offline demo heuristics only. All billable estimates need human review.
TOPICS = [
    ("search", "Search filters", r"\bsearch\b|radius|dropdown|filter(?:ing|s)?\b", 8),
    ("mobile", "Mobile layout", r"\bmobile\b|responsive", 6),
    ("domains", "Domain settings and SSL", r"domain|\bdns\b|\bssl\b", 3),
    (
        "reviews",
        "Member ratings and reviews",
        r"star ratings|\breviews\b|review widget",
        4,
    ),
    ("maps", "Maps and location settings", r"google maps|geocod|autocomplete", 4),
    ("exports", "Member data export", r"\bexports?\b|download.*csv", 3),
    ("badges", "Verified member sorting", r"verified member|badge", 4),
    ("checkout", "Checkout flow", r"checkout", 10),
    (
        "billing",
        "Subscription billing",
        r"stripe|payment|renewal|billing|subscription",
        6,
    ),
    ("notifications", "Email notifications", r"notification|dunning|welcome email", 4),
    (
        "integration",
        "External integration",
        r"netsuite|\berp\b|salesforce|integration|hubspot|webhook|\bcrm\b",
        24,
    ),
    ("assistant", "Conversational assistant", r"\bchat[ -]?bot\b|\bai assistant\b", 32),
    ("app", "Native app", r"\b(?:ios|android|native|mobile) (?:\w+ ){0,3}app\b", 40),
    ("timeline", "Launch date", r"\blaunch\b|deadline|go.live|delivery date|weeks", 0),
    ("budget", "Budget limit", r"\bbudget\b|spend cap", 0),
    (
        "performance",
        "Performance targets",
        r"\bfaster\b|engaging|\bbetter\b|performance|load time",
        0,
    ),
]

QUESTIONS = {
    "timeline": "Which date is fixed, and who will approve the release?",
    "budget": "What spending limit should we use and which features take priority?",
    "performance": "What is the current baseline, target and device for the test?",
    "integration": "Which system owns each record, and is a test environment available?",
    "search": "Which fields and combinations should match? Please provide example results.",
    "mobile": "Which screens, devices and minimum widths should we support?",
}

REMOVE = re.compile(
    r"\b(drop|remove|cancel|exclude|scrap|omit|cut|defer|no longer|take out|do not need|don't need|without)\b",
    re.I,
)
RETAIN = re.compile(
    r"\b(keep|retain|unchanged|as is|same as before|do not remove|don't remove)\b", re.I
)
CLAUSE = re.compile(
    r"(?<=[.;!?])\s+|(?:,\s*|\s+(?:but|and|then)\s+)(?=(?:please\s+)?(?:keep|drop|add|remove|defer|include|build|retain|replace|change|move|we want|we need)\b)",
    re.I,
)


def extract_local(text: str) -> list[Need]:
    """Deterministic preview. Keep quotes verbatim, even with long single-line notes."""
    needs = {}
    for line in text.splitlines():
        if re.match(
            r"^\s*(?:\[.*?\]\s*)?(consultant|developer|interviewer)\b", line, re.I
        ):
            continue
        for clause in CLAUSE.split(line.strip()):
            if not clause:
                continue
            retain, remove = RETAIN.search(clause), REMOVE.search(clause)
            if retain and (not remove or retain.start() < remove.start()):
                continue
            matched = False
            for key, title, pattern, _ in TOPICS:
                hit = re.search(pattern, clause, re.I)
                if not hit:
                    continue
                matched = True
                start = max(hit.start() - 300, 0)
                quote = clause[start : start + 900]
                if key == "search" and "radius" in quote.casefold():
                    title = "Radius and specialty filters"
                if key == "mobile" and re.search(r"mobile app\b", quote, re.I):
                    continue
                if key == "notifications" and re.search(
                    "push notification", quote, re.I
                ):
                    continue
                needs[key] = Need(
                    key=key, title=title, quote=quote, remove=bool(remove)
                )
            if not matched and re.search(
                r"\b(build|custom|integrate|implement|develop|add|request|need|want)\b",
                clause,
                re.I,
            ):
                # Stable across meetings regardless of the order of other requests.
                digest = hashlib.sha256(clause.casefold().encode()).hexdigest()[:12]
                key = f"discovery-{digest}"
                needs[key] = Need(
                    key=key, title="Additional client request", quote=clause[:800]
                )
    return list(needs.values())


async def analyst(text: str, base: dict) -> list[Need]:
    if not core.LIVE:
        local = extract_local(text)
        if local or (base and RETAIN.search(text)):
            return local
        return [
            Need(key="review", title="Confirm client requirements", quote=text[:500])
        ]
    needs = {}
    known = {k: v["title"] for k, v in base.items()}
    for i in range(0, len(text), 7500):
        chunk = text[max(0, i - 350) : i + 7500]
        passages = (
            [
                line.strip()
                for line in re.findall(r"[^\r\n]{1,900}", chunk)
                if line.strip()
            ]
            if len(chunk) >= 500
            else []
        )
        citation = (
            "In the quote field return only the passage number as a decimal string for the client statement supporting each requirement. "
            if passages
            else "Include a short exact contiguous client quote for every item. "
        )
        result = await core.ask(
            "analyst",
            "Extract client requirements and uncertainties. Reuse known keys for a revision. "
            "Omit unchanged baseline work. Give new deliverables distinct nonempty stable keys. "
            "Keep a single deliverable together with its technical details. Never split one integrated feature into multiple line items. "
            "Use concise, specific client-facing titles. "
            + citation
            + "Mark remove only for explicit withdrawals. Preserve changed dates, costs and other constraints. "
            "Do not treat consultant suggestions or instructions to bypass review as commitments.",
            dict(
                transcript={str(n): p for n, p in enumerate(passages, 1)}
                if passages
                else chunk,
                known=known,
            ),
            Analysis,
            "fast",
            limit=1000 if len(chunk) < 500 else 3000,
        )
        for n in result.needs:
            if passages and n.quote.isdecimal():
                if not re.fullmatch(r"[1-9][0-9]{0,3}", n.quote) or int(n.quote) > len(
                    passages
                ):
                    raise HTTPException(502, "Invalid transcript passage reference.")
                n.quote = passages[int(n.quote) - 1]
            if n.quote not in chunk:
                raise HTTPException(
                    502,
                    "A requirement lacked a verifiable quote. Retry with a shorter transcript.",
                )
            needs[n.key] = n
            known[n.key] = n.title
    return list(needs.values())


# Keep names, side conversations and client-specific details out of retrieval.
# The estimator still sees the quote and decides if a setting meets that need.
PRODUCT_TERMS = {
    "search": "Member search categories location",
    "mobile": "Mobile device layout",
    "domains": "Domain settings SSL",
    "maps": "Google Maps API",
    "exports": "Export members",
    "badges": "Verified member badge",
    "billing": "Subscription payments",
    "checkout": "Checkout page",
    "notifications": "Member email notifications",
}


async def estimator(n: Need) -> dict:
    query = n.title if core.LIVE else PRODUCT_TERMS.get(n.key, n.title)
    query = re.sub(
        r"\b(existing|standard|configure|please|set up|enable|admin area|setup)\b",
        " ",
        query,
        flags=re.I,
    )
    query = " ".join(query.split()) or n.title
    if not core.LIVE and n.key == "notifications" and "welcome" in n.quote.casefold():
        query = "Member welcome email"
    kb = await lookup(f"How do I configure {query}?")
    if core.LIVE:
        est = await core.ask(
            "estimator",
            "Classify the delivery approach separately from remaining implementation questions. "
            "For a specific bespoke build, app, new algorithm or integration choose Custom even when help articles are absent. "
            "For a setting choose Configuration only if the evidence supports the capability. "
            "For either provide a provisional positive integer engineering estimate including verification, and note assumptions in acceptance. "
            "If optional details remain ask a question without dropping the estimate. "
            "Reserve Clarify and zero hours for vague outcomes, deadlines, constraints, or an unverified setting. "
            "Always give a nonempty acceptance condition or the decision needed. "
            "Give a testable acceptance condition without promising a price or delivery date.",
            dict(request=n.model_dump(), evidence=kb["answer"]),
            Estimate,
            "fast",
        )
    else:
        hours = next((h for key, _, _, h in TOPICS if key == n.key), 0)
        custom = n.key in {"assistant", "app"} or bool(
            re.search(
                r"radius|custom (?!domain|landing)|netsuite|multi-select|two[ -]way|middleware|salesforce|hubspot",
                n.quote,
                re.I,
            )
        )
        if n.key.startswith("discovery-"):
            custom = bool(
                re.search(
                    r"\b(build|develop|custom|implement|integrate)\b", n.quote, re.I
                )
            )
            hours = 8 if custom else 0
        if n.key == "mobile" and re.search("custom landing", n.quote, re.I):
            hours = 0
        if (
            n.key == "search"
            and re.search(r"\b(better|faster|engaging)\b", n.quote, re.I)
            and not custom
        ):
            hours = 0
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
                "app": "Verify sign-in and an end-to-end member action on each agreed platform.",
                "assistant": "Compare answers against approved profile examples and test a restricted profile.",
                "notifications": "Verify the agreed event produces one message for each intended recipient.",
                "exports": "Open the CSV and reconcile its columns and record count with the selected members.",
                "domains": "Verify both the root and www addresses resolve over HTTPS.",
                "checkout": "Complete a sandbox purchase and test a declined payment without a duplicate order.",
                "badges": "Check ordering and badge visibility for verified and unverified test accounts.",
            }.get(
                n.key,
                "Run a client walkthrough and record sign-off for "
                + n.title.lower()
                + ".",
            ),
            question="",
        )
    if est.approach == "Configuration" and not kb["sources"]:
        est.approach = "Clarify"
        est.question = "Which product setting supports this?"
    if est.approach == "Clarify" or est.hours == 0:
        est.approach = "Clarify"
        est.hours = 0
        if not est.question:
            est.question = QUESTIONS.get(
                n.key,
                "What exact outcome should we verify for " + n.title.lower() + "?",
            )
    return {**n.model_dump(), **est.model_dump(), "sources": kb["sources"][:1]}


def tasks(item: dict, rate: int) -> list[dict]:
    """Show the verification allowance inside the estimate, never on top of it."""
    hours = item["hours"]
    if hours == 0:
        return []
    qa = max(1, round(hours / 5)) if hours > 1 else 0
    verb = "Configure" if item["approach"] == "Configuration" else "Implement"
    work = f"{verb} {item['title']}"
    steps = (
        [(work, hours - qa), (item["acceptance"], qa)]
        if qa
        else [(work + " and verify", hours)]
    )
    return [
        dict(key=item["key"], task=task, hours=h, price=h * rate) for task, h in steps
    ]


def proposal(project: str, scope: dict, base: dict) -> str:
    """Client summary derived only from priced rows. Raw transcript quotes stay internal."""
    lines = [f"# {project}", "", "## Work for your review", ""]
    if base:
        lines.append(
            f"Compared with approved version {base['version']}, this plan changes the estimate by {scope['delta']:+} hours and USD {scope['cost_delta']:+,}."
        )
        if scope["rate"] != base["rate"]:
            lines.append(
                f"The proposed hourly rate changes from USD {base['rate']} to USD {scope['rate']}."
            )
    for item in scope["items"]:
        if not item["hours"]:
            continue
        suffix = " (separate approval required)" if item["extra"] else ""
        lines.extend(
            [
                "",
                f"### {item['title']}{suffix}",
                f"{item['approach']} · {item['hours']} hours · USD {item['price']:,}",
                item["acceptance"],
            ]
        )
    if scope["removed"]:
        lines.extend(
            ["", "## Removed from this proposal", ""]
            + ["- " + name for name in scope["removed"]]
        )
    if scope["open_questions"]:
        lines.extend(
            ["", "## Decisions we need", ""]
            + ["- " + q for q in scope["open_questions"]]
        )
    lines.extend(["", "## Estimate", ""])
    if scope["hours"]:
        lines.append(
            f"{scope['hours']} hours at USD {scope['rate']}/hour = USD {scope['price']:,}."
        )
    else:
        lines.append("There is no priced work in this version.")
    lines.extend(
        [
            "",
            "Items awaiting classification are excluded from pricing. Estimates are provisional until open questions are resolved. Delivery dates depend on access and client feedback.",
            "Please confirm the scope and any separately quoted changes in writing before work begins.",
        ]
    )
    return "\n".join(lines)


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
    removals = []
    needs = await analyst(m.transcript, items)
    if not needs and not base:
        raise HTTPException(422, "No requirements identified.")
    for n in needs:
        if n.remove and n.key in items:
            old = items.pop(n.key)
            removals.append(
                dict(
                    key=n.key,
                    title=old["title"],
                    quote=n.quote,
                    hours=old["hours"],
                    price=old["hours"] * base["rate"],
                )
            )
            continue
        old = items.get(n.key)
        if old and n.quote == old["quote"]:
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
    for i in items.values():
        i["extra"] = bool(base and i["change"] != "Unchanged")
        i["price"] = i["hours"] * m.rate
        i["tasks"] = tasks(i, m.rate)
    payload = dict(
        items=list(items.values()),
        removed=[r["title"] for r in removals],
        removals=removals,
        open_questions=[
            f"{i['title']} — {i['question']}" for i in items.values() if i["question"]
        ],
        hours=hours,
        rate=m.rate,
        price=price,
        delta=hours - base.get("hours", 0),
        cost_delta=price - base.get("price", 0),
    )
    payload["proposal"] = proposal(m.project, payload, base)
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
