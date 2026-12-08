"""
flow.py — Book Writing pipeline orchestrator.

AI-generated books from source material + voice references.
Pipeline: instruction_set -> outline_draft -> outline_approved -> chapter_drafting
          -> chapters_complete -> editing -> edit_approved -> compiling
          -> final_sweep -> publishing -> complete

Each chapter is drafted individually with continuity tracking, voice scoring,
and source material injection. The compiled manuscript gets a full quality sweep
before final DOCX + HTML export.
"""
import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import sys

_PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
if _PT_ROOT not in sys.path:
    sys.path.insert(0, _PT_ROOT)
from ai_router import route

_ENGINE_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _ENGINE_ROOT not in sys.path:
    sys.path.insert(0, _ENGINE_ROOT)

from core.voice import compute_voice_profile, score_against_profile
from core.quality_sweep import sweep_full_document
from core.stage_exporter import export_stage
from core.reference_manager import build_reference_context, search_references
from db.session import get_project_conn, get_project_db_path
from config import get_output_dir, FACE_CONFIGS

from faces.book_writing.chapter_manager import (
    get_chapter_status,
    get_chapter_context,
    init_book_tables,
)

logger = logging.getLogger("we.faces.book_writing.flow")


# ── Helpers ──────────────────────────────────────────────────────────────────

def _now_iso() -> str:
    """Return current UTC timestamp in ISO format."""
    return datetime.now(timezone.utc).isoformat()


def _get_conn(db_path: Path) -> sqlite3.Connection:
    """Open a connection with WAL mode and row factory."""
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _clean_ai_json(text: str) -> str:
    """Strip markdown code fences from AI response text."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.split("\n")
        lines = [line for line in lines if not line.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    return cleaned


def _get_project_dir(project_slug: str) -> Path:
    """Get the project directory path (where exports/ and memory.db live)."""
    from db.session import PROJECTS_DIR
    return PROJECTS_DIR / project_slug


def _get_db_path(project_slug: str) -> Path:
    """Get the database path for a project."""
    return get_project_db_path(project_slug)


def _advance_stage(project_slug: str, new_stage: str):
    """Update the project's pipeline_stage in the master registry and project DB."""
    conn = get_project_conn(project_slug)
    conn.execute(
        "UPDATE projects SET pipeline_stage = ?, updated_at = ? WHERE slug = ?",
        (new_stage, _now_iso(), project_slug),
    )
    conn.commit()
    conn.close()
    logger.info("Project '%s' advanced to stage: %s", project_slug, new_stage)


def _load_instruction_set(db_path: Path, project_id: int) -> Optional[dict]:
    """Load the instruction set from the project DB."""
    conn = _get_conn(db_path)
    row = conn.execute(
        "SELECT * FROM instruction_sets WHERE project_id = ?", (project_id,)
    ).fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    # Parse JSON fields
    val = d.get("style_references_json")
    if val and isinstance(val, str):
        try:
            d["style_references_json"] = json.loads(val)
        except (json.JSONDecodeError, TypeError):
            pass
    return d


def _load_outline(db_path: Path, project_id: int) -> Optional[dict]:
    """Load the most recent approved outline for a project."""
    conn = _get_conn(db_path)
    row = conn.execute(
        """SELECT * FROM outlines WHERE project_id = ?
           ORDER BY id DESC LIMIT 1""",
        (project_id,),
    ).fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    val = d.get("outline_json")
    if val and isinstance(val, str):
        try:
            d["outline_json"] = json.loads(val)
        except (json.JSONDecodeError, TypeError):
            pass
    return d


def _get_project_id(db_path: Path, project_slug: str) -> int:
    """Get the project ID from the project's local DB."""
    conn = _get_conn(db_path)
    row = conn.execute(
        "SELECT id FROM projects WHERE slug = ?", (project_slug,)
    ).fetchone()
    conn.close()
    if not row:
        raise ValueError(f"Project '{project_slug}' not found in project DB")
    return row["id"]


def _read_source_file(file_path: str) -> str:
    """Read a source material file. Supports .txt, .md, and .docx."""
    path = Path(file_path)
    if not path.exists():
        logger.warning("Source file not found: %s", file_path)
        return ""

    if path.suffix == ".docx":
        try:
            from docx import Document
            doc = Document(str(path))
            return "\n\n".join(p.text for p in doc.paragraphs if p.text.strip())
        except Exception as e:
            logger.error("Failed to read DOCX %s: %s", file_path, e)
            return ""
    else:
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            logger.error("Failed to read file %s: %s", file_path, e)
            return ""


