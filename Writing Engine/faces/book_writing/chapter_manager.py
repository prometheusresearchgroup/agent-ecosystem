"""
chapter_manager.py — Chapter-level operations for the book_writing face.

Manages chapter status tracking, context building for individual chapter drafting,
and chapter-to-chapter continuity. Source material is referenced by path and read
on demand — never copied into the database.
"""
import json
import logging
import sqlite3
from pathlib import Path
from typing import Optional

import sys

_PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
if _PT_ROOT not in sys.path:
    sys.path.insert(0, _PT_ROOT)

_ENGINE_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _ENGINE_ROOT not in sys.path:
    sys.path.insert(0, _ENGINE_ROOT)

from core.reference_manager import search_references
from db.session import get_project_conn, get_project_db_path

logger = logging.getLogger("we.faces.book_writing.chapter_manager")


# ── Schema ───────────────────────────────────────────────────────────────────

def init_book_tables(db_path: Path):
    """Ensure book_writing-specific tables exist in the project DB.

    The chapters table is already created by db.session.init_project_db,
    but this adds any book_writing-specific indices or columns that may be
    needed beyond the base schema.
    """
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")

    conn.executescript("""
        CREATE TABLE IF NOT EXISTS chapters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL DEFAULT 1,
            number INTEGER NOT NULL,
            title TEXT,
            summary TEXT,
            word_count INTEGER DEFAULT 0,
            draft_text TEXT,
            draft_version INTEGER NOT NULL DEFAULT 0,
            edit_status TEXT NOT NULL DEFAULT 'pending',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX IF NOT EXISTS idx_chapters_project_number
            ON chapters(project_id, number);

        CREATE TABLE IF NOT EXISTS chapter_continuity (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL,
            chapter_number INTEGER NOT NULL,
            summary_text TEXT NOT NULL,
            characters_present TEXT DEFAULT '[]',
            open_threads TEXT DEFAULT '[]',
            resolved_threads TEXT DEFAULT '[]',
            generated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_continuity_project_chapter
            ON chapter_continuity(project_id, chapter_number);
    """)
    conn.commit()
    conn.close()
    logger.debug("Book tables initialized at %s", db_path)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _get_conn(db_path: Path) -> sqlite3.Connection:
    """Open a connection with WAL mode and row factory."""
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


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


# ── Chapter Status ───────────────────────────────────────────────────────────

def get_chapter_status(project_slug: str) -> list[dict]:
    """Get status of all chapters in the project.

    Returns a list of dicts, one per chapter, with keys:
        number, title, status, word_count, draft_version, has_draft.

    Status values:
        - pending: chapter stub exists but no draft written
        - drafting: draft in progress (partial)
        - drafted: first draft complete
        - editing: draft is being edited
        - complete: editing approved, chapter finalized
    """
    db_path = get_project_db_path(project_slug)
    project_id = _get_project_id(db_path, project_slug)

    conn = _get_conn(db_path)
    rows = conn.execute(
        """SELECT number, title, summary, word_count, draft_version, edit_status,
                  CASE WHEN draft_text IS NOT NULL AND draft_text != '' THEN 1 ELSE 0 END as has_draft
           FROM chapters
           WHERE project_id = ?
           ORDER BY number""",
        (project_id,),
    ).fetchall()
    conn.close()

    results = []
    for row in rows:
        d = dict(row)
        # Map edit_status to a more descriptive status
        status = d.pop("edit_status", "pending")
        d["status"] = status
        d["has_draft"] = bool(d.get("has_draft", 0))
        results.append(d)

    return results


def get_chapter_draft(project_slug: str, chapter_number: int) -> Optional[dict]:
    """Get the full draft text and metadata for a specific chapter.

    Returns dict with: number, title, summary, draft_text, word_count,
                       draft_version, edit_status.
    Returns None if chapter not found.
    """
    db_path = get_project_db_path(project_slug)
    project_id = _get_project_id(db_path, project_slug)

    conn = _get_conn(db_path)
    row = conn.execute(
        """SELECT number, title, summary, draft_text, word_count,
                  draft_version, edit_status
           FROM chapters
           WHERE project_id = ? AND number = ?""",
        (project_id, chapter_number),
    ).fetchone()
    conn.close()

    return dict(row) if row else None


