"""
hierarchical_graph.py — Hierarchical Concept Graph with Bidirectional Scale Filtering
and Session Context Integration

Architecture:
  MASTER GRAPH (ecosystem-wide)
  ├── ENTITY: Wiggleworm Media
  │   ├── PROJECT: Productivity Tools
  │   ├── PROJECT: Content Pipeline
  │   └── ...
  ├── ENTITY: Project Prometheus
  │   ├── PROJECT: Time Ledger Theory
  │   ├── PROJECT: Living Brain
  │   ├── PROJECT: Harmonic Parallel Compute
  │   └── PROJECT: Resonant Energy Generator
  └── ENTITY: Market App
      └── PROJECT: Trading Bot

Each level has its own concept graph. Queries can:
  - FILTER DOWN: from master → entity → project → specific concept
  - FILTER UP: from a specific concept → what project/entity it belongs to
    → what other projects/entities connect to it

Session JSON Integration:
  Session logs contain conversations with undocumented insights.
  The system ingests session JSONs, extracts key discussion points,
  and surfaces them as COMPANION CONTEXT alongside project queries.

  "You're working on Project X. Here's what was discussed in sessions
   that's directly relevant to this work."

Usage:
  from core.hierarchical_graph import HierarchicalGraph
  hg = HierarchicalGraph()

  # Query for a project
  context = hg.get_project_context("time_ledger_theory")
  # Returns: project roots + bridges + relevant session discussions

  # Filter UP: what connects to this concept across the ecosystem?
  connections = hg.filter_up("C_potential", from_project="time_ledger_theory")
  # Returns: REG amplification, HPC resonance, etc.

  # Filter DOWN: what in this entity is relevant to this topic?
  details = hg.filter_down("dimensional_overflow", entity="prometheus")
  # Returns: TLT overflow tests + REG 3D results + HPC stochastic resonance

  # Session companion: what did we discuss about this?
  companion = hg.get_session_companion("pentagonal_frustration")
  # Returns: session excerpts where this was discussed, with context
"""

import json
import logging
import sqlite3
import hashlib
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger("we.hierarchical_graph")

# Paths
_ECOSYSTEM_ROOT = Path("/root/rhetroiluso")
_CONTEXT_LOGS = _ECOSYSTEM_ROOT / "context"
_GRAPH_DB = _ECOSYSTEM_ROOT / "Wiggle Worm Media/Productivity Tools/data/hierarchical_graph.db"


# ══════════════════════════════════════════════════════════════════════════════
# Schema
# ══════════════════════════════════════════════════════════════════════════════

def init_hierarchical_db():
    """Create the hierarchical graph database."""
    _GRAPH_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_GRAPH_DB), timeout=10)
    conn.executescript("""
        -- Entities (companies/projects at the top level)
        CREATE TABLE IF NOT EXISTS entities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            entity_type TEXT DEFAULT 'entity',
            path TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );

        -- Projects within entities
        CREATE TABLE IF NOT EXISTS graph_projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            slug TEXT NOT NULL,
            path TEXT DEFAULT '',
            focal_document TEXT DEFAULT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (entity_id) REFERENCES entities(id)
        );

        -- Concept nodes (shared across all levels)
        CREATE TABLE IF NOT EXISTS graph_nodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER,
            entity_id INTEGER,
            level TEXT DEFAULT 'project',
            concept TEXT NOT NULL,
            description TEXT DEFAULT '',
            role TEXT DEFAULT 'leaf',
            importance REAL DEFAULT 0.5,
            connectivity INTEGER DEFAULT 0,
            source_type TEXT DEFAULT 'document',
            source_ref TEXT DEFAULT '',
            metadata_json TEXT DEFAULT '{}',
            created_at TEXT NOT NULL
        );

        -- Edges between concepts (within and across projects)
        CREATE TABLE IF NOT EXISTS graph_edges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            from_node_id INTEGER NOT NULL,
            to_node_id INTEGER NOT NULL,
            relationship TEXT NOT NULL,
            cross_project INTEGER DEFAULT 0,
            cross_entity INTEGER DEFAULT 0,
            weight REAL DEFAULT 1.0,
            created_at TEXT NOT NULL,
            FOREIGN KEY (from_node_id) REFERENCES graph_nodes(id),
            FOREIGN KEY (to_node_id) REFERENCES graph_nodes(id)
        );

        -- Session context entries (from session JSON logs)
        CREATE TABLE IF NOT EXISTS session_context (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_date TEXT NOT NULL,
            session_file TEXT NOT NULL,
            topic TEXT NOT NULL,
            context_text TEXT NOT NULL,
            relevance_tags TEXT DEFAULT '[]',
            project_refs TEXT DEFAULT '[]',
            importance REAL DEFAULT 0.5,
            content_hash TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );

        -- Indexes
        CREATE INDEX IF NOT EXISTS idx_gnodes_project ON graph_nodes(project_id);
        CREATE INDEX IF NOT EXISTS idx_gnodes_entity ON graph_nodes(entity_id);
        CREATE INDEX IF NOT EXISTS idx_gnodes_role ON graph_nodes(role);
        CREATE INDEX IF NOT EXISTS idx_gnodes_concept ON graph_nodes(concept);
        CREATE INDEX IF NOT EXISTS idx_gedges_from ON graph_edges(from_node_id);
        CREATE INDEX IF NOT EXISTS idx_gedges_to ON graph_edges(to_node_id);
        CREATE INDEX IF NOT EXISTS idx_gedges_cross ON graph_edges(cross_project);
        CREATE INDEX IF NOT EXISTS idx_session_topic ON session_context(topic);
        CREATE INDEX IF NOT EXISTS idx_session_date ON session_context(session_date);
    """)
    conn.commit()
    conn.close()
    logger.info("Hierarchical graph DB initialized at %s", _GRAPH_DB)