def _gather_source_texts(
    db_path: Path, project_id: int, source_materials: list
) -> str:
    """Gather source material text from file paths and/or the references DB.

    Args:
        db_path: Project database path.
        project_id: Project identifier.
        source_materials: List of dicts with at least 'path' key, optionally 'label'.

    Returns:
        Formatted string with all source material excerpts.
    """
    blocks = []

    # From explicit source_materials list
    for i, mat in enumerate(source_materials):
        mat_path = mat.get("path", "") if isinstance(mat, dict) else str(mat)
        label = mat.get("label", f"Source {i + 1}") if isinstance(mat, dict) else f"Source {i + 1}"
        text = _read_source_file(mat_path)
        if text:
            # Truncate individual sources to prevent context overflow
            if len(text) > 15000:
                text = text[:15000] + "\n\n[... truncated for context window ...]"
            blocks.append(f"=== {label} ({Path(mat_path).name}) ===\n{text}")

    # Also pull from the project's references DB
    ref_context = build_reference_context(db_path, project_id, "", max_refs=10)
    if ref_context and "No relevant references" not in ref_context:
        blocks.append(ref_context)

    if not blocks:
        return "(No source materials provided.)"

    return "\n\n".join(blocks)


def _build_voice_guidance(instruction_set: dict, voice_profile: dict = None) -> str:
    """Build voice guidance text from instruction set and optional computed profile.

    The voice profile is computed from the instruction set's style reference samples.
    """
    parts = []

    tone = instruction_set.get("tone", "")
    narration = instruction_set.get("narration_type", "")
    audience = instruction_set.get("audience", "")
    guidance = instruction_set.get("additional_guidance", "")

    if narration:
        parts.append(f"Narration style: {narration}")
    if tone:
        parts.append(f"Tone: {tone}")
    if audience:
        parts.append(f"Target audience: {audience}")
    if guidance:
        parts.append(f"Additional guidance: {guidance}")

    # Style references — these are the "borrowed voice" samples
    style_refs = instruction_set.get("style_references_json", [])
    if isinstance(style_refs, str):
        try:
            style_refs = json.loads(style_refs)
        except (json.JSONDecodeError, TypeError):
            style_refs = []

    if style_refs:
        parts.append("\n--- Voice Reference Samples ---")
        for ref in style_refs:
            if isinstance(ref, dict):
                label = ref.get("label", "Reference")
                excerpt = ref.get("excerpt", ref.get("text", ""))
                if excerpt:
                    parts.append(f"[{label}]: {excerpt[:2000]}")
            elif isinstance(ref, str):
                parts.append(f"[Style Reference]: {ref[:2000]}")

    if voice_profile:
        parts.append("\n--- Voice Profile Metrics (target these) ---")
        parts.append(f"Avg sentence length: {voice_profile.get('avg_sentence_length', 'N/A')} words")
        parts.append(f"Vocabulary richness (TTR): {voice_profile.get('vocabulary_richness', 'N/A')}")
        parts.append(f"Dialog ratio: {voice_profile.get('dialog_ratio', 'N/A')}")
        parts.append(f"Adverb density: {voice_profile.get('adverb_density', 'N/A')}")

        punct = voice_profile.get("punctuation_patterns", {})
        if isinstance(punct, str):
            try:
                punct = json.loads(punct)
            except (json.JSONDecodeError, TypeError):
                punct = {}
        if punct:
            parts.append(f"Comma rate (per 1k words): {punct.get('comma_rate', 'N/A')}")
            parts.append(f"Em-dash rate (per 1k words): {punct.get('em_dash_rate', 'N/A')}")

    return "\n".join(parts) if parts else "(No voice guidance specified.)"


def _compute_combined_voice_profile(instruction_set: dict) -> Optional[dict]:
    """Compute a voice profile from the style reference excerpts in the instruction set.

    Combines all style reference texts into one sample and computes a unified profile.
    Returns None if no style reference text is available.
    """
    style_refs = instruction_set.get("style_references_json", [])
    if isinstance(style_refs, str):
        try:
            style_refs = json.loads(style_refs)
        except (json.JSONDecodeError, TypeError):
            return None

    if not style_refs:
        return None

    combined_text = []
    for ref in style_refs:
        if isinstance(ref, dict):
            text = ref.get("excerpt", ref.get("text", ""))
            if text:
                combined_text.append(text)
        elif isinstance(ref, str):
            combined_text.append(ref)

    if not combined_text:
        return None

    full_text = "\n\n".join(combined_text)
    if len(full_text.split()) < 50:
        logger.warning("Style reference text too short for reliable voice profile")
        return None

    return compute_voice_profile(full_text)


# ── 1. Generate Outline ──────────────────────────────────────────────────────

