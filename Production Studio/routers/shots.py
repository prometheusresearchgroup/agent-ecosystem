"""
routers/shots.py — Shot planning and management.
"""
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel

from memory import get_conn
from routers.projects import _find_project

router = APIRouter(tags=["shots"])


class GenerateShotsRequest(BaseModel):
    min_duration: int = 5
    max_duration: int = 30
    provider_target: str = "generic"


class UpdateShotRequest(BaseModel):
    description: Optional[str] = None
    shot_type: Optional[str] = None
    camera_movement: Optional[str] = None
    duration_seconds: Optional[int] = None
    dialogue_excerpt: Optional[str] = None
    transition_in: Optional[str] = None
    transition_out: Optional[str] = None


@router.post("/projects/{project_id}/screenplays/{sp_id}/shots")
async def generate_shots(project_id: int, sp_id: int, req: GenerateShotsRequest,
                         background_tasks: BackgroundTasks):
    """Generate shot plan for a screenplay."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    sp = conn.execute("SELECT * FROM screenplays WHERE id=?", (sp_id,)).fetchone()
    conn.close()
    if not sp:
        raise HTTPException(404, "Screenplay not found")

    background_tasks.add_task(_generate_shots_bg, project_id, sp_id, db_path,
                              req.min_duration, req.max_duration)
    return {"status": "generating", "screenplay_id": sp_id}


async def _generate_shots_bg(project_id: int, sp_id: int, db_path: Path,
                              min_dur: int, max_dur: int):
    try:
        from shotplan import run_shot_planning
        await run_shot_planning(project_id, sp_id, db_path, min_dur, max_dur)
    except Exception as e:
        print(f"[Production Studio] Shot planning failed for screenplay {sp_id}: {e}")


@router.get("/projects/{project_id}/screenplays/{sp_id}/shots")
async def list_shots(project_id: int, sp_id: int):
    """List all shots for a screenplay."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    rows = conn.execute(
        """SELECT sh.*, sc.scene_number, sc.slugline
           FROM shots sh JOIN scenes sc ON sh.scene_id = sc.id
           WHERE sc.screenplay_id = ?
           ORDER BY sc.scene_number, sh.shot_number""",
        (sp_id,),
    ).fetchall()
    conn.close()

    return {"shots": [dict(r) for r in rows], "count": len(rows)}


@router.patch("/projects/{project_id}/screenplays/{sp_id}/shots/{shot_id}")
async def update_shot(project_id: int, sp_id: int, shot_id: int, req: UpdateShotRequest):
    """Edit a shot."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    updates = []
    params = []
    for field in ["description", "shot_type", "camera_movement", "duration_seconds",
                  "dialogue_excerpt", "transition_in", "transition_out"]:
        val = getattr(req, field)
        if val is not None:
            updates.append(f"{field}=?")
            params.append(val)

    if updates:
        params.append(shot_id)
        conn.execute(f"UPDATE shots SET {', '.join(updates)} WHERE id=?", params)
        conn.commit()
    conn.close()
    return {"updated": True, "shot_id": shot_id}


@router.delete("/projects/{project_id}/screenplays/{sp_id}/shots/{shot_id}")
async def delete_shot(project_id: int, sp_id: int, shot_id: int):
    """Remove a shot."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    conn.execute("DELETE FROM video_prompts WHERE shot_id=?", (shot_id,))
    conn.execute("DELETE FROM shots WHERE id=?", (shot_id,))
    conn.commit()
    conn.close()
    return {"deleted": True, "shot_id": shot_id}
