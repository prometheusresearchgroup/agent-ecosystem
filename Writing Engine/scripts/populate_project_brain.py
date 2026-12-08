#!/usr/bin/env python3
"""
populate_project_brain.py — Scan project directories and extract concepts
directly into the hierarchical graph DB.

This is the cascade script: it populates concept data for ANY project
in the ecosystem, not just Writing Engine projects. It:

1. Scans each project's directory for key documents
2. Extracts concepts (root/bridge/leaf/capstone) using the AI router
3. Stores them in the hierarchical graph DB with edges
4. Sets focal points where appropriate

Usage:
    python3 populate_project_brain.py                  # All projects
    python3 populate_project_brain.py resonant_energy   # Single project
"""

import json
import logging
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

# Setup paths
_ROOT = Path("/root/rhetroiluso")
_PT = _ROOT / "Wiggle Worm Media/Productivity Tools"
_WE = _PT / "Writing Engine"
_GRAPH_DB = _PT / "data/hierarchical_graph.db"

sys.path.insert(0, str(_WE))
sys.path.insert(0, str(_PT))

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger("populate_brain")

# File patterns to scan for key documents (priority order)
KEY_FILE_PATTERNS = [
    "theory.txt", "theory_*.txt",
    "CLAUDE.md", "README.md",
    "*_spec.txt", "*_specification.txt",
    "theory_connections.txt",
    "design*.txt", "architecture*.txt",
    "config.py", "main.py",
    "notes/*.txt", "docs/*.txt", "docs/*.md",
]

# Max files per project to avoid overwhelming the AI
MAX_FILES_PER_PROJECT = 8

# Max chars per file for concept extraction
MAX_CHARS = 15000


def get_projects_needing_extraction():
    """Get projects that have file paths but no concept data."""
    conn = sqlite3.connect(str(_GRAPH_DB), timeout=10)
    conn.row_factory = sqlite3.Row

    projects = conn.execute("""
        SELECT gp.id, gp.slug, gp.name, gp.path, gp.focal_document,
               e.name as entity, e.id as entity_id,
               (SELECT COUNT(*) FROM graph_nodes WHERE project_id = gp.id) as nodes
        FROM graph_projects gp
        JOIN entities e ON gp.entity_id = e.id
        WHERE gp.path != '' AND gp.path NOT LIKE 'Port%'
              AND gp.path NOT LIKE 'Mobile%'
              AND gp.path NOT LIKE 'Gaming%'
              AND gp.path NOT LIKE 'Books%'
              AND gp.path NOT LIKE 'Animated%'
        ORDER BY e.name, gp.name
    """).fetchall()

    conn.close()
    return [dict(p) for p in projects]


def find_key_files(project_path: str) -> list[dict]:
    """Find the most important files in a project directory."""
    proj_dir = Path(project_path)
    if not proj_dir.exists():
        logger.warning("Project path does not exist: %s", project_path)
        return []

    found = []
    seen_paths = set()

    # Walk the directory looking for key files
    for pattern in KEY_FILE_PATTERNS:
        if "/" in pattern:
            # Subdirectory pattern
            subdir, fname = pattern.rsplit("/", 1)
            search_dir = proj_dir / subdir
            if search_dir.exists():
                for f in search_dir.glob(fname):
                    if f.is_file() and str(f) not in seen_paths:
                        found.append({"path": f, "name": f.name, "priority": len(found)})
                        seen_paths.add(str(f))
        else:
            # Direct file pattern
            for f in proj_dir.glob(pattern):
                if f.is_file() and str(f) not in seen_paths:
                    found.append({"path": f, "name": f.name, "priority": len(found)})
                    seen_paths.add(str(f))

    # Also check one level deep for important files
    if len(found) < 3:
        for subdir in proj_dir.iterdir():
            if subdir.is_dir() and not subdir.name.startswith("."):
                for pattern in ["*.txt", "*.md", "*.py"]:
                    for f in subdir.glob(pattern):
                        if f.is_file() and str(f) not in seen_paths and f.stat().st_size > 500:
                            found.append({"path": f, "name": f.name, "priority": len(found)})
                            seen_paths.add(str(f))
                            if len(found) >= MAX_FILES_PER_PROJECT * 2:
                                break

    # Sort by priority and limit
    found.sort(key=lambda x: x["priority"])
    return found[:MAX_FILES_PER_PROJECT]