def get_all_drafts(project_slug: str) -> list[dict]:
    """Get all chapter drafts for a project, ordered by chapter number.

    Returns list of dicts with: number, title, draft_text, word_count.
    Only returns chapters that have a non-empty draft_text.
    """
    db_path = get_project_db_path(project_slug)
    project_id = _get_project_id(db_path, project_slug)

    conn = _get_conn(db_path)
    rows = conn.execute(
        """SELECT number, title, draft_text, word_count
           FROM chapters
           WHERE project_id = ? AND draft_text IS NOT NULL AND draft_text != ''
           ORDER BY number""",
        (project_id,),
    ).fetchall()
    conn.close()

    return [dict(r) for r in rows]


# ── Chapter Context Building ────────────────────────────────────────────────

def get_chapter_context(
    project_slug: str,
    chapter_number: int,
    outline: dict,
    source_materials: list,
) -> str:
    """Build context for drafting a specific chapter.

    Includes:
    - Previous chapter summary (for continuity)
    - Relevant source material excerpts (searched by chapter topic)
    - Overall book arc context
    - Continuity notes (characters, open threads)

    The context is designed for injection into an AI writing prompt.

    Args:
        project_slug: Unique project identifier.
        chapter_number: Which chapter to build context for.
        outline: Full outline dict with chapters list.
        source_materials: List of source material dicts with 'path' key.

    Returns:
        Formatted context string.
    """
    db_path = get_project_db_path(project_slug)
    project_id = _get_project_id(db_path, project_slug)

    chapters = outline.get("chapters", [])
    current_chapter = None
    for ch in chapters:
        if ch.get("number") == chapter_number:
            current_chapter = ch
            break

    if not current_chapter:
        return "(Chapter not found in outline.)"

    context_parts = []

    # 1. Previous chapter summary (for continuity)
    if chapter_number > 1:
        prev_summary = _get_previous_chapter_summary(
            db_path, project_id, chapter_number, outline
        )
        if prev_summary:
            context_parts.append(
                f"=== PREVIOUS CHAPTER SUMMARY (for continuity) ===\n{prev_summary}"
            )

    # 2. Overall arc position
    total_chapters = len(chapters)
    position = chapter_number / total_chapters if total_chapters > 0 else 0
    arc_note = _get_arc_position_note(position, total_chapters, chapter_number)
    context_parts.append(f"=== ARC POSITION ===\n{arc_note}")

    # 3. Continuity notes from previous chapters
    continuity = _get_continuity_notes(db_path, project_id, chapter_number)
    if continuity:
        context_parts.append(f"=== CONTINUITY NOTES ===\n{continuity}")

    # 4. Relevant source material excerpts
    source_context = _search_sources_for_chapter(
        db_path, project_id, current_chapter, source_materials
    )
    if source_context:
        context_parts.append(f"=== RELEVANT SOURCE MATERIAL ===\n{source_context}")

    # 5. Upcoming chapter titles (for foreshadowing awareness)
    if chapter_number < total_chapters:
        upcoming = []
        for ch in chapters:
            if ch["number"] > chapter_number:
                upcoming.append(f"  Ch {ch['number']}: {ch['title']}")
        if upcoming:
            context_parts.append(
                "=== UPCOMING CHAPTERS (for foreshadowing) ===\n"
                + "\n".join(upcoming[:5])
            )

    return "\n\n".join(context_parts) if context_parts else "(No additional context.)"


