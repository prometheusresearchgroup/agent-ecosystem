"""
routers/instructions.py — Instruction set management for writing projects.

Each project has one active instruction set that guides tone, audience,
style references, and narration type.
"""
import json
import logging
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from db.session import get_master_conn, get_project_conn

logger = logging.getLogger("we.routers.instructions")

router = APIRouter()


# ── Pydantic Models ──────────────────────────────────────────────────────────

class InstructionSetCreate(BaseModel):
    narration_type: Optional[str] = Field(
        None,
        description="e.g., first_person, third_person_limited, omniscient",
    )
    tone: Optional[str] = Field(
        None,
        description="e.g., formal, conversational, academic, gritty",
    )
    audience: Optional[str] = Field(
        None,
        description="Target audience description",
    )
    style_references: list[int] = Field(
        default_factory=list,
        description="List of voice library sample IDs to reference",
    )
    progression_arc: Optional[str] = Field(
        None,
        description="Narrative arc guidance (e.g., hero_journey, three_act, episodic)",
    )
    additional_guidance: Optional[str] = Field(
        None,
        description="Freeform additional writing instructions",
    )


class InstructionSetOut(BaseModel):
    id: int
    narration_type: Optional[str]
    tone: Optional[str]
    audience: Optional[str]
    style_references: list[int]
    progression_arc: Optional[str]
    additional_guidance: Optional[str]
    created_at: str
    updated_at: str


# ── Helpers ──────────────────────────────────────────────────────────────────

def _get_project(project_id: int) -> dict:
    """Fetch project from master DB or raise 404."""
    conn = get_master_conn()
    row = conn.execute(
        "SELECT * FROM projects WHERE id = ?", (project_id,)
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(404, f"Project {project_id} not found")
    return dict(row)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("/projects/{project_id}/instruction-set", status_code=201)
def create_or_update_instruction_set(project_id: int, body: InstructionSetCreate):
    """Create or update the instruction set for a project.

    If an instruction set already exists, it is updated in place.
    Otherwise a new one is created.
    """
    project = _get_project(project_id)
    pconn = get_project_conn(project["slug"])
    now = _now()

    # Check for existing instruction set
    existing = pconn.execute(
        "SELECT id FROM instruction_sets ORDER BY id DESC LIMIT 1"
    ).fetchone()

    style_refs_json = json.dumps(body.style_references)

    if existing:
        # Update existing
        pconn.execute(
            """UPDATE instruction_sets SET
               narration_type = ?,
               tone = ?,
               audience = ?,
               style_references_json = ?,
               progression_arc = ?,
               additional_guidance = ?,
               updated_at = ?
               WHERE id = ?""",
            (
                body.narration_type,
                body.tone,
                body.audience,
                style_refs_json,
                body.progression_arc,
                body.additional_guidance,
                now,
                existing["id"],
            ),
        )
        pconn.commit()
        iset_id = existing["id"]
        logger.info(
            "Updated instruction set %d for project %d (%s)",
            iset_id, project_id, project["slug"],
        )
    else:
        # Create new
        pconn.execute(
            """INSERT INTO instruction_sets
               (narration_type, tone, audience, style_references_json,
                progression_arc, additional_guidance, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                body.narration_type,
                body.tone,
                body.audience,
                style_refs_json,
                body.progression_arc,
                body.additional_guidance,
                now,
                now,
            ),
        )
        pconn.commit()
        iset_id = pconn.execute(
            "SELECT last_insert_rowid()"
        ).fetchone()[0]
        logger.info(
            "Created instruction set %d for project %d (%s)",
            iset_id, project_id, project["slug"],
        )

    pconn.close()

    return {
        "id": iset_id,
        "project_id": project_id,
        "narration_type": body.narration_type,
        "tone": body.tone,
        "audience": body.audience,
        "style_references": body.style_references,
        "progression_arc": body.progression_arc,
        "additional_guidance": body.additional_guidance,
        "created_at": now if not existing else None,
        "updated_at": now,
    }


@router.get("/projects/{project_id}/instruction-set")
def get_instruction_set(project_id: int):
    """Get the current instruction set for a project."""
    project = _get_project(project_id)
    pconn = get_project_conn(project["slug"])

    row = pconn.execute(
        "SELECT * FROM instruction_sets ORDER BY id DESC LIMIT 1"
    ).fetchone()
    pconn.close()

    if not row:
        raise HTTPException(
            404,
            f"No instruction set found for project {project_id}. "
            f"Create one via POST /projects/{project_id}/instruction-set",
        )

    iset = dict(row)
    # Parse JSON fields
    try:
        iset["style_references"] = json.loads(
            iset.pop("style_references_json", "[]")
        )
    except (json.JSONDecodeError, TypeError):
        iset["style_references"] = []

    iset["project_id"] = project_id
    return iset
