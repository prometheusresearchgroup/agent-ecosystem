"""
brain_bridge.py — Bridge between the Hierarchical Concept Graph and the Living Brain

Two push mechanisms:
  1. AUTOMATIC: When concepts are extracted from a project, immediately push
     roots and bridges to the Memory Cortex as insights. Leaves are not pushed
     automatically (they're too specific / noisy).

  2. CYCLED: On a schedule (aligned with the Brain's breathing cycle), push
     a digest of concept graph changes to the Cortex for deeper processing
     (cross-pollination, hypothesis generation, dreamer input).

The Brain then processes these through its 10 layers and surfaces relevant
context during sessions via the session-context hook.
"""

import json
import logging
import requests
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger("we.brain_bridge")

CORTEX_URL = "http://localhost:8101"
CORTEX_TIMEOUT = 30


# ══════════════════════════════════════════════════════════════════════════════
# 1. AUTOMATIC PUSH — On concept extraction
# ══════════════════════════════════════════════════════════════════════════════

def push_concept_to_cortex(concept: dict, project_slug: str,
                            entity_name: str = "Project Prometheus") -> bool:
    """Push a single concept (root or bridge) to the Memory Cortex.

    Only pushes roots and bridges — leaves are too granular for the brain.
    The concept becomes a memory that the Cortex can use for cross-pollination,
    hypothesis generation, and session context.

    Returns True if successfully ingested.
    """
    role = concept.get("role", "leaf")
    if role not in ("root", "bridge", "capstone"):
        return False  # Don't push leaves

    concept_name = concept.get("concept", "unnamed")
    description = concept.get("description", "")
    importance = concept.get("importance", 0.5)

    # Build insight text
    insight_text = (
        f"[{role.upper()}] {concept_name}: {description} "
        f"(project: {project_slug}, entity: {entity_name}, "
        f"importance: {importance:.1f})"
    )

    try:
        resp = requests.post(
            f"{CORTEX_URL}/ingest",
            params={
                "text": insight_text,
                "service": f"concept_graph:{project_slug}",
            },
            timeout=CORTEX_TIMEOUT,
        )
        if resp.status_code == 200:
            logger.debug("Pushed %s concept '%s' to Cortex", role, concept_name)
            return True
        else:
            logger.warning("Cortex rejected concept push: %s", resp.text)
            return False
    except Exception as e:
        logger.error("Failed to push concept to Cortex: %s", e)
        return False


def push_project_roots_to_cortex(project_slug: str,
                                   concepts: list[dict]) -> dict:
    """Push all roots and bridges from a project to the Cortex.

    Call after concept extraction completes for a project.

    Returns dict with push stats.
    """
    pushed = 0
    skipped = 0

    for concept in concepts:
        if push_concept_to_cortex(concept, project_slug):
            pushed += 1
        else:
            skipped += 1

    logger.info(
        "Pushed %d concepts to Cortex from %s (%d skipped)",
        pushed, project_slug, skipped
    )
    return {"pushed": pushed, "skipped": skipped, "project": project_slug}


# ══════════════════════════════════════════════════════════════════════════════
# 2. CYCLED PUSH — Digest for deeper processing
# ══════════════════════════════════════════════════════════════════════════════

def push_graph_digest_to_cortex() -> dict:
    """Push a digest of the hierarchical concept graph to the Cortex.

    This runs on a schedule (aligned with the Brain's breathing cycle).
    It produces a summary of:
      - New concepts since last digest
      - Cross-project connections discovered
      - Session context insights that haven't been processed
      - The current state of each project's concept graph

    The Cortex then processes this through its layers (contrarian, dreamer,
    hypothesis engine, etc.) during the DIGEST phase of the breathing cycle.
    """
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from core.hierarchical_graph import _get_conn

    conn = _get_conn()
    now = datetime.now(timezone.utc).isoformat()

    # Count nodes by role and project
    stats = {}
    rows = conn.execute("""
        SELECT gp.slug, gn.role, COUNT(*) as cnt
        FROM graph_nodes gn
        JOIN graph_projects gp ON gn.project_id = gp.id
        GROUP BY gp.slug, gn.role
        ORDER BY gp.slug, gn.role
    """).fetchall()

    for r in rows:
        slug = r["slug"]
        if slug not in stats:
            stats[slug] = {}
        stats[slug][r["role"]] = r["cnt"]

    # Count cross-project edges
    cross_edges = conn.execute(
        "SELECT COUNT(*) FROM graph_edges WHERE cross_project = 1"
    ).fetchone()[0]

    # Get recent session context entries
    recent_sessions = conn.execute("""
        SELECT session_date, topic, importance
        FROM session_context
        WHERE importance > 0.3
        ORDER BY session_date DESC
        LIMIT 10
    """).fetchall()

    conn.close()

    # Build digest text
    digest_lines = ["CONCEPT GRAPH DIGEST:"]
    for slug, role_counts in stats.items():
        total = sum(role_counts.values())
        roots = role_counts.get("root", 0)
        bridges = role_counts.get("bridge", 0)
        digest_lines.append(
            f"  {slug}: {total} concepts ({roots} roots, {bridges} bridges)"
        )
    digest_lines.append(f"  Cross-project edges: {cross_edges}")
    digest_lines.append(f"  Recent session context: {len(recent_sessions)} entries")

    digest_text = "\n".join(digest_lines)

    # Push to Cortex
    try:
        resp = requests.post(
            f"{CORTEX_URL}/ingest",
            params={
                "text": digest_text,
                "service": "concept_graph:digest",
            },
            timeout=CORTEX_TIMEOUT,
        )
        success = resp.status_code == 200
    except Exception as e:
        logger.error("Failed to push digest to Cortex: %s", e)
        success = False

    # Also trigger cross-pollination if the Cortex supports it
    try:
        requests.post(
            f"{CORTEX_URL}/trigger/cross-pollinate",
            timeout=CORTEX_TIMEOUT,
        )
        logger.info("Triggered cross-pollination on Cortex")
    except Exception:
        pass  # non-critical

    result = {
        "digest_pushed": success,
        "project_stats": stats,
        "cross_edges": cross_edges,
        "session_entries": len(recent_sessions),
        "timestamp": now,
    }

    logger.info("Graph digest pushed to Cortex: %s", result)
    return result


