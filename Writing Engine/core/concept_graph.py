"""
concept_graph.py — Layer 3: Structural Concept Graph for Reference Intelligence

Borrowed from the Living Brain's topological shadow index. Instead of flat
keyword chunks, this builds a GRAPH of concepts where:
  - Nodes = claims/concepts extracted from references
  - Edges = structural relationships (depends_on, extends, validates, contradicts)
  - Roles = root (foundational), bridge (connects domains), leaf (specific detail),
            capstone (synthesizes multiple inputs)

The graph ensures:
  1. Foundational concepts (roots) are ALWAYS surfaced, even if buried in text
  2. The outline generator sees the STRUCTURE, not just the content
  3. Source audits check graph coverage, not just keyword overlap
  4. Writing retrieves concepts by structural role, not just similarity

Integration:
  - Built on top of existing reference_chunks (Layer 1) and reference_claims (Layer 2)
  - Uses AI Router for concept extraction and relationship detection
  - Stores in concept_nodes and concept_edges tables
  - Provides graph-aware retrieval for outline generation and writing
"""

import json
import logging
import sqlite3
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger("we.concept_graph")


# ══════════════════════════════════════════════════════════════════════════════
# Schema
# ══════════════════════════════════════════════════════════════════════════════

def init_concept_tables(db_path: Path):
    """Create concept graph tables."""
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS concept_nodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL,
            reference_id INTEGER,
            concept TEXT NOT NULL,
            description TEXT DEFAULT '',
            role TEXT DEFAULT 'leaf',
            importance REAL DEFAULT 0.5,
            source_line TEXT DEFAULT '',
            metadata_json TEXT DEFAULT '{}',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS concept_edges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL,
            from_node_id INTEGER NOT NULL,
            to_node_id INTEGER NOT NULL,
            relationship TEXT NOT NULL,
            weight REAL DEFAULT 1.0,
            created_at TEXT NOT NULL,
            FOREIGN KEY (from_node_id) REFERENCES concept_nodes(id),
            FOREIGN KEY (to_node_id) REFERENCES concept_nodes(id)
        );

        CREATE INDEX IF NOT EXISTS idx_concept_nodes_project
            ON concept_nodes(project_id);
        CREATE INDEX IF NOT EXISTS idx_concept_nodes_role
            ON concept_nodes(role);
        CREATE INDEX IF NOT EXISTS idx_concept_edges_from
            ON concept_edges(from_node_id);
        CREATE INDEX IF NOT EXISTS idx_concept_edges_to
            ON concept_edges(to_node_id);
    """)
    conn.commit()
    conn.close()
    logger.info("Concept graph tables initialized at %s", db_path)


def _get_conn(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


# ══════════════════════════════════════════════════════════════════════════════
# Concept Extraction
# ══════════════════════════════════════════════════════════════════════════════

def extract_concepts_from_reference(db_path: Path, project_id: int,
                                      reference_id: int, content: str,
                                      title: str = "") -> list[dict]:
    """Extract structural concepts from a reference document.

    Uses AI to identify:
      - ROOT concepts (foundational axioms everything depends on)
      - BRIDGE concepts (connect two domains)
      - LEAF concepts (specific results/data)
      - CAPSTONE concepts (synthesize multiple inputs)

    Returns list of concept dicts.
    """
    import sys
    _PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
    if _PT_ROOT not in sys.path:
        sys.path.insert(0, _PT_ROOT)
    from ai_router import route

    # Truncate very long documents for the extraction call
    max_chars = 15000
    if len(content) > max_chars:
        # Take first + last portions to capture both foundations and conclusions
        content_for_ai = content[:max_chars // 2] + "\n\n[...middle truncated...]\n\n" + content[-max_chars // 2:]
    else:
        content_for_ai = content

    system_prompt = (
        "You are a knowledge architect. Extract STRUCTURAL CONCEPTS from a document.\n\n"
        "For each concept, determine:\n"
        "- concept: short name (3-8 words)\n"
        "- description: one-sentence explanation\n"
        "- role: one of:\n"
        "  'root' = foundational axiom that other concepts depend on\n"
        "  'bridge' = connects two different domains or scales\n"
        "  'leaf' = specific result, measurement, or detail\n"
        "  'capstone' = synthesizes or unifies multiple concepts\n"
        "- importance: 0.0 to 1.0 (how central is this to the document?)\n"
        "- depends_on: array of concept names this concept requires\n"
        "- source_hint: where in the document this appears (section name or line range)\n\n"
        "Extract 10-25 concepts. Prioritize FOUNDATIONAL concepts (roots) — these are\n"
        "the ideas that, if removed, would collapse the argument. A common mistake is\n"
        "to extract only the conclusions (leaves) and miss the axioms (roots).\n\n"
        "Return ONLY a JSON object with:\n"
        "- concepts: array of concept objects as described above\n"
        "No markdown, no explanation, just the JSON."
    )

    user_prompt = (
        f"Document Title: {title}\n\n"
        f"DOCUMENT CONTENT:\n{content_for_ai}"
    )

    try:
        result = route(
            task_type="analyze",
            messages=[{"role": "user", "content": user_prompt}],
            entity="basement_productions",
            system=system_prompt,
            max_tokens=8000,
        )
        response_text = result.get("content", "")

        # Clean and parse
        cleaned = response_text.strip()
        if cleaned.startswith("```"):
            lines = cleaned.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            cleaned = "\n".join(lines).strip()

        parsed = json.loads(cleaned)
        concepts = parsed.get("concepts", [])

    except Exception as e:
        logger.error("Concept extraction failed for ref %d: %s", reference_id, e)
        return []

    # Store in database
    db_path = Path(db_path)
    init_concept_tables(db_path)
    conn = _get_conn(db_path)
    now = datetime.now(timezone.utc).isoformat()

    stored_concepts = []
    concept_id_map = {}  # name → id for edge creation

    for c in concepts:
        concept_name = c.get("concept", "unnamed")
        role = c.get("role", "leaf")
        if role not in ("root", "bridge", "leaf", "capstone"):
            role = "leaf"

        conn.execute(
            """INSERT INTO concept_nodes
               (project_id, reference_id, concept, description, role,
                importance, source_line, metadata_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (project_id, reference_id, concept_name,
             c.get("description", ""), role,
             c.get("importance", 0.5),
             c.get("source_hint", ""),
             json.dumps({"depends_on": c.get("depends_on", [])}),
             now)
        )
        conn.commit()
        node_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        concept_id_map[concept_name] = node_id

        stored_concepts.append({
            "id": node_id,
            "concept": concept_name,
            "role": role,
            "importance": c.get("importance", 0.5),
        })

    # Create edges from depends_on relationships
    for c in concepts:
        concept_name = c.get("concept", "unnamed")
        from_id = concept_id_map.get(concept_name)
        if not from_id:
            continue

        for dep_name in c.get("depends_on", []):
            to_id = concept_id_map.get(dep_name)
            if to_id:
                conn.execute(
                    """INSERT INTO concept_edges
                       (project_id, from_node_id, to_node_id, relationship, weight, created_at)
                       VALUES (?, ?, ?, 'depends_on', 1.0, ?)""",
                    (project_id, from_id, to_id, now)
                )

    conn.commit()
    conn.close()

    logger.info(
        "Extracted %d concepts from ref %d (%s): %d roots, %d bridges, %d leaves, %d capstones",
        len(stored_concepts), reference_id, title,
        sum(1 for c in stored_concepts if c["role"] == "root"),
        sum(1 for c in stored_concepts if c["role"] == "bridge"),
        sum(1 for c in stored_concepts if c["role"] == "leaf"),
        sum(1 for c in stored_concepts if c["role"] == "capstone"),
    )
    return stored_concepts


