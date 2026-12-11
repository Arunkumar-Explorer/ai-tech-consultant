import json
import os
import re
import time
from pathlib import Path
from typing import Any

import anthropic
import httpx
from dotenv import load_dotenv

ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
load_dotenv(ENV_PATH)

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_FAST_MODEL = os.getenv("CLAUDE_FAST_MODEL", "claude-haiku-5-5")
CLAUDE_SMART_MODEL = os.getenv("CLAUDE_SMART_MODEL", "claude-sonnet-5-5")
TASK1_API_URL = os.getenv("TASK1_API_URL", "http://127.0.0.1:8001").rstrip("/")
DEFAULT_HOURLY_RATE = float(os.getenv("HOURLY_RATE_USD", "150"))

_client = anthropic.AsyncAnthropic(api_key=ANTHROPIC_API_KEY)


def extract_text(msg: Any) -> str:
    return "\n".join(
        b.text for b in msg.content if getattr(b, "type", None) == "text" and hasattr(b, "text")
    ).strip()


def extract_json(raw: str) -> Any:
    text = raw.strip()
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text, re.IGNORECASE)
    if fenced:
        text = fenced.group(1).strip()
    start_obj = text.find("{")
    start_arr = text.find("[")
    if start_arr != -1 and (start_obj == -1 or start_arr < start_obj):
        end = text.rfind("]")
        candidate = text[start_arr : end + 1]
    elif start_obj != -1:
        end = text.rfind("}")
        candidate = text[start_obj : end + 1]
    else:
        raise ValueError("No JSON found in model response")

    candidate = re.sub(r",\s*([}\]])", r"\1", candidate)
    try:
        return json.loads(candidate, strict=False)
    except json.JSONDecodeError:
        fixed = candidate.replace("\n", " ").replace("\r", " ")
        return json.loads(fixed, strict=False)


async def call_json_with_repair(
    model: str, max_tokens: int, system_prompt: str, user_content: str
) -> Any:
    msg = await _client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=system_prompt,
        messages=[{"role": "user", "content": user_content}],
    )
    raw = extract_text(msg)
    try:
        return extract_json(raw)
    except json.JSONDecodeError:
        repair_msg = await _client.messages.create(
            model=CLAUDE_FAST_MODEL,
            max_tokens=4096,
            system="You are a JSON repair tool. Fix any unescaped quotes, truncation, or syntax errors and return ONLY valid JSON.",
            messages=[{"role": "user", "content": raw}],
        )
        return extract_json(extract_text(repair_msg))


def chunk_transcript(transcript: str, max_chars: int = 4000, overlap: int = 400) -> list[str]:
    if len(transcript) <= max_chars:
        return [transcript]
    chunks: list[str] = []
    start = 0
    while start < len(transcript):
        end = min(len(transcript), start + max_chars)
        chunks.append(transcript[start:end])
        if end == len(transcript):
            break
        start = max(0, end - overlap)
    return chunks


async def stage1_extract_requirements(transcript: str) -> dict[str, Any]:
    chunks = chunk_transcript(transcript)
    all_reqs: list[dict[str, Any]] = []
    target_delivery_date: str | None = None

    system_prompt = (
        "You are Stage 1: Transcript Analyst. Extract structured requirements from the meeting transcript.\n"
        "IMPORTANT: Return ONLY valid JSON. Escape any double quotes inside string values as \\\" or use single quotes.\n"
        "{\n"
        '  "target_delivery_date": "<string or null>",\n'
        '  "requirements": [\n'
        "    {\n"
        '      "description": "<clear requirement>",\n'
        '      "source_quote": "<exact quote from transcript>",\n'
        '      "timestamp": "<timestamp like 00:01:05 or unknown>",\n'
        '      "status": "confirmed" | "unclear",\n'
        '      "priority": "high" | "medium" | "low",\n'
        '      "dependencies": ["<string>"],\n'
        '      "open_questions": ["<string>"]\n'
        "    }\n"
        "  ]\n"
        "}"
    )

    for idx, chunk in enumerate(chunks):
        parsed = await call_json_with_repair(
            CLAUDE_FAST_MODEL,
            1800,
            system_prompt,
            f"<transcript_chunk index='{idx + 1}'>\n{chunk}\n</transcript_chunk>",
        )
        if isinstance(parsed, dict):
            if parsed.get("target_delivery_date") and not target_delivery_date:
                target_delivery_date = str(parsed["target_delivery_date"])
            for req in parsed.get("requirements", []):
                all_reqs.append(req)

    # Deduplicate by normalized description and assign REQ-001, REQ-002...
    seen: set[str] = set()
    numbered: list[dict[str, Any]] = []
    for req in all_reqs:
        key = re.sub(r"\s+", " ", str(req.get("description", "")).strip().lower())
        if not key or key in seen:
            continue
        seen.add(key)
        numbered.append(
            {
                "id": f"REQ-{len(numbered) + 1:03d}",
                "description": req.get("description", ""),
                "source_quote": req.get("source_quote", ""),
                "timestamp": req.get("timestamp", "unknown"),
                "status": req.get("status", "unclear"),
                "priority": req.get("priority", "medium"),
                "dependencies": req.get("dependencies", []),
                "open_questions": req.get("open_questions", []),
            }
        )

    return {
        "target_delivery_date": target_delivery_date,
        "requirements": numbered,
    }


