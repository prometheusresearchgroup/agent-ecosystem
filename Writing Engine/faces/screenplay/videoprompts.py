"""
videoprompts.py — Stage 6: Generate AI video generation prompts from shot plans.
Produces detailed prompts for each shot with character refs, camera instructions,
lighting, and transitions. Provider dispatch is stubbed for future API integration.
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


async def run_videoprompt_generation(project_id: int, episode_id: int, db_path: Path,
                                     provider: str = "generic",
                                     include_style: bool = True,
                                     style_block: str = None,
                                     part_count: int = 4):
    """Generate video prompts for all shots in an episode."""
    conn = _get_conn(db_path)
    project = dict(conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone())
    ep = dict(conn.execute("SELECT * FROM episodes WHERE id=?", (episode_id,)).fetchone())

    # Get all shots
    shots = conn.execute(
        """SELECT sh.*, sc.scene_number, sc.slugline
           FROM shots sh
           JOIN scenes sc ON sh.scene_id = sc.id
           JOIN screenplays sp ON sc.screenplay_id = sp.id
           WHERE sp.episode_id = ?
           ORDER BY sc.scene_number, sh.shot_number""",
        (episode_id,),
    ).fetchall()

    # Get material feed references
    materials = conn.execute(
        "SELECT * FROM material_feed WHERE project_id=?", (project_id,)
    ).fetchall()
    conn.close()

    if not shots:
        print(f"[Production Studio] No shots found for episode {episode_id}")
        return

    # Build reference maps
    char_refs = [dict(m) for m in materials if m["category"] == "character"]
    bg_refs = [dict(m) for m in materials if m["category"] == "background"]
    style_refs = [dict(m) for m in materials if m["category"] == "style"]

    ref_context = _build_ref_context(char_refs, bg_refs, style_refs)

    project_context = f"PROJECT: {project['name']} (entity: {project.get('entity', 'unknown')})"

    # Process shots in parts
    shot_list = [dict(s) for s in shots]
    shots_per_part = max(1, len(shot_list) // part_count)
    now = datetime.now(timezone.utc).isoformat()
    total_prompts = 0

    for part_idx in range(part_count):
        start = part_idx * shots_per_part
        end = start + shots_per_part if part_idx < part_count - 1 else len(shot_list)
        part_shots = shot_list[start:end]
        if not part_shots:
            continue

        shots_desc = "\n\n".join(
            f"Shot {s['scene_number']}.{s['shot_number']}:\n"
            f"  Scene: {s['slugline']}\n"
            f"  Type: {s.get('shot_type', 'MEDIUM')} | Camera: {s.get('camera_movement', 'STATIC')}\n"
            f"  Duration: {s.get('duration_seconds', 15)}s\n"
            f"  Visual: {s['description']}\n"
            f"  Dialogue: {s.get('dialogue_excerpt', '')}\n"
            f"  Transition: {s.get('transition_in', 'HARD_CUT')} -> {s.get('transition_out', 'HARD_CUT')}"
            for s in part_shots
        )

        prompt = f"""{project_context}

REFERENCE MATERIAL:
{ref_context}

Generate detailed AI video generation prompts for each shot below.
Target provider: {provider}

For each shot, output a JSON object with:
1. "scene_shot": "X.Y" (scene.shot number)
2. "full_prompt": detailed visual prompt for the AI video generator (be specific about composition, lighting, movement, style)
3. "camera_instruction": specific camera direction (degrees, seconds, easing)
4. "lighting_notes": lighting setup
5. "style_notes": animation/rendering style notes
6. "character_refs": array of character reference image paths to use
7. "background_refs": array of background reference paths
8. "transition_notes": transition details

{f'OVERALL STYLE: {style_block}' if style_block else ''}

SHOTS (Part {part_idx + 1}/{part_count}):
{shots_desc}

Return a JSON array of prompt objects. No markdown wrapping."""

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
            prompts = json.loads(text)
        except Exception as e:
            print(f"[Production Studio] Video prompt generation failed for part {part_idx+1}: {e}")
            continue

        # Store prompts
        conn = _get_conn(db_path)
        for p in prompts:
            scene_shot = p.get("scene_shot", "1.1").split(".")
            scene_num = int(scene_shot[0]) if len(scene_shot) > 0 else 1
            shot_num = int(scene_shot[1]) if len(scene_shot) > 1 else 1

            # Find matching shot_id
            shot_row = conn.execute(
                """SELECT sh.id FROM shots sh
                   JOIN scenes sc ON sh.scene_id = sc.id
                   WHERE sc.screenplay_id IN (
                       SELECT id FROM screenplays WHERE episode_id = ?
                   ) AND sc.scene_number = ? AND sh.shot_number = ?""",
                (episode_id, scene_num, shot_num),
            ).fetchone()
            if not shot_row:
                continue

            conn.execute(
                """INSERT OR REPLACE INTO video_prompts
                   (shot_id, provider_target, full_prompt, style_notes,
                    character_refs, background_refs, style_refs,
                    camera_instruction, lighting_notes, transition_notes,
                    duration_seconds, generation_status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,  'pending')""",
                (shot_row["id"], provider,
                 p.get("full_prompt", ""),
                 p.get("style_notes", ""),
                 json.dumps(p.get("character_refs", [])),
                 json.dumps(p.get("background_refs", [])),
                 json.dumps(p.get("style_refs", [])),
                 p.get("camera_instruction", ""),
                 p.get("lighting_notes", ""),
                 p.get("transition_notes", ""),
                 part_shots[0].get("duration_seconds", 15) if part_shots else 15),
            )
            total_prompts += 1

        conn.commit()
        conn.close()

    # Update pipeline stage
    conn = _get_conn(db_path)
    conn.execute(
        "UPDATE projects SET pipeline_stage='prompts' WHERE id=? "
        "AND pipeline_stage IN ('ingested','episodic','screenplay','shotplan','storyboard')",
        (project_id,),
    )
    conn.execute(
        "INSERT INTO pipeline_runs (project_id, stage, started_at, completed_at, status, model_used) "
        "VALUES (?, 'videoprompts', ?, ?, 'complete', 'claude-sonnet-4-20250514')",
        (project_id, now, datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
    conn.close()

    print(f"[Production Studio] Video prompts generated: {total_prompts} prompts for ep {ep['episode_number']}")


def _build_ref_context(char_refs: list, bg_refs: list, style_refs: list) -> str:
    """Build reference material context string for prompt injection."""
    lines = []
    if char_refs:
        lines.append("CHARACTER REFERENCES:")
        for c in char_refs:
            lines.append(f"  - {c['name']}: {c.get('file_path', 'N/A')} — {c.get('description', '')}")
    if bg_refs:
        lines.append("BACKGROUND REFERENCES:")
        for b in bg_refs:
            lines.append(f"  - {b['name']}: {b.get('file_path', 'N/A')} — {b.get('description', '')}")
    if style_refs:
        lines.append("STYLE REFERENCES:")
        for s in style_refs:
            lines.append(f"  - {s['name']}: {s.get('file_path', 'N/A')} — {s.get('description', '')}")
    return "\n".join(lines) if lines else "(no reference material indexed yet)"
