"""
Book Editing face — pipeline logic.

Connects the book editing face to the core editing modules.
Handles: manuscript ingestion, analysis, edit proposal generation,
approval workflow, and export.
"""
import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger("we.book_editing")


def _get_conn(db_path):
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def _now():
    return datetime.now(timezone.utc).isoformat()


def ingest_manuscript(project_dir: Path, source_path: str) -> dict:
    """Ingest a manuscript for editing.

    1. Copy source to original/ (locked at 444)
    2. Create working copies
    3. Compute voice profile
    4. Run 14-section analysis
    5. Extract chapters and structure
    6. Auto-export analysis DOCX

    Returns ingestion results dict.
    """
    from core.documents import setup_project_copies, read_docx_text
    from core.voice import compute_voice_profile
    from core.stage_exporter import export_stage

    db_path = project_dir / "memory.db"
    source = Path(source_path)

    if not source.exists():
        return {"error": f"Source file not found: {source_path}"}

    # Setup 3-copy structure
    copies = setup_project_copies(project_dir, source)
    logger.info("Copies created: %s", list(copies.keys()))

    # Read the manuscript text
    text = read_docx_text(source)
    word_count = len(text.split())

    # Compute voice profile
    voice_profile = compute_voice_profile(text, mode="full")

    # Store voice profile in DB
    conn = _get_conn(db_path)
    conn.execute(
        """INSERT OR REPLACE INTO voice_samples (id, label, sample_text, voice_profile_json, created_at)
           VALUES (1, 'original_manuscript', ?, ?, ?)""",
        (text[:5000], json.dumps(voice_profile), _now()),
    )
    conn.commit()
    conn.close()

    # Auto-export the ingestion summary
    summary = f"# Manuscript Ingestion Report\n\n"
    summary += f"**Source:** {source.name}\n"
    summary += f"**Words:** {word_count:,}\n"
    summary += f"**Voice Profile Baseline:** {voice_profile.get('baseline_score', 100)}\n\n"
    summary += f"## Voice Metrics\n"
    for key, val in voice_profile.items():
        if key != "characteristic_phrases" and key != "baseline_score":
            summary += f"- **{key}:** {val}\n"

    export_stage(project_dir, "Manuscript Analysis", "ingestion", summary)

    return {
        "status": "ingested",
        "word_count": word_count,
        "voice_profile": voice_profile,
        "copies": {k: str(v) for k, v in copies.items()},
    }


def propose_edits(project_dir: Path, chapter_id: int = None,
                  proposal_types: list = None) -> dict:
    """Generate edit proposals for the manuscript or a specific chapter.

    Uses the editing/proposals.py engine to generate scored proposals.
    Returns proposal summary.
    """
    # Phase 2 expansion: wire to editing/proposals.py
    # For now, return the interface
    return {
        "status": "proposal_generation",
        "chapter_id": chapter_id,
        "types": proposal_types or ["SENTENCE", "WORD_CHOICE", "GRAMMAR", "CUT"],
        "message": "Edit proposal generation ready — requires AI Router integration",
    }


def apply_approved_edits(project_dir: Path, proposal_ids: list,
                         target_copy: str = "human_approved") -> dict:
    """Apply approved edit proposals to the specified document copy.

    Uses core/documents.py apply_text_replacement for each proposal.
    """
    from core.documents import apply_text_replacement

    db_path = project_dir / "memory.db"
    conn = _get_conn(db_path)

    applied = 0
    failed = 0

    for pid in proposal_ids:
        row = conn.execute(
            "SELECT original_text, proposed_text FROM edit_proposals WHERE id=? AND status='pending'",
            (pid,),
        ).fetchone()
        if not row:
            continue

        target_path = project_dir / target_copy
        docx_files = list(target_path.glob("*.docx"))
        if not docx_files:
            failed += 1
            continue

        result = apply_text_replacement(docx_files[0], row["original_text"], row["proposed_text"])
        if result.get("matched"):
            conn.execute(
                "UPDATE edit_proposals SET status='approved', approved_at=? WHERE id=?",
                (_now(), pid),
            )
            applied += 1
        else:
            failed += 1

    conn.commit()
    conn.close()

    return {"applied": applied, "failed": failed, "total": len(proposal_ids)}


def export_current_state(project_dir: Path, copy_name: str = "human_approved") -> Path:
    """Export the current state of a document copy as a stage export DOCX."""
    from core.documents import read_docx_text
    from core.stage_exporter import export_stage

    target = project_dir / copy_name
    docx_files = list(target.glob("*.docx"))
    if not docx_files:
        return None

    text = read_docx_text(docx_files[0])
    return export_stage(project_dir, "Manuscript Edit", f"edit_pass_{copy_name}", text)