async def _query_task1_kb(question: str, workspace_id: str) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.post(
                f"{TASK1_API_URL}/query",
                json={"question": question, "workspace_id": workspace_id, "use_cache": True},
            )
            if resp.status_code == 200:
                return resp.json()
    except Exception as exc:
        return {"status": "fallback", "answer": f"KB unavailable: {exc}", "sources": [], "needs_human": True}
    return {"status": "fallback", "answer": "KB returned non-200 status", "sources": [], "needs_human": True}


async def stage2_product_feasibility(
    requirements: list[dict[str, Any]], workspace_id: str = "brilliant-directories"
) -> dict[str, Any]:
    kb_results: list[dict[str, Any]] = []
    for req in requirements:
        kb = await _query_task1_kb(req["description"], workspace_id)
        kb_results.append(
            {
                "req_id": req["id"],
                "description": req["description"],
                "status": req["status"],
                "kb_status": kb.get("status", "fallback"),
                "kb_answer": str(kb.get("answer", ""))[:500],
                "kb_sources": kb.get("sources", [])[:2],
            }
        )

    system_prompt = (
        "You are Stage 2: Product Feasibility Agent.\n"
        "Using the Knowledge Brain results for each requirement, classify each requirement into one of:\n"
        "- existing_configuration\n"
        "- existing_feature_with_limitation\n"
        "- potential_custom_development\n"
        "- needs_clarification\n"
        "Also estimate config_before_code_hours_saved (number >= 0: hours saved by configuring built-in features instead of custom coding).\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        '  "assessments": [\n'
        "    {\n"
        '      "req_id": "REQ-001",\n'
        '      "classification": "existing_configuration",\n'
        '      "rationale": "<short explanation>",\n'
        '      "config_before_code_hours_saved": 12\n'
        "    }\n"
        "  ]\n"
        "}"
    )

    parsed = await call_json_with_repair(
        CLAUDE_FAST_MODEL, 1600, system_prompt, json.dumps(kb_results, indent=2)
    )
    assessments = parsed.get("assessments", []) if isinstance(parsed, dict) else []
    total_saved = sum(float(a.get("config_before_code_hours_saved", 0)) for a in assessments)

    return {
        "assessments": assessments,
        "total_config_before_code_hours_saved": round(total_saved, 2),
        "kb_evidence": kb_results,
    }


async def stage3_generate_scope(
    requirements_data: dict[str, Any], feasibility_data: dict[str, Any]
) -> dict[str, Any]:
    system_prompt = (
        "You are Stage 3: Scope Agent. Generate a structured 10-section Scope of Work.\n"
        "IMPORTANT: Escape any double quotes inside string values as \\\" or use single quotes. Keep descriptions concise.\n"
        "Return ONLY valid JSON with these exact keys:\n"
        "{\n"
        '  "objective": "<string>",\n'
        '  "current_problem": "<string>",\n'
        '  "agreed_requirements": [{"id": "REQ-001", "summary": "<string>"}],\n'
        '  "proposed_solution": "<string>",\n'
        '  "deliverables": [{"id": "DEL-001", "title": "<string>", "description": "<string>", "req_ids": ["REQ-001"]}],\n'
        '  "explicit_exclusions": ["<string>"],\n'
        '  "assumptions_dependencies": ["<string>"],\n'
        '  "testable_acceptance_criteria": ["<string>"],\n'
        '  "client_responsibilities": ["<string>"],\n'
        '  "open_questions_risks": ["<string>"],\n'
        '  "target_delivery_date": "<string or null>"\n'
        "}"
    )

    payload = {
        "target_delivery_date": requirements_data.get("target_delivery_date"),
        "requirements": requirements_data.get("requirements", []),
        "feasibility": feasibility_data.get("assessments", []),
    }
    return await call_json_with_repair(
        CLAUDE_SMART_MODEL, 4096, system_prompt, json.dumps(payload, indent=2)
    )


