"""
routers/screenplays.py — Screenplay generation and management.
"""
from pathlib import Path
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel

from memory import get_conn
from routers.projects import _find_project, PROJECTS_DIR

router = APIRouter(tags=["screenplays"])


@router.post("/projects/{project_id}/episodes/{ep_id}/screenplay")
async def generate_screenplay(project_id: int, ep_id: int, background_tasks: BackgroundTasks):
    """Generate screenplay for an episode."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    ep = conn.execute(
        "SELECT * FROM episodes WHERE id=? AND project_id=?", (ep_id, project_id)
    ).fetchone()
    conn.close()
    if not ep:
        raise HTTPException(404, "Episode not found")

    background_tasks.add_task(_generate_screenplay_bg, project_id, ep_id, db_path)
    return {"status": "generating", "episode_id": ep_id}


async def _generate_screenplay_bg(project_id: int, ep_id: int, db_path: Path):
    """Background screenplay generation."""
    try:
        from screenplay import run_screenplay_generation
        await run_screenplay_generation(project_id, ep_id, db_path)
    except Exception as e:
        print(f"[Production Studio] Screenplay generation failed for ep {ep_id}: {e}")


@router.get("/projects/{project_id}/episodes/{ep_id}/screenplay")
async def get_screenplay(project_id: int, ep_id: int):
    """Get screenplay text."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    row = conn.execute(
        "SELECT sp.* FROM screenplays sp JOIN episodes e ON sp.episode_id=e.id "
        "WHERE sp.episode_id=? AND e.project_id=?", (ep_id, project_id)
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(404, "Screenplay not yet generated for this episode")
    return dict(row)


@router.post("/projects/{project_id}/episodes/{ep_id}/screenplay/approve")
async def approve_screenplay(project_id: int, ep_id: int):
    """Submit screenplay to Approval Hub."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    sp = conn.execute(
        "SELECT sp.* FROM screenplays sp JOIN episodes e ON sp.episode_id=e.id "
        "WHERE sp.episode_id=? AND e.project_id=?", (ep_id, project_id)
    ).fetchone()
    if not sp:
        conn.close()
        raise HTTPException(404, "Screenplay not found")

    from approval_bridge import propose
    proposal_id = propose(
        entity=project["entity"],
        stage="screenplay",
        artifact_type="file",
        content=sp["formatted_text"][:50_000],
    )

    if proposal_id:
        conn.execute(
            "UPDATE screenplays SET approval_id=? WHERE id=?", (proposal_id, sp["id"])
        )
        conn.commit()
    conn.close()

    return {"submitted": True, "proposal_id": proposal_id}


@router.get("/projects/{project_id}/episodes/{ep_id}/screenplay/export")
async def export_screenplay_endpoint(project_id: int, ep_id: int):
    """Export formatted screenplay to disk."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    from documents import export_screenplay
    exports_dir = PROJECTS_DIR / project["slug"] / "exports"
    out_path = export_screenplay(project_id, ep_id, db_path, exports_dir)
    if not out_path:
        raise HTTPException(404, "Screenplay not found")
    return {"exported": True, "path": str(out_path)}
