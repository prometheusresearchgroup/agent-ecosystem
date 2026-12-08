"""
material_feed.py — Manage the reference library for a production project.
Handles indexing of image files (Characters, Backgrounds, Styles).
"""
import json
from pathlib import Path
from datetime import datetime, timezone

from db.session import get_conn

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tiff", ".heic"}

# Directory name -> category mapping
CATEGORY_MAP = {
    "characters": "character",
    "character": "character",
    "character_style_a": "character",
    "character_style_b": "character",
    "backgrounds": "background",
    "background": "background",
    "styles": "style",
    "style": "style",
    "option_a": "style",
    "option_b": "style",
    "option_c": "style",
    "option_d": "style",
    "props": "prop",
    "concepts": "concept",
    "music": "music",
}


def index_existing_references(project_id: int, source_dir: Path, db_path: Path) -> int:
    """Walk a directory tree and register all image files into material_feed."""
    source_dir = Path(source_dir)
    if not source_dir.exists():
        return 0

    conn = get_conn(db_path)
    now = datetime.now(timezone.utc).isoformat()
    count = 0

    for img_path in source_dir.rglob("*"):
        if img_path.suffix.lower() not in IMAGE_EXTENSIONS:
            continue
        if img_path.is_dir():
            continue

        # Determine category from parent directory names
        category = "style"  # default
        rel_parts = img_path.relative_to(source_dir).parts
        for part in rel_parts:
            part_lower = part.lower().replace(" ", "_")
            if part_lower in CATEGORY_MAP:
                category = CATEGORY_MAP[part_lower]
                break

        # Build name and tags
        name = img_path.stem
        tags = [p.lower() for p in rel_parts[:-1]]  # parent dirs as tags

        # Check for duplicates
        existing = conn.execute(
            "SELECT id FROM material_feed WHERE project_id=? AND file_path=?",
            (project_id, str(img_path)),
        ).fetchone()
        if existing:
            continue

        conn.execute(
            """INSERT INTO material_feed (project_id, category, name, file_path,
               tags, added_at, added_by)
               VALUES (?, ?, ?, ?, ?, ?, 'auto')""",
            (project_id, category, name, str(img_path),
             json.dumps(tags), now),
        )
        count += 1

    conn.commit()
    conn.close()
    return count


def get_refs_for_prompt(project_id: int, categories: list, db_path: Path) -> dict:
    """Return formatted reference data for injection into video prompts."""
    conn = get_conn(db_path)
    result = {"character_refs": [], "background_refs": [], "style_refs": []}

    for cat in categories:
        rows = conn.execute(
            "SELECT name, file_path, description FROM material_feed "
            "WHERE project_id=? AND category=?",
            (project_id, cat),
        ).fetchall()
        key = f"{cat}_refs"
        if key in result:
            result[key] = [
                {"name": r["name"], "file_path": r["file_path"], "description": r["description"]}
                for r in rows
            ]

    conn.close()
    return result
