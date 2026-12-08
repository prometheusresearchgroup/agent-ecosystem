"""
storyboard.py — Stage 5: Generate formatted storyboard documents from shot plans.
Produces a structured markdown document combining all shots for an episode.
"""
import json
import sqlite3
from pathlib import Path
from datetime import datetime, timezone


def _get_conn(db_path):
    """Get a SQLite connection with Row factory."""
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


async def run_storyboard_generation(project_id: int, episode_id: int, db_path: Path):
    """Generate a storyboard document from the shot plan for an episode."""
    conn = _get_conn(db_path)
    project = dict(conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone())
    ep = dict(conn.execute("SELECT * FROM episodes WHERE id=?", (episode_id,)).fetchone())

    # Get all shots through the chain: episode -> screenplay -> scenes -> shots
    rows = conn.execute(
        """SELECT sh.*, sc.scene_number, sc.slugline, sc.location, sc.time_of_day
           FROM shots sh
           JOIN scenes sc ON sh.scene_id = sc.id
           JOIN screenplays sp ON sc.screenplay_id = sp.id
           WHERE sp.episode_id = ?
           ORDER BY sc.scene_number, sh.shot_number""",
        (episode_id,),
    ).fetchall()
    conn.close()

    if not rows:
        print(f"[Production Studio] No shots found for episode {episode_id}")
        return

    # Build storyboard document
    lines = [
        f"# {project['name']} — Episode {ep['episode_number']}: {ep.get('title', 'Untitled')}",
        f"## Storyboard",
        f"",
        f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"Total shots: {len(rows)}",
        f"",
    ]

    current_scene = None
    total_duration = 0

    for r in rows:
        r = dict(r)
        if r["scene_number"] != current_scene:
            current_scene = r["scene_number"]
            lines.append(f"---")
            lines.append(f"")
            lines.append(f"### Scene {current_scene} — {r['slugline']}")
            lines.append(f"")

        duration = r.get("duration_seconds", 15)
        total_duration += duration

        lines.append(
            f"**[Shot {current_scene}.{r['shot_number']}]** — "
            f"{duration}s | {r.get('shot_type', 'MEDIUM')} | "
            f"{r.get('camera_movement', 'STATIC')}"
        )
        lines.append(f"> {r['description']}")

        if r.get("dialogue_excerpt"):
            lines.append(f'> Dialogue: "{r["dialogue_excerpt"]}"')

        trans_in = r.get("transition_in", "HARD_CUT")
        trans_out = r.get("transition_out", "HARD_CUT")
        if trans_in != "HARD_CUT" or trans_out != "HARD_CUT":
            lines.append(f"> Transition: {trans_in} -> {trans_out}")

        lines.append(f"")

    # Summary footer
    minutes = total_duration / 60
    lines.append(f"---")
    lines.append(f"")
    lines.append(f"**Total Duration:** {total_duration}s ({minutes:.1f} min)")
    lines.append(f"**Total Shots:** {len(rows)}")
    lines.append(f"**Scenes:** {current_scene or 0}")

    document_text = "\n".join(lines)

    # Store storyboard
    conn = _get_conn(db_path)
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """INSERT OR REPLACE INTO storyboard
           (episode_id, document_text, shot_count, generated_at)
           VALUES (?, ?, ?, ?)""",
        (episode_id, document_text, len(rows), now),
    )

    conn.execute(
        "UPDATE projects SET pipeline_stage='storyboard' WHERE id=? "
        "AND pipeline_stage IN ('ingested','episodic','screenplay','shotplan')",
        (project_id,),
    )
    conn.execute(
        "INSERT INTO pipeline_runs (project_id, stage, started_at, completed_at, status) "
        "VALUES (?, 'storyboard', ?, ?, 'complete')",
        (project_id, now, now),
    )
    conn.commit()
    conn.close()

    print(f"[Production Studio] Storyboard generated for ep {ep['episode_number']}: "
          f"{len(rows)} shots, {minutes:.1f} min estimated")