# ══════════════════════════════════════════════════════════════════════════════
# Graph Queries
# ══════════════════════════════════════════════════════════════════════════════

def get_concept_graph(db_path: Path, project_id: int) -> dict:
    """Return the full concept graph for a project.

    Returns dict with:
      - nodes: list of concept dicts
      - edges: list of edge dicts
      - roots: concepts with role='root' (sorted by importance)
      - bridges: concepts with role='bridge'
      - capstones: concepts with role='capstone'
      - connectivity: {concept_name: in_degree + out_degree}
    """
    db_path = Path(db_path)
    init_concept_tables(db_path)
    conn = _get_conn(db_path)

    nodes = [dict(r) for r in conn.execute(
        "SELECT * FROM concept_nodes WHERE project_id = ? ORDER BY importance DESC",
        (project_id,)
    ).fetchall()]

    edges = [dict(r) for r in conn.execute(
        "SELECT * FROM concept_edges WHERE project_id = ?",
        (project_id,)
    ).fetchall()]

    conn.close()

    # Compute connectivity
    connectivity = {}
    for node in nodes:
        connectivity[node["id"]] = 0
    for edge in edges:
        connectivity[edge["from_node_id"]] = connectivity.get(edge["from_node_id"], 0) + 1
        connectivity[edge["to_node_id"]] = connectivity.get(edge["to_node_id"], 0) + 1

    # Sort nodes by connectivity (most connected = most important structurally)
    for node in nodes:
        node["connectivity"] = connectivity.get(node["id"], 0)

    roots = sorted([n for n in nodes if n["role"] == "root"],
                   key=lambda x: x["importance"], reverse=True)
    bridges = sorted([n for n in nodes if n["role"] == "bridge"],
                     key=lambda x: x["connectivity"], reverse=True)
    capstones = [n for n in nodes if n["role"] == "capstone"]
    leaves = [n for n in nodes if n["role"] == "leaf"]

    return {
        "nodes": nodes,
        "edges": edges,
        "roots": roots,
        "bridges": bridges,
        "capstones": capstones,
        "leaves": leaves,
        "total_nodes": len(nodes),
        "total_edges": len(edges),
    }


