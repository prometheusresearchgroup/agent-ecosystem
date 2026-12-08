"""
routers/flow.py — Pipeline flow management for writing projects.

Tracks each project through its lifecycle stages and provides
advance/status endpoints. Auto-triggers DOCX export on stage transitions.
"""
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, BackgroundTasks
from pydantic import BaseModel, Field

from db.session import get_master_conn, get_project_conn

logger = logging.getLogger("we.routers.flow")

router = APIRouter()

# ── Stage Definitions ─────────────────────────────────────────────────────────
# Each face type has its own pipeline stages.

FACE_PIPELINES = {
    "book_editing": [
        "created",
        "ingesting",
        "analysis",
        "editing",
        "review",
        "approved",
        "exported",
        "complete",
    ],
    "article": [
        "created",
        "outline_pending",
        "outline_audit",
        "outline_review",
        "writing",
        "write_audit",
        "write_review",
        "final_sweep",
        "complete",
    ],
    "research_paper": [
        "created",
        "outline_pending",
        "outline_audit",
        "outline_review",
        "writing",
        "write_audit",
        "write_review",
        "final_sweep",
        "complete",
    ],
    "book_writing": [
        "created",
        "outline_pending",
        "outline_review",
        "chapter_drafting",
        "chapter_review",
        "editing",
        "final_review",
        "complete",
    ],
    "screenplay": [
        "created",
        "ingesting",
        "analysis",
        "screenplay_draft",
        "screenplay_review",
        "storyboard",
        "video_prompts",
        "production_review",
        "complete",
    ],
}


