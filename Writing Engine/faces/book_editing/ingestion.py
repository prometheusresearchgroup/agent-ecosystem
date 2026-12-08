"""
analysis.py — Retrieve and present analysis sections and structured data from memory.db.
"""
import json
from pathlib import Path
from typing import Optional

import sqlite3


def get_conn(db_path):
    """Get a SQLite connection with row factory."""
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def get_all_analysis(project_id: int, db_path: Path) -> list:
    conn = get_conn(db_path)
    rows = conn.execute(
        """SELECT section_name, content, score, generated_at, model_used
           FROM analysis_sections WHERE project_id=? ORDER BY id""",
        (project_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_section(project_id: int, section_name: str, db_path: Path) -> Optional[dict]:
    conn = get_conn(db_path)
    row = conn.execute(
        """SELECT section_name, content, score, generated_at, model_used
           FROM analysis_sections WHERE project_id=? AND section_name=?""",
        (project_id, section_name),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def get_chapters(project_id: int, db_path: Path) -> list:
    conn = get_conn(db_path)
    rows = conn.execute(
        "SELECT * FROM chapters WHERE project_id=? ORDER BY number",
        (project_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_chapter(chapter_id: int, db_path: Path) -> Optional[dict]:
    conn = get_conn(db_path)
    row = conn.execute("SELECT * FROM chapters WHERE id=?", (chapter_id,)).fetchone()
    if not row:
        conn.close()
        return None
    chapter = dict(row)
    scenes = conn.execute(
        "SELECT * FROM scenes_editorial WHERE chapter_id=? ORDER BY scene_number", (chapter_id,)
    ).fetchall()
    chapter["scenes"] = [dict(s) for s in scenes]
    conn.close()
    return chapter


def get_characters(project_id: int, db_path: Path) -> list:
    conn = get_conn(db_path)
    rows = conn.execute(
        "SELECT * FROM characters WHERE project_id=? ORDER BY name", (project_id,)
    ).fetchall()
    conn.close()
    result = []
    for r in rows:
        d = dict(r)
        for field in ["relationships", "consistency_flags"]:
            if d.get(field):
                try:
                    d[field] = json.loads(d[field])
                except Exception:
                    pass
        result.append(d)
    return result


def get_continuity(project_id: int, severity: Optional[str], db_path: Path) -> list:
    conn = get_conn(db_path)
    if severity:
        rows = conn.execute(
            "SELECT * FROM continuity WHERE project_id=? AND severity=? ORDER BY id",
            (project_id, severity.upper()),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM continuity WHERE project_id=? ORDER BY id", (project_id,)
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_themes(project_id: int, db_path: Path) -> list:
    conn = get_conn(db_path)
    rows = conn.execute(
        "SELECT * FROM themes WHERE project_id=? ORDER BY strength_score DESC", (project_id,)
    ).fetchall()
    conn.close()
    result = []
    for r in rows:
        d = dict(r)
        for field in ["supporting_chapters", "detracting_chapters"]:
            if d.get(field):
                try:
                    d[field] = json.loads(d[field])
                except Exception:
                    pass
        result.append(d)
    return result