def get_outline_guidance(db_path: Path, project_id: int,
                         focal_document: Optional[str] = None) -> str:
    """Generate outline guidance from the concept graph.

    Walks the graph from roots outward and produces a structured
    guidance text that ensures all foundational concepts are covered.

    When focal_document is provided, the guidance is ORIENTED:
    concepts from/connected to the focal document lead, and bridges
    are labeled as NUANCES — the non-obvious connections that add
    depth and insight to the writing.

    Returns a formatted string for the outline generator.
    """
    graph = get_concept_graph(db_path, project_id)

    if not graph["nodes"]:
        return "No concept graph available. Generate concepts from references first."

    lines = []

    if focal_document:
        lines.append(f"=== FOCAL-ORIENTED CONCEPT GUIDANCE ===")
        lines.append(f"Focal document: {focal_document}")
        lines.append(f"Traversal: focal roots → nuances (bridges) → supporting evidence\n")
    else:
        lines.append("=== CONCEPT GRAPH GUIDANCE FOR OUTLINE ===\n")

    lines.append(f"Total concepts: {graph['total_nodes']} ({len(graph['roots'])} roots, "
                 f"{len(graph['bridges'])} bridges, {len(graph['leaves'])} leaves, "
                 f"{len(graph['capstones'])} capstones)\n")

    lines.append("FOUNDATIONAL CONCEPTS (MUST be covered — these are the axioms):")
    for r in graph["roots"]:
        lines.append(f"  [ROOT] {r['concept']}: {r['description']}")
        lines.append(f"         importance={r['importance']:.1f}, connectivity={r['connectivity']}")

    if focal_document:
        lines.append("\nNUANCES (bridges that connect focal concepts — these add depth):")
        lines.append("  These are the insights that aren't immediately obvious but emerge")
        lines.append("  from the connections between foundational claims. Slow down here.")
    else:
        lines.append("\nBRIDGE CONCEPTS (connect domains — critical for unification papers):")

    for b in graph["bridges"]:
        label = "NUANCE" if focal_document else "BRIDGE"
        lines.append(f"  [{label}] {b['concept']}: {b['description']}")

    lines.append("\nCAPSTONE CONCEPTS (synthesize — typically conclusion/summary material):")
    for c in graph["capstones"]:
        lines.append(f"  [CAPSTONE] {c['concept']}: {c['description']}")

    lines.append(f"\nLEAF CONCEPTS ({len(graph['leaves'])} specific results/details):")
    top_leaves = sorted(graph["leaves"], key=lambda x: x["importance"], reverse=True)[:10]
    for l in top_leaves:
        lines.append(f"  [LEAF] {l['concept']}: {l['description']}")

    lines.append(f"\n=== END {'FOCAL-ORIENTED' if focal_document else 'CONCEPT GRAPH'} GUIDANCE ===")

    return "\n".join(lines)


