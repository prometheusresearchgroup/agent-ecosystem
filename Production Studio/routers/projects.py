"""
routers/projects.py — Project CRUD and ingestion trigger.
"""
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel

from memory import get_db_path, init_db, get_conn, build_project_memory
from documents import setup_project_copies

router = APIRouter(tags=["projects"])

PROJECTS_DIR = Path(__file__).parent.parent / "projects"


class CreateProjectRequest(BaseModel):
    name: str
    slug: str
    entity: str  # wiggleworm | lizard_brain | dengjen | basement_productions
    content_type: str  # short_story | novel_excerpt | episode_transcript | concept
    source_path: str


class DirectorNotesRequest(BaseModel):
    notes: str


def _find_project(project_id: int):
    """Locate a project across all per-project databases."""
    for p in PROJECTS_DIR.glob("*/memory.db"):
        conn = get_conn(p)
        row = conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        conn.close()
        if row:
            return dict(row), p
    return None, None


@router.post("/projects")
async def create_project(req: CreateProjectRequest, background_tasks: BackgroundTasks):
    """Create a new production project and trigger ingestion."""
    project_dir = PROJECTS_DIR / req.slug
    db_path = get_db_path(req.slug, PROJECTS_DIR.parent)

    if db_path.exists():
        raise HTTPException(409, f"Project '{req.slug}' already exists")

    source = Path(req.source_path)
    if not source.exists():
        raise HTTPException(400, f"Source file not found: {req.source_path}")

    # Initialize database
    init_db(db_path)

    # Setup directory structure
    copies = setup_project_copies(project_dir, source)

    # Create project record
    conn = get_conn(db_path)
    conn.execute(
        """INSERT INTO projects (slug, name, entity, content_type, source_path, status)
           VALUES (?, ?, ?, ?, ?, 'pending')""",
        (req.slug, req.name, req.entity, req.content_type, req.source_path),
    )
    conn.execute(
        """INSERT INTO project_context (project_id, director_notes, updated_at)
           VALUES (1, '', ?)""",
        (datetime.now(timezone.utc).isoformat(),),
    )
    conn.commit()
    project_id = conn.execute("SELECT id FROM projects WHERE slug=?", (req.slug,)).fetchone()["id"]
    conn.close()

    # Auto-trigger ingestion in background
    background_tasks.add_task(_run_ingestion_bg, project_id, db_path)

    return {
        "project_id": project_id,
        "slug": req.slug,
        "status": "pending",
        "copies": copies,
        "message": "Project created. Ingestion started in background.",
    }


async def _run_ingestion_bg(project_id: int, db_path: Path):
    """Background task wrapper for ingestion."""
    try:
        from ingestion import run_ingestion
        await run_ingestion(project_id, db_path)
    except Exception as e:
        conn = get_conn(db_path)
        conn.execute("UPDATE projects SET status='error' WHERE id=?", (project_id,))
        conn.commit()
        conn.close()
        print(f"[Production Studio] Ingestion failed for project {project_id}: {e}")


@router.get("/projects")
async def list_projects():
    """List all production projects."""
    projects = []
    for p in PROJECTS_DIR.glob("*/memory.db"):
        conn = get_conn(p)
        rows = conn.execute("SELECT * FROM projects").fetchall()
        for row in rows:
            projects.append(dict(row))
        conn.close()
    return {"projects": projects, "count": len(projects)}


