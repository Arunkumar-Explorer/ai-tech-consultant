from contextlib import asynccontextmanager
from datetime import datetime, timezone
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from app.claude_service import answer_question
from app.config import DEFAULT_SITEMAP_URL
from ingestion.crawler import run_ingestion
from ingestion.db import get_conn, init_db
from retrieval.hybrid_store import upsert_expert_answer


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="AI Tech Consultant — Task 1: Knowledge Brain API",
    version="1.0.0",
    description="Multimodal, daily-synced RAG Knowledge Brain with citations and human-expert escalation.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class QueryRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=2000)
    workspace_id: str = Field(default="brilliant-directories")
    model: str | None = Field(default=None)
    use_cache: bool = Field(default=True)


class IngestionRequest(BaseModel):
    sitemap_url: str = Field(default=DEFAULT_SITEMAP_URL)
    workspace_id: str = Field(default="brilliant-directories")
    limit: int | None = Field(default=25, ge=1, le=2000)
    enable_vision: bool = Field(default=True)


class EscalationCreate(BaseModel):
    question: str = Field(..., min_length=3)
    reason: str = Field(default="Insufficient evidence in Knowledge Brain")
    workspace_id: str = Field(default="brilliant-directories")


class EscalationResolve(BaseModel):
    expert_answer: str = Field(..., min_length=3)
    scope: str = Field(default="global_policy")  # global_policy | case_specific


@app.get("/health")
async def health() -> dict:
    with get_conn() as conn:
        active_articles = conn.execute("SELECT COUNT(*) FROM articles WHERE status = 'active'").fetchone()[0]
        open_escalations = conn.execute("SELECT COUNT(*) FROM escalations WHERE status = 'open'").fetchone()[0]
    return {"status": "ok", "active_articles": active_articles, "open_escalations": open_escalations}


@app.post("/query")
async def query_kb(req: QueryRequest) -> dict:
    result = await answer_question(
        question=req.question,
        workspace_id=req.workspace_id,
        model=req.model,
        use_cache=req.use_cache,
    )
    if result["needs_human"]:
        with get_conn() as conn:
            cur = conn.execute(
                "INSERT INTO escalations (workspace_id, question, reason, status, created_at) VALUES (?, ?, ?, 'open', ?)",
                (req.workspace_id, req.question, "Low retrieval confidence or missing evidence", datetime.now(timezone.utc).isoformat()),
            )
            result["escalation_id"] = cur.lastrowid
    return result


@app.post("/ingestion/run")
async def trigger_ingestion(req: IngestionRequest) -> dict:
    return await run_ingestion(
        sitemap_url=req.sitemap_url,
        workspace_id=req.workspace_id,
        limit=req.limit,
        enable_vision=req.enable_vision,
    )


@app.get("/ingestion/status")
async def ingestion_status() -> dict:
    with get_conn() as conn:
        runs = [dict(r) for r in conn.execute("SELECT * FROM ingestion_runs ORDER BY id DESC LIMIT 5").fetchall()]
        counts = conn.execute(
            "SELECT status, COUNT(*) as cnt FROM articles GROUP BY status"
        ).fetchall()
    return {"recent_runs": runs, "article_counts": {r["status"]: r["cnt"] for r in counts}}


@app.get("/escalations")
async def list_escalations(workspace_id: str = "brilliant-directories") -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM escalations WHERE workspace_id = ? ORDER BY id DESC", (workspace_id,)
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/escalations")
async def create_escalation(req: EscalationCreate) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO escalations (workspace_id, question, reason, status, created_at) VALUES (?, ?, ?, 'open', ?)",
            (req.workspace_id, req.question, req.reason, now),
        )
        esc_id = cur.lastrowid
    return {"id": esc_id, "status": "open", "question": req.question}


@app.post("/escalations/{escalation_id}/resolve")
async def resolve_escalation(escalation_id: int, req: EscalationResolve) -> dict:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM escalations WHERE id = ?", (escalation_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Escalation not found")
        conn.execute(
            "UPDATE escalations SET expert_answer = ?, scope = ?, status = 'resolved' WHERE id = ?",
            (req.expert_answer, req.scope, escalation_id),
        )
    if req.scope == "global_policy":
        upsert_expert_answer(row["workspace_id"], escalation_id, row["question"], req.expert_answer)
    return {"id": escalation_id, "status": "resolved", "indexed_to_memory": req.scope == "global_policy"}