def generate_outline(
    project_slug: str,
    instruction_set: dict,
    source_materials: list,
) -> dict:
    """Generate a chapter-by-chapter outline from instruction set + source material.

    Uses AI Router to analyze source material and create a structured outline.
    Auto-exports DOCX via stage_exporter.

    Args:
        project_slug: Unique project identifier.
        instruction_set: Dict with narration_type, tone, audience, style_references_json,
                         progression_arc, additional_guidance.
        source_materials: List of dicts with 'path' and optional 'label' keys.

    Returns:
        Outline dict with keys: title, chapters, total_estimated_words.
        Each chapter: {number, title, summary, key_points, estimated_words}.
    """
    db_path = _get_db_path(project_slug)
    init_book_tables(db_path)
    project_id = _get_project_id(db_path, project_slug)

    # Gather source material
    source_text = _gather_source_texts(db_path, project_id, source_materials)

    # Build voice guidance
    voice_guidance = _build_voice_guidance(instruction_set)

    # Extract arc guidance
    arc = instruction_set.get("progression_arc", "")
    arc_instruction = f"\nProgression arc: {arc}" if arc else ""

    system_prompt = (
        "You are a professional book architect and outline designer. "
        "Given source material, voice guidance, and writing instructions, "
        "produce a detailed chapter-by-chapter outline for a book.\n\n"
        "The outline must:\n"
        "- Cover ALL major topics and themes from the source material\n"
        "- Organize content into a logical narrative flow\n"
        "- Each chapter should have a clear purpose and contribution to the overall arc\n"
        "- Include enough detail for a writer to draft each chapter independently\n\n"
        "For each chapter, provide:\n"
        "- number: integer chapter number (starting from 1)\n"
        "- title: descriptive chapter title\n"
        "- summary: 2-4 sentence description of what this chapter covers\n"
        "- key_points: array of 3-8 specific points/scenes/arguments to include\n"
        "- estimated_words: estimated word count for this chapter (integer)\n\n"
        "Return ONLY a JSON object with:\n"
        "- title: the book title\n"
        "- chapters: array of chapter objects as described above\n"
        "- total_estimated_words: sum of all chapter word counts\n\n"
        "No markdown, no explanation, just the JSON object."
    )

    user_prompt = (
        f"Book Title: {instruction_set.get('title', project_slug)}\n"
        f"Narration Type: {instruction_set.get('narration_type', 'third-person')}\n"
        f"Tone: {instruction_set.get('tone', 'engaging')}\n"
        f"Audience: {instruction_set.get('audience', 'general')}\n"
        f"{arc_instruction}\n\n"
        f"=== VOICE GUIDANCE ===\n{voice_guidance}\n\n"
        f"=== SOURCE MATERIAL ===\n{source_text}"
    )

    try:
        result = route(
            task_type="draft",
            messages=[{"role": "user", "content": user_prompt}],
            system=system_prompt,
            entity="wiggleworm",
            max_tokens=16000,
        )
        response_text = result.get("content", "")
    except Exception as e:
        logger.error("AI Router failed during outline generation for '%s': %s", project_slug, e)
        raise RuntimeError(f"Outline generation failed: {e}") from e

    # Parse the outline
    try:
        cleaned = _clean_ai_json(response_text)
        outline = json.loads(cleaned)
        if not isinstance(outline, dict):
            raise ValueError("Expected a JSON object")
    except (json.JSONDecodeError, ValueError) as e:
        logger.error("Failed to parse outline response for '%s': %s", project_slug, e)
        raise RuntimeError(f"Could not parse AI outline response: {e}") from e

    # Validate and normalize outline structure
    if "chapters" not in outline or not isinstance(outline["chapters"], list):
        raise RuntimeError("Outline is missing 'chapters' array")

    for i, chapter in enumerate(outline["chapters"]):
        chapter.setdefault("number", i + 1)
        chapter.setdefault("title", f"Chapter {i + 1}")
        chapter.setdefault("summary", "")
        chapter.setdefault("key_points", [])
        chapter.setdefault("estimated_words", 2000)
        if not isinstance(chapter["key_points"], list):
            chapter["key_points"] = [str(chapter["key_points"])]

    outline.setdefault("title", instruction_set.get("title", project_slug))
    outline.setdefault(
        "total_estimated_words",
        sum(ch.get("estimated_words", 2000) for ch in outline["chapters"]),
    )

    # Store outline in the project DB
    conn = _get_conn(db_path)
    conn.execute(
        """INSERT INTO outlines (project_id, outline_json, outline_text, stage, created_at)
           VALUES (?, ?, ?, 'draft', ?)""",
        (project_id, json.dumps(outline), response_text, _now_iso()),
    )

    # Also store chapter stubs in the chapters table
    for ch in outline["chapters"]:
        conn.execute(
            """INSERT OR REPLACE INTO chapters
               (project_id, number, title, summary, word_count, edit_status, draft_version)
               VALUES (?, ?, ?, ?, ?, 'pending', 0)""",
            (project_id, ch["number"], ch["title"], ch["summary"],
             ch["estimated_words"]),
        )

    # Log pipeline transition
    conn.execute(
        """INSERT INTO pipeline_runs (project_id, stage, started_at, status, model_used)
           VALUES (?, 'outline_draft', ?, 'completed', 'ai_router')""",
        (project_id, _now_iso()),
    )
    conn.commit()
    conn.close()

    # Auto-export DOCX
    project_dir = _get_project_dir(project_slug)
    outline_text = _format_outline_for_export(outline)
    export_stage(
        project_dir=project_dir,
        project_name=outline.get("title", project_slug),
        stage_name="outline_draft",
        content=outline_text,
        metadata={"project_type": "book_writing"},
    )

    _advance_stage(project_slug, "outline_draft")

    logger.info(
        "Outline generated for '%s': %d chapters, ~%d estimated words",
        project_slug, len(outline["chapters"]), outline["total_estimated_words"],
    )
    return outline


