"""
routers/pipeline.py — Pipeline orchestration and status.
"""
from pathlib import Path
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, HTTPException

from memory import get_conn
from routers.projects import _find_project, PROJECTS_DIR

router = APIRouter(tags=["pipeline"])


@router.get("/projects/{project_id}/pipeline/status")
async def pipeline_status(project_id: int):
    """Stage completion status + approval states."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)

    # Count per stage
    analysis = conn.execute(
        "SELECT COUNT(*) as cnt FROM story_analysis WHERE project_id=?", (project_id,)
    ).fetchone()["cnt"]
    voice = conn.execute(
        "SELECT COUNT(*) as cnt FROM creative_voice WHERE project_id=?", (project_id,)
    ).fetchone()["cnt"]
    episodes = conn.execute(
        "SELECT COUNT(*) as cnt FROM episodes WHERE project_id=?", (project_id,)
    ).fetchone()["cnt"]
    screenplays = conn.execute(
        "SELECT COUNT(*) as cnt FROM screenplays sp JOIN episodes e ON sp.episode_id=e.id "
        "WHERE e.project_id=?", (project_id,)
    ).fetchone()["cnt"]
    scenes = conn.execute(
        "SELECT COUNT(*) as cnt FROM scenes sc JOIN screenplays sp ON sc.screenplay_id=sp.id "
        "JOIN episodes e ON sp.episode_id=e.id WHERE e.project_id=?", (project_id,)
    ).fetchone()["cnt"]
    shots = conn.execute(
        "SELECT COUNT(*) as cnt FROM shots sh JOIN scenes sc ON sh.scene_id=sc.id "
        "JOIN screenplays sp ON sc.screenplay_id=sp.id "
        "JOIN episodes e ON sp.episode_id=e.id WHERE e.project_id=?", (project_id,)
    ).fetchone()["cnt"]
    storyboards = conn.execute(
        "SELECT COUNT(*) as cnt FROM storyboard sb JOIN episodes e ON sb.episode_id=e.id "
        "WHERE e.project_id=?", (project_id,)
    ).fetchone()["cnt"]
    prompts = conn.execute(
        "SELECT COUNT(*) as cnt FROM video_prompts vp JOIN shots sh ON vp.shot_id=sh.id "
        "JOIN scenes sc ON sh.scene_id=sc.id JOIN screenplays sp ON sc.screenplay_id=sp.id "
        "JOIN episodes e ON sp.episode_id=e.id WHERE e.project_id=?", (project_id,)
    ).fetchone()["cnt"]

    conn.close()

    return {
        "project_id": project_id,
        "pipeline_stage": project["pipeline_stage"],
        "status": project["status"],
        "stages": {
            "ingestion": {"analysis_sections": analysis, "has_voice": voice > 0},
            "episodic": {"episode_count": episodes},
            "screenplay": {"screenplay_count": screenplays, "scene_count": scenes},
            "shotplan": {"shot_count": shots},
            "storyboard": {"storyboard_count": storyboards},
            "videoprompts": {"prompt_count": prompts},
        },
    }


@router.get("/projects/{project_id}/pipeline/runs")
async def pipeline_runs(project_id: int):
    """Historical run log."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    rows = conn.execute(
        "SELECT * FROM pipeline_runs WHERE project_id=? ORDER BY id DESC LIMIT 50",
        (project_id,),
    ).fetchall()
    conn.close()
    return {"runs": [dict(r) for r in rows], "count": len(rows)}


@router.post("/projects/{project_id}/pipeline/run_full")
async def run_full_pipeline(project_id: int, background_tasks: BackgroundTasks):
    """Run all stages in sequence (background task)."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    background_tasks.add_task(_run_full_pipeline_bg, project_id, db_path)
    return {"status": "started", "project_id": project_id,
            "message": "Full pipeline running in background. Check /pipeline/status for progress."}


async def _run_full_pipeline_bg(project_id: int, db_path: Path):
    """Run all pipeline stages sequentially."""
    from datetime import datetime, timezone

    conn = get_conn(db_path)
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO pipeline_runs (project_id, stage, started_at, status) VALUES (?, 'full', ?, 'running')",
        (project_id, now),
    )
    run_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.commit()
    conn.close()

    try:
        # Stage 1: Ingestion (if not already done)
        conn = get_conn(db_path)
        project = dict(conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone())
        conn.close()

        if project["pipeline_stage"] == "created":
            from ingestion import run_ingestion
            await run_ingestion(project_id, db_path)

        # Stage 2: Episodic (auto-generate 6 episodes if none exist)
        conn = get_conn(db_path)
        ep_count = conn.execute(
            "SELECT COUNT(*) as cnt FROM episodes WHERE project_id=?", (project_id,)
        ).fetchone()["cnt"]
        conn.close()

        if ep_count == 0:
            from episodic import run_episodic_division
            await run_episodic_division(project_id, db_path, 6, 30)

        # Stage 3: Screenplay for each episode
        conn = get_conn(db_path)
        eps = conn.execute(
            "SELECT id FROM episodes WHERE project_id=? ORDER BY episode_number", (project_id,)
        ).fetchall()
        conn.close()

        for ep in eps:
            from screenplay import run_screenplay_generation
            await run_screenplay_generation(project_id, ep["id"], db_path)

        # Stage 4: Shot planning for each screenplay
        conn = get_conn(db_path)
        sps = conn.execute(
            "SELECT sp.id FROM screenplays sp JOIN episodes e ON sp.episode_id=e.id "
            "WHERE e.project_id=?", (project_id,)
        ).fetchall()
        conn.close()

        for sp in sps:
            from shotplan import run_shot_planning
            await run_shot_planning(project_id, sp["id"], db_path)

        # Stage 5: Storyboard for each episode
        for ep in eps:
            from storyboard import run_storyboard_generation
            await run_storyboard_generation(project_id, ep["id"], db_path)

        # Stage 6: Video prompts for each episode
        for ep in eps:
            from videoprompts import run_videoprompt_generation
            await run_videoprompt_generation(project_id, ep["id"], db_path)

        # Mark complete
        conn = get_conn(db_path)
        conn.execute(
            "UPDATE pipeline_runs SET status='complete', completed_at=? WHERE id=?",
            (datetime.now(timezone.utc).isoformat(), run_id),
        )
        conn.execute(
            "UPDATE projects SET pipeline_stage='complete' WHERE id=?", (project_id,)
        )
        conn.commit()
        conn.close()

    except Exception as e:
        conn = get_conn(db_path)
        conn.execute(
            "UPDATE pipeline_runs SET status='error', error_msg=?, completed_at=? WHERE id=?",
            (str(e)[:500], datetime.now(timezone.utc).isoformat(), run_id),
        )
        conn.commit()
        conn.close()
        print(f"[Production Studio] Full pipeline failed: {e}")


@router.get("/projects/{project_id}/approvals")
async def list_approvals(project_id: int):
    """List all approval statuses for this project."""
    project, db_path = _find_project(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    conn = get_conn(db_path)
    # Gather approval IDs from screenplays and video prompts
    approvals = []

    sp_rows = conn.execute(
        "SELECT sp.id, sp.approval_id, sp.status, e.episode_number "
        "FROM screenplays sp JOIN episodes e ON sp.episode_id=e.id "
        "WHERE e.project_id=? AND sp.approval_id IS NOT NULL", (project_id,)
    ).fetchall()
    for r in sp_rows:
        approvals.append({
            "type": "screenplay",
            "episode": r["episode_number"],
            "approval_id": r["approval_id"],
            "status": r["status"],
        })

    conn.close()
    return {"approvals": approvals, "count": len(approvals)}
