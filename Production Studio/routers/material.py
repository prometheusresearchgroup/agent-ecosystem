"""
routers/material.py — Material feed (reference library) management.
"""
import json
from pathlib import Path
from typing import Optional, List
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from memory import get_conn
from routers.projects import _find_project

router = APIRouter(tags=["material"])


class AddMaterialRequest(BaseModel):
    category: str  # character | background | style | music | concept | prop
    name: str
    description: Optional[str] = None
    file_path: Optional[str] = None
    tags: Optional[List[str]] = None


class IndexMaterialRequest(BaseModel):
    source_dir: str


class UpdateMaterialRequest(BaseModel):
    description: Optional[str] = None
    tags: Optional[List[str]] = None


@router.post("/projects/{project_id}/material")
async def add_material(project_id: int, req: AddMaterialRequest):
    """Add a reference item to the material feed."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    conn.execute(
        """INSERT INTO material_feed (project_id, category, name, description,
           file_path, tags, added_at, added_by)
           VALUES (?, ?, ?, ?, ?, ?, ?, 'manual')""",
        (project_id, req.category, req.name, req.description,
         req.file_path, json.dumps(req.tags or []),
         datetime.now(timezone.utc).isoformat()),
    )
    mat_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.commit()
    conn.close()
    return {"material_id": mat_id, "name": req.name, "category": req.category}


@router.post("/projects/{project_id}/material/index")
async def index_material(project_id: int, req: IndexMaterialRequest):
    """Auto-index reference images from a directory tree."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    source = Path(req.source_dir)
    if not source.exists():
        raise HTTPException(400, f"Directory not found: {req.source_dir}")

    from material_feed import index_existing_references
    count = index_existing_references(project_id, source, db_path)
    return {"indexed": count, "source_dir": req.source_dir}


@router.get("/projects/{project_id}/material")
async def list_material(project_id: int, category: Optional[str] = Query(None)):
    """List all material feed items, optionally filtered by category."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    if category:
        rows = conn.execute(
            "SELECT * FROM material_feed WHERE project_id=? AND category=? ORDER BY name",
            (project_id, category),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM material_feed WHERE project_id=? ORDER BY category, name",
            (project_id,),
        ).fetchall()
    conn.close()
    return {"material": [dict(r) for r in rows], "count": len(rows)}


@router.patch("/projects/{project_id}/material/{mat_id}")
async def update_material(project_id: int, mat_id: int, req: UpdateMaterialRequest):
    """Update material description or tags."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    updates = []
    params = []
    if req.description is not None:
        updates.append("description=?")
        params.append(req.description)
    if req.tags is not None:
        updates.append("tags=?")
        params.append(json.dumps(req.tags))

    if updates:
        params.append(mat_id)
        conn.execute(f"UPDATE material_feed SET {', '.join(updates)} WHERE id=?", params)
        conn.commit()
    conn.close()
    return {"updated": True}


@router.delete("/projects/{project_id}/material/{mat_id}")
async def delete_material(project_id: int, mat_id: int):
    """Remove from library."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    conn.execute("DELETE FROM material_feed WHERE id=? AND project_id=?", (mat_id, project_id))
    conn.commit()
    conn.close()
    return {"deleted": True}