def _get_available_actions(project_type: str, current_stage: str) -> list[str]:
    """Return list of available next actions for the current stage."""
    stages = FACE_PIPELINES.get(project_type, [])
    if current_stage not in stages:
        return ["reset_to_created"]

    idx = stages.index(current_stage)
    actions = []

    # Can always advance to the next stage (if not at the end)
    if idx < len(stages) - 1:
        actions.append(f"advance_to_{stages[idx + 1]}")

    # Some stages allow going back
    if idx > 0:
        actions.append(f"revert_to_{stages[idx - 1]}")

    # Always allow export at any stage past creation
    if idx > 0:
        actions.append("export_current")

    return actions


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_project(project_id: int) -> dict:
    """Fetch project from master DB or raise 404."""
    conn = get_master_conn()
    row = conn.execute(
        "SELECT * FROM projects WHERE id = ?", (project_id,)
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(404, f"Project {project_id} not found")
    project = dict(row)
    if project["status"] == "archived":
        raise HTTPException(400, "Cannot modify an archived project")
    return project


def _auto_export(project_id: int, slug: str, stage: str):
    """Background task: auto-export current state as DOCX on stage transition."""
    try:
        from db.session import get_project_conn as _gpc
        pconn = _gpc(slug)
        now = _now()

        # Gather content from the project database
        sections = pconn.execute(
            "SELECT heading, content FROM sections ORDER BY order_index"
        ).fetchall()

        if not sections:
            pconn.close()
            logger.info(
                "Auto-export skipped for project %d stage %s (no sections)",
                project_id, stage,
            )
            return

        # Build a simple DOCX export
        try:
            from docx import Document
            from docx.shared import Pt
            from docx.enum.text import WD_ALIGN_PARAGRAPH

            doc = Document()
            doc.add_heading(f"Stage Export: {stage}", level=1)

            for section in sections:
                if section["heading"]:
                    doc.add_heading(section["heading"], level=2)
                if section["content"]:
                    doc.add_paragraph(section["content"])

            # Save to exports directory
            project_dir = Path(
                "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools/"
                "Writing Engine/projects"
            ) / slug / "exports"
            project_dir.mkdir(parents=True, exist_ok=True)

            timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            filename = f"{stage}_{timestamp}.docx"
            export_path = project_dir / filename
            doc.save(str(export_path))

            # Record export in project DB
            pconn.execute(
                """INSERT INTO exports (stage, format, file_path, metadata_json, created_at)
                   VALUES (?, 'docx', ?, ?, ?)""",
                (stage, str(export_path), json.dumps({"auto": True}), now),
            )
            pconn.commit()
            logger.info(
                "Auto-exported stage %s for project %d -> %s",
                stage, project_id, export_path,
            )
        except ImportError:
            logger.warning(
                "python-docx not available; skipping auto-export for project %d",
                project_id,
            )

        pconn.close()
    except Exception as e:
        logger.error(
            "Auto-export failed for project %d stage %s: %s",
            project_id, stage, e,
        )


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("/projects/{project_id}/pipeline/status")
def pipeline_status(project_id: int):
    """Get current pipeline stage and available next actions."""
    project = _get_project(project_id)
    current_stage = project.get("pipeline_stage", "created")
    project_type = project["project_type"]

    stages = FACE_PIPELINES.get(project_type, [])
    stage_index = stages.index(current_stage) if current_stage in stages else -1

    # Get recent pipeline log entries
    try:
        pconn = get_project_conn(project["slug"])
        log_rows = pconn.execute(
            "SELECT * FROM pipeline_log ORDER BY id DESC LIMIT 10"
        ).fetchall()
        pipeline_log = [dict(r) for r in log_rows]
        pconn.close()
    except Exception:
        pipeline_log = []

    return {
        "project_id": project_id,
        "project_type": project_type,
        "current_stage": current_stage,
        "stage_index": stage_index,
        "total_stages": len(stages),
        "all_stages": stages,
        "available_actions": _get_available_actions(project_type, current_stage),
        "progress_pct": round(
            (stage_index / max(len(stages) - 1, 1)) * 100, 1
        ) if stage_index >= 0 else 0,
        "recent_log": pipeline_log,
    }


class AdvanceRequest(BaseModel):
    force: bool = Field(
        False,
        description="Force advancement even if preconditions are not met",
    )
    notes: Optional[str] = Field(
        None,
        description="Optional notes for the pipeline log",
    )


@router.post("/projects/{project_id}/pipeline/advance")
def advance_pipeline(
    project_id: int,
    body: AdvanceRequest,
    background_tasks: BackgroundTasks,
):
    """Advance project to the next pipeline stage.

    Triggers auto-DOCX export as a background task on stage transition.
    """
    project = _get_project(project_id)
    current_stage = project.get("pipeline_stage", "created")
    project_type = project["project_type"]

    stages = FACE_PIPELINES.get(project_type, [])
    if current_stage not in stages:
        raise HTTPException(
            400,
            f"Current stage '{current_stage}' is not valid for project type '{project_type}'. "
            f"Valid stages: {stages}",
        )

    idx = stages.index(current_stage)
    if idx >= len(stages) - 1:
        raise HTTPException(
            400,
            f"Project is already at the final stage '{current_stage}'. "
            f"No further advancement possible.",
        )

    next_stage = stages[idx + 1]
    now = _now()

    # Update master DB
    conn = get_master_conn()
    conn.execute(
        "UPDATE projects SET pipeline_stage = ?, updated_at = ? WHERE id = ?",
        (next_stage, now, project_id),
    )
    conn.commit()
    conn.close()

    # Log the transition in the project's own DB
    try:
        pconn = get_project_conn(project["slug"])
        pconn.execute(
            """INSERT INTO pipeline_log
               (from_stage, to_stage, action, details_json, created_at)
               VALUES (?, ?, 'advance', ?, ?)""",
            (
                current_stage,
                next_stage,
                json.dumps({
                    "notes": body.notes,
                    "forced": body.force,
                }),
                now,
            ),
        )
        pconn.commit()
        pconn.close()
    except Exception as e:
        logger.warning("Failed to log pipeline transition: %s", e)

    # Schedule auto-export as background task
    background_tasks.add_task(
        _auto_export, project_id, project["slug"], next_stage
    )

    logger.info(
        "Pipeline advanced: project=%d %s -> %s",
        project_id, current_stage, next_stage,
    )

    return {
        "project_id": project_id,
        "previous_stage": current_stage,
        "current_stage": next_stage,
        "stage_index": idx + 1,
        "total_stages": len(stages),
        "progress_pct": round(((idx + 1) / max(len(stages) - 1, 1)) * 100, 1),
        "auto_export_scheduled": True,
        "available_actions": _get_available_actions(project_type, next_stage),
    }