def _format_outline_for_export(outline: dict) -> str:
    """Format an outline dict as readable markdown text for DOCX export."""
    lines = [
        f"# {outline.get('title', 'Untitled Book')}",
        "",
        f"**Total Estimated Words:** {outline.get('total_estimated_words', 'N/A')}",
        f"**Chapters:** {len(outline.get('chapters', []))}",
        "",
        "---",
        "",
    ]

    for ch in outline.get("chapters", []):
        lines.append(f"## Chapter {ch['number']}: {ch['title']}")
        lines.append("")
        if ch.get("summary"):
            lines.append(ch["summary"])
            lines.append("")
        if ch.get("key_points"):
            lines.append("### Key Points")
            for kp in ch["key_points"]:
                lines.append(f"- {kp}")
            lines.append("")
        if ch.get("estimated_words"):
            lines.append(f"*Estimated words: {ch['estimated_words']}*")
            lines.append("")

    return "\n".join(lines)


# ── 2. Draft Chapter ─────────────────────────────────────────────────────────

def draft_chapter(
    project_slug: str,
    chapter_number: int,
    outline: dict,
    instruction_set: dict,
    source_materials: list,
    voice_profile: dict = None,
) -> dict:
    """Draft a single chapter using the outline, source material, and voice profile.

    Pulls relevant source material for this chapter's topic. Applies voice profile
    from instruction set's style references. The AI prompt includes: instruction set
    guidance, chapter outline, relevant source excerpts, previous chapter summary
    (for continuity), and voice profile metrics to target.

    Args:
        project_slug: Unique project identifier.
        chapter_number: Which chapter to draft (1-indexed).
        outline: The full outline dict (from generate_outline).
        instruction_set: Writing instruction set dict.
        source_materials: List of source material dicts with 'path' key.
        voice_profile: Optional pre-computed voice profile dict. If None,
                       computed from instruction_set style references.

    Returns:
        Dict with: chapter_number, title, draft_text, word_count, voice_score.
    """
    db_path = _get_db_path(project_slug)
    project_id = _get_project_id(db_path, project_slug)

    # Find the chapter in the outline
    chapters = outline.get("chapters", [])
    chapter_outline = None
    for ch in chapters:
        if ch.get("number") == chapter_number:
            chapter_outline = ch
            break

    if not chapter_outline:
        raise ValueError(
            f"Chapter {chapter_number} not found in outline "
            f"(outline has {len(chapters)} chapters)"
        )

    # Build chapter-specific context
    chapter_ctx = get_chapter_context(
        project_slug, chapter_number, outline, source_materials
    )

    # Compute voice profile from style references if not provided
    if voice_profile is None:
        voice_profile = _compute_combined_voice_profile(instruction_set)

    voice_guidance = _build_voice_guidance(instruction_set, voice_profile)

    # Build the system prompt
    system_prompt = (
        "You are a professional book writer. You are writing a chapter of a book "
        "based on source material and an approved outline.\n\n"
        "IMPORTANT RULES:\n"
        "- Write the COMPLETE chapter, not a summary or abbreviated version\n"
        "- Follow the outline's key points but expand them into full prose\n"
        "- Maintain the specified voice, tone, and narration style throughout\n"
        "- Ensure smooth transitions between sections within the chapter\n"
        "- Use source material as the factual foundation, but write original prose\n"
        "- If a previous chapter summary is provided, ensure continuity\n"
        "- Target the estimated word count from the outline (within +/- 20%)\n\n"
        "Write the full chapter text. Do NOT include the chapter title as a heading — "
        "it will be added during compilation. Start directly with the chapter content.\n\n"
        "Output ONLY the chapter text, no JSON wrapping or commentary."
    )

    estimated_words = chapter_outline.get("estimated_words", 2000)

    user_prompt = (
        f"=== WRITING INSTRUCTIONS ===\n{voice_guidance}\n\n"
        f"=== CHAPTER OUTLINE ===\n"
        f"Chapter {chapter_number}: {chapter_outline['title']}\n"
        f"Summary: {chapter_outline.get('summary', '')}\n"
        f"Key points to cover:\n"
    )
    for kp in chapter_outline.get("key_points", []):
        user_prompt += f"  - {kp}\n"
    user_prompt += f"Target word count: ~{estimated_words}\n\n"
    user_prompt += f"{chapter_ctx}"

    try:
        result = route(
            task_type="draft",
            messages=[{"role": "user", "content": user_prompt}],
            system=system_prompt,
            entity="wiggleworm",
            max_tokens=max(4000, estimated_words * 2),
        )
        draft_text = result.get("content", "").strip()
    except Exception as e:
        logger.error(
            "AI Router failed drafting chapter %d for '%s': %s",
            chapter_number, project_slug, e,
        )
        raise RuntimeError(f"Chapter {chapter_number} drafting failed: {e}") from e

    if not draft_text:
        raise RuntimeError(f"AI returned empty draft for chapter {chapter_number}")

    # Compute voice score
    voice_score = 0
    if voice_profile:
        voice_score = score_against_profile(draft_text, voice_profile)

    word_count = len(draft_text.split())

    # Store the draft in the chapters table
    conn = _get_conn(db_path)
    existing = conn.execute(
        "SELECT id, draft_version FROM chapters WHERE project_id = ? AND number = ?",
        (project_id, chapter_number),
    ).fetchone()

    if existing:
        new_version = (existing["draft_version"] or 0) + 1
        conn.execute(
            """UPDATE chapters SET
               draft_text = ?, word_count = ?, draft_version = ?,
               edit_status = 'drafted'
               WHERE id = ?""",
            (draft_text, word_count, new_version, existing["id"]),
        )
    else:
        conn.execute(
            """INSERT INTO chapters
               (project_id, number, title, summary, draft_text,
                word_count, draft_version, edit_status)
               VALUES (?, ?, ?, ?, ?, ?, 1, 'drafted')""",
            (project_id, chapter_number, chapter_outline["title"],
             chapter_outline.get("summary", ""), draft_text, word_count),
        )

    # Log pipeline run
    conn.execute(
        """INSERT INTO pipeline_runs
           (project_id, stage, started_at, completed_at, status, model_used, tokens_used)
           VALUES (?, ?, ?, ?, 'completed', 'ai_router', ?)""",
        (project_id, f"chapter_{chapter_number}_draft", _now_iso(), _now_iso(),
         len(draft_text)),
    )
    conn.commit()
    conn.close()

    # Auto-export chapter DOCX
    project_dir = _get_project_dir(project_slug)
    export_stage(
        project_dir=project_dir,
        project_name=f"Chapter {chapter_number}: {chapter_outline['title']}",
        stage_name=f"chapter_{chapter_number}_draft",
        content=draft_text,
        metadata={"project_type": "book_writing"},
    )

    # Check if all chapters are now drafted
    _check_all_chapters_drafted(project_slug, db_path, project_id, outline)

    chapter_result = {
        "chapter_number": chapter_number,
        "title": chapter_outline["title"],
        "draft_text": draft_text,
        "word_count": word_count,
        "voice_score": voice_score,
    }

    logger.info(
        "Chapter %d drafted for '%s': %d words, voice score %d",
        chapter_number, project_slug, word_count, voice_score,
    )
    return chapter_result


