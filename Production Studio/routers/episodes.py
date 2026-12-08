"""
routers/episodes.py — Episode division, import, and management.
"""
import json
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional, List

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel

from memory import get_conn
from routers.projects import _find_project, PROJECTS_DIR

router = APIRouter(tags=["episodes"])


class GenerateEpisodesRequest(BaseModel):
    episode_count: int = 6
    target_runtime_minutes: int = 30
    episode_naming_style: str = "sequential"


class ImportEpisodeItem(BaseModel):
    number: int
    title: str
    source_file: Optional[str] = None
    logline: Optional[str] = None


class ImportEpisodesRequest(BaseModel):
    episodes: List[ImportEpisodeItem]


class UpdateEpisodeRequest(BaseModel):
    title: Optional[str] = None
    logline: Optional[str] = None
    target_runtime: Optional[int] = None


@router.post("/projects/{project_id}/episodes/generate")
async def generate_episodes(project_id: int, req: GenerateEpisodesRequest,
                            background_tasks: BackgroundTasks):
    """Run AI-driven episodic division."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    if project["status"] != "ready":
        raise HTTPException(400, "Project must be ingested first (status != ready)")

    background_tasks.add_task(_generate_episodes_bg, project_id, db_path, req)
    return {"status": "generating", "project_id": project_id, "requested_count": req.episode_count}


async def _generate_episodes_bg(project_id: int, db_path: Path, req: GenerateEpisodesRequest):
    """Background episodic division via Claude."""
    try:
        from episodic import run_episodic_division
        await run_episodic_division(project_id, db_path, req.episode_count,
                                    req.target_runtime_minutes)
    except Exception as e:
        print(f"[Production Studio] Episode generation failed: {e}")


@router.post("/projects/{project_id}/episodes/import")
async def import_episodes(project_id: int, req: ImportEpisodesRequest):
    """Import existing episode breakdown (e.g., Lizard Brain already has 6 episodes)."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    now = datetime.now(timezone.utc).isoformat()
    imported = []

    for ep in req.episodes:
        # Read episode text if source_file provided
        raw_text = ""
        if ep.source_file:
            source = Path(ep.source_file)
            if source.exists():
                from documents import read_source_file
                raw_text = read_source_file(source)

        word_count = len(raw_text.split()) if raw_text else 0

        conn.execute(
            """INSERT INTO episodes (project_id, episode_number, title, logline,
               word_count, source_file, status)
               VALUES (?, ?, ?, ?, ?, ?, 'imported')""",
            (project_id, ep.number, ep.title, ep.logline, word_count, ep.source_file),
        )
        ep_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        if raw_text:
            conn.execute(
                "INSERT INTO episode_text (episode_id, raw_text, generated_at) VALUES (?, ?, ?)",
                (ep_id, raw_text, now),
            )

        imported.append({"episode_id": ep_id, "number": ep.number, "title": ep.title})

    conn.execute(
        "UPDATE projects SET pipeline_stage='episodic' WHERE id=?", (project_id,)
    )
    conn.commit()
    conn.close()

    return {"imported": imported, "count": len(imported)}


@router.get("/projects/{project_id}/episodes")
async def list_episodes(project_id: int):
    """List all episodes for a project."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    rows = conn.execute(
        "SELECT id, episode_number, title, logline, word_count, status, source_file "
        "FROM episodes WHERE project_id=? ORDER BY episode_number", (project_id,)
    ).fetchall()
    conn.close()

    return {"episodes": [dict(r) for r in rows], "count": len(rows)}


@router.get("/projects/{project_id}/episodes/{ep_id}")
async def get_episode(project_id: int, ep_id: int):
    """Episode detail with text."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    ep = conn.execute(
        "SELECT * FROM episodes WHERE id=? AND project_id=?", (ep_id, project_id)
    ).fetchone()
    if not ep:
        conn.close()
        raise HTTPException(404, "Episode not found")

    text_row = conn.execute(
        "SELECT raw_text, voice_score, version FROM episode_text WHERE episode_id=?", (ep_id,)
    ).fetchone()
    conn.close()

    result = dict(ep)
    if text_row:
        result["text"] = dict(text_row)
    return result


@router.patch("/projects/{project_id}/episodes/{ep_id}")
async def update_episode(project_id: int, ep_id: int, req: UpdateEpisodeRequest):
    """Update episode metadata."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    updates = []
    params = []
    if req.title is not None:
        updates.append("title=?")
        params.append(req.title)
    if req.logline is not None:
        updates.append("logline=?")
        params.append(req.logline)
    if req.target_runtime is not None:
        updates.append("target_runtime=?")
        params.append(req.target_runtime)

    if updates:
        params.extend([ep_id, project_id])
        conn.execute(
            f"UPDATE episodes SET {', '.join(updates)} WHERE id=? AND project_id=?",
            params,
        )
        conn.commit()
    conn.close()
    return {"updated": True}


@router.post("/projects/{project_id}/episodes/{ep_id}/approve")
async def approve_episode(project_id: int, ep_id: int):
    """Approve episode breakdown."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    conn.execute(
        "UPDATE episodes SET status='approved', approved_at=?, approved_by='jonathan' WHERE id=? AND project_id=?",
        (datetime.now(timezone.utc).isoformat(), ep_id, project_id),
    )
    conn.commit()
    conn.close()
    return {"approved": True, "episode_id": ep_id}
