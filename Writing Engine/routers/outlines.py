"""
routers/outlines.py — Outline CRUD and AI-assisted outline generation.

Outlines define the structure of a writing project before sections are drafted.
"""
import json
import logging
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, BackgroundTasks
from pydantic import BaseModel, Field

from db.session import get_master_conn, get_project_conn

logger = logging.getLogger("we.routers.outlines")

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

class OutlineSection(BaseModel):
    heading: str
    level: int = 2
    notes: Optional[str] = None


class OutlineCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=300)
    style: str = Field("article", description="article or research")
    structure: list[OutlineSection] = Field(
        default_factory=list,
        description="List of section headings with levels",
    )


class OutlineUpdate(BaseModel):
    title: Optional[str] = None
    structure: Optional[list[OutlineSection]] = None
    status: Optional[str] = None


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("/projects/{project_id}/outlines", status_code=201)
def create_outline(project_id: int, body: OutlineCreate):
    """Create a new outline for a project."""
    project = _get_project(project_id)
    pconn = get_project_conn(project["slug"])
    now = _now()

    structure_json = json.dumps(
        [s.model_dump() for s in body.structure]
    )

    pconn.execute(
        """INSERT INTO outlines (title, structure_json, style, status, created_at, updated_at)
           VALUES (?, ?, ?, 'draft', ?, ?)""",
        (body.title, structure_json, body.style, now, now),
    )
    pconn.commit()
    outline_id = pconn.execute("SELECT last_insert_rowid()").fetchone()[0]

    # Auto-create sections from outline structure
    for i, section in enumerate(body.structure):
        pconn.execute(
            """INSERT INTO sections
               (outline_id, heading, level, content, order_index, status, created_at, updated_at)
               VALUES (?, ?, ?, '', ?, 'pending', ?, ?)""",
            (outline_id, section.heading, section.level, i, now, now),
        )
    pconn.commit()
    pconn.close()

    logger.info(
        "Created outline %d for project %d with %d sections",
        outline_id, project_id, len(body.structure),
    )

    return {
        "id": outline_id,
        "project_id": project_id,
        "title": body.title,
        "style": body.style,
        "sections": len(body.structure),
        "status": "draft",
        "created_at": now,
    }


@router.get("/projects/{project_id}/outlines")
def list_outlines(project_id: int):
    """List all outlines for a project."""
    project = _get_project(project_id)
    pconn = get_project_conn(project["slug"])

    rows = pconn.execute(
        "SELECT * FROM outlines ORDER BY created_at DESC"
    ).fetchall()
    pconn.close()

    outlines = []
    for r in rows:
        o = dict(r)
        try:
            o["structure"] = json.loads(o.pop("structure_json", "[]"))
        except (json.JSONDecodeError, TypeError):
            o["structure"] = []
        outlines.append(o)

    return {"project_id": project_id, "outlines": outlines}


@router.get("/projects/{project_id}/outlines/{outline_id}")
def get_outline(project_id: int, outline_id: int):
    """Get outline detail with its sections."""
    project = _get_project(project_id)
    pconn = get_project_conn(project["slug"])

    row = pconn.execute(
        "SELECT * FROM outlines WHERE id = ?", (outline_id,)
    ).fetchone()
    if not row:
        pconn.close()
        raise HTTPException(404, f"Outline {outline_id} not found")

    outline = dict(row)
    try:
        outline["structure"] = json.loads(outline.pop("structure_json", "[]"))
    except (json.JSONDecodeError, TypeError):
        outline["structure"] = []

    # Fetch linked sections
    sections = pconn.execute(
        "SELECT * FROM sections WHERE outline_id = ? ORDER BY order_index",
        (outline_id,),
    ).fetchall()
    pconn.close()

    outline["sections"] = [dict(s) for s in sections]
    return outline


@router.put("/projects/{project_id}/outlines/{outline_id}")
def update_outline(project_id: int, outline_id: int, body: OutlineUpdate):
    """Update an existing outline."""
    project = _get_project(project_id)
    pconn = get_project_conn(project["slug"])

    existing = pconn.execute(
        "SELECT * FROM outlines WHERE id = ?", (outline_id,)
    ).fetchone()
    if not existing:
        pconn.close()
        raise HTTPException(404, f"Outline {outline_id} not found")

    now = _now()
    updates = []
    params = []

    if body.title is not None:
        updates.append("title = ?")
        params.append(body.title)
    if body.status is not None:
        updates.append("status = ?")
        params.append(body.status)
    if body.structure is not None:
        structure_json = json.dumps([s.model_dump() for s in body.structure])
        updates.append("structure_json = ?")
        params.append(structure_json)

    if updates:
        updates.append("updated_at = ?")
        params.append(now)
        params.append(outline_id)
        pconn.execute(
            f"UPDATE outlines SET {', '.join(updates)} WHERE id = ?",
            params,
        )
        pconn.commit()

    pconn.close()
    return {"id": outline_id, "updated": True, "updated_at": now}
