"""
Memory Bridge — connects Production Studio to the Wiggleworm FAISS memory system.
Stores production decisions, voice patterns, and learned rules into hierarchical vector memory.
All operations wrapped in try/except — memory failure NEVER blocks production.

Tiers used:
  DEPARTMENT/wiggleworm_production — cross-project production patterns
  PROJECT/production_studio        — project-specific decisions
"""
import sys
import logging
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

_memory_loaded = False


def _ensure_memory():
    """Lazy sys.path injection + import. Only runs once."""
    global _memory_loaded
    if _memory_loaded:
        return True
    try:
        import os
        prod_tools = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
        if prod_tools not in sys.path:
            sys.path.insert(0, prod_tools)
        from memory import store, query, MemoryTier  # noqa: F401
        _memory_loaded = True
        logger.info("Memory bridge: FAISS memory system loaded successfully")
        return True
    except Exception as e:
        logger.warning(f"Memory bridge: failed to load memory system: {e}")
        return False


def store_production_decision(
    project_name: str,
    stage: str,
    artifact_summary: str,
    score: float,
    decision: str,
) -> Optional[str]:
    """Store a production decision into both DEPARTMENT and PROJECT tiers."""
    try:
        if not _ensure_memory():
            return None
        from memory import store, MemoryTier

        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")
        text = (
            f"PRODUCTION {decision} {ts} | {stage} | score={score:.2f} | "
            f"project={project_name} | {artifact_summary[:200]}"
        )
        tags = ["production_decision", stage.lower(), decision.lower()]

        doc_id = store(
            text,
            tier=MemoryTier.PROJECT,
            name="production_studio",
            source=f"production_{decision.lower()}",
            tags=tags,
            entity="wiggleworm",
        )

        store(
            text,
            tier=MemoryTier.DEPARTMENT,
            name="wiggleworm_production",
            source=f"production_{decision.lower()}",
            tags=tags,
            entity="wiggleworm",
        )

        return doc_id
    except Exception as e:
        logger.warning(f"Memory bridge: store_production_decision failed: {e}")
        return None


def store_voice_insight(
    project_name: str,
    voice_score: int,
    stage: str,
    insight: str,
) -> Optional[str]:
    """Store a voice preservation insight from production."""
    try:
        if not _ensure_memory():
            return None
        from memory import store, MemoryTier

        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")
        level = "EXEMPLARY" if voice_score >= 90 else "ALERT"
        text = (
            f"VOICE {level} {ts} | score={voice_score} | {stage} | "
            f"project={project_name} | {insight[:200]}"
        )
        tags = ["voice_pattern", level.lower(), stage.lower()]

        return store(
            text,
            tier=MemoryTier.DEPARTMENT,
            name="wiggleworm_production",
            source="voice_scoring",
            tags=tags,
            entity="wiggleworm",
        )
    except Exception as e:
        logger.warning(f"Memory bridge: store_voice_insight failed: {e}")
        return None


def query_similar_productions(
    query_text: str,
    k: int = 5,
    stage: Optional[str] = None,
) -> list:
    """Search for similar past production decisions."""
    try:
        if not _ensure_memory():
            return []
        from memory import query, MemoryTier

        results = query(
            query_text,
            tiers=[MemoryTier.DEPARTMENT, MemoryTier.PROJECT],
            tier_names=["wiggleworm_production", "production_studio"],
            k=k * 2 if stage else k,
            threshold=0.3,
            entity="wiggleworm",
        )

        if stage:
            filtered = [r for r in results if stage.lower() in r.get("tags", [])]
            results = (filtered + [r for r in results if r not in filtered])[:k]

        return results[:k]
    except Exception as e:
        logger.warning(f"Memory bridge: query failed: {e}")
        return []


def build_faiss_context(stage: str, text_excerpt: str = "", k: int = 3) -> str:
    """Build a compact FAISS-sourced context block for Claude prompts."""
    try:
        if not _ensure_memory():
            return ""

        q = f"{stage} production"
        if text_excerpt:
            q += f" {text_excerpt[:200]}"

        results = query_similar_productions(q, k=k, stage=stage)
        if not results:
            return ""

        lines = ["\n=== LEARNED PRODUCTION PATTERNS (from memory) ==="]
        for r in results:
            text = r.get("text", "")[:200]
            score = r.get("score", 0)
            lines.append(f"  [{score:.2f}] {text}")
        lines.append("=== END PRODUCTION PATTERNS ===\n")
        return "\n".join(lines)
    except Exception as e:
        logger.warning(f"Memory bridge: build_faiss_context failed: {e}")
        return ""