def draft_all_chapters(
    project_slug: str,
    outline: dict,
    instruction_set: dict,
    source_materials: list,
    voice_profile: dict = None,
) -> list[dict]:
    """Draft all chapters sequentially. Convenience wrapper around draft_chapter.

    Args:
        project_slug: Unique project identifier.
        outline: Full outline dict.
        instruction_set: Writing instruction set dict.
        source_materials: List of source material dicts.
        voice_profile: Optional pre-computed voice profile.

    Returns:
        List of chapter result dicts from draft_chapter.
    """
    _advance_stage(project_slug, "chapter_drafting")

    if voice_profile is None:
        voice_profile = _compute_combined_voice_profile(instruction_set)

    results = []
    for ch in outline.get("chapters", []):
        chapter_result = draft_chapter(
            project_slug=project_slug,
            chapter_number=ch["number"],
            outline=outline,
            instruction_set=instruction_set,
            source_materials=source_materials,
            voice_profile=voice_profile,
        )
        results.append(chapter_result)

    return results


def _check_all_chapters_drafted(
    project_slug: str, db_path: Path, project_id: int, outline: dict
):
    """Check if every chapter in the outline has a draft. If so, advance stage."""
    total_chapters = len(outline.get("chapters", []))
    if total_chapters == 0:
        return

    conn = _get_conn(db_path)
    drafted_count = conn.execute(
        """SELECT COUNT(*) as cnt FROM chapters
           WHERE project_id = ? AND draft_text IS NOT NULL AND draft_text != ''""",
        (project_id,),
    ).fetchone()["cnt"]
    conn.close()

    if drafted_count >= total_chapters:
        _advance_stage(project_slug, "chapters_complete")
        logger.info(
            "All %d chapters drafted for '%s' — stage advanced to chapters_complete",
            total_chapters, project_slug,
        )