def build_coverage_checklist(db_path: Path, project_id: int,
                             max_roots: int = 15,
                             max_bridges: int = 10,
                             max_capstones: int = 5,
                             min_importance: float = 0.5) -> dict:
    """Build a tight, numbered checklist of MUST-INCLUDE concepts for outline generation.

    Unlike get_outline_guidance() which dumps all 290 nodes, this produces a
    TIGHT constraint list (max ~30 items) that the AI cannot triage away.
    Only the highest-importance roots and bridges are included.

    The key insight: a 200-item checklist is noise. A 25-item checklist is
    a hard constraint. Quality over quantity.

    Args:
        max_roots: Maximum root concepts to include (default 15)
        max_bridges: Maximum bridge concepts to include (default 10)
        max_capstones: Maximum capstone concepts to include (default 5)
        min_importance: Minimum importance score to qualify (default 0.5)

    Returns:
        Dict with:
        - checklist_text: formatted string for injection into system prompt
        - items: list of dicts with id, concept, role, description
        - count: number of items
    """
    graph = get_concept_graph(db_path, project_id)
    items = []

    # Filter and rank by importance, then cap
    all_roots = sorted(
        [r for r in graph.get("roots", []) if r.get("importance", 0) >= min_importance],
        key=lambda x: x.get("importance", 0), reverse=True,
    )[:max_roots]

    all_bridges = sorted(
        [b for b in graph.get("bridges", []) if b.get("importance", 0) >= min_importance],
        key=lambda x: x.get("importance", 0), reverse=True,
    )[:max_bridges]

    all_capstones = sorted(
        [c for c in graph.get("capstones", []) if c.get("importance", 0) >= min_importance],
        key=lambda x: x.get("importance", 0), reverse=True,
    )[:max_capstones]

    for r in all_roots:
        items.append({
            "id": len(items) + 1,
            "concept": r["concept"],
            "role": "ROOT",
            "description": r["description"][:120],
        })

    for b in all_bridges:
        items.append({
            "id": len(items) + 1,
            "concept": b["concept"],
            "role": "BRIDGE",
            "description": b["description"][:120],
        })

    for c in all_capstones:
        items.append({
            "id": len(items) + 1,
            "concept": c["concept"],
            "role": "CAPSTONE",
            "description": c["description"][:120],
        })

    if not items:
        return {"checklist_text": "", "items": [], "count": 0}

    # Build the checklist text — tight, numbered, prescriptive
    lines = [
        "╔══════════════════════════════════════════════════════════════╗",
        "║  MANDATORY COVERAGE CHECKLIST                              ║",
        "║  Every item below MUST appear in at least one section      ║",
        "║  or key_point. The outline will be REJECTED if any ROOT    ║",
        "║  concept is missing. This is not advisory — it is a        ║",
        "║  hard constraint.                                          ║",
        "╚══════════════════════════════════════════════════════════════╝",
        "",
    ]

    roots = [i for i in items if i["role"] == "ROOT"]
    bridges = [i for i in items if i["role"] == "BRIDGE"]
    capstones = [i for i in items if i["role"] == "CAPSTONE"]

    if roots:
        lines.append(f"ROOTS ({len(roots)} items — REQUIRED, each needs dedicated coverage):")
        for item in roots:
            lines.append(f"  □ [{item['id']}] {item['concept']}")
            lines.append(f"       {item['description']}")
        lines.append("")

    if bridges:
        lines.append(f"BRIDGES ({len(bridges)} items — REQUIRED, must connect sections):")
        for item in bridges:
            lines.append(f"  □ [{item['id']}] {item['concept']}")
            lines.append(f"       {item['description']}")
        lines.append("")

    if capstones:
        lines.append(f"CAPSTONES ({len(capstones)} items — place in discussion/conclusion):")
        for item in capstones:
            lines.append(f"  □ [{item['id']}] {item['concept']}")
        lines.append("")

    lines.append(f"TOTAL: {len(items)} concepts must be covered. After generating the outline,")
    lines.append("verify each checkbox is addressed by at least one section or key_point.")

    return {
        "checklist_text": "\n".join(lines),
        "items": items,
        "count": len(items),
    }