def _get_previous_chapter_summary(
    db_path: Path, project_id: int, chapter_number: int, outline: dict
) -> str:
    """Get a summary of the previous chapter.

    First tries to find a stored continuity summary. Falls back to the outline
    summary. If the previous chapter has a draft, generates a quick summary.
    """
    prev_number = chapter_number - 1
    if prev_number < 1:
        return ""

    conn = _get_conn(db_path)

    # Check for stored continuity summary
    cont_row = conn.execute(
        """SELECT summary_text, characters_present, open_threads
           FROM chapter_continuity
           WHERE project_id = ? AND chapter_number = ?
           ORDER BY id DESC LIMIT 1""",
        (project_id, prev_number),
    ).fetchone()

    if cont_row:
        conn.close()
        parts = [cont_row["summary_text"]]
        chars = cont_row["characters_present"]
        if chars:
            try:
                char_list = json.loads(chars) if isinstance(chars, str) else chars
                if char_list:
                    parts.append(f"Characters present: {', '.join(char_list)}")
            except (json.JSONDecodeError, TypeError):
                pass
        threads = cont_row["open_threads"]
        if threads:
            try:
                thread_list = json.loads(threads) if isinstance(threads, str) else threads
                if thread_list:
                    parts.append(f"Open threads: {', '.join(thread_list)}")
            except (json.JSONDecodeError, TypeError):
                pass
        return "\n".join(parts)

    # Check for a drafted previous chapter — use its last ~500 words as context
    prev_row = conn.execute(
        """SELECT title, draft_text, summary
           FROM chapters WHERE project_id = ? AND number = ?""",
        (project_id, prev_number),
    ).fetchone()
    conn.close()

    if prev_row and prev_row["draft_text"]:
        draft = prev_row["draft_text"]
        # Take the last ~500 words for continuity
        words = draft.split()
        tail = " ".join(words[-500:]) if len(words) > 500 else draft
        return (
            f"Chapter {prev_number} ({prev_row['title']}) ended with:\n"
            f"...{tail}"
        )

    # Fall back to outline summary
    for ch in outline.get("chapters", []):
        if ch.get("number") == prev_number:
            summary = ch.get("summary", "")
            if summary:
                return f"Chapter {prev_number} ({ch['title']}): {summary}"
            break

    return ""


def _get_arc_position_note(
    position: float, total_chapters: int, chapter_number: int
) -> str:
    """Generate a note about where this chapter falls in the overall story arc."""
    if total_chapters <= 1:
        return "This is a standalone chapter."

    if position <= 0.15:
        phase = "OPENING — Establish the world, introduce key themes, hook the reader"
    elif position <= 0.30:
        phase = "RISING ACTION — Build momentum, introduce complications, deepen characters"
    elif position <= 0.50:
        phase = "DEVELOPMENT — Core content, main arguments/events, turning points"
    elif position <= 0.70:
        phase = "ESCALATION — Raise stakes, accelerate pacing, build toward climax"
    elif position <= 0.85:
        phase = "CLIMAX — Peak intensity, key revelations, decisive moments"
    else:
        phase = "RESOLUTION — Tie up threads, deliver conclusions, final impact"

    return (
        f"Chapter {chapter_number} of {total_chapters} "
        f"({position:.0%} through the book)\n"
        f"Arc phase: {phase}"
    )


