"""
Memory Bridge — connects the book editing system to the Wiggleworm FAISS memory system.

Stores editorial decisions, voice patterns, and learned rules into hierarchical vector memory,
enabling cross-project learning and richer context injection into Claude prompts.

All operations are wrapped in try/except — memory failure NEVER blocks editing.

Tiers used:
  DEPARTMENT/wiggleworm_editing — cross-project editorial patterns, voice rules
  PROJECT/book_editor           — project-specific decisions, rationales, continuity patterns
"""

import sys
import logging
from datetime import datetime, timezone
from typing import Optional

import requests

logger = logging.getLogger(__name__)

CORTEX_URL = "http://localhost:8101/ingest"


def publish_to_cortex(event_type: str, data: dict) -> None:
    """Fire-and-forget publish to Memory Cortex (port 8101).

    Never blocks or raises — failures are logged and swallowed.
    """
    try:
        summary_parts = [f"[book_editor:{event_type}]"]
        for key, value in data.items():
            summary_parts.append(f"{key}={value}")
        text = " | ".join(summary_parts)

        tags = ["book_editor", event_type]
        if "proposal_type" in data:
            tags.append(data["proposal_type"].lower())
        if "decision" in data:
            tags.append(data["decision"].lower())

        requests.post(
            CORTEX_URL,
            params={
                "text": text[:2000],
                "service": "book_editor",
                "tags": ",".join(tags),
            },
            timeout=3,
        )
        logger.info("Published %s event to Memory Cortex", event_type)
    except Exception:
        logger.warning("Failed to publish %s to Memory Cortex", event_type, exc_info=True)


# ── Lazy import of memory package ────────────────────────────────────────────

_memory_loaded = False


def _ensure_memory():
    """Lazy sys.path injection + import. Only runs once."""
    global _memory_loaded
    if _memory_loaded:
        return True
    try:
        import os
        prod_tools = os.path.normpath(os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "..", "..", "..", "..", "Productivity Tools",
        ))
        if prod_tools not in sys.path:
            sys.path.insert(0, prod_tools)
        from memory import store, query, MemoryTier  # noqa: F401
        _memory_loaded = True
        logger.info("Memory bridge: FAISS memory system loaded successfully")
        return True
    except Exception as e:
        logger.warning(f"Memory bridge: failed to load memory system: {e}")
        return False


# ── Store: editorial decision (on approve/reject) ───────────────────────────

def store_edit_decision(
    project_name: str,
    proposal_type: str,
    original_text: str,
    proposed_text: str,
    rationale: str,
    voice_score: int,
    decision: str,  # "APPROVED" or "REJECTED"
    approved_by: str = "",
) -> Optional[str]:
    """
    Store an editorial decision into both DEPARTMENT and PROJECT tiers.
    This is the core learning signal — what was approved, what was rejected, and why.
    """
    try:
        if not _ensure_memory():
            return None
        from memory import store, MemoryTier

        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")
        orig_snippet = original_text[:80].replace("\n", " ")
        prop_snippet = proposed_text[:80].replace("\n", " ") if proposed_text else "[DELETE]"

        text = (
            f"EDIT {decision} {ts} | {proposal_type} | voice_score={voice_score} | "
            f"project={project_name} | "
            f'Original: "{orig_snippet}..." | '
            f'Proposed: "{prop_snippet}..." | '
            f"Rationale: {rationale[:150]}"
        )

        tags = ["edit_decision", proposal_type.lower(), decision.lower()]

        # Store in PROJECT tier (project-specific learning)
        doc_id = store(
            text,
            tier=MemoryTier.PROJECT,
            name="book_editor",
            source=f"edit_{decision.lower()}",
            tags=tags,
            entity="wiggleworm",
        )

        # Also store in DEPARTMENT tier (cross-project patterns)
        store(
            text,
            tier=MemoryTier.DEPARTMENT,
            name="wiggleworm_editing",
            source=f"edit_{decision.lower()}",
            tags=tags,
            entity="wiggleworm",
        )

        # Publish to Memory Cortex (fire-and-forget)
        publish_to_cortex("edit_decision", {
            "project": project_name,
            "proposal_type": proposal_type,
            "decision": decision,
            "voice_score": voice_score,
            "rationale": rationale[:150],
        })

        return doc_id
    except Exception as e:
        logger.warning(f"Memory bridge: store_edit_decision failed: {e}")
        return None


# ── Store: voice pattern insight ─────────────────────────────────────────────

