"""
episodic.py — Stage 2: Divide source material into episodes.
AI-driven episodic division using story analysis and full text.
"""
import json
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

from ai_router import route
from core.documents import read_docx_text


def _get_conn(db_path):
    """Get a SQLite connection with Row factory."""
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def _read_source_file(path: Path) -> str:
    """Read .docx, .txt, or .md and return plain text."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Source file not found: {path}")
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return read_docx_text(path)
    return path.read_text(encoding="utf-8", errors="replace")


async def run_episodic_division(project_id: int, db_path: Path,
                                episode_count: int = 6,
                                target_runtime_minutes: int = 30):
    """Divide source material into episodes using Claude."""
    conn = _get_conn(db_path)
    project = dict(conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone())

    # Get story analysis for context
    analysis_rows = conn.execute(
        "SELECT section_name, content FROM story_analysis WHERE project_id=?",
        (project_id,),
    ).fetchall()
    analysis = {r["section_name"]: r["content"] for r in analysis_rows}
    conn.close()

    # Build context
    project_context = f"PROJECT: {project['name']} (entity: {project.get('entity', 'unknown')})"
    source_text = _read_source_file(Path(project["source_path"]))

    prompt = f"""{project_context}

STORY ANALYSIS:
{json.dumps(analysis, indent=2)[:10_000]}

FULL SOURCE TEXT:
{source_text[:80_000]}

Divide this material into exactly {episode_count} episodes, each targeting ~{target_runtime_minutes} minutes of runtime.

For each episode, provide:
1. "number": episode number (1-{episode_count})
2. "title": a compelling episode title
3. "logline": one-sentence summary
4. "act_structure": {{"act1": "setup description", "act2": "confrontation description", "act3": "resolution description"}}
5. "target_runtime": {target_runtime_minutes}

Return a JSON array of episode objects. No markdown wrapping."""

    try:
        result = route(
            task_type="draft",
            messages=[{"role": "user", "content": prompt}],
            entity=project.get("entity", "basement_productions"),
            max_tokens=4000,
        )
        text = result["content"].strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        episodes = json.loads(text)
    except Exception as e:
        print(f"[Production Studio] Episodic division failed: {e}")
        return

    # Store episodes
    conn = _get_conn(db_path)
    now = datetime.now(timezone.utc).isoformat()

    for ep in episodes:
        conn.execute(
            """INSERT INTO episodes (project_id, episode_number, title, logline,
               act_structure, target_runtime, status)
               VALUES (?, ?, ?, ?, ?, ?, 'draft')""",
            (project_id, ep["number"], ep["title"], ep["logline"],
             json.dumps(ep.get("act_structure", {})),
             ep.get("target_runtime", target_runtime_minutes)),
        )

    conn.execute(
        "UPDATE projects SET pipeline_stage='episodic' WHERE id=?", (project_id,)
    )

    # Log pipeline run
    conn.execute(
        "INSERT INTO pipeline_runs (project_id, stage, started_at, completed_at, status, model_used) "
        "VALUES (?, 'episodic', ?, ?, 'complete', 'claude-sonnet-4-20250514')",
        (project_id, now, datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
    conn.close()

    # Submit to Approval Hub
    from approval_bridge import propose
    summary = "\n".join(
        f"Ep {ep['number']}: {ep['title']} — {ep['logline']}" for ep in episodes
    )
    propose(
        entity=project["entity"],
        stage="episodic",
        artifact_type="file",
        content=f"Episode Breakdown ({episode_count} episodes):\n\n{summary}",
    )

    print(f"[Production Studio] Episodic division complete: {len(episodes)} episodes")
