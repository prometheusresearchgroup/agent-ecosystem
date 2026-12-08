"""
routers/projects.py — CRUD for writing projects across all face types.
"""
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from db.session import (
    get_master_conn, get_project_db_path, init_project_db,
    PROJECTS_DIR,
)

logger = logging.getLogger("we.routers.projects")

router = APIRouter(prefix="/projects")

# Import from config.py (always present) with fallbacks
try:
    from config import ENTITY_PATHS, VALID_PROJECT_TYPES as _VPT
    VALID_PROJECT_TYPES = set(_VPT)
except ImportError:
    VALID_PROJECT_TYPES = {
        "book_editing",
        "article",
        "research_paper",
        "book_writing",
        "screenplay",
    }
    ENTITY_PATHS = {
        "wiggleworm": {"root": Path("/root/rhetroiluso/Wiggle Worm Media/Wiggle Worm Media")},
        "dengjen": {"root": Path("/root/rhetroiluso/Wiggle Worm Media/DengJen")},
        "lizard_brain": {"root": Path("/root/rhetroiluso/Wiggle Worm Media/Lizard Brain")},
        "basement_productions": {"root": Path("/root/rhetroiluso/Wiggle Worm Media/Basement Productions")},
        "project_prometheus": {"root": Path("/root/rhetroiluso/project_prometheus")},
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── Pydantic Models ──────────────────────────────────────────────────────────

class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    slug: str = Field(..., min_length=1, max_length=80, pattern=r"^[a-z0-9_-]+$")
    entity: str = Field(..., description="Entity key (wiggleworm, dengjen, lizard_brain, basement)")
    project_type: str = Field(..., description="Face type")
    source_path: Optional[str] = Field(None, description="Path to source document (for book_editing)")


class ProjectOut(BaseModel):
    id: int
    name: str
    slug: str
    entity: str
    project_type: str
    status: str
    source_path: Optional[str]
    project_dir: str
    pipeline_stage: str
    created_at: str
    updated_at: str


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("", status_code=201)
def create_project(body: ProjectCreate):
    """Create a new writing project.

    Sets up directory structure and per-project SQLite database.
    """
    # Validate entity
    if body.entity not in ENTITY_PATHS:
        raise HTTPException(
            400,
            f"Unknown entity '{body.entity}'. Valid: {', '.join(sorted(ENTITY_PATHS))}",
        )

    # Validate project type
    if body.project_type not in VALID_PROJECT_TYPES:
        raise HTTPException(
            400,
            f"Unknown project_type '{body.project_type}'. "
            f"Valid: {', '.join(sorted(VALID_PROJECT_TYPES))}",
        )

    # Check slug uniqueness
    conn = get_master_conn()
    existing = conn.execute(
        "SELECT id FROM projects WHERE slug = ?", (body.slug,)
    ).fetchone()
    if existing:
        conn.close()
        raise HTTPException(409, f"Project with slug '{body.slug}' already exists")

    # Create project directory structure
    project_dir = PROJECTS_DIR / body.slug
    try:
        project_dir.mkdir(parents=True, exist_ok=True)
        (project_dir / "original").mkdir(exist_ok=True)
        (project_dir / "working").mkdir(exist_ok=True)
        (project_dir / "exports").mkdir(exist_ok=True)

        # Screenplay face gets additional material_feed subdirs
        if body.project_type == "screenplay":
            mf = project_dir / "material_feed"
            mf.mkdir(exist_ok=True)
            (mf / "characters").mkdir(exist_ok=True)
            (mf / "backgrounds").mkdir(exist_ok=True)
            (mf / "styles").mkdir(exist_ok=True)

        logger.info("Created project directory: %s", project_dir)
    except OSError as e:
        conn.close()
        raise HTTPException(500, f"Failed to create project directory: {e}")

    # Initialize per-project database
    db_path = get_project_db_path(body.slug)
    init_project_db(body.slug)

    # Insert into master registry
    now = _now()
    try:
        conn.execute(
            """INSERT INTO projects
               (name, slug, entity, project_type, status, source_path,
                project_dir, db_path, pipeline_stage, metadata_json,
                created_at, updated_at)
               VALUES (?, ?, ?, ?, 'active', ?, ?, ?, 'created', '{}', ?, ?)""",
            (
                body.name,
                body.slug,
                body.entity,
                body.project_type,
                body.source_path,
                str(project_dir),
                str(db_path),
                now,
                now,
            ),
        )
        conn.commit()
        project_id = conn.execute(
            "SELECT id FROM projects WHERE slug = ?", (body.slug,)
        ).fetchone()["id"]
    except Exception as e:
        conn.close()
        logger.error("Failed to insert project: %s", e)
        raise HTTPException(500, f"Database error: {e}")

    conn.close()

    logger.info(
        "Created project: name=%s slug=%s entity=%s type=%s",
        body.name, body.slug, body.entity, body.project_type,
    )

    return {
        "id": project_id,
        "name": body.name,
        "slug": body.slug,
        "entity": body.entity,
        "project_type": body.project_type,
        "status": "active",
        "source_path": body.source_path,
        "project_dir": str(project_dir),
        "db_path": str(db_path),
        "pipeline_stage": "created",
        "created_at": now,
        "updated_at": now,
    }


@router.get("")
def list_projects(
    entity: Optional[str] = Query(None, description="Filter by entity"),
    project_type: Optional[str] = Query(None, description="Filter by project type"),
    status: Optional[str] = Query(None, description="Filter by status"),
    limit: int = Query(50, le=200),
    offset: int = Query(0, ge=0),
):
    """List all projects with optional filters."""
    conn = get_master_conn()

    conditions = []
    params = []

    if entity:
        conditions.append("entity = ?")
        params.append(entity)
    if project_type:
        conditions.append("project_type = ?")
        params.append(project_type)
    if status:
        conditions.append("status = ?")
        params.append(status)

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    # Total count
    total = conn.execute(
        f"SELECT COUNT(*) FROM projects {where}", params
    ).fetchone()[0]

    # Fetch rows
    rows = conn.execute(
        f"SELECT * FROM projects {where} ORDER BY updated_at DESC LIMIT ? OFFSET ?",
        params + [limit, offset],
    ).fetchall()

    conn.close()

    return {
        "total": total,
        "projects": [dict(r) for r in rows],
    }


@router.get("/{project_id}")
def get_project(project_id: int):
    """Get project detail with pipeline status."""
    conn = get_master_conn()
    row = conn.execute(
        "SELECT * FROM projects WHERE id = ?", (project_id,)
    ).fetchone()
    conn.close()

    if not row:
        raise HTTPException(404, f"Project {project_id} not found")

    project = dict(row)

    # Enrich with pipeline status from the project's own database
    try:
        from db.session import get_project_conn
        pconn = get_project_conn(project["slug"])

        # Count sections, proposals, exports
        section_count = pconn.execute(
            "SELECT COUNT(*) FROM sections"
        ).fetchone()[0]
        proposal_count = pconn.execute(
            "SELECT COUNT(*) FROM edit_proposals"
        ).fetchone()[0]
        export_count = pconn.execute(
            "SELECT COUNT(*) FROM exports"
        ).fetchone()[0]
        outline_count = pconn.execute(
            "SELECT COUNT(*) FROM outlines"
        ).fetchone()[0]

        project["pipeline"] = {
            "stage": project.get("pipeline_stage", "created"),
            "outlines": outline_count,
            "sections": section_count,
            "edit_proposals": proposal_count,
            "exports": export_count,
        }
        pconn.close()
    except Exception as e:
        project["pipeline"] = {
            "stage": project.get("pipeline_stage", "created"),
            "error": str(e),
        }

    return project


@router.delete("/{project_id}")
def archive_project(project_id: int):
    """Archive a project (set status=archived, don't delete files)."""
    conn = get_master_conn()
    row = conn.execute(
        "SELECT * FROM projects WHERE id = ?", (project_id,)
    ).fetchone()

    if not row:
        conn.close()
        raise HTTPException(404, f"Project {project_id} not found")

    if row["status"] == "archived":
        conn.close()
        raise HTTPException(400, "Project is already archived")

    now = _now()
    conn.execute(
        "UPDATE projects SET status = 'archived', archived_at = ?, updated_at = ? WHERE id = ?",
        (now, now, project_id),
    )
    conn.commit()
    conn.close()

    logger.info("Archived project %d (%s)", project_id, row["slug"])

    return {
        "id": project_id,
        "slug": row["slug"],
        "status": "archived",
        "archived_at": now,
    }