def _get_continuity_notes(
    db_path: Path, project_id: int, chapter_number: int
) -> str:
    """Gather continuity information from all previous chapters.

    Collects open narrative threads, recurring characters, and any
    unresolved elements that this chapter should be aware of.
    """
    if chapter_number <= 1:
        return ""

    conn = _get_conn(db_path)

    # Get all continuity records for previous chapters
    rows = conn.execute(
        """SELECT chapter_number, characters_present, open_threads, resolved_threads
           FROM chapter_continuity
           WHERE project_id = ? AND chapter_number < ?
           ORDER BY chapter_number""",
        (project_id, chapter_number),
    ).fetchall()
    conn.close()

    if not rows:
        return ""

    # Collect all characters mentioned so far
    all_characters = set()
    open_threads = []
    resolved_threads = set()

    for row in rows:
        chars = row["characters_present"]
        if chars:
            try:
                char_list = json.loads(chars) if isinstance(chars, str) else chars
                all_characters.update(char_list)
            except (json.JSONDecodeError, TypeError):
                pass

        threads = row["open_threads"]
        if threads:
            try:
                thread_list = json.loads(threads) if isinstance(threads, str) else threads
                open_threads.extend(thread_list)
            except (json.JSONDecodeError, TypeError):
                pass

        resolved = row["resolved_threads"]
        if resolved:
            try:
                resolved_list = json.loads(resolved) if isinstance(resolved, str) else resolved
                resolved_threads.update(resolved_list)
            except (json.JSONDecodeError, TypeError):
                pass

    # Filter out resolved threads
    still_open = [t for t in open_threads if t not in resolved_threads]
    # Deduplicate while preserving order
    seen = set()
    unique_open = []
    for t in still_open:
        if t not in seen:
            seen.add(t)
            unique_open.append(t)

    parts = []
    if all_characters:
        parts.append(f"Characters introduced so far: {', '.join(sorted(all_characters))}")
    if unique_open:
        parts.append("Open narrative threads:")
        for thread in unique_open:
            parts.append(f"  - {thread}")

    return "\n".join(parts)


def _search_sources_for_chapter(
    db_path: Path,
    project_id: int,
    chapter_outline: dict,
    source_materials: list,
) -> str:
    """Search source materials for content relevant to this specific chapter.

    Uses the chapter's title, summary, and key points as search queries.
    Pulls relevant excerpts from both the source material files and the
    project's reference database.
    """
    # Build search query from chapter info
    search_terms = []
    if chapter_outline.get("title"):
        search_terms.append(chapter_outline["title"])
    if chapter_outline.get("summary"):
        search_terms.append(chapter_outline["summary"])
    for kp in chapter_outline.get("key_points", [])[:3]:
        search_terms.append(str(kp))

    query = " ".join(search_terms)
    if not query.strip():
        return ""

    blocks = []

    # Search the reference database
    try:
        ref_results = search_references(db_path, project_id, query)
        if ref_results:
            for ref in ref_results[:5]:
                title = ref.get("title", "Untitled")
                summary = ref.get("summary", "")
                if summary:
                    blocks.append(f"[{title}]: {summary[:1000]}")
    except Exception as e:
        logger.warning("Reference search failed for chapter context: %s", e)

    # Search source material files by keyword
    query_words = set(query.lower().split())
    # Remove common words for better matching
    stop_words = {
        "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for",
        "of", "with", "by", "from", "is", "was", "are", "were", "be", "this",
        "that", "it", "as", "not", "has", "have", "had",
    }
    search_words = query_words - stop_words

    for mat in source_materials:
        mat_path = mat.get("path", "") if isinstance(mat, dict) else str(mat)
        if not mat_path:
            continue

        text = _read_source_file(mat_path)
        if not text:
            continue

        # Find relevant paragraphs
        paragraphs = text.split("\n\n")
        scored_paragraphs = []
        for para in paragraphs:
            para_words = set(para.lower().split())
            overlap = len(search_words & para_words)
            if overlap >= 2:  # at least 2 keyword matches
                scored_paragraphs.append((overlap, para.strip()))

        # Sort by relevance, take top 3
        scored_paragraphs.sort(key=lambda x: x[0], reverse=True)
        for _, para in scored_paragraphs[:3]:
            label = mat.get("label", Path(mat_path).stem) if isinstance(mat, dict) else Path(mat_path).stem
            truncated = para[:1500] if len(para) > 1500 else para
            blocks.append(f"[{label}]: {truncated}")

    if not blocks:
        return ""

    return "\n\n".join(blocks[:8])  # Cap at 8 excerpts


# ── Continuity Storage ───────────────────────────────────────────────────────

