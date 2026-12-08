"""
episodic.py — Stage 2: Divide source material into episodes.
AI-driven episodic division using story analysis and full text.
"""
import json
from pathlib import Path
from datetime import datetime, timezone

import anthropic

from memory import get_conn, build_project_memory
from documents import read_source_file


async def run_episodic_division(project_id: int, db_path: Path,
                                episode_count: int = 6,
                                target_runtime_minutes: int = 30):
    """Divide source material into episodes using Claude."""
    conn = get_conn(db_path)
    project = dict(conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone())

    # Get story analysis for context
    analysis_rows = conn.execute(
        "SELECT section_name, content FROM story_analysis WHERE project_id=?",
        (project_id,),
    ).fetchall()
    analysis = {r["section_name"]: r["content"] for r in analysis_rows}
    conn.close()

    # Build context
    project_memory = build_project_memory(project_id, db_path)
    source_text = read_source_file(Path(project["source_path"]))

    client = anthropic.Anthropic()

    prompt = f"""{project_memory}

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
        resp = client.messages.create(
            model="claude-sonnet-4-20250514",
            max_tokens=4000,
            messages=[{"role": "user", "content": prompt}],
        )
        text = resp.content[0].text.strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        episodes = json.loads(text)
    except Exception as e:
        print(f"[Production Studio] Episodic division failed: {e}")
        return

    # Store episodes
    conn = get_conn(db_path)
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