# ── 3. Compile Manuscript ────────────────────────────────────────────────────

def compile_manuscript(project_slug: str, chapters: list = None) -> str:
    """Compile all chapter drafts into a single manuscript.

    Adds front matter (title page, table of contents). Joins chapters with
    proper spacing and numbering. Auto-exports compiled manuscript DOCX.

    Args:
        project_slug: Unique project identifier.
        chapters: Optional list of chapter dicts with 'number', 'title', 'draft_text'.
                  If None, loads from the database.

    Returns:
        Full manuscript text as a single string.
    """
    db_path = _get_db_path(project_slug)
    project_id = _get_project_id(db_path, project_slug)

    _advance_stage(project_slug, "compiling")

    # Load chapters from DB if not provided
    if chapters is None:
        conn = _get_conn(db_path)
        rows = conn.execute(
            """SELECT number, title, draft_text, word_count
               FROM chapters WHERE project_id = ? AND draft_text IS NOT NULL
               ORDER BY number""",
            (project_id,),
        ).fetchall()
        conn.close()

        chapters = [dict(r) for r in rows]

    if not chapters:
        raise ValueError(f"No drafted chapters found for project '{project_slug}'")

    # Sort by chapter number
    chapters.sort(key=lambda c: c.get("number", 0))

    # Load project info for title
    conn = _get_conn(db_path)
    project_row = conn.execute(
        "SELECT name FROM projects WHERE id = ?", (project_id,)
    ).fetchone()
    conn.close()
    book_title = project_row["name"] if project_row else project_slug

    # Build the manuscript
    manuscript_parts = []

    # Front matter
    manuscript_parts.append(f"# {book_title}")
    manuscript_parts.append("")
    manuscript_parts.append("---")
    manuscript_parts.append("")

    # Table of contents
    manuscript_parts.append("## Table of Contents")
    manuscript_parts.append("")
    for ch in chapters:
        manuscript_parts.append(
            f"- Chapter {ch['number']}: {ch.get('title', 'Untitled')}"
        )
    manuscript_parts.append("")
    manuscript_parts.append("---")
    manuscript_parts.append("")

    # Chapters
    total_words = 0
    for ch in chapters:
        ch_number = ch.get("number", 0)
        ch_title = ch.get("title", "Untitled")
        ch_text = ch.get("draft_text", "")

        manuscript_parts.append(f"## Chapter {ch_number}: {ch_title}")
        manuscript_parts.append("")
        manuscript_parts.append(ch_text)
        manuscript_parts.append("")
        manuscript_parts.append("---")
        manuscript_parts.append("")

        total_words += len(ch_text.split())

    manuscript_text = "\n".join(manuscript_parts)

    # Store compiled manuscript metadata
    conn = _get_conn(db_path)
    conn.execute(
        """INSERT INTO pipeline_runs
           (project_id, stage, started_at, completed_at, status, tokens_used)
           VALUES (?, 'compiling', ?, ?, 'completed', ?)""",
        (project_id, _now_iso(), _now_iso(), total_words),
    )
    conn.commit()
    conn.close()

    # Auto-export DOCX
    project_dir = _get_project_dir(project_slug)
    export_stage(
        project_dir=project_dir,
        project_name=book_title,
        stage_name="compiled_manuscript",
        content=manuscript_text,
        metadata={"project_type": "book_writing", "word_count": total_words},
    )

    logger.info(
        "Manuscript compiled for '%s': %d chapters, %d total words",
        project_slug, len(chapters), total_words,
    )
    return manuscript_text