@router.get("/projects/{project_id}")
async def get_project(project_id: int):
    """Get project detail including pipeline stage."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    return project


@router.get("/projects/{project_id}/dashboard")
async def project_dashboard(project_id: int):
    """Full status: pipeline stage, counts, scores."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)

    ep_count = conn.execute(
        "SELECT COUNT(*) as cnt FROM episodes WHERE project_id=?", (project_id,)
    ).fetchone()["cnt"]
    sp_count = conn.execute(
        "SELECT COUNT(*) as cnt FROM screenplays s JOIN episodes e ON s.episode_id=e.id "
        "WHERE e.project_id=?", (project_id,)
    ).fetchone()["cnt"]
    scene_count = conn.execute(
        "SELECT COUNT(*) as cnt FROM scenes sc JOIN screenplays sp ON sc.screenplay_id=sp.id "
        "JOIN episodes e ON sp.episode_id=e.id WHERE e.project_id=?", (project_id,)
    ).fetchone()["cnt"]
    shot_count = conn.execute(
        "SELECT COUNT(*) as cnt FROM shots sh JOIN scenes sc ON sh.scene_id=sc.id "
        "JOIN screenplays sp ON sc.screenplay_id=sp.id "
        "JOIN episodes e ON sp.episode_id=e.id WHERE e.project_id=?", (project_id,)
    ).fetchone()["cnt"]
    prompt_count = conn.execute(
        "SELECT COUNT(*) as cnt FROM video_prompts vp JOIN shots sh ON vp.shot_id=sh.id "
        "JOIN scenes sc ON sh.scene_id=sc.id JOIN screenplays sp ON sc.screenplay_id=sp.id "
        "JOIN episodes e ON sp.episode_id=e.id WHERE e.project_id=?", (project_id,)
    ).fetchone()["cnt"]
    analysis_count = conn.execute(
        "SELECT COUNT(*) as cnt FROM story_analysis WHERE project_id=?", (project_id,)
    ).fetchone()["cnt"]
    material_count = conn.execute(
        "SELECT COUNT(*) as cnt FROM material_feed WHERE project_id=?", (project_id,)
    ).fetchone()["cnt"]

    conn.close()

    return {
        "project": project,
        "pipeline_stage": project["pipeline_stage"],
        "counts": {
            "analysis_sections": analysis_count,
            "episodes": ep_count,
            "screenplays": sp_count,
            "scenes": scene_count,
            "shots": shot_count,
            "video_prompts": prompt_count,
            "material_feed_items": material_count,
        },
    }


@router.post("/projects/{project_id}/ingest")
async def trigger_ingestion(project_id: int, background_tasks: BackgroundTasks):
    """Manual ingestion trigger."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    background_tasks.add_task(_run_ingestion_bg, project_id, db_path)
    return {"status": "ingestion_started", "project_id": project_id}


@router.get("/projects/{project_id}/ingest/status")
async def ingest_status(project_id: int):
    """Check ingestion progress."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    analysis_count = conn.execute(
        "SELECT COUNT(*) as cnt FROM story_analysis WHERE project_id=?", (project_id,)
    ).fetchone()["cnt"]
    has_voice = conn.execute(
        "SELECT COUNT(*) as cnt FROM creative_voice WHERE project_id=?", (project_id,)
    ).fetchone()["cnt"]
    conn.close()

    return {
        "project_id": project_id,
        "status": project["status"],
        "pipeline_stage": project["pipeline_stage"],
        "analysis_sections": analysis_count,
        "has_voice_profile": has_voice > 0,
        "word_count": project.get("word_count"),
        "token_count": project.get("token_count"),
    }


@router.get("/projects/{project_id}/analysis")
async def get_analysis(project_id: int):
    """All story analysis sections."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    rows = conn.execute(
        "SELECT section_name, content, score, generated_at, model_used "
        "FROM story_analysis WHERE project_id=? ORDER BY id", (project_id,)
    ).fetchall()
    conn.close()

    return {
        "project_id": project_id,
        "sections": [dict(r) for r in rows],
        "count": len(rows),
    }


@router.get("/projects/{project_id}/voice")
async def get_voice(project_id: int):
    """Creative voice profile."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    row = conn.execute(
        "SELECT * FROM creative_voice WHERE project_id=?", (project_id,)
    ).fetchone()
    conn.close()

    if not row:
        raise HTTPException(404, "Voice profile not yet computed. Run ingestion first.")
    return dict(row)


@router.post("/projects/{project_id}/voice/notes")
async def update_director_notes(project_id: int, req: DirectorNotesRequest):
    """Update director's creative notes for this project."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    conn.execute(
        "UPDATE project_context SET director_notes=?, updated_at=? WHERE project_id=?",
        (req.notes, datetime.now(timezone.utc).isoformat(), project_id),
    )
    conn.commit()
    conn.close()
    return {"updated": True, "project_id": project_id}


@router.delete("/projects/{project_id}")
async def archive_project(project_id: int):
    """Archive a project (set status, never delete originals)."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    conn.execute("UPDATE projects SET status='archived' WHERE id=?", (project_id,))
    conn.commit()
    conn.close()
    return {"archived": True, "project_id": project_id}
