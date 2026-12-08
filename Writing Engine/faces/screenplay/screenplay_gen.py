"""
screenplay.py — Stage 3: Generate formatted screenplays from episode text.
Produces properly formatted screenplays with sluglines, character cues,
parentheticals, action lines, and cutaway markers.
"""
import json
import re
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

from ai_router import route
from core.voice import score_against_profile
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


async def run_screenplay_generation(project_id: int, episode_id: int, db_path: Path):
    """Generate a formatted screenplay for an episode."""
    conn = _get_conn(db_path)
    project = dict(conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone())
    ep = dict(conn.execute("SELECT * FROM episodes WHERE id=?", (episode_id,)).fetchone())
    ep_text = conn.execute(
        "SELECT raw_text FROM episode_text WHERE episode_id=?", (episode_id,)
    ).fetchone()

    # Get voice profile for scoring
    voice = conn.execute(
        "SELECT * FROM creative_voice WHERE project_id=?", (project_id,)
    ).fetchone()
    conn.close()

    source_text = ep_text["raw_text"] if ep_text else ""
    if not source_text:
        # Fall back to reading source file for the episode
        if ep.get("source_file"):
            source_text = _read_source_file(Path(ep["source_file"]))

    project_context = f"PROJECT: {project['name']} (entity: {project.get('entity', 'unknown')})"

    system_prompt = """You are a professional screenplay formatter. Follow these exact formatting rules:

1. Scene sluglines: INT./EXT. LOCATION - SUB-LOCATION - TIME (all caps)
2. Character cues: centered, all-caps character name before dialogue
3. Parentheticals: (action or tone) in parentheses below character name
4. Action lines: concise, present tense, visual descriptions
5. Cutaway markers: (CUTAWAY: description) for visual cutaways
6. Camera suggestions: embedded in action lines for AI video context
7. Transitions: FADE IN, FADE OUT, CUT TO:, DISSOLVE TO: (right-aligned)
8. CONT'D for characters resuming after action lines
9. END OF PART X/Y markers for multi-part episodes

Preserve the author's dialogue VERBATIM — do not rewrite or paraphrase dialogue.
You may add action lines, camera suggestions, and formatting."""

    prompt = f"""{project_context}

EPISODE {ep['episode_number']}: {ep.get('title', 'Untitled')}
LOGLINE: {ep.get('logline', '')}

FORMAT THIS AS A PRODUCTION SCREENPLAY:

{source_text[:60_000]}

Output the complete formatted screenplay. No markdown wrapping — just the screenplay text."""

    try:
        result = route(
            task_type="draft",
            messages=[{"role": "user", "content": prompt}],
            entity=project.get("entity", "basement_productions"),
            system=system_prompt,
            max_tokens=8000,
        )
        screenplay_text = result["content"].strip()
    except Exception as e:
        print(f"[Production Studio] Screenplay generation failed: {e}")
        return

    # Parse scenes from screenplay
    scenes = _parse_scenes(screenplay_text)

    # Score voice preservation (dialogue only)
    voice_score = None
    if voice:
        dialogue = _extract_dialogue(screenplay_text)
        if dialogue:
            voice_score = score_against_profile(dialogue, dict(voice))

    # Store
    conn = _get_conn(db_path)
    now = datetime.now(timezone.utc).isoformat()

    conn.execute(
        """INSERT OR REPLACE INTO screenplays
           (episode_id, formatted_text, scene_count, voice_score, status)
           VALUES (?, ?, ?, ?, 'draft')""",
        (episode_id, screenplay_text, len(scenes), voice_score),
    )
    sp_id = conn.execute(
        "SELECT id FROM screenplays WHERE episode_id=?", (episode_id,)
    ).fetchone()["id"]

    # Store parsed scenes
    for i, scene in enumerate(scenes, 1):
        conn.execute(
            """INSERT INTO scenes (screenplay_id, scene_number, slugline, int_ext,
               location, time_of_day, action_lines, characters, purpose)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (sp_id, i, scene["slugline"], scene.get("int_ext"),
             scene.get("location"), scene.get("time_of_day"),
             scene.get("action_lines", ""), json.dumps(scene.get("characters", [])),
             scene.get("purpose", "")),
        )

    conn.execute(
        "UPDATE projects SET pipeline_stage='screenplay' WHERE id=? AND pipeline_stage IN ('ingested','episodic')",
        (project_id,),
    )

    conn.execute(
        "INSERT INTO pipeline_runs (project_id, stage, started_at, completed_at, status, model_used) "
        "VALUES (?, 'screenplay', ?, ?, 'complete', 'claude-sonnet-4-20250514')",
        (project_id, now, datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
    conn.close()

    print(f"[Production Studio] Screenplay generated for ep {ep['episode_number']}: "
          f"{len(scenes)} scenes, voice_score={voice_score}")


def _parse_scenes(text: str) -> list:
    """Parse scene headings from formatted screenplay text."""
    scenes = []
    # Match INT./EXT. sluglines
    pattern = re.compile(r'^((?:INT|EXT|INT/EXT)\.\s+.+)$', re.MULTILINE)
    matches = list(pattern.finditer(text))

    for i, match in enumerate(matches):
        slugline = match.group(1).strip()
        start = match.end()
        end = matches[i+1].start() if i+1 < len(matches) else len(text)
        body = text[start:end].strip()

        # Parse slugline components
        int_ext = "INT" if slugline.startswith("INT.") else "EXT" if slugline.startswith("EXT.") else "INT/EXT"
        parts = slugline.split(" - ")
        location = parts[0].replace("INT.", "").replace("EXT.", "").replace("INT/EXT.", "").strip() if parts else ""
        time_of_day = parts[-1].strip() if len(parts) > 1 else ""

        # Extract character names (all-caps words that appear as dialogue cues)
        char_pattern = re.compile(r'^([A-Z][A-Z\s]{2,})$', re.MULTILINE)
        characters = list(set(c.strip() for c in char_pattern.findall(body) if len(c.strip()) > 1))

        scenes.append({
            "slugline": slugline,
            "int_ext": int_ext,
            "location": location,
            "time_of_day": time_of_day,
            "action_lines": body[:500],
            "characters": characters[:10],
        })

    return scenes


def _extract_dialogue(screenplay_text: str) -> str:
    """Extract only dialogue text from screenplay (for voice scoring)."""
    lines = screenplay_text.split("\n")
    dialogue_lines = []
    in_dialogue = False

    for line in lines:
        stripped = line.strip()
        # Character cue (all caps, 2+ chars, not a slugline)
        if re.match(r'^[A-Z][A-Z\s]{2,}$', stripped) and not stripped.startswith(("INT.", "EXT.", "CUT", "FADE")):
            in_dialogue = True
            continue
        # Parenthetical
        if stripped.startswith("(") and stripped.endswith(")"):
            continue
        # Empty line ends dialogue block
        if not stripped:
            in_dialogue = False
            continue
        # Collect dialogue
        if in_dialogue and not stripped.startswith(("INT.", "EXT.", "CUT TO", "FADE")):
            dialogue_lines.append(stripped)

    return " ".join(dialogue_lines)