# ── 4. Final Sweep ──────────────────────────────────────────────────────────

def run_final_sweep(
    project_slug: str,
    manuscript_text: str,
    instruction_set: dict,
    source_materials: list,
) -> dict:
    """Run quality sweep on the full compiled manuscript.

    Uses core.quality_sweep for a 5-check audit (accuracy, voice, slant,
    information loss, citation integrity). Compares the manuscript against
    itself (since there is no prior "original" to diff against, we check
    voice consistency, factual accuracy, and bias).

    Args:
        project_slug: Unique project identifier.
        manuscript_text: Full compiled manuscript text.
        instruction_set: Writing instruction set dict (for voice comparison).
        source_materials: List of source material dicts.

    Returns:
        Sweep results dict with per-section and aggregate quality scores.
    """
    db_path = _get_db_path(project_slug)
    project_id = _get_project_id(db_path, project_slug)

    _advance_stage(project_slug, "final_sweep")

    # Split the manuscript into chapter-sized sections for the sweep
    # Parse chapters from the compiled manuscript
    sections = {}
    current_chapter = None
    current_lines = []

    for line in manuscript_text.split("\n"):
        if line.startswith("## Chapter "):
            # Save previous chapter
            if current_chapter and current_lines:
                sections[current_chapter] = {
                    "edited": "\n".join(current_lines),
                    "original": "\n".join(current_lines),  # Self-comparison for new content
                    "edit_type": "book_writing_sweep",
                }
            current_chapter = line.strip("# ").strip()
            current_lines = []
        elif current_chapter:
            if line.strip() == "---":
                continue
            current_lines.append(line)

    # Don't forget the last chapter
    if current_chapter and current_lines:
        sections[current_chapter] = {
            "edited": "\n".join(current_lines),
            "original": "\n".join(current_lines),
            "edit_type": "book_writing_sweep",
        }

    if not sections:
        # Fall back to sweeping the whole manuscript as one section
        sections["Full Manuscript"] = {
            "edited": manuscript_text,
            "original": manuscript_text,
            "edit_type": "book_writing_sweep",
        }

    # Run the sweep
    sweep_results = sweep_full_document(db_path, project_id, sections)

    # Store sweep results
    conn = _get_conn(db_path)
    conn.execute(
        """INSERT INTO pipeline_runs
           (project_id, stage, started_at, completed_at, status, tokens_used)
           VALUES (?, 'final_sweep', ?, ?, 'completed', ?)""",
        (project_id, _now_iso(), _now_iso(), len(manuscript_text)),
    )
    conn.commit()
    conn.close()

    # Export sweep report as DOCX
    project_dir = _get_project_dir(project_slug)
    sweep_report_text = _format_sweep_report(sweep_results)
    export_stage(
        project_dir=project_dir,
        project_name=f"{project_slug} — Quality Sweep Report",
        stage_name="final_sweep_report",
        content=sweep_report_text,
        metadata={"project_type": "book_writing"},
    )

    logger.info(
        "Final sweep completed for '%s': quality score %.1f, %d/%d sections passed",
        project_slug,
        sweep_results.get("quality_score", 0),
        sweep_results.get("sections_passed", 0),
        sweep_results.get("total_sections", 0),
    )
    return sweep_results


def _format_sweep_report(sweep_results: dict) -> str:
    """Format sweep results as human-readable text for export."""
    lines = [
        "# Quality Sweep Report",
        "",
        f"**Overall Quality Score:** {sweep_results.get('quality_score', 0):.1f}/100",
        f"**Sections Passed:** {sweep_results.get('sections_passed', 0)} / "
        f"{sweep_results.get('total_sections', 0)}",
        "",
    ]

    # Check totals
    totals = sweep_results.get("check_totals", {})
    if totals:
        lines.append("## Check Summary")
        lines.append("")
        for check_name, counts in totals.items():
            passed = counts.get("pass", 0)
            failed = counts.get("fail", 0)
            status = "PASS" if failed == 0 else "ISSUES"
            lines.append(f"- **{check_name.replace('_', ' ').title()}**: "
                         f"{passed} passed, {failed} failed [{status}]")
        lines.append("")

    # Per-section details
    section_results = sweep_results.get("sections", [])
    if section_results:
        lines.append("## Per-Section Results")
        lines.append("")
        for section in section_results:
            name = section.get("section_name", "Unknown")
            passed = section.get("overall_pass", False)
            status_emoji = "PASS" if passed else "FAIL"
            lines.append(f"### {name} [{status_emoji}]")
            for check_name, check_data in section.get("checks", {}).items():
                check_pass = check_data.get("pass", False)
                details = check_data.get("details", "")
                lines.append(f"  - {check_name}: {'OK' if check_pass else 'ISSUE'} — {details}")
            lines.append("")

    return "\n".join(lines)