def verify_outline_coverage(outline: dict, checklist_items: list[dict],
                             fuzzy_threshold: float = 0.3) -> dict:
    """Deterministically verify that an outline covers all checklist items.

    Checks each checklist concept against all section headings and key_points
    using keyword overlap scoring. No AI call needed.

    Args:
        outline: The outline dict with sections[].heading and sections[].key_points
        checklist_items: List of concept dicts from build_coverage_checklist()
        fuzzy_threshold: Minimum keyword overlap ratio to count as "covered"

    Returns:
        Dict with:
        - covered: list of covered item dicts
        - missing: list of missing item dicts (these need to be added)
        - coverage_pct: percentage of items covered
        - all_covered: bool
    """
    import re as _re

    if not checklist_items:
        return {"covered": [], "missing": [], "coverage_pct": 100.0, "all_covered": True}

    # Build the full text of the outline for matching
    outline_texts = []
    for section in outline.get("sections", []):
        outline_texts.append(section.get("heading", "").lower())
        for kp in section.get("key_points", []):
            if isinstance(kp, str):
                outline_texts.append(kp.lower())

    full_outline_text = " ".join(outline_texts)

    # Extract keywords from each concept for matching
    stop_words = {
        'the', 'and', 'for', 'are', 'but', 'not', 'you', 'all', 'can', 'her',
        'was', 'one', 'our', 'out', 'has', 'had', 'its', 'that', 'this', 'with',
        'from', 'they', 'been', 'have', 'into', 'than', 'also', 'each', 'which',
        'when', 'where', 'what', 'does', 'based', 'through', 'between',
    }

    covered = []
    missing = []

    for item in checklist_items:
        concept = item["concept"].lower()
        description = item.get("description", "").lower()

        # Extract meaningful keywords (3+ chars, not stop words)
        concept_words = set(_re.findall(r'[a-z]{3,}', concept)) - stop_words
        desc_words = set(_re.findall(r'[a-z]{4,}', description)) - stop_words
        all_keywords = concept_words | desc_words

        if not all_keywords:
            covered.append(item)  # Can't check, assume covered
            continue

        # Count how many keywords appear in the outline
        hits = sum(1 for kw in all_keywords if kw in full_outline_text)
        ratio = hits / len(all_keywords) if all_keywords else 0

        # Also check for concept name as a phrase
        concept_clean = _re.sub(r'[^a-z0-9 ]', '', concept)
        phrase_match = concept_clean in full_outline_text

        if ratio >= fuzzy_threshold or phrase_match:
            item["coverage_ratio"] = round(ratio, 2)
            covered.append(item)
        else:
            item["coverage_ratio"] = round(ratio, 2)
            item["keywords_checked"] = len(all_keywords)
            item["keywords_found"] = hits
            missing.append(item)

    coverage_pct = (len(covered) / len(checklist_items) * 100) if checklist_items else 100.0

    return {
        "covered": covered,
        "missing": missing,
        "coverage_pct": round(coverage_pct, 1),
        "all_covered": len(missing) == 0,
    }


