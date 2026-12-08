"""
routers/storyboards.py — Storyboard generation and management.
"""
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, HTTPException

from memory import get_conn
from routers.projects import _find_project, PROJECTS_DIR

router = APIRouter(tags=["storyboards"])


@router.post("/projects/{project_id}/episodes/{ep_id}/storyboard")
async def generate_storyboard(project_id: int, ep_id: int, background_tasks: BackgroundTasks):
    """Generate storyboard document for an episode."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    background_tasks.add_task(_generate_storyboard_bg, project_id, ep_id, db_path)
    return {"status": "generating", "episode_id": ep_id}


async def _generate_storyboard_bg(project_id: int, ep_id: int, db_path: Path):
    try:
        from storyboard import run_storyboard_generation
        await run_storyboard_generation(project_id, ep_id, db_path)
    except Exception as e:
        print(f"[Production Studio] Storyboard generation failed for ep {ep_id}: {e}")


@router.get("/projects/{project_id}/episodes/{ep_id}/storyboard")
async def get_storyboard(project_id: int, ep_id: int):
    """Get storyboard document."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    row = conn.execute(
        "SELECT sb.* FROM storyboard sb JOIN episodes e ON sb.episode_id=e.id "
        "WHERE sb.episode_id=? AND e.project_id=?", (ep_id, project_id)
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(404, "Storyboard not yet generated")
    return dict(row)


@router.post("/projects/{project_id}/episodes/{ep_id}/storyboard/approve")
async def approve_storyboard(project_id: int, ep_id: int):
    """Submit storyboard to Approval Hub."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    sb = conn.execute(
        "SELECT sb.* FROM storyboard sb JOIN episodes e ON sb.episode_id=e.id "
        "WHERE sb.episode_id=? AND e.project_id=?", (ep_id, project_id)
    ).fetchone()
    if not sb:
        conn.close()
        raise HTTPException(404, "Storyboard not found")

    from approval_bridge import propose
    proposal_id = propose(
        entity=project["entity"],
        stage="storyboard",
        artifact_type="file",
        content=sb["document_text"][:50_000],
    )
    conn.close()
    return {"submitted": True, "proposal_id": proposal_id}


@router.get("/projects/{project_id}/episodes/{ep_id}/storyboard/export")
async def export_storyboard_endpoint(project_id: int, ep_id: int):
    """Export storyboard to disk."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    from documents import export_storyboard
    exports_dir = PROJECTS_DIR / project["slug"] / "exports"
    out_path = export_storyboard(project_id, ep_id, db_path, exports_dir)
    if not out_path:
        raise HTTPException(404, "Storyboard not found")
    return {"exported": True, "path": str(out_path)}
