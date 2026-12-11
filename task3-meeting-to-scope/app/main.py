import sys
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
if str(BASE_DIR / "scope-diff") not in sys.path:
    sys.path.insert(0, str(BASE_DIR / "scope-diff"))

from agents.pipeline import DEFAULT_HOURLY_RATE, run_five_stage_pipeline  # noqa: E402
from differ import ScopeStore, diff_against_baseline  # noqa: E402

TRANSCRIPTS_DIR = BASE_DIR / "transcripts"

app = FastAPI(title="Task 3: Meeting-to-Scope Agent", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

store = ScopeStore()


class GenerateScopeRequest(BaseModel):
    project_id: str = Field(..., min_length=2)
    name: str = Field(default="Client Scope Project")
    transcript_name: str | None = Field(default=None)
    transcript_text: str | None = Field(default=None)
    workspace_id: str = Field(default="brilliant-directories")
    hourly_rate: float = Field(default=DEFAULT_HOURLY_RATE, gt=0)


class ApproveRequest(BaseModel):
    version: int | None = Field(default=None)
    approved_by: str = Field(default="human_reviewer")


class DiffRequest(BaseModel):
    followup_transcript_name: str | None = Field(default=None)
    followup_transcript_text: str | None = Field(default=None)
    followup_version: int | None = Field(default=None)
    hourly_rate: float = Field(default=DEFAULT_HOURLY_RATE, gt=0)


def _load_transcript(name: str | None, text: str | None) -> tuple[str, str]:
    if text and text.strip():
        return name or "inline_transcript", text.strip()
    if name:
        path = TRANSCRIPTS_DIR / name
        if not path.exists():
            raise HTTPException(status_code=404, detail=f"Transcript '{name}' not found")
        return name, path.read_text(encoding="utf-8")
    raise HTTPException(status_code=400, detail="Provide transcript_name or transcript_text")


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "service": "task3-meeting-to-scope", "port": 8003}


@app.get("/transcripts")
async def list_transcripts() -> dict:
    files = sorted(p.name for p in TRANSCRIPTS_DIR.glob("*.txt"))
    return {"transcripts": files}


@app.post("/projects/generate")
async def generate_scope(req: GenerateScopeRequest) -> dict:
    t_name, t_text = _load_transcript(req.transcript_name, req.transcript_text)
    pipeline_result = await run_five_stage_pipeline(
        transcript=t_text,
        workspace_id=req.workspace_id,
        hourly_rate=req.hourly_rate,
    )
    meta = store.create_or_add_version(
        project_id=req.project_id,
        name=req.name,
        workspace_id=req.workspace_id,
        transcript_name=t_name,
        pipeline_result=pipeline_result,
    )
    return {**meta, "pipeline": pipeline_result}


@app.get("/projects/{project_id}")
async def get_project(project_id: str) -> dict:
    proj = store.get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    return proj


@app.get("/projects/{project_id}/versions/{version}")
async def get_project_version(project_id: str, version: int) -> dict:
    ver = store.get_version(project_id, version)
    if not ver:
        raise HTTPException(status_code=404, detail="Version not found")
    return ver


@app.post("/projects/{project_id}/approve")
async def approve_project(project_id: str, req: ApproveRequest) -> dict:
    try:
        return store.approve_version(
            project_id=project_id,
            version=req.version,
            approved_by=req.approved_by,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/projects/{project_id}/export")
async def export_project(project_id: str, version: int | None = None) -> dict:
    ver = store.get_version(project_id, version)
    if not ver:
        raise HTTPException(status_code=404, detail="Project or version not found")
    if ver["status"] != "approved":
        raise HTTPException(
            status_code=403,
            detail=f"Human Approval Gate: version {ver['version']} has status '{ver['status']}'. Approve it via POST /projects/{project_id}/approve before exporting.",
        )
    return {
        "project_id": project_id,
        "version": ver["version"],
        "approved_by": ver["approved_by"],
        "approved_at": ver["approved_at"],
        "proposal_markdown": ver["pipeline"]["stage5_proposal"]["proposal_markdown"],
        "scope": ver["pipeline"]["stage3_scope"],
        "estimation": ver["pipeline"]["stage4_estimation"],
    }


@app.post("/projects/{project_id}/diff")
async def diff_project(project_id: str, req: DiffRequest) -> dict:
    proj = store.get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    approved_v = proj.get("approved_version")
    if not approved_v:
        raise HTTPException(
            status_code=400,
            detail="No approved baseline version exists for this project. Approve a baseline first.",
        )
    baseline = store.get_version(project_id, int(approved_v))
    if not baseline:
        raise HTTPException(status_code=404, detail="Approved baseline version not found")

    if req.followup_version is not None:
        followup = store.get_version(project_id, req.followup_version)
        if not followup:
            raise HTTPException(status_code=404, detail="Follow-up version not found")
        followup_pipeline = followup["pipeline"]
        followup_meta = {"version": followup["version"], "status": followup["status"]}
    else:
        t_name, t_text = _load_transcript(req.followup_transcript_name, req.followup_transcript_text)
        followup_pipeline = await run_five_stage_pipeline(
            transcript=t_text,
            workspace_id=proj["workspace_id"],
            hourly_rate=req.hourly_rate,
        )
        followup_meta = store.create_or_add_version(
            project_id=project_id,
            name=proj["name"],
            workspace_id=proj["workspace_id"],
            transcript_name=t_name,
            pipeline_result=followup_pipeline,
        )

    diff = await diff_against_baseline(baseline["pipeline"], followup_pipeline)
    return {
        "project_id": project_id,
        "baseline_version": approved_v,
        "followup_version": followup_meta["version"],
        "diff": diff,
    }