async def stage4_estimate_effort(
    scope_data: dict[str, Any],
    feasibility_data: dict[str, Any],
    hourly_rate: float = DEFAULT_HOURLY_RATE,
) -> dict[str, Any]:
    system_prompt = (
        "You are Stage 4: Estimation Agent. Break each deliverable into 2-3 concise engineering/configuration tasks.\n"
        "Keep reasoning and assumptions to 1 short sentence each. Escape any double quotes inside strings.\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        '  "tasks": [\n'
        "    {\n"
        '      "task_id": "TASK-001",\n'
        '      "deliverable_id": "DEL-001",\n'
        '      "task_name": "<string>",\n'
        '      "low_hours": 2,\n'
        '      "likely_hours": 4,\n'
        '      "high_hours": 6,\n'
        '      "reasoning": "<string>",\n'
        '      "assumptions": ["<string>"]\n'
        "    }\n"
        "  ]\n"
        "}"
    )

    payload = {
        "deliverables": scope_data.get("deliverables", []),
        "feasibility": feasibility_data.get("assessments", []),
    }
    parsed = await call_json_with_repair(
        CLAUDE_SMART_MODEL, 4096, system_prompt, json.dumps(payload, indent=2)
    )
    tasks = parsed.get("tasks", []) if isinstance(parsed, dict) else []

    low_total = sum(float(t.get("low_hours", 0)) for t in tasks)
    likely_total = sum(float(t.get("likely_hours", 0)) for t in tasks)
    high_total = sum(float(t.get("high_hours", 0)) for t in tasks)

    return {
        "hourly_rate_usd": hourly_rate,
        "tasks": tasks,
        "totals": {
            "low_hours": round(low_total, 2),
            "likely_hours": round(likely_total, 2),
            "high_hours": round(high_total, 2),
            "low_cost_usd": round(low_total * hourly_rate, 2),
            "likely_cost_usd": round(likely_total * hourly_rate, 2),
            "high_cost_usd": round(high_total * hourly_rate, 2),
        },
    }


async def stage5_generate_proposal(
    scope_data: dict[str, Any],
    feasibility_data: dict[str, Any],
    estimation_data: dict[str, Any],
) -> dict[str, Any]:
    system_prompt = (
        "You are Stage 5: Proposal & Review Agent.\n"
        "Generate a client-ready proposal checked against feasibility results.\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        '  "executive_summary": "<string>",\n'
        '  "consistency_warnings": ["<string>"],\n'
        '  "proposal_markdown": "<clean markdown proposal ready to send after human approval>"\n'
        "}"
    )

    payload = {
        "scope": scope_data,
        "feasibility": feasibility_data.get("assessments", []),
        "config_before_code_hours_saved": feasibility_data.get("total_config_before_code_hours_saved", 0),
        "estimation": estimation_data,
    }
    return await call_json_with_repair(
        CLAUDE_SMART_MODEL, 2200, system_prompt, json.dumps(payload, indent=2)
    )


async def run_five_stage_pipeline(
    transcript: str,
    workspace_id: str = "brilliant-directories",
    hourly_rate: float = DEFAULT_HOURLY_RATE,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    stage1 = await stage1_extract_requirements(transcript)
    stage2 = await stage2_product_feasibility(stage1["requirements"], workspace_id=workspace_id)
    stage3 = await stage3_generate_scope(stage1, stage2)
    stage4 = await stage4_estimate_effort(stage3, stage2, hourly_rate=hourly_rate)
    stage5 = await stage5_generate_proposal(stage3, stage2, stage4)
    latency_ms = round((time.perf_counter() - t0) * 1000, 1)

    return {
        "stage1_requirements": stage1,
        "stage2_feasibility": stage2,
        "stage3_scope": stage3,
        "stage4_estimation": stage4,
        "stage5_proposal": stage5,
        "telemetry": {
            "latency_ms": latency_ms,
            "fast_model": CLAUDE_FAST_MODEL,
            "smart_model": CLAUDE_SMART_MODEL,
        },
    }
