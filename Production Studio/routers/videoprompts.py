"""
routers/videoprompts.py — AI video prompt generation and management.
"""
import json
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel

from memory import get_conn
from routers.projects import _find_project, PROJECTS_DIR

router = APIRouter(tags=["videoprompts"])


class GeneratePromptsRequest(BaseModel):
    provider: str = "generic"
    include_style_notes: bool = True
    overall_style_block: Optional[str] = None
    part_count: int = 4


class UpdatePromptRequest(BaseModel):
    full_prompt: Optional[str] = None
    camera_instruction: Optional[str] = None
    lighting_notes: Optional[str] = None
    style_notes: Optional[str] = None
    human_notes: Optional[str] = None


@router.post("/projects/{project_id}/episodes/{ep_id}/videoprompts")
async def generate_videoprompts(project_id: int, ep_id: int, req: GeneratePromptsRequest,
                                background_tasks: BackgroundTasks):
    """Generate all video prompts for an episode."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    background_tasks.add_task(_generate_prompts_bg, project_id, ep_id, db_path,
                              req.provider, req.include_style_notes,
                              req.overall_style_block, req.part_count)
    return {"status": "generating", "episode_id": ep_id}


async def _generate_prompts_bg(project_id: int, ep_id: int, db_path: Path,
                                provider: str, include_style: bool,
                                style_block: str, part_count: int):
    try:
        from videoprompts import run_videoprompt_generation
        await run_videoprompt_generation(project_id, ep_id, db_path, provider,
                                         include_style, style_block, part_count)
    except Exception as e:
        print(f"[Production Studio] Video prompt generation failed for ep {ep_id}: {e}")


@router.get("/projects/{project_id}/episodes/{ep_id}/videoprompts")
async def list_videoprompts(project_id: int, ep_id: int):
    """List all video prompts for an episode."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    rows = conn.execute(
        """SELECT vp.*, sh.shot_number, sh.shot_type, sc.scene_number, sc.slugline
           FROM video_prompts vp
           JOIN shots sh ON vp.shot_id = sh.id
           JOIN scenes sc ON sh.scene_id = sc.id
           JOIN screenplays sp ON sc.screenplay_id = sp.id
           WHERE sp.episode_id = ?
           ORDER BY sc.scene_number, sh.shot_number""",
        (ep_id,),
    ).fetchall()
    conn.close()

    return {"prompts": [dict(r) for r in rows], "count": len(rows)}


@router.get("/projects/{project_id}/episodes/{ep_id}/videoprompts/{prompt_id}")
async def get_videoprompt(project_id: int, ep_id: int, prompt_id: int):
    """Get single video prompt detail."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    row = conn.execute("SELECT * FROM video_prompts WHERE id=?", (prompt_id,)).fetchone()
    conn.close()
    if not row:
        raise HTTPException(404, "Video prompt not found")
    return dict(row)


@router.patch("/projects/{project_id}/episodes/{ep_id}/videoprompts/{prompt_id}")
async def update_videoprompt(project_id: int, ep_id: int, prompt_id: int,
                             req: UpdatePromptRequest):
    """Edit a video prompt."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    updates = []
    params = []
    for field in ["full_prompt", "camera_instruction", "lighting_notes",
                  "style_notes", "human_notes"]:
        val = getattr(req, field)
        if val is not None:
            updates.append(f"{field}=?")
            params.append(val)

    if updates:
        params.append(prompt_id)
        conn.execute(f"UPDATE video_prompts SET {', '.join(updates)} WHERE id=?", params)
        conn.commit()
    conn.close()
    return {"updated": True, "prompt_id": prompt_id}


@router.post("/projects/{project_id}/episodes/{ep_id}/videoprompts/approve")
async def approve_videoprompts(project_id: int, ep_id: int):
    """Submit prompt package to Approval Hub."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    # Build summary of all prompts for approval
    conn = get_conn(db_path)
    rows = conn.execute(
        """SELECT vp.full_prompt, sh.shot_number, sc.scene_number
           FROM video_prompts vp
           JOIN shots sh ON vp.shot_id = sh.id
           JOIN scenes sc ON sh.scene_id = sc.id
           JOIN screenplays sp ON sc.screenplay_id = sp.id
           WHERE sp.episode_id = ?
           ORDER BY sc.scene_number, sh.shot_number""",
        (ep_id,),
    ).fetchall()
    conn.close()

    summary = "\n\n".join(
        f"Scene {r['scene_number']} Shot {r['shot_number']}:\n{r['full_prompt'][:500]}"
        for r in rows
    )

    from approval_bridge import propose
    proposal_id = propose(
        entity=project["entity"],
        stage="video_prompt",
        artifact_type="file",
        content=summary[:50_000],
    )
    return {"submitted": True, "proposal_id": proposal_id, "prompt_count": len(rows)}


@router.get("/projects/{project_id}/episodes/{ep_id}/videoprompts/export")
async def export_videoprompts_endpoint(project_id: int, ep_id: int):
    """Export full prompt guide to disk."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    from documents import export_videoprompts
    exports_dir = PROJECTS_DIR / project["slug"] / "exports"
    out_path = export_videoprompts(project_id, ep_id, db_path, exports_dir)
    if not out_path:
        raise HTTPException(404, "No video prompts found for this episode")
    return {"exported": True, "path": str(out_path)}


@router.post("/projects/{project_id}/episodes/{ep_id}/videoprompts/{prompt_id}/generate")
async def dispatch_to_provider(project_id: int, ep_id: int, prompt_id: int):
    """[PLACEHOLDER] Send prompt to AI video provider. Returns stub response."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    row = conn.execute("SELECT * FROM video_prompts WHERE id=?", (prompt_id,)).fetchone()
    conn.close()
    if not row:
        raise HTTPException(404, "Video prompt not found")

    return {
        "status": "placeholder",
        "message": "AI video provider integration not yet configured. "
                   "Set RUNWAY_API_KEY, KLING_API_KEY, etc. to activate.",
        "provider": row["provider_target"],
        "prompt_stored": True,
        "prompt_id": prompt_id,
    }
