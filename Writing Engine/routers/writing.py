"""
routers/writing.py — Section writing and content management.

CRUD for section content within a project, plus AI-assisted draft generation.
"""
import json
import logging
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, BackgroundTasks
from pydantic import BaseModel, Field

from db.session import get_master_conn, get_project_conn

logger = logging.getLogger("we.routers.writing")

router = APIRouter()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_project(project_id: int) -> dict:
    conn = get_master_conn()
    row = conn.execute(
        "SELECT * FROM projects WHERE id = ?", (project_id,)
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(404, f"Project {project_id} not found")
    return dict(row)


# ── Models ────────────────────────────────────────────────────────────────────

class SectionCreate(BaseModel):
    outline_id: Optional[int] = None
    heading: str = Field(..., min_length=1)
    level: int = Field(2, ge=1, le=6)
    content: str = Field("")
    order_index: int = Field(0)


class SectionUpdate(BaseModel):
    heading: Optional[str] = None
    level: Optional[int] = None
    content: Optional[str] = None
    order_index: Optional[int] = None
    status: Optional[str] = None


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("/projects/{project_id}/sections")
def list_sections(project_id: int, outline_id: Optional[int] = None):
    """List all sections for a project, optionally filtered by outline."""
    project = _get_project(project_id)
    pconn = get_project_conn(project["slug"])

    if outline_id:
        rows = pconn.execute(
            "SELECT * FROM sections WHERE outline_id = ? ORDER BY order_index",
            (outline_id,),
        ).fetchall()
    else:
        rows = pconn.execute(
            "SELECT * FROM sections ORDER BY order_index"
        ).fetchall()

    pconn.close()

    sections = [dict(r) for r in rows]
    total_words = sum(s.get("word_count", 0) for s in sections)

    return {
        "project_id": project_id,
        "total": len(sections),
        "total_words": total_words,
        "sections": sections,
    }


@router.post("/projects/{project_id}/sections", status_code=201)
def create_section(project_id: int, body: SectionCreate):
    """Create a new section."""
    project = _get_project(project_id)
    pconn = get_project_conn(project["slug"])
    now = _now()

    word_count = len(body.content.split()) if body.content else 0

    pconn.execute(
        """INSERT INTO sections
           (outline_id, heading, level, content, order_index, status,
            word_count, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, 'draft', ?, ?, ?)""",
        (
            body.outline_id,
            body.heading,
            body.level,
            body.content,
            body.order_index,
            word_count,
            now,
            now,
        ),
    )
    pconn.commit()
    section_id = pconn.execute("SELECT last_insert_rowid()").fetchone()[0]
    pconn.close()

    logger.info(
        "Created section %d for project %d: %s (%d words)",
        section_id, project_id, body.heading, word_count,
    )

    return {
        "id": section_id,
        "project_id": project_id,
        "heading": body.heading,
        "word_count": word_count,
        "status": "draft",
        "created_at": now,
    }


@router.get("/projects/{project_id}/sections/{section_id}")
def get_section(project_id: int, section_id: int):
    """Get a single section with its content."""
    project = _get_project(project_id)
    pconn = get_project_conn(project["slug"])

    row = pconn.execute(
        "SELECT * FROM sections WHERE id = ?", (section_id,)
    ).fetchone()
    pconn.close()

    if not row:
        raise HTTPException(404, f"Section {section_id} not found")

    return dict(row)


@router.put("/projects/{project_id}/sections/{section_id}")
def update_section(project_id: int, section_id: int, body: SectionUpdate):
    """Update a section's content or metadata."""
    project = _get_project(project_id)
    pconn = get_project_conn(project["slug"])

    existing = pconn.execute(
        "SELECT * FROM sections WHERE id = ?", (section_id,)
    ).fetchone()
    if not existing:
        pconn.close()
        raise HTTPException(404, f"Section {section_id} not found")

    now = _now()
    updates = []
    params = []

    if body.heading is not None:
        updates.append("heading = ?")
        params.append(body.heading)
    if body.level is not None:
        updates.append("level = ?")
        params.append(body.level)
    if body.content is not None:
        updates.append("content = ?")
        params.append(body.content)
        updates.append("word_count = ?")
        params.append(len(body.content.split()) if body.content else 0)
    if body.order_index is not None:
        updates.append("order_index = ?")
        params.append(body.order_index)
    if body.status is not None:
        updates.append("status = ?")
        params.append(body.status)

    if updates:
        updates.append("updated_at = ?")
        params.append(now)
        params.append(section_id)
        pconn.execute(
            f"UPDATE sections SET {', '.join(updates)} WHERE id = ?",
            params,
        )
        pconn.commit()

    pconn.close()
    logger.info("Updated section %d for project %d", section_id, project_id)
    return {"id": section_id, "updated": True, "updated_at": now}


@router.delete("/projects/{project_id}/sections/{section_id}")
def delete_section(project_id: int, section_id: int):
    """Delete a section."""
    project = _get_project(project_id)
    pconn = get_project_conn(project["slug"])

    existing = pconn.execute(
        "SELECT id FROM sections WHERE id = ?", (section_id,)
    ).fetchone()
    if not existing:
        pconn.close()
        raise HTTPException(404, f"Section {section_id} not found")

    pconn.execute("DELETE FROM sections WHERE id = ?", (section_id,))
    pconn.commit()
    pconn.close()

    logger.info("Deleted section %d from project %d", section_id, project_id)
    return {"id": section_id, "deleted": True}