# ── 5. Publish ───────────────────────────────────────────────────────────────

def publish_manuscript(
    project_slug: str,
    manuscript_text: str,
    entity: str = "wiggleworm",
) -> dict:
    """Generate final output files (DOCX + HTML) for the completed manuscript.

    Args:
        project_slug: Unique project identifier.
        manuscript_text: The final manuscript text.
        entity: Entity name for output path resolution.

    Returns:
        Dict with paths to generated output files.
    """
    db_path = _get_db_path(project_slug)
    project_id = _get_project_id(db_path, project_slug)
    project_dir = _get_project_dir(project_slug)

    _advance_stage(project_slug, "publishing")

    # Load project name
    conn = _get_conn(db_path)
    project_row = conn.execute(
        "SELECT name FROM projects WHERE id = ?", (project_id,)
    ).fetchone()
    conn.close()
    book_title = project_row["name"] if project_row else project_slug

    outputs = {}

    # Export final DOCX
    docx_path = export_stage(
        project_dir=project_dir,
        project_name=book_title,
        stage_name="final_manuscript",
        content=manuscript_text,
        metadata={"project_type": "book_writing", "author": ""},
    )
    outputs["docx"] = str(docx_path)

    # Generate HTML version
    html_path = project_dir / "exports" / f"{project_slug}_final.html"
    html_path.parent.mkdir(parents=True, exist_ok=True)
    html_content = _manuscript_to_html(book_title, manuscript_text)
    html_path.write_text(html_content, encoding="utf-8")
    outputs["html"] = str(html_path)

    # Mark complete
    _advance_stage(project_slug, "complete")

    conn = _get_conn(db_path)
    conn.execute(
        """INSERT INTO pipeline_runs
           (project_id, stage, started_at, completed_at, status)
           VALUES (?, 'publishing', ?, ?, 'completed')""",
        (project_id, _now_iso(), _now_iso()),
    )
    conn.execute(
        "UPDATE projects SET status = 'complete', updated_at = ? WHERE id = ?",
        (_now_iso(), project_id),
    )
    conn.commit()
    conn.close()

    logger.info("Manuscript published for '%s': %s", project_slug, outputs)
    return outputs


def _manuscript_to_html(title: str, manuscript_text: str) -> str:
    """Convert markdown-ish manuscript text to basic HTML."""
    import html as html_mod

    lines = manuscript_text.split("\n")
    html_parts = [
        "<!DOCTYPE html>",
        "<html lang='en'>",
        "<head>",
        f"  <title>{html_mod.escape(title)}</title>",
        "  <meta charset='utf-8'>",
        "  <style>",
        "    body { font-family: Georgia, serif; max-width: 800px; margin: 2em auto; "
        "           padding: 0 1em; line-height: 1.6; color: #333; }",
        "    h1 { text-align: center; margin-top: 3em; }",
        "    h2 { margin-top: 2em; border-bottom: 1px solid #ccc; padding-bottom: 0.3em; }",
        "    h3 { margin-top: 1.5em; }",
        "    hr { margin: 2em 0; border: none; border-top: 1px solid #ddd; }",
        "    p { text-indent: 1.5em; margin: 0.5em 0; }",
        "    .toc { list-style: none; padding-left: 0; }",
        "    .toc li { margin: 0.3em 0; }",
        "  </style>",
        "</head>",
        "<body>",
    ]

    i = 0
    while i < len(lines):
        line = lines[i].rstrip()

        if line.startswith("### "):
            html_parts.append(f"<h3>{html_mod.escape(line[4:].strip())}</h3>")
        elif line.startswith("## "):
            html_parts.append(f"<h2>{html_mod.escape(line[3:].strip())}</h2>")
        elif line.startswith("# "):
            html_parts.append(f"<h1>{html_mod.escape(line[2:].strip())}</h1>")
        elif line.strip() == "---":
            html_parts.append("<hr>")
        elif line.startswith("- "):
            # Collect list items
            items = [html_mod.escape(line[2:].strip())]
            i += 1
            while i < len(lines) and lines[i].startswith("- "):
                items.append(html_mod.escape(lines[i][2:].strip()))
                i += 1
            html_parts.append("<ul>")
            for item in items:
                html_parts.append(f"  <li>{item}</li>")
            html_parts.append("</ul>")
            continue  # skip the i += 1 at bottom
        elif line.strip():
            html_parts.append(f"<p>{html_mod.escape(line.strip())}</p>")

        i += 1

    html_parts.extend(["</body>", "</html>"])
    return "\n".join(html_parts)