def store_chapter_continuity(
    project_slug: str,
    chapter_number: int,
    summary_text: str,
    characters_present: list[str] = None,
    open_threads: list[str] = None,
    resolved_threads: list[str] = None,
):
    """Store continuity notes for a chapter after it has been drafted.

    Called after each chapter is drafted to maintain cross-chapter continuity.

    Args:
        project_slug: Unique project identifier.
        chapter_number: The chapter number these notes apply to.
        summary_text: Brief summary of what happened in this chapter.
        characters_present: List of character names present in the chapter.
        open_threads: New narrative threads opened in this chapter.
        resolved_threads: Threads from previous chapters resolved here.
    """
    db_path = get_project_db_path(project_slug)
    project_id = _get_project_id(db_path, project_slug)

    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()

    conn = _get_conn(db_path)
    conn.execute(
        """INSERT INTO chapter_continuity
           (project_id, chapter_number, summary_text,
            characters_present, open_threads, resolved_threads, generated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            project_id,
            chapter_number,
            summary_text,
            json.dumps(characters_present or []),
            json.dumps(open_threads or []),
            json.dumps(resolved_threads or []),
            now,
        ),
    )
    conn.commit()
    conn.close()

    logger.info(
        "Stored continuity notes for '%s' chapter %d: %d chars, %d open threads",
        project_slug, chapter_number,
        len(characters_present or []),
        len(open_threads or []),
    )


def generate_chapter_continuity(
    project_slug: str,
    chapter_number: int,
    draft_text: str,
):
    """Auto-generate and store continuity notes from a chapter's draft text.

    Uses AI to extract: summary, characters present, open threads, resolved threads.
    Called automatically after each chapter draft.

    Args:
        project_slug: Unique project identifier.
        chapter_number: The chapter these notes apply to.
        draft_text: The full draft text of the chapter.
    """
    from ai_router import route

    if not draft_text or len(draft_text.split()) < 50:
        logger.warning(
            "Chapter %d draft too short for continuity extraction", chapter_number
        )
        return

    system_prompt = (
        "You are a continuity editor for a book. Read the chapter text below and extract:\n\n"
        "1. A brief summary (2-3 sentences) of what happens in this chapter\n"
        "2. Characters who appear or are mentioned significantly\n"
        "3. New narrative threads, questions, or unresolved elements introduced\n"
        "4. Any previously open threads that are resolved in this chapter\n\n"
        "Return ONLY a JSON object with:\n"
        "- summary: string\n"
        "- characters: array of character name strings\n"
        "- open_threads: array of brief thread description strings\n"
        "- resolved_threads: array of brief thread description strings\n\n"
        "No markdown, no explanation, just the JSON."
    )

    # Truncate for context window
    truncated = draft_text[:12000] if len(draft_text) > 12000 else draft_text

    try:
        result = route(
            task_type="analyze",
            messages=[{"role": "user", "content": f"Chapter {chapter_number}:\n\n{truncated}"}],
            system=system_prompt,
            entity="wiggleworm",
        )
        response_text = result.get("content", "")
    except Exception as e:
        logger.error("AI continuity extraction failed for chapter %d: %s", chapter_number, e)
        # Store a minimal continuity note
        store_chapter_continuity(
            project_slug, chapter_number,
            summary_text=f"Chapter {chapter_number} (continuity auto-extract failed)",
        )
        return

    # Parse
    try:
        cleaned = response_text.strip()
        if cleaned.startswith("```"):
            lines = cleaned.split("\n")
            lines = [line for line in lines if not line.strip().startswith("```")]
            cleaned = "\n".join(lines).strip()

        parsed = json.loads(cleaned)
    except (json.JSONDecodeError, ValueError):
        logger.error("Failed to parse continuity response for chapter %d", chapter_number)
        store_chapter_continuity(
            project_slug, chapter_number,
            summary_text=f"Chapter {chapter_number} drafted (parse error on continuity)",
        )
        return

    store_chapter_continuity(
        project_slug=project_slug,
        chapter_number=chapter_number,
        summary_text=parsed.get("summary", f"Chapter {chapter_number}"),
        characters_present=parsed.get("characters", []),
        open_threads=parsed.get("open_threads", []),
        resolved_threads=parsed.get("resolved_threads", []),
    )
