"""
shotplan.py — Stage 4: Break screenplay scenes into individual shots.
Each shot is 5-30 seconds, designed for AI video generation.
"""
import json
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

from ai_router import route


def _get_conn(db_path):
    """Get a SQLite connection with Row factory."""
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


async def run_shot_planning(project_id: int, screenplay_id: int, db_path: Path,
                            min_duration: int = 5, max_duration: int = 30):
    """Generate shot plan for all scenes in a screenplay."""
    conn = _get_conn(db_path)
    project = dict(conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone())
    scenes = conn.execute(
        "SELECT * FROM scenes WHERE screenplay_id=? ORDER BY scene_number",
        (screenplay_id,),
    ).fetchall()
    sp = dict(conn.execute("SELECT * FROM screenplays WHERE id=?", (screenplay_id,)).fetchone())
    conn.close()

    if not scenes:
        print(f"[Production Studio] No scenes found for screenplay {screenplay_id}")
        return

    project_context = f"PROJECT: {project['name']} (entity: {project.get('entity', 'unknown')})"

    total_shots = 0
    now = datetime.now(timezone.utc).isoformat()

    # Process scenes in batches of 3-5
    scene_list = [dict(s) for s in scenes]
    batch_size = 4

    for batch_start in range(0, len(scene_list), batch_size):
        batch = scene_list[batch_start:batch_start + batch_size]

        scenes_desc = "\n\n".join(
            f"SCENE {s['scene_number']}: {s['slugline']}\n"
            f"Characters: {s.get('characters', '[]')}\n"
            f"Action: {s.get('action_lines', '')[:800]}"
            for s in batch
        )

        prompt = f"""{project_context}

Break each scene below into individual shots of {min_duration}-{max_duration} seconds each, suitable for AI video generation.

For each shot, provide:
1. "scene_number": which scene this shot belongs to
2. "shot_number": sequential within the scene
3. "duration_seconds": {min_duration}-{max_duration}
4. "shot_type": one of WIDE, MEDIUM, CLOSE_UP, CUTAWAY, INSERT
5. "camera_movement": one of STATIC, PUSH_IN, ZOOM_OUT, ORBIT, PAN, TILT, DOLLY
6. "description": detailed visual description of the shot
7. "dialogue_excerpt": any character dialogue during this shot (empty string if none)
8. "transition_in": HARD_CUT, CROSS_DISSOLVE, GLITCH_FADE, MATCH_CUT
9. "transition_out": same options

SCENES:
{scenes_desc}

Return a JSON array of shot objects. No markdown wrapping."""

        try:
            result = route(
                task_type="draft",
                messages=[{"role": "user", "content": prompt}],
                entity=project.get("entity", "basement_productions"),
                max_tokens=6000,
            )
            text = result["content"].strip()
            if text.startswith("```"):
                text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
            shots = json.loads(text)
        except Exception as e:
            print(f"[Production Studio] Shot planning failed for batch: {e}")
            continue

        # Store shots
        conn = _get_conn(db_path)
        for shot in shots:
            scene_num = shot.get("scene_number", 1)
            # Find scene_id for this scene_number
            scene_row = conn.execute(
                "SELECT id FROM scenes WHERE screenplay_id=? AND scene_number=?",
                (screenplay_id, scene_num),
            ).fetchone()
            if not scene_row:
                continue

            conn.execute(
                """INSERT INTO shots (scene_id, shot_number, duration_seconds, shot_type,
                   camera_movement, description, dialogue_excerpt, transition_in, transition_out)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (scene_row["id"], shot.get("shot_number", 1),
                 shot.get("duration_seconds", 15),
                 shot.get("shot_type", "MEDIUM"),
                 shot.get("camera_movement", "STATIC"),
                 shot.get("description", ""),
                 shot.get("dialogue_excerpt", ""),
                 shot.get("transition_in", "HARD_CUT"),
                 shot.get("transition_out", "HARD_CUT")),
            )
            total_shots += 1

        conn.commit()
        conn.close()

    # Update pipeline stage
    conn = _get_conn(db_path)
    conn.execute(
        "UPDATE projects SET pipeline_stage='shotplan' WHERE id=? AND pipeline_stage IN ('ingested','episodic','screenplay')",
        (project_id,),
    )
    conn.execute(
        "INSERT INTO pipeline_runs (project_id, stage, started_at, completed_at, status, model_used) "
        "VALUES (?, 'shotplan', ?, ?, 'complete', 'claude-sonnet-4-20250514')",
        (project_id, now, datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
    conn.close()

    print(f"[Production Studio] Shot planning complete: {total_shots} shots across {len(scene_list)} scenes")
