"""
graph_sync.py — Sync per-project concept graphs into the hierarchical ecosystem graph
and detect cross-project / cross-entity connections.

This is the connective tissue: it takes the concept graphs built by the
Writing Engine for individual projects and wires them into the master
hierarchical graph, creating cross-project edges where concepts overlap.
"""

import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger("we.graph_sync")

_GRAPH_DB = Path("/root/rhetroiluso/Wiggle Worm Media/Productivity Tools/data/hierarchical_graph.db")


def _get_master_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_GRAPH_DB), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def sync_project_concepts(project_db_path: Path, project_slug: str,
                           source_project_id: int) -> dict:
    """Sync concepts AND edges from a per-project DB into the hierarchical master graph.

    Reads concept_nodes and concept_edges from the project's memory.db and
    copies them into the master graph_nodes and graph_edges tables, tagged
    with the project's hierarchical ID.

    Source references are resolved to document titles for focal point matching.

    Returns dict with sync stats.
    """
    project_db = Path(project_db_path)
    if not project_db.exists():
        return {"error": f"Project DB not found: {project_db}"}

    master = _get_master_conn()
    now = datetime.now(timezone.utc).isoformat()

    # Find the project in the hierarchical DB
    project_row = master.execute(
        "SELECT id, entity_id FROM graph_projects WHERE slug = ?",
        (project_slug,)
    ).fetchone()

    if not project_row:
        master.close()
        return {"error": f"Project '{project_slug}' not registered in hierarchical graph"}

    hier_project_id = project_row["id"]
    entity_id = project_row["entity_id"]

    # Read concepts and edges from per-project DB
    proj_conn = sqlite3.connect(str(project_db), timeout=10)
    proj_conn.row_factory = sqlite3.Row

    try:
        concepts = proj_conn.execute(
            "SELECT * FROM concept_nodes WHERE project_id = ?",
            (source_project_id,)
        ).fetchall()
    except sqlite3.OperationalError:
        proj_conn.close()
        master.close()
        return {"error": "No concept_nodes table in project DB"}

    # Read edges
    try:
        edges = proj_conn.execute(
            "SELECT * FROM concept_edges WHERE project_id = ?",
            (source_project_id,)
        ).fetchall()
    except sqlite3.OperationalError:
        edges = []

    # Build reference title lookup (ref_id → title) for focal point resolution
    ref_titles = {}
    try:
        refs = proj_conn.execute("SELECT id, title FROM references_").fetchall()
        for r in refs:
            ref_titles[r["id"]] = r["title"]
    except sqlite3.OperationalError:
        pass

    proj_conn.close()

    if not concepts:
        master.close()
        return {"synced": 0, "edges_synced": 0, "project": project_slug}

    # Clear existing nodes and within-project edges for this project (re-sync)
    master.execute(
        "DELETE FROM graph_edges WHERE from_node_id IN "
        "(SELECT id FROM graph_nodes WHERE project_id = ?) "
        "AND cross_project = 0",
        (hier_project_id,)
    )
    master.execute(
        "DELETE FROM graph_nodes WHERE project_id = ?",
        (hier_project_id,)
    )

    # Sync nodes — map old IDs to new hierarchical IDs
    old_to_new_id = {}
    synced = 0
    for c in concepts:
        # Resolve source_ref: use reference title instead of bare ref_id
        ref_id = c["reference_id"]
        if ref_id and ref_id in ref_titles:
            source_ref = ref_titles[ref_id]
        elif ref_id:
            source_ref = f"ref_id={ref_id}"
        else:
            source_ref = ""

        master.execute(
            """INSERT INTO graph_nodes
               (project_id, entity_id, level, concept, description, role,
                importance, connectivity, source_type, source_ref,
                metadata_json, created_at)
               VALUES (?, ?, 'project', ?, ?, ?, ?, ?, 'concept_graph', ?, ?, ?)""",
            (hier_project_id, entity_id,
             c["concept"], c["description"], c["role"],
             c["importance"], 0,
             source_ref,
             c["metadata_json"], now)
        )
        new_id = master.execute("SELECT last_insert_rowid()").fetchone()[0]
        old_to_new_id[c["id"]] = new_id
        synced += 1

    # Sync within-project edges using the ID mapping
    edges_synced = 0
    for e in edges:
        new_from = old_to_new_id.get(e["from_node_id"])
        new_to = old_to_new_id.get(e["to_node_id"])
        if new_from and new_to:
            master.execute(
                """INSERT INTO graph_edges
                   (from_node_id, to_node_id, relationship,
                    cross_project, cross_entity, weight, created_at)
                   VALUES (?, ?, ?, 0, 0, ?, ?)""",
                (new_from, new_to, e["relationship"], e["weight"], now)
            )
            edges_synced += 1

    # Update connectivity counts for synced nodes
    for old_id, new_id in old_to_new_id.items():
        count = master.execute(
            """SELECT COUNT(*) FROM graph_edges
               WHERE from_node_id = ? OR to_node_id = ?""",
            (new_id, new_id)
        ).fetchone()[0]
        master.execute(
            "UPDATE graph_nodes SET connectivity = ? WHERE id = ?",
            (count, new_id)
        )

    master.commit()
    master.close()

    logger.info("Synced %d concepts + %d edges from %s into hierarchical graph",
                synced, edges_synced, project_slug)
    return {"synced": synced, "edges_synced": edges_synced, "project": project_slug}


