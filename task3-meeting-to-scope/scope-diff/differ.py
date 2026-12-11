import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agents.pipeline import CLAUDE_SMART_MODEL, call_json_with_repair

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
DB_PATH = DATA_DIR / "scope_projects.sqlite"


class ScopeStore:
    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    workspace_id TEXT NOT NULL,
                    approved_version INTEGER,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS scope_versions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    transcript_name TEXT,
                    pipeline_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'draft',
                    approved_by TEXT,
                    approved_at TEXT,
                    created_at TEXT NOT NULL,
                    UNIQUE(project_id, version)
                )
                """
            )

    def create_or_add_version(
        self,
        project_id: str,
        name: str,
        workspace_id: str,
        transcript_name: str,
        pipeline_result: dict[str, Any],
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            proj = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not proj:
                conn.execute(
                    "INSERT INTO projects (id, name, workspace_id, approved_version, created_at) VALUES (?, ?, ?, NULL, ?)",
                    (project_id, name, workspace_id, now),
                )
                next_version = 1
            else:
                row = conn.execute(
                    "SELECT COALESCE(MAX(version), 0) AS max_v FROM scope_versions WHERE project_id = ?",
                    (project_id,),
                ).fetchone()
                next_version = int(row["max_v"]) + 1

            conn.execute(
                """
                INSERT INTO scope_versions (project_id, version, transcript_name, pipeline_json, status, created_at)
                VALUES (?, ?, ?, ?, 'draft', ?)
                """,
                (project_id, next_version, transcript_name, json.dumps(pipeline_result), now),
            )

        return {
            "project_id": project_id,
            "version": next_version,
            "status": "draft",
            "created_at": now,
        }

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            proj = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not proj:
                return None
            versions = conn.execute(
                "SELECT version, transcript_name, status, approved_by, approved_at, created_at FROM scope_versions WHERE project_id = ? ORDER BY version ASC",
                (project_id,),
            ).fetchall()
            return {
                **dict(proj),
                "versions": [dict(v) for v in versions],
            }

    def get_version(self, project_id: str, version: int | None = None) -> dict[str, Any] | None:
        with self._conn() as conn:
            if version is None:
                row = conn.execute(
                    "SELECT * FROM scope_versions WHERE project_id = ? ORDER BY version DESC LIMIT 1",
                    (project_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM scope_versions WHERE project_id = ? AND version = ?",
                    (project_id, version),
                ).fetchone()
            if not row:
                return None
            data = dict(row)
            data["pipeline"] = json.loads(data.pop("pipeline_json"))
            return data

    def approve_version(
        self, project_id: str, version: int | None = None, approved_by: str = "human_reviewer"
    ) -> dict[str, Any]:
        target = self.get_version(project_id, version)
        if not target:
            raise ValueError(f"Project '{project_id}' or version not found")
        v_num = int(target["version"])
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                "UPDATE scope_versions SET status = 'approved', approved_by = ?, approved_at = ? WHERE project_id = ? AND version = ?",
                (approved_by, now, project_id, v_num),
            )
            conn.execute(
                "UPDATE projects SET approved_version = ? WHERE id = ?",
                (v_num, project_id),
            )
        return {
            "project_id": project_id,
            "approved_version": v_num,
            "status": "approved",
            "approved_by": approved_by,
            "approved_at": now,
        }


async def diff_against_baseline(
    baseline_pipeline: dict[str, Any],
    followup_pipeline: dict[str, Any],
) -> dict[str, Any]:
    baseline_scope = baseline_pipeline.get("stage3_scope", {})
    followup_scope = followup_pipeline.get("stage3_scope", {})
    baseline_hours = baseline_pipeline.get("stage4_estimation", {}).get("totals", {})
    followup_hours = followup_pipeline.get("stage4_estimation", {}).get("totals", {})

    system_prompt = (
        "You are an Approved-Baseline Scope Diff Engine.\n"
        "Compare the follow-up scope against the human-approved baseline scope.\n"
        "Identify added requirements/deliverables, modified items (including timeline changes), removed items, "
        "and flag any out-of-scope additions that require a separate quote.\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        '  "added": [{"item": "<string>", "impact": "<string>"}],\n'
        '  "modified": [{"item": "<string>", "from": "<string>", "to": "<string>"}],\n'
        '  "removed": [{"item": "<string>", "reason": "<string>"}],\n'
        '  "out_of_scope_quote_needed": [{"item": "<string>", "reason": "<string>"}],\n'
        '  "timeline_impact": "<string>",\n'
        '  "summary": "<string>"\n'
        "}"
    )

    payload = {
        "approved_baseline_scope": baseline_scope,
        "followup_scope": followup_scope,
        "baseline_hours": baseline_hours,
        "followup_hours": followup_hours,
    }
    diff_result = await call_json_with_repair(
        CLAUDE_SMART_MODEL, 2400, system_prompt, json.dumps(payload, indent=2)
    )
    diff_result["revised_hours"] = {
        "baseline_likely_hours": baseline_hours.get("likely_hours", 0),
        "followup_likely_hours": followup_hours.get("likely_hours", 0),
        "delta_likely_hours": round(
            float(followup_hours.get("likely_hours", 0)) - float(baseline_hours.get("likely_hours", 0)),
            2,
        ),
        "baseline_likely_cost_usd": baseline_hours.get("likely_cost_usd", 0),
        "followup_likely_cost_usd": followup_hours.get("likely_cost_usd", 0),
    }
    return diff_result