# ══════════════════════════════════════════════════════════════════════════════
# 3. HYPOTHESIS GENERATION — Feed the Brain's hypothesis engine
# ══════════════════════════════════════════════════════════════════════════════

def push_cross_project_hypotheses() -> dict:
    """Generate hypotheses from cross-project concept connections.

    When the concept graph finds connections between projects (e.g.,
    "dimensional overflow" in TLT connects to "amplification" in REG),
    generate hypotheses and push them to the Cortex's hypothesis engine.
    """
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from core.hierarchical_graph import _get_conn

    conn = _get_conn()

    # Find cross-project edges with their concept names
    cross_edges = conn.execute("""
        SELECT ge.*,
               gn_from.concept as from_concept, gn_from.role as from_role,
               gp_from.name as from_project,
               gn_to.concept as to_concept, gn_to.role as to_role,
               gp_to.name as to_project
        FROM graph_edges ge
        JOIN graph_nodes gn_from ON ge.from_node_id = gn_from.id
        JOIN graph_nodes gn_to ON ge.to_node_id = gn_to.id
        LEFT JOIN graph_projects gp_from ON gn_from.project_id = gp_from.id
        LEFT JOIN graph_projects gp_to ON gn_to.project_id = gp_to.id
        WHERE ge.cross_project = 1
        ORDER BY ge.weight DESC
        LIMIT 20
    """).fetchall()

    conn.close()

    hypotheses_pushed = 0
    for edge in cross_edges:
        hypothesis_text = (
            f"IF {edge['from_concept']} ({edge['from_project']}) "
            f"THEN {edge['to_concept']} ({edge['to_project']}) "
            f"may be connected through {edge['relationship']} "
            f"(weight: {edge['weight']:.2f})"
        )

        try:
            resp = requests.post(
                f"{CORTEX_URL}/hypotheses",
                json={
                    "text": hypothesis_text,
                    "source": "concept_graph:cross_project",
                    "tags": ["cross_project", edge['from_project'] or "", edge['to_project'] or ""],
                },
                timeout=CORTEX_TIMEOUT,
            )
            if resp.status_code == 200:
                hypotheses_pushed += 1
        except Exception as e:
            logger.debug("Failed to push hypothesis: %s", e)

    logger.info("Pushed %d cross-project hypotheses to Cortex", hypotheses_pushed)
    return {"hypotheses_pushed": hypotheses_pushed}


# ══════════════════════════════════════════════════════════════════════════════
# 4. FULL BRIDGE CYCLE — Run everything
# ══════════════════════════════════════════════════════════════════════════════

def run_full_bridge_cycle() -> dict:
    """Run the complete bridge cycle:
    1. Sync project concept graphs to hierarchical DB
    2. Build cross-project edges
    3. Push digest to Cortex
    4. Push cross-project hypotheses

    Call on a schedule (every 2h, aligned with Brain's breathing cycle)
    or manually at session boundaries.
    """
    from core.graph_sync import full_sync

    # Step 1+2: Sync and build edges
    sync_result = full_sync()

    # Step 3: Push digest
    digest_result = push_graph_digest_to_cortex()

    # Step 4: Push hypotheses
    hypothesis_result = push_cross_project_hypotheses()

    return {
        "sync": sync_result,
        "digest": digest_result,
        "hypotheses": hypothesis_result,
    }