def build_cross_project_edges(min_similarity: float = 0.7) -> dict:
    """Detect and create edges between concepts from DIFFERENT projects.

    Uses concept name matching to find related concepts across projects.
    Two concepts from different projects are connected if:
    1. Their names share significant keyword overlap, OR
    2. One concept's description mentions the other's name

    Returns dict with edge creation stats.
    """
    master = _get_master_conn()
    now = datetime.now(timezone.utc).isoformat()

    # Get all concepts grouped by project
    all_nodes = [dict(r) for r in master.execute(
        "SELECT id, project_id, concept, description, role FROM graph_nodes"
    ).fetchall()]

    if len(all_nodes) < 2:
        master.close()
        return {"edges_created": 0, "reason": "not enough nodes"}

    # Clear old cross-project edges
    master.execute("DELETE FROM graph_edges WHERE cross_project = 1")

    # Build keyword sets for each concept
    def get_keywords(text):
        words = set(text.lower().split())
        # Remove common words
        stop = {"the", "a", "an", "is", "are", "was", "were", "be", "been",
                "and", "or", "of", "in", "to", "for", "with", "on", "at",
                "from", "by", "as", "that", "this", "it", "not", "but"}
        return words - stop

    node_keywords = {}
    for node in all_nodes:
        keywords = get_keywords(node["concept"])
        keywords |= get_keywords(node.get("description", ""))
        node_keywords[node["id"]] = {
            "keywords": keywords,
            "project_id": node["project_id"],
            "concept": node["concept"],
            "role": node["role"],
        }

    edges_created = 0

    # Compare all pairs from different projects
    node_ids = list(node_keywords.keys())
    for i in range(len(node_ids)):
        for j in range(i + 1, len(node_ids)):
            id_a = node_ids[i]
            id_b = node_ids[j]
            a = node_keywords[id_a]
            b = node_keywords[id_b]

            # Skip same project
            if a["project_id"] == b["project_id"]:
                continue

            # Calculate keyword overlap
            overlap = a["keywords"] & b["keywords"]
            if not overlap:
                continue

            union = a["keywords"] | b["keywords"]
            similarity = len(overlap) / len(union) if union else 0

            if similarity >= min_similarity:
                # Strong match — create edge
                relationship = "cross_reference"
                weight = similarity

                # Check for specific relationship types
                a_lower = a["concept"].lower()
                b_lower = b["concept"].lower()
                if a_lower in b["concept"].lower() or b_lower in a["concept"].lower():
                    relationship = "same_concept"
                    weight = 1.0

                master.execute(
                    """INSERT INTO graph_edges
                       (from_node_id, to_node_id, relationship,
                        cross_project, cross_entity, weight, created_at)
                       VALUES (?, ?, ?, 1, ?, ?, ?)""",
                    (id_a, id_b, relationship,
                     1 if a["project_id"] != b["project_id"] else 0,
                     weight, now)
                )
                edges_created += 1

    # Also create edges based on concept name appearing in other concepts' descriptions
    for i in range(len(node_ids)):
        for j in range(len(node_ids)):
            if i == j:
                continue
            id_a = node_ids[i]
            id_b = node_ids[j]
            a = node_keywords[id_a]
            b = node_keywords[id_b]

            if a["project_id"] == b["project_id"]:
                continue

            # Check if concept A's name appears in concept B's keywords
            a_name_words = set(a["concept"].lower().split())
            if len(a_name_words) >= 2 and a_name_words.issubset(b["keywords"]):
                # A is mentioned in B's context
                existing = master.execute(
                    "SELECT id FROM graph_edges WHERE from_node_id = ? AND to_node_id = ?",
                    (id_b, id_a)
                ).fetchone()
                if not existing:
                    master.execute(
                        """INSERT INTO graph_edges
                           (from_node_id, to_node_id, relationship,
                            cross_project, cross_entity, weight, created_at)
                           VALUES (?, ?, 'references', 1, 0, 0.6, ?)""",
                        (id_b, id_a, now)
                    )
                    edges_created += 1

    master.commit()

    # Update connectivity counts
    for node_id in node_ids:
        count = master.execute(
            """SELECT COUNT(*) FROM graph_edges
               WHERE from_node_id = ? OR to_node_id = ?""",
            (node_id, node_id)
        ).fetchone()[0]
        master.execute(
            "UPDATE graph_nodes SET connectivity = ? WHERE id = ?",
            (count, node_id)
        )

    master.commit()
    master.close()

    logger.info("Created %d cross-project edges", edges_created)
    return {"edges_created": edges_created}