# ══════════════════════════════════════════════════════════════════════════════
# Batch Processing
# ══════════════════════════════════════════════════════════════════════════════

def build_concept_graph_for_project(db_path: Path, project_id: int) -> dict:
    """Extract concepts from ALL references and build the complete graph.

    This is the main entry point — call after all references are ingested.

    Returns the complete graph dict.
    """
    db_path = Path(db_path)
    init_concept_tables(db_path)

    # Fetch references WITH content (get_references excludes content for performance)
    conn = _get_conn(db_path)
    refs = [dict(r) for r in conn.execute(
        "SELECT id, title, content FROM references_ WHERE project_id = ?",
        (project_id,)
    ).fetchall()]
    conn.close()

    if not refs:
        logger.warning("No references found for project %d", project_id)
        return {"nodes": [], "edges": [], "total_nodes": 0}

    total_concepts = 0
    for ref in refs:
        ref_id = ref["id"]
        title = ref.get("title", "Untitled")
        content = ref.get("content", "")

        if not content:
            logger.warning("Reference %d (%s) has no content, skipping", ref_id, title)
            continue

        logger.info("Extracting concepts from: %s (ref_id=%d)", title, ref_id)
        concepts = extract_concepts_from_reference(
            db_path, project_id, ref_id, content, title
        )
        total_concepts += len(concepts)
        logger.info("  → %d concepts extracted", len(concepts))

    # Build cross-reference edges (concepts from different refs that relate)
    # This is where the graph becomes powerful — connecting concepts across documents
    _build_cross_reference_edges(db_path, project_id)

    graph = get_concept_graph(db_path, project_id)
    logger.info(
        "Concept graph complete for project %d: %d nodes, %d edges",
        project_id, graph["total_nodes"], graph["total_edges"],
    )
    return graph


def _build_cross_reference_edges(db_path: Path, project_id: int):
    """Find and create edges between concepts from DIFFERENT references.

    Uses simple name matching — if concept A from ref 1 is mentioned in
    concept B's depends_on from ref 2, create a cross-reference edge.
    """
    conn = _get_conn(db_path)

    nodes = conn.execute(
        "SELECT id, concept, metadata_json, reference_id FROM concept_nodes WHERE project_id = ?",
        (project_id,)
    ).fetchall()

    # Build name → id map
    name_to_ids = {}
    for node in nodes:
        name = node["concept"].lower().strip()
        if name not in name_to_ids:
            name_to_ids[name] = []
        name_to_ids[name].append({"id": node["id"], "ref_id": node["reference_id"]})

    now = datetime.now(timezone.utc).isoformat()
    cross_edges = 0

    for node in nodes:
        meta = node["metadata_json"]
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except (json.JSONDecodeError, TypeError):
                meta = {}

        deps = meta.get("depends_on", [])
        for dep_name in deps:
            dep_lower = dep_name.lower().strip()
            if dep_lower in name_to_ids:
                for target in name_to_ids[dep_lower]:
                    # Only create cross-reference edges (different refs)
                    if target["ref_id"] != node["reference_id"]:
                        # Check if edge already exists
                        existing = conn.execute(
                            "SELECT id FROM concept_edges WHERE from_node_id = ? AND to_node_id = ?",
                            (node["id"], target["id"])
                        ).fetchone()
                        if not existing:
                            conn.execute(
                                """INSERT INTO concept_edges
                                   (project_id, from_node_id, to_node_id, relationship, weight, created_at)
                                   VALUES (?, ?, ?, 'cross_reference', 0.8, ?)""",
                                (project_id, node["id"], target["id"], now)
                            )
                            cross_edges += 1

    conn.commit()
    conn.close()

    if cross_edges > 0:
        logger.info("Created %d cross-reference edges for project %d", cross_edges, project_id)