def extract_and_store(project_id: int, entity_id: int, slug: str,
                      files: list[dict]) -> dict:
    """Extract concepts from files and store in hierarchical graph DB."""
    from ai_router import route

    conn = sqlite3.connect(str(_GRAPH_DB), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    now = datetime.now(timezone.utc).isoformat()

    total_concepts = 0
    total_edges = 0
    node_id_map = {}  # (file_idx, concept_name) → node_id

    for file_idx, file_info in enumerate(files):
        filepath = file_info["path"]
        try:
            content = filepath.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            logger.warning("Cannot read %s: %s", filepath, e)
            continue

        if len(content) < 100:
            continue

        # Truncate for AI
        if len(content) > MAX_CHARS:
            content = content[:MAX_CHARS // 2] + "\n\n[...truncated...]\n\n" + content[-MAX_CHARS // 2:]

        title = file_info["name"]
        logger.info("  Extracting from: %s (%d chars)", title, len(content))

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
            "- depends_on: array of concept names this concept requires\n\n"
            "Extract 8-15 concepts. Prioritize FOUNDATIONAL concepts (roots).\n\n"
            "Return ONLY a JSON object with:\n"
            "- concepts: array of concept objects as described above\n"
            "No markdown, no explanation, just the JSON."
        )

        try:
            result = route(
                task_type="analyze",
                messages=[{"role": "user", "content": f"Document: {title}\n\n{content}"}],
                entity="basement_productions",
                system=system_prompt,
                max_tokens=4000,
            )
            response_text = result.get("content", "")
            cleaned = response_text.strip()
            if cleaned.startswith("```"):
                lines = cleaned.split("\n")
                lines = [l for l in lines if not l.strip().startswith("```")]
                cleaned = "\n".join(lines).strip()

            parsed = json.loads(cleaned)
            concepts = parsed.get("concepts", [])
        except Exception as e:
            logger.error("  Extraction failed for %s: %s", title, e)
            continue

        # Store concepts
        for c in concepts:
            concept_name = c.get("concept", "unnamed")
            role = c.get("role", "leaf")
            if role not in ("root", "bridge", "leaf", "capstone"):
                role = "leaf"

            conn.execute(
                """INSERT INTO graph_nodes
                   (project_id, entity_id, level, concept, description, role,
                    importance, connectivity, source_type, source_ref,
                    metadata_json, created_at)
                   VALUES (?, ?, 'project', ?, ?, ?, ?, 0, 'concept_graph', ?, ?, ?)""",
                (project_id, entity_id,
                 concept_name, c.get("description", ""), role,
                 c.get("importance", 0.5),
                 title,
                 json.dumps({"depends_on": c.get("depends_on", []),
                            "source_file": str(filepath)}),
                 now)
            )
            node_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            node_id_map[(file_idx, concept_name)] = node_id
            total_concepts += 1

        # Create depends_on edges within this file
        for c in concepts:
            concept_name = c.get("concept", "unnamed")
            from_id = node_id_map.get((file_idx, concept_name))
            if not from_id:
                continue
            for dep_name in c.get("depends_on", []):
                to_id = node_id_map.get((file_idx, dep_name))
                if to_id:
                    conn.execute(
                        """INSERT INTO graph_edges
                           (from_node_id, to_node_id, relationship,
                            cross_project, cross_entity, weight, created_at)
                           VALUES (?, ?, 'depends_on', 0, 0, 1.0, ?)""",
                        (from_id, to_id, now)
                    )
                    total_edges += 1

        logger.info("  → %d concepts extracted", len(concepts))

    # Create cross-file edges (same project, different files)
    all_names = {}
    for (fidx, name), nid in node_id_map.items():
        key = name.lower().strip()
        if key not in all_names:
            all_names[key] = []
        all_names[key].append({"id": nid, "file_idx": fidx})

    for name, entries in all_names.items():
        if len(entries) > 1:
            for i in range(len(entries)):
                for j in range(i + 1, len(entries)):
                    if entries[i]["file_idx"] != entries[j]["file_idx"]:
                        conn.execute(
                            """INSERT INTO graph_edges
                               (from_node_id, to_node_id, relationship,
                                cross_project, cross_entity, weight, created_at)
                               VALUES (?, ?, 'cross_reference', 0, 0, 0.8, ?)""",
                            (entries[i]["id"], entries[j]["id"], now)
                        )
                        total_edges += 1

    # Update connectivity counts
    for (_, _), nid in node_id_map.items():
        count = conn.execute(
            "SELECT COUNT(*) FROM graph_edges WHERE from_node_id = ? OR to_node_id = ?",
            (nid, nid)
        ).fetchone()[0]
        conn.execute(
            "UPDATE graph_nodes SET connectivity = ? WHERE id = ?",
            (count, nid)
        )

    conn.commit()
    conn.close()

    return {"concepts": total_concepts, "edges": total_edges, "files": len(files)}


def populate_project(slug: str, force: bool = False) -> dict:
    """Populate a single project's concept data in the hierarchical graph."""
    conn = sqlite3.connect(str(_GRAPH_DB), timeout=10)
    conn.row_factory = sqlite3.Row

    project = conn.execute(
        "SELECT * FROM graph_projects WHERE slug = ?", (slug,)
    ).fetchone()

    if not project:
        conn.close()
        return {"error": f"Project not found: {slug}"}

    project_id = project["id"]
    entity_id = project["entity_id"]
    path = project["path"]

    # Check if already populated
    existing = conn.execute(
        "SELECT COUNT(*) FROM graph_nodes WHERE project_id = ?",
        (project_id,)
    ).fetchone()[0]

    if existing > 0 and not force:
        conn.close()
        return {"skipped": True, "slug": slug, "existing_nodes": existing}

    # Clear existing if forcing
    if existing > 0 and force:
        conn.execute(
            "DELETE FROM graph_edges WHERE from_node_id IN "
            "(SELECT id FROM graph_nodes WHERE project_id = ?) AND cross_project = 0",
            (project_id,)
        )
        conn.execute(
            "DELETE FROM graph_nodes WHERE project_id = ?",
            (project_id,)
        )
        conn.commit()

    conn.close()

    # Find key files
    files = find_key_files(path)
    if not files:
        return {"error": f"No key files found in: {path}", "slug": slug}

    logger.info("Populating %s: %d key files found", slug, len(files))
    for f in files:
        logger.info("  → %s", f["name"])

    # Extract and store
    result = extract_and_store(project_id, entity_id, slug, files)
    result["slug"] = slug

    logger.info("Done: %s — %d concepts, %d edges from %d files",
                slug, result["concepts"], result["edges"], result["files"])

    return result


def populate_all(force: bool = False) -> list[dict]:
    """Populate all projects that need concept extraction."""
    projects = get_projects_needing_extraction()
    results = []

    for proj in projects:
        if proj["nodes"] > 0 and not force:
            logger.info("Skipping %s (already has %d nodes)", proj["slug"], proj["nodes"])
            continue

        if not proj["path"] or not Path(proj["path"]).exists():
            logger.info("Skipping %s (path doesn't exist: %s)", proj["slug"], proj["path"])
            continue

        result = populate_project(proj["slug"], force=force)
        results.append(result)

    return results


if __name__ == "__main__":
    if len(sys.argv) > 1:
        slug = sys.argv[1]
        force = "--force" in sys.argv
        result = populate_project(slug, force=force)
        print(json.dumps(result, indent=2, default=str))
    else:
        results = populate_all()
        for r in results:
            print(json.dumps(r, indent=2, default=str))