def _get_conn() -> sqlite3.Connection:
    init_hierarchical_db()
    conn = sqlite3.connect(str(_GRAPH_DB), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    # Migrate: add focal_document if missing
    cols = [r[1] for r in conn.execute("PRAGMA table_info(graph_projects)").fetchall()]
    if "focal_document" not in cols:
        conn.execute("ALTER TABLE graph_projects ADD COLUMN focal_document TEXT DEFAULT NULL")
        conn.commit()
    return conn


# ══════════════════════════════════════════════════════════════════════════════
# Focal Point
# ══════════════════════════════════════════════════════════════════════════════

def set_focal_point(project_slug: str, document_path: str) -> bool:
    """Set the focal document for a project.

    The focal document orients the concept graph traversal. When set,
    get_project_context() returns concepts ordered by their relationship
    to the focal document's concepts — roots first, then bridges (nuances),
    then supporting leaves.

    Args:
        project_slug: Project slug (e.g., "time_ledger_theory")
        document_path: Path to the focal document (e.g., "theory.txt")

    Returns True if set successfully.
    """
    conn = _get_conn()
    project = conn.execute(
        "SELECT id FROM graph_projects WHERE slug = ?", (project_slug,)
    ).fetchone()
    if not project:
        conn.close()
        logger.warning("Project not found: %s", project_slug)
        return False

    conn.execute(
        "UPDATE graph_projects SET focal_document = ? WHERE slug = ?",
        (document_path, project_slug)
    )
    conn.commit()
    conn.close()
    logger.info("Focal point set for %s: %s", project_slug, document_path)
    return True


def get_focal_point(project_slug: str) -> Optional[str]:
    """Get the focal document for a project, if set."""
    conn = _get_conn()
    row = conn.execute(
        "SELECT focal_document FROM graph_projects WHERE slug = ?",
        (project_slug,)
    ).fetchone()
    conn.close()
    return row["focal_document"] if row and row["focal_document"] else None


# ══════════════════════════════════════════════════════════════════════════════
# Session JSON Ingestion
# ══════════════════════════════════════════════════════════════════════════════

def ingest_session_logs(context_dir: Optional[Path] = None, max_files: int = 30):
    """Ingest session JSON/markdown logs and extract key discussion points.

    Scans the context directory for CLAUDE_YYYY-MM-DD.md files and extracts
    user requests, key discussions, and insights that may not have been
    formally documented elsewhere.

    Returns count of new entries added.
    """
    if context_dir is None:
        context_dir = _CONTEXT_LOGS

    context_dir = Path(context_dir)
    if not context_dir.exists():
        logger.warning("Context directory not found: %s", context_dir)
        return 0

    # Find session files
    session_files = sorted(
        context_dir.glob("CLAUDE_*.md"),
        key=lambda f: f.name,
        reverse=True  # newest first
    )[:max_files]

    if not session_files:
        logger.info("No session files found in %s", context_dir)
        return 0

    conn = _get_conn()
    now = datetime.now(timezone.utc).isoformat()
    new_count = 0

    for sf in session_files:
        # Check if already ingested
        content = sf.read_text(encoding="utf-8", errors="replace")
        content_hash = hashlib.sha256(content.encode()).hexdigest()

        existing = conn.execute(
            "SELECT id FROM session_context WHERE content_hash = ?",
            (content_hash,)
        ).fetchone()
        if existing:
            continue  # already ingested this version

        # Extract session date from filename
        date_match = re.search(r'(\d{4}-\d{2}-\d{2})', sf.name)
        session_date = date_match.group(1) if date_match else "unknown"

        # Extract user requests (the most valuable part)
        user_requests = []
        lines = content.split("\n")
        in_requests = False
        current_request = []

        for line in lines:
            if "## User Requests" in line:
                in_requests = True
                continue
            if in_requests and line.startswith("## ") and "User Requests" not in line:
                in_requests = False
                if current_request:
                    user_requests.append(" ".join(current_request))
                    current_request = []
                continue
            if in_requests and line.strip():
                # Extract the actual request text (after timestamp)
                cleaned = re.sub(r'^\*\*\d{2}:\d{2}\*\*\s*—?\s*', '', line.strip())
                if cleaned and not cleaned.startswith("<task-notification"):
                    current_request.append(cleaned)
                elif current_request:
                    user_requests.append(" ".join(current_request))
                    current_request = []

        if current_request:
            user_requests.append(" ".join(current_request))

        # Store each substantial user request as a session context entry
        for req in user_requests:
            if len(req) < 30:  # skip very short entries
                continue

            # Determine project relevance from keywords
            project_refs = []
            relevance_tags = []

            if any(kw in req.lower() for kw in ["tlt", "theory", "cipher", "phi", "fibonacci",
                                                   "decoherence", "c_potential", "overflow",
                                                   "hexagonal", "pentagonal"]):
                project_refs.append("time_ledger_theory")
                relevance_tags.append("physics_theory")

            if any(kw in req.lower() for kw in ["trading", "bot", "drift", "solana",
                                                   "strategy", "scalper"]):
                project_refs.append("trading_bot")
                relevance_tags.append("trading")

            if any(kw in req.lower() for kw in ["reg", "resonant", "amplification",
                                                   "containment", "s7", "sphere"]):
                project_refs.append("resonant_energy")
                relevance_tags.append("engineering")

            if any(kw in req.lower() for kw in ["hpc", "harmonic", "parallel",
                                                   "stochastic", "gate"]):
                project_refs.append("harmonic_compute")
                relevance_tags.append("computation")

            if any(kw in req.lower() for kw in ["book", "writing", "article",
                                                   "publish", "edit"]):
                project_refs.append("writing_engine")
                relevance_tags.append("content")

            if any(kw in req.lower() for kw in ["memory", "cortex", "faiss",
                                                   "dreamer", "hypothesis"]):
                project_refs.append("living_brain")
                relevance_tags.append("ai_memory")

            if any(kw in req.lower() for kw in ["24-cell", "24cell", "4d_engine",
                                                   "isoclinic", "clifford", "sqrt(3)",
                                                   "sqrt3", "4d research", "dual orientation",
                                                   "form_a", "form_b", "schlafli",
                                                   "f4 family", "d4 lattice"]):
                project_refs.append("4d_research")
                relevance_tags.append("4d_geometry")

            if any(kw in req.lower() for kw in ["cipher", "compass", "periodic table",
                                                   "alchemical", "archetype", "alchemy",
                                                   "prescriptive", "coordination number",
                                                   "compton frequency", "cone map",
                                                   "conical map", "lattice constant",
                                                   "melting point", "amplitude model"]):
                project_refs.append("alchemical_geometry")
                relevance_tags.append("materials_geometry")

            # Compute importance (longer + more project refs = more important)
            importance = min(1.0, len(req) / 500 + len(project_refs) * 0.2)

            # Extract a topic summary (first 100 chars or first sentence)
            topic = req[:100].rsplit(" ", 1)[0] if len(req) > 100 else req

            conn.execute(
                """INSERT INTO session_context
                   (session_date, session_file, topic, context_text,
                    relevance_tags, project_refs, importance, content_hash, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (session_date, sf.name, topic, req,
                 json.dumps(relevance_tags), json.dumps(project_refs),
                 importance, content_hash, now)
            )
            new_count += 1

        # Update the hash for this file (so we don't re-process unchanged files)
        # Store a marker with the file's hash
        conn.execute(
            """INSERT OR REPLACE INTO session_context
               (session_date, session_file, topic, context_text,
                relevance_tags, project_refs, importance, content_hash, created_at)
               VALUES (?, ?, ?, ?, '[]', '[]', 0, ?, ?)""",
            (session_date, sf.name, f"__file_marker__{sf.name}",
             f"File marker for {sf.name}", content_hash, now)
        )

    conn.commit()
    conn.close()

    logger.info("Ingested %d session context entries from %d files", new_count, len(session_files))
    return new_count


# ══════════════════════════════════════════════════════════════════════════════
# Bidirectional Scale Filtering
# ══════════════════════════════════════════════════════════════════════════════

def filter_down(topic: str, entity: Optional[str] = None,
                project: Optional[str] = None, max_results: int = 20) -> dict:
    """Filter DOWN from master → entity → project → specific concepts.

    Given a topic, find all relevant concepts at the specified level
    and below.

    Returns dict with matching concepts organized by level.
    """
    conn = _get_conn()

    # Search concept nodes by topic keyword
    keywords = [kw.strip().lower() for kw in topic.split() if len(kw.strip()) > 2]
    if not keywords:
        conn.close()
        return {"matches": [], "session_companion": []}

    # Build search conditions
    conditions = " OR ".join(["LOWER(concept) LIKE ? OR LOWER(description) LIKE ?"] * len(keywords))
    params = []
    for kw in keywords:
        params.extend([f"%{kw}%", f"%{kw}%"])

    query = f"""
        SELECT gn.*, gp.name as project_name, gp.slug as project_slug,
               e.name as entity_name
        FROM graph_nodes gn
        LEFT JOIN graph_projects gp ON gn.project_id = gp.id
        LEFT JOIN entities e ON gn.entity_id = e.id
        WHERE ({conditions})
        ORDER BY gn.importance DESC, gn.connectivity DESC
        LIMIT ?
    """
    params.append(max_results)

    rows = conn.execute(query, params).fetchall()
    matches = [dict(r) for r in rows]

    # Also get session companion context
    session_companion = _get_session_companion(conn, topic, max_results=5)

    conn.close()

    return {
        "topic": topic,
        "matches": matches,
        "session_companion": session_companion,
        "total_matches": len(matches),
    }


def filter_up(concept: str, from_project: Optional[str] = None,
              max_results: int = 15) -> dict:
    """Filter UP from a specific concept → project → entity → ecosystem.

    Given a concept, find what connects to it across the ecosystem.

    Returns dict with the concept's connections at each level.
    """
    conn = _get_conn()

    # Find the concept node
    if from_project:
        nodes = conn.execute(
            """SELECT gn.* FROM graph_nodes gn
               JOIN graph_projects gp ON gn.project_id = gp.id
               WHERE LOWER(gn.concept) LIKE ? AND gp.slug = ?""",
            (f"%{concept.lower()}%", from_project)
        ).fetchall()
    else:
        nodes = conn.execute(
            "SELECT * FROM graph_nodes WHERE LOWER(concept) LIKE ?",
            (f"%{concept.lower()}%",)
        ).fetchall()

    if not nodes:
        conn.close()
        return {"concept": concept, "found": False, "connections": []}

    # Find all edges connected to these nodes
    node_ids = [n["id"] for n in nodes]
    placeholders = ",".join(["?"] * len(node_ids))

    edges = conn.execute(
        f"""SELECT ge.*,
               gn_from.concept as from_concept, gn_from.role as from_role,
               gn_to.concept as to_concept, gn_to.role as to_role
            FROM graph_edges ge
            JOIN graph_nodes gn_from ON ge.from_node_id = gn_from.id
            JOIN graph_nodes gn_to ON ge.to_node_id = gn_to.id
            WHERE ge.from_node_id IN ({placeholders}) OR ge.to_node_id IN ({placeholders})
            ORDER BY ge.weight DESC
            LIMIT ?""",
        node_ids + node_ids + [max_results]
    ).fetchall()

    # Session companion
    session_companion = _get_session_companion(conn, concept, max_results=3)

    conn.close()

    return {
        "concept": concept,
        "found": True,
        "source_nodes": [dict(n) for n in nodes],
        "connections": [dict(e) for e in edges],
        "session_companion": session_companion,
    }


def _get_session_companion(conn, topic: str, max_results: int = 5) -> list:
    """Get relevant session discussion context for a topic."""
    keywords = [kw.strip().lower() for kw in topic.split() if len(kw.strip()) > 2]
    if not keywords:
        return []

    conditions = " OR ".join(["LOWER(context_text) LIKE ?"] * len(keywords))
    params = [f"%{kw}%" for kw in keywords]

    rows = conn.execute(
        f"""SELECT session_date, topic, context_text, relevance_tags, project_refs, importance
            FROM session_context
            WHERE importance > 0 AND ({conditions})
            ORDER BY importance DESC, session_date DESC
            LIMIT ?""",
        params + [max_results]
    ).fetchall()

    return [dict(r) for r in rows]


# ══════════════════════════════════════════════════════════════════════════════
# Project Context Query (the main interface)
# ══════════════════════════════════════════════════════════════════════════════

def get_full_project_context(project_slug: str, topic: Optional[str] = None,
                              max_concepts: int = 15, max_sessions: int = 5,
                              max_gotchas: int = 10, max_protocols: int = 10,
                              max_roadmap: int = 15) -> dict:
    """Get COMPREHENSIVE context: concepts + gotchas + protocols + roadmap + sessions.

    This is the primary interface for the 'second brain' — one call returns
    everything needed to work on a project with full awareness.
    """
    # Get the base context
    ctx = get_project_context(project_slug, topic, max_concepts, max_sessions)
    if not ctx.get("found"):
        return ctx

    conn = _get_conn()
    project = conn.execute(
        "SELECT id FROM graph_projects WHERE slug = ?", (project_slug,)
    ).fetchone()

    if not project:
        conn.close()
        return ctx

    pid = project["id"]

    # Gotchas (unresolved, sorted by severity)
    severity_order = "CASE severity WHEN 'CRITICAL' THEN 0 WHEN 'HIGH' THEN 1 WHEN 'MEDIUM' THEN 2 WHEN 'LOW' THEN 3 ELSE 4 END"
    gotchas = [dict(r) for r in conn.execute(
        f"""SELECT * FROM project_gotchas
            WHERE project_id = ? AND resolved = 0
            ORDER BY {severity_order}
            LIMIT ?""",
        (pid, max_gotchas)
    ).fetchall()]

    # Operational protocols (active, relevant to topic if provided)
    if topic:
        keywords = [f"%{kw}%" for kw in topic.lower().split() if len(kw) > 2]
        if keywords:
            conditions = " OR ".join(["LOWER(trigger_context) LIKE ? OR LOWER(tags) LIKE ?"] * len(keywords))
            params = []
            for kw in keywords:
                params.extend([kw, kw])
            protocols = [dict(r) for r in conn.execute(
                f"""SELECT * FROM operational_protocols
                    WHERE project_id = ? AND active = 1 AND ({conditions})
                    LIMIT ?""",
                [pid] + params + [max_protocols]
            ).fetchall()]
        else:
            protocols = []
        # Also get always-applicable protocols (project-specific + universal)
        always_protocols = [dict(r) for r in conn.execute(
            """SELECT * FROM operational_protocols
               WHERE (project_id = ? OR project_id IS NULL) AND active = 1 AND priority = 'always'
               LIMIT ?""",
            (pid, max_protocols)
        ).fetchall()]
        protocols = always_protocols + [p for p in protocols if p["id"] not in {a["id"] for a in always_protocols}]
    else:
        protocols = [dict(r) for r in conn.execute(
            """SELECT * FROM operational_protocols
               WHERE project_id = ? AND active = 1
               ORDER BY priority
               LIMIT ?""",
            (pid, max_protocols)
        ).fetchall()]

    # Roadmap (active items with status)
    roadmap = [dict(r) for r in conn.execute(
        """SELECT * FROM roadmap_items
           WHERE project_id = ? AND status != 'completed'
           ORDER BY
             CASE priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1
                           WHEN 'normal' THEN 2 WHEN 'low' THEN 3 END,
             CASE status WHEN 'in_progress' THEN 0 WHEN 'blocked' THEN 1
                         WHEN 'planned' THEN 2 END
           LIMIT ?""",
        (pid, max_roadmap)
    ).fetchall()]

    conn.close()

    ctx["gotchas"] = gotchas
    ctx["protocols"] = protocols
    ctx["roadmap"] = roadmap
    ctx["summary"]["n_gotchas"] = len(gotchas)
    ctx["summary"]["n_protocols"] = len(protocols)
    ctx["summary"]["n_roadmap_active"] = len(roadmap)

    return ctx


def get_project_context(project_slug: str, topic: Optional[str] = None,
                         max_concepts: int = 20, max_sessions: int = 5) -> dict:
    """Get comprehensive context for a project, including session companion.

    This is the primary query interface. Given a project and optional topic:
    1. Returns the project's root + bridge concepts
    2. Returns cross-project connections
    3. Returns relevant session discussions as companion context

    When a focal_document is set for the project, results are ORIENTED:
    - Roots are ordered by proximity to the focal document's concepts
    - Bridges are ordered by how many focal roots they connect (nuances)
    - The traversal becomes directional: focal roots → bridges → leaves
    """
    conn = _get_conn()

    # Find project
    project = conn.execute(
        "SELECT * FROM graph_projects WHERE slug = ?",
        (project_slug,)
    ).fetchone()

    if not project:
        conn.close()
        return {"project": project_slug, "found": False}

    project_id = project["id"]
    entity_id = project["entity_id"]
    focal_doc = project["focal_document"] if "focal_document" in project.keys() else None

    # Get project's root and bridge concepts
    roots = [dict(r) for r in conn.execute(
        """SELECT * FROM graph_nodes
           WHERE project_id = ? AND role = 'root'
           ORDER BY importance DESC LIMIT ?""",
        (project_id, max_concepts)
    ).fetchall()]

    bridges = [dict(r) for r in conn.execute(
        """SELECT * FROM graph_nodes
           WHERE project_id = ? AND role = 'bridge'
           ORDER BY connectivity DESC LIMIT ?""",
        (project_id, max_concepts)
    ).fetchall()]

    # Orient by focal point if set
    if focal_doc:
        roots, bridges = _orient_by_focal(conn, project_id, focal_doc, roots, bridges)

    # Get cross-project edges
    cross_edges = [dict(r) for r in conn.execute(
        """SELECT ge.*, gn_from.concept as from_concept, gn_to.concept as to_concept
           FROM graph_edges ge
           JOIN graph_nodes gn_from ON ge.from_node_id = gn_from.id
           JOIN graph_nodes gn_to ON ge.to_node_id = gn_to.id
           WHERE ge.cross_project = 1 AND (gn_from.project_id = ? OR gn_to.project_id = ?)
           LIMIT 20""",
        (project_id, project_id)
    ).fetchall()]

    # Cross-project node traversal: pull in concepts from connected projects
    # This gives projects like books access to their subject matter's full concept graph
    cross_project_nodes = [dict(r) for r in conn.execute(
        """SELECT DISTINCT gn.*, gp.slug as source_project, ge.relationship, ge.weight as edge_weight
           FROM graph_edges ge
           JOIN graph_nodes gn ON (
               (ge.to_node_id = gn.id AND ge.from_node_id IN (SELECT id FROM graph_nodes WHERE project_id = ?))
               OR
               (ge.from_node_id = gn.id AND ge.to_node_id IN (SELECT id FROM graph_nodes WHERE project_id = ?))
           )
           JOIN graph_projects gp ON gn.project_id = gp.id
           WHERE ge.cross_project = 1 AND gn.project_id != ?
           ORDER BY gn.importance DESC, ge.weight DESC
           LIMIT ?""",
        (project_id, project_id, project_id, max_concepts * 10)
    ).fetchall()]

    # Merge cross-project roots and bridges into the results, tagged with source
    for cpn in cross_project_nodes:
        cpn["from_project"] = cpn.pop("source_project", "unknown")
        if cpn.get("role") in ("root", "capstone"):
            roots.append(cpn)
        elif cpn.get("role") == "bridge":
            bridges.append(cpn)

    # Session companion
    search_topic = topic or project_slug.replace("-", " ").replace("_", " ")
    session_companion = _get_session_companion(conn, search_topic, max_results=max_sessions)

    conn.close()

    result = {
        "project": project_slug,
        "found": True,
        "roots": roots,
        "bridges": bridges,
        "cross_project_connections": cross_edges,
        "session_companion": session_companion,
        "summary": {
            "n_roots": len(roots),
            "n_bridges": len(bridges),
            "n_cross_connections": len(cross_edges),
            "n_session_entries": len(session_companion),
        },
    }

    if focal_doc:
        result["focal_document"] = focal_doc
        result["oriented"] = True

    return result


def _orient_by_focal(conn, project_id: int, focal_doc: str,
                     roots: list, bridges: list) -> tuple:
    """Orient roots and bridges by proximity to the focal document.

    The focal document's source_ref is matched against concept source_refs.
    Roots from/about the focal document sort first. Bridges are scored by
    how many focal-root edges they carry — the more connections to focal
    roots, the richer the nuance.

    Returns (oriented_roots, oriented_bridges).
    """
    # Find concept nodes whose source matches the focal document
    focal_lower = focal_doc.lower()
    focal_node_ids = set()

    for r in conn.execute(
        """SELECT id, source_ref, source_type FROM graph_nodes
           WHERE project_id = ? AND (
               LOWER(source_ref) LIKE ? OR LOWER(source_ref) LIKE ?
           )""",
        (project_id, f"%{focal_lower}%", f"%{focal_lower.replace('.', '%')}%")
    ).fetchall():
        focal_node_ids.add(r["id"])

    if not focal_node_ids:
        # No focal nodes found — fall back to default ordering
        return roots, bridges

    # Score roots: those connected to focal nodes get boosted
    focal_root_ids = set()
    for root in roots:
        root["_focal_score"] = 0
        if root["id"] in focal_node_ids:
            root["_focal_score"] = 2.0  # direct match
            focal_root_ids.add(root["id"])
        else:
            # Check edge connections to focal nodes
            edges_to_focal = conn.execute(
                """SELECT COUNT(*) as cnt FROM graph_edges
                   WHERE (from_node_id = ? AND to_node_id IN ({placeholders}))
                      OR (to_node_id = ? AND from_node_id IN ({placeholders}))""".format(
                    placeholders=",".join(["?"] * len(focal_node_ids))
                ),
                [root["id"]] + list(focal_node_ids) +
                [root["id"]] + list(focal_node_ids)
            ).fetchone()
            if edges_to_focal and edges_to_focal["cnt"] > 0:
                root["_focal_score"] = 1.0 + edges_to_focal["cnt"] * 0.1
                focal_root_ids.add(root["id"])

    # Sort roots: focal-connected first, then by importance
    oriented_roots = sorted(
        roots,
        key=lambda r: (r["_focal_score"], r.get("importance", 0)),
        reverse=True
    )

    # Score bridges: by how many focal roots they connect
    # This is where nuances surface — a bridge that connects two focal roots
    # is a deeper insight than one connecting a focal root to a leaf
    all_focal_ids = focal_node_ids | focal_root_ids
    for bridge in bridges:
        bridge["_nuance_score"] = 0
        if not all_focal_ids:
            continue
        edges = conn.execute(
            """SELECT from_node_id, to_node_id FROM graph_edges
               WHERE from_node_id = ? OR to_node_id = ?""",
            (bridge["id"], bridge["id"])
        ).fetchall()

        focal_connections = 0
        for edge in edges:
            other_id = edge["to_node_id"] if edge["from_node_id"] == bridge["id"] else edge["from_node_id"]
            if other_id in all_focal_ids:
                focal_connections += 1
        bridge["_nuance_score"] = focal_connections

    # Sort bridges: most focal-connected first (richest nuances)
    oriented_bridges = sorted(
        bridges,
        key=lambda b: (b["_nuance_score"], b.get("connectivity", 0)),
        reverse=True
    )

    # Clean up internal scores
    for r in oriented_roots:
        del r["_focal_score"]
    for b in oriented_bridges:
        del b["_nuance_score"]

    return oriented_roots, oriented_bridges


# ══════════════════════════════════════════════════════════════════════════════
# Bootstrap (populate from ecosystem)
# ══════════════════════════════════════════════════════════════════════════════

def bootstrap_ecosystem():
    """Register all known entities and projects in the hierarchical graph.

    Call once to set up the structure. Can be called again safely
    (uses INSERT OR IGNORE for entities/projects).
    """
    conn = _get_conn()
    now = datetime.now(timezone.utc).isoformat()

    # Entities
    entities = [
        ("Project Prometheus", "entity", str(_ECOSYSTEM_ROOT / "project_prometheus")),
        ("Wiggleworm Media", "entity", str(_ECOSYSTEM_ROOT / "Wiggle Worm Media")),
        ("Market App", "entity", str(_ECOSYSTEM_ROOT / "Market App")),
    ]

    for name, etype, path in entities:
        conn.execute(
            "INSERT OR IGNORE INTO entities (name, entity_type, path, created_at) VALUES (?, ?, ?, ?)",
            (name, etype, path, now)
        )

    conn.commit()

    # Get entity IDs
    entity_map = {}
    for row in conn.execute("SELECT id, name FROM entities").fetchall():
        entity_map[row["name"]] = row["id"]

    # Projects
    projects = [
        (entity_map.get("Project Prometheus"), "Time Ledger Theory", "time_ledger_theory",
         str(_ECOSYSTEM_ROOT / "project_prometheus/time_ledger_theory")),
        (entity_map.get("Project Prometheus"), "Living Brain", "living_brain",
         str(_ECOSYSTEM_ROOT / "project_prometheus/living_brain")),
        (entity_map.get("Project Prometheus"), "Harmonic Parallel Compute", "harmonic_compute",
         str(_ECOSYSTEM_ROOT / "project_prometheus/harmonic_parallel_compute")),
        (entity_map.get("Project Prometheus"), "Resonant Energy Generator", "resonant_energy",
         str(_ECOSYSTEM_ROOT / "project_prometheus/resonant_energy_generator")),
        (entity_map.get("Wiggleworm Media"), "Productivity Tools", "productivity_tools",
         str(_ECOSYSTEM_ROOT / "Wiggle Worm Media/Productivity Tools")),
        (entity_map.get("Wiggleworm Media"), "Writing Engine", "writing_engine",
         str(_ECOSYSTEM_ROOT / "Wiggle Worm Media/Productivity Tools/Writing Engine")),
        (entity_map.get("Market App"), "Trading Bot", "trading_bot",
         str(_ECOSYSTEM_ROOT / "Market App/trading_bot")),
        # TLT sub-projects (speculative extensions with own audit pipelines)
        (entity_map.get("Project Prometheus"), "4D Research (24-Cell)", "4d_research",
         str(_ECOSYSTEM_ROOT / "project_prometheus/time_ledger_theory/4d_research")),
        (entity_map.get("Project Prometheus"), "Alchemical Geometry (Cipher/Compass/PT)", "alchemical_geometry",
         str(_ECOSYSTEM_ROOT / "project_prometheus/time_ledger_theory/alchemical_geometry")),
    ]

    for entity_id, name, slug, path in projects:
        if entity_id:
            existing = conn.execute(
                "SELECT id FROM graph_projects WHERE slug = ?", (slug,)
            ).fetchone()
            if not existing:
                conn.execute(
                    """INSERT INTO graph_projects (entity_id, name, slug, path, created_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (entity_id, name, slug, path, now)
                )

    conn.commit()
    conn.close()

    logger.info("Ecosystem bootstrapped: %d entities, %d projects",
                len(entities), len(projects))


def bootstrap_full():
    """Full bootstrap: register ecosystem + ingest session logs.

    Call at session start or periodically to keep the graph fresh.
    """
    bootstrap_ecosystem()
    n_sessions = ingest_session_logs()
    return {
        "ecosystem": "bootstrapped",
        "session_entries": n_sessions,
    }