def store_voice_insight(
    project_name: str,
    voice_score: int,
    proposal_type: str,
    insight: str,
) -> Optional[str]:
    """
    Store a voice preservation insight (e.g., patterns that consistently
    score high or low). Called when voice score is notably high (≥90) or low (<70).
    """
    try:
        if not _ensure_memory():
            return None
        from memory import store, MemoryTier

        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")
        level = "EXEMPLARY" if voice_score >= 90 else "ALERT"
        text = (
            f"VOICE {level} {ts} | score={voice_score} | {proposal_type} | "
            f"project={project_name} | {insight[:200]}"
        )
        tags = ["voice_pattern", level.lower(), proposal_type.lower()]

        doc_id = store(
            text,
            tier=MemoryTier.DEPARTMENT,
            name="wiggleworm_editing",
            source="voice_scoring",
            tags=tags,
            entity="wiggleworm",
        )

        # Publish to Memory Cortex (fire-and-forget)
        publish_to_cortex("voice_insight", {
            "project": project_name,
            "proposal_type": proposal_type,
            "voice_score": voice_score,
            "level": level,
            "insight": insight[:200],
        })

        return doc_id
    except Exception as e:
        logger.warning(f"Memory bridge: store_voice_insight failed: {e}")
        return None


# ── Query: similar edit decisions ────────────────────────────────────────────

def query_similar_edits(
    query_text: str,
    k: int = 5,
    proposal_type: Optional[str] = None,
) -> list[dict]:
    """
    Search for similar past editorial decisions across all projects.
    Used to enrich proposal generation context.
    """
    try:
        if not _ensure_memory():
            return []
        from memory import query, MemoryTier

        # Search both department (cross-project) and project (this editor) tiers
        results = query(
            query_text,
            tiers=[MemoryTier.DEPARTMENT, MemoryTier.PROJECT],
            tier_names=["wiggleworm_editing", "book_editor"],
            k=k * 2 if proposal_type else k,
            threshold=0.3,
            entity="wiggleworm",
        )

        if proposal_type:
            filtered = [r for r in results if proposal_type.lower() in r.get("tags", [])]
            results = (filtered + [r for r in results if r not in filtered])[:k]

        return results[:k]
    except Exception as e:
        logger.warning(f"Memory bridge: query_similar_edits failed: {e}")
        return []


# ── Build memory context block for Claude prompts ───────────────────────────

def build_faiss_context(
    proposal_type: str,
    manuscript_excerpt: str = "",
    k: int = 3,
) -> str:
    """
    Build a compact FAISS-sourced context block to inject into Claude prompts
    alongside the existing build_project_memory() SQL-sourced context.

    Returns a string block or empty string if no relevant memories found.
    """
    try:
        if not _ensure_memory():
            return ""

        # Build a query that combines proposal type and manuscript context
        query = f"{proposal_type} edit"
        if manuscript_excerpt:
            query += f" {manuscript_excerpt[:200]}"

        results = query_similar_edits(query, k=k, proposal_type=proposal_type)
        if not results:
            return ""

        lines = ["\n=== LEARNED EDITORIAL PATTERNS (from memory) ==="]
        for r in results:
            text = r.get("text", "")[:200]
            score = r.get("score", 0)
            lines.append(f"  [{score:.2f}] {text}")
        lines.append("=== END EDITORIAL PATTERNS ===\n")
        return "\n".join(lines)
    except Exception as e:
        logger.warning(f"Memory bridge: build_faiss_context failed: {e}")
        return ""


# ── Outcome recording (tracks what edits ultimately worked) ─────────────────

def record_edit_outcome(
    memory_uuid: str,
    outcome_type: str,
    score: float = 0.0,
    details: str = "",
) -> None:
    """Record real-world feedback on an editorial decision.

    outcome_type: "kept" (edit survived final review), "reverted" (edit was undone),
                  "improved" (edit was further refined), "praised" (author liked it)
    score: quality metric (e.g. voice score delta, reader feedback score)
    """
    try:
        if not _ensure_memory():
            return
        from memory import record_outcome, MemoryTier

        record_outcome(
            memory_uuid=memory_uuid,
            outcome_type=outcome_type,
            score=score,
            details=details,
            tier=MemoryTier.PROJECT,
            name="book_editor",
        )
        record_outcome(
            memory_uuid=memory_uuid,
            outcome_type=outcome_type,
            score=score,
            details=details,
            tier=MemoryTier.DEPARTMENT,
            name="wiggleworm_editing",
        )
        logger.info(f"Memory bridge: recorded edit outcome {outcome_type} (score={score})")
    except Exception as e:
        logger.warning(f"Memory bridge: record_edit_outcome failed: {e}")


def extract_editing_lessons() -> list[dict]:
    """Synthesize patterns from accumulated editorial outcomes.

    Call periodically (e.g. after each editing pass or weekly).
    """
    try:
        if not _ensure_memory():
            return []
        from memory import extract_lessons, MemoryTier

        dept_lessons = extract_lessons(
            MemoryTier.DEPARTMENT, name="wiggleworm_editing", min_outcomes=3
        )
        proj_lessons = extract_lessons(
            MemoryTier.PROJECT, name="book_editor", min_outcomes=3
        )
        all_lessons = dept_lessons + proj_lessons
        if all_lessons:
            logger.info(f"Memory bridge: extracted {len(all_lessons)} new editing lessons")
        return all_lessons
    except Exception as e:
        logger.warning(f"Memory bridge: extract_editing_lessons failed: {e}")
        return []
