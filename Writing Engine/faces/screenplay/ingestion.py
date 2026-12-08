"""
ingestion.py — Stage 1: Ingest source material and analyze structure.
Reads source file, computes voice profile, runs LLM analysis across 14 sections.
"""
import json
from pathlib import Path
from datetime import datetime, timezone

from ai_router import route
from db.session import get_conn
from core.documents import read_docx_text
from core.voice import compute_voice_profile as compute_creative_voice


def _read_source_file(path: Path) -> str:
    """Read .docx, .txt, or .md and return plain text."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Source file not found: {path}")
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return read_docx_text(path)
    return path.read_text(encoding="utf-8", errors="replace")


PRODUCTION_ANALYSIS_SECTIONS = [
    "logline",
    "three_act_structure",
    "character_roster",
    "world_building",
    "theme_analysis",
    "tone_and_voice",
    "pacing_analysis",
    "episodic_potential",
    "visual_language",
    "genre_markers",
    "dialogue_style",
    "production_complexity",
    "target_audience",
    "priority_production_list",
]


def _count_tokens(text: str) -> int:
    """Estimate token count (4 chars per token approximation)."""
    return len(text) // 4


async def run_ingestion(project_id: int, db_path: Path):
    """Full ingestion pipeline: read file, compute voice, run LLM analysis."""
    conn = get_conn(db_path)
    project = dict(conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone())
    conn.execute("UPDATE projects SET status='ingesting' WHERE id=?", (project_id,))
    conn.commit()
    conn.close()

    # Read source text
    text = _read_source_file(Path(project["source_path"]))
    word_count = len(text.split())
    token_count = _count_tokens(text)

    # Update word/token counts
    conn = get_conn(db_path)
    conn.execute(
        "UPDATE projects SET word_count=?, token_count=? WHERE id=?",
        (word_count, token_count, project_id),
    )
    conn.commit()
    conn.close()

    # Compute statistical voice profile
    prose_metrics = compute_creative_voice(text)

    # LLM pass 1: Creative voice descriptors
    llm_descriptors = await _extract_creative_descriptors(text[:8000])

    # Merge statistical + LLM voice
    full_voice = {**prose_metrics, **llm_descriptors}

    # Store voice profile
    conn = get_conn(db_path)
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """INSERT OR REPLACE INTO creative_voice
           (project_id, computed_at, avg_sentence_length, sentence_length_stddev,
            vocabulary_richness, dialog_ratio, adverb_density,
            tone_descriptor, humor_style, pacing_feel,
            characteristic_phrases, genre_markers)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (project_id, now,
         full_voice.get("avg_sentence_length"),
         full_voice.get("sentence_length_stddev"),
         full_voice.get("vocabulary_richness"),
         full_voice.get("dialog_ratio"),
         full_voice.get("adverb_density"),
         full_voice.get("tone_descriptor", ""),
         full_voice.get("humor_style", ""),
         full_voice.get("pacing_feel", ""),
         json.dumps(full_voice.get("characteristic_phrases", [])),
         json.dumps(full_voice.get("genre_markers", []))),
    )
    conn.commit()
    conn.close()

    # LLM pass 2: Full analysis across 14 sections
    # Use truncated text if very long
    analysis_text = text if token_count < 100_000 else text[:400_000]
    sections = await _run_analysis(analysis_text, project["name"])

    # Store analysis sections
    conn = get_conn(db_path)
    model_used = "claude-sonnet-4-20250514"
    for section_name, content in sections.items():
        conn.execute(
            """INSERT INTO story_analysis (project_id, section_name, content, generated_at, model_used)
               VALUES (?, ?, ?, ?, ?)""",
            (project_id, section_name, content, now, model_used),
        )

    conn.execute(
        "UPDATE projects SET status='ready', pipeline_stage='ingested', ingested_at=? WHERE id=?",
        (now, project_id),
    )
    conn.commit()
    conn.close()

    print(f"[Production Studio] Ingestion complete for project {project_id}: "
          f"{word_count} words, {len(sections)} analysis sections")


async def _extract_creative_descriptors(text_sample: str) -> dict:
    """LLM pass to extract creative voice descriptors."""
    prompt = f"""Analyze the following creative text sample and extract these descriptors.
Return ONLY valid JSON with these keys:
- "tone_descriptor": a 3-6 word description of the overall tone (e.g., "dry wit with cosmic wonder")
- "humor_style": one of: "absurdist", "deadpan", "slapstick", "satirical", "dark", "witty", "none"
- "pacing_feel": one of: "contemplative", "punchy", "ensemble", "breakneck", "measured", "episodic"
- "genre_markers": array of 2-4 genre tags (e.g., ["sci-fi", "talk show", "mockumentary"])

TEXT SAMPLE:
{text_sample[:6000]}

Return only the JSON object, no markdown or explanation."""

    try:
        result = route(
            task_type="draft",
            messages=[{"role": "user", "content": prompt}],
            entity="basement_productions",
            max_tokens=500,
        )
        text = result["content"].strip()
        # Clean potential markdown wrapping
        if text.startswith("```"):
            text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        return json.loads(text)
    except Exception as e:
        print(f"[Production Studio] Creative descriptor extraction failed: {e}")
        return {
            "tone_descriptor": "",
            "humor_style": "",
            "pacing_feel": "",
            "genre_markers": [],
        }


async def _run_analysis(text: str, project_name: str) -> dict:
    """LLM analysis across all 14 production sections."""
    sections_str = "\n".join(f"  {i+1}. {s}" for i, s in enumerate(PRODUCTION_ANALYSIS_SECTIONS))

    prompt = f"""You are a production analyst for a creative content studio. Analyze the following source material for production planning.

PROJECT: {project_name}

For each of these 14 sections, provide a detailed analysis:
{sections_str}

Return a JSON object where each key is the section name and the value is your analysis text (a paragraph or two per section).

SOURCE MATERIAL:
{text[:100_000]}

Return only the JSON object, no markdown wrapping."""

    try:
        result = route(
            task_type="draft",
            messages=[{"role": "user", "content": prompt}],
            entity="basement_productions",
            max_tokens=8000,
        )
        text_resp = result["content"].strip()
        if text_resp.startswith("```"):
            text_resp = text_resp.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        sections = json.loads(text_resp)

        # Ensure all expected sections present
        for s in PRODUCTION_ANALYSIS_SECTIONS:
            if s not in sections:
                sections[s] = "(analysis not generated)"

        return sections
    except Exception as e:
        print(f"[Production Studio] Analysis failed: {e}")
        return {s: f"(analysis failed: {e})" for s in PRODUCTION_ANALYSIS_SECTIONS}