def full_sync() -> dict:
    """Full sync: sync all known project concept graphs + build cross edges.

    Scans for all project DBs that have concept_nodes tables and syncs them.
    Then builds cross-project edges.

    Returns comprehensive stats.
    """
    from core.hierarchical_graph import bootstrap_ecosystem, ingest_session_logs

    # Ensure ecosystem is registered
    bootstrap_ecosystem()

    master = _get_master_conn()
    projects = [dict(r) for r in master.execute(
        "SELECT id, slug, path FROM graph_projects"
    ).fetchall()]
    master.close()

    # Known project DB locations
    WE_PROJECTS = Path("/root/rhetroiluso/Wiggle Worm Media/Productivity Tools/Writing Engine/projects")
    WE_DB = Path("/root/rhetroiluso/Wiggle Worm Media/Productivity Tools/Writing Engine/data/writing_engine.db")

    # Build WE slug → hierarchical slug mapping from writing_engine.db
    we_to_hier = {}
    if WE_DB.exists():
        we_conn = sqlite3.connect(str(WE_DB), timeout=10)
        we_conn.row_factory = sqlite3.Row
        try:
            we_projects = we_conn.execute("SELECT slug, name FROM projects WHERE status = 'active'").fetchall()
            for wp in we_projects:
                we_slug = wp["slug"]
                we_name = wp["name"].lower()
                # Match WE projects to hierarchical projects by name similarity
                for hp in projects:
                    hp_name = hp.get("slug", "").replace("_", " ")
                    if (hp_name in we_name or we_name in hp_name or
                        any(kw in we_name for kw in hp_name.split() if len(kw) > 3)):
                        we_to_hier[we_slug] = hp["slug"]
                        break
        except sqlite3.OperationalError:
            pass
        we_conn.close()

    sync_results = []
    synced_hier_slugs = set()

    # First: scan all WE project directories for memory.db with concept_nodes
    if WE_PROJECTS.exists():
        master2 = _get_master_conn()
        for proj_dir in WE_PROJECTS.iterdir():
            if not proj_dir.is_dir():
                continue
            we_db = proj_dir / "memory.db"
            if not we_db.exists():
                continue

            we_slug = proj_dir.name
            # Map to hierarchical slug
            hier_slug = we_to_hier.get(we_slug, we_slug)

            # Check if this hier_slug exists in the hierarchical DB
            hier_match = master2.execute(
                "SELECT id FROM graph_projects WHERE slug = ?", (hier_slug,)
            ).fetchone()
            if not hier_match:
                continue

            proj_conn = sqlite3.connect(str(we_db), timeout=10)
            proj_conn.row_factory = sqlite3.Row
            try:
                sample = proj_conn.execute(
                    "SELECT DISTINCT project_id FROM concept_nodes LIMIT 1"
                ).fetchone()
                if sample:
                    source_pid = sample[0]
                    proj_conn.close()
                    result = sync_project_concepts(we_db, hier_slug, source_pid)
                    sync_results.append(result)
                    synced_hier_slugs.add(hier_slug)
                    logger.info("Synced %s (from WE %s): %s", hier_slug, we_slug, result)
                else:
                    proj_conn.close()
            except sqlite3.OperationalError:
                proj_conn.close()
        master2.close()

    # Second: check hierarchical project paths for any remaining
    for proj in projects:
        if proj["slug"] in synced_hier_slugs:
            continue
        we_db = WE_PROJECTS / proj["slug"] / "memory.db"
        if we_db.exists():
            proj_conn = sqlite3.connect(str(we_db), timeout=10)
            proj_conn.row_factory = sqlite3.Row
            try:
                sample = proj_conn.execute(
                    "SELECT DISTINCT project_id FROM concept_nodes LIMIT 1"
                ).fetchone()
                if sample:
                    source_pid = sample[0]
                    proj_conn.close()
                    result = sync_project_concepts(we_db, proj["slug"], source_pid)
                    sync_results.append(result)
                    logger.info("Synced %s: %s", proj["slug"], result)
                else:
                    proj_conn.close()
            except sqlite3.OperationalError:
                proj_conn.close()

    # Build cross-project edges
    cross_result = build_cross_project_edges(min_similarity=0.5)

    # Ingest latest session logs
    n_sessions = ingest_session_logs()

    return {
        "projects_synced": sync_results,
        "cross_project_edges": cross_result,
        "session_entries_added": n_sessions,
    }
