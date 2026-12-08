"""
documents.py — File handling for Production Studio.
Supports .docx (via python-docx), .txt, and .md source files.
Three-copy management: original (444), working, exports.
"""
import os
import shutil
from pathlib import Path
from typing import Optional


def read_source_file(path: Path) -> str:
    """Read .docx, .txt, or .md and return plain text."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Source file not found: {path}")

    suffix = path.suffix.lower()
    if suffix == ".docx":
        try:
            from docx import Document
            doc = Document(str(path))
            return "\n\n".join(p.text for p in doc.paragraphs if p.text.strip())
        except ImportError:
            raise RuntimeError("python-docx not installed — cannot read .docx files")
    elif suffix in (".txt", ".md", ".text", ".markdown"):
        return path.read_text(encoding="utf-8", errors="replace")
    else:
        # Try plain text as fallback
        return path.read_text(encoding="utf-8", errors="replace")


def setup_project_copies(project_dir: Path, source_path: Path) -> dict:
    """
    Create project directory structure and copy source file.
    Returns dict of paths: {original, working, exports, material_feed}.
    """
    dirs = {
        "original": project_dir / "original",
        "working": project_dir / "working",
        "exports": project_dir / "exports",
        "material_feed": project_dir / "material_feed",
    }
    for sub in ["characters", "backgrounds", "styles"]:
        (dirs["material_feed"] / sub).mkdir(parents=True, exist_ok=True)
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)

    # Copy source to original (locked) and working
    source = Path(source_path)
    if source.exists():
        dest_orig = dirs["original"] / source.name
        dest_work = dirs["working"] / source.name
        shutil.copy2(source, dest_orig)
        shutil.copy2(source, dest_work)
        # Lock original
        os.chmod(dest_orig, 0o444)
    return {k: str(v) for k, v in dirs.items()}


def export_screenplay(project_id: int, episode_id: int, db_path: Path,
                      exports_dir: Path) -> Optional[Path]:
    """Write formatted screenplay to exports/. Returns path."""
    from memory import get_conn
    conn = get_conn(db_path)
    row = conn.execute(
        "SELECT sp.formatted_text, e.title, e.episode_number "
        "FROM screenplays sp JOIN episodes e ON sp.episode_id = e.id "
        "WHERE sp.episode_id = ? AND e.project_id = ?",
        (episode_id, project_id),
    ).fetchone()
    conn.close()
    if not row:
        return None

    exports_dir = Path(exports_dir)
    exports_dir.mkdir(parents=True, exist_ok=True)
    filename = f"ep{row['episode_number']:02d}_screenplay.txt"
    out_path = exports_dir / filename
    out_path.write_text(row["formatted_text"], encoding="utf-8")
    return out_path


def export_storyboard(project_id: int, episode_id: int, db_path: Path,
                      exports_dir: Path) -> Optional[Path]:
    """Write storyboard markdown to exports/. Returns path."""
    from memory import get_conn
    conn = get_conn(db_path)
    row = conn.execute(
        "SELECT sb.document_text, e.episode_number "
        "FROM storyboard sb JOIN episodes e ON sb.episode_id = e.id "
        "WHERE sb.episode_id = ? AND e.project_id = ?",
        (episode_id, project_id),
    ).fetchone()
    conn.close()
    if not row:
        return None

    exports_dir = Path(exports_dir)
    exports_dir.mkdir(parents=True, exist_ok=True)
    filename = f"ep{row['episode_number']:02d}_storyboard.md"
    out_path = exports_dir / filename
    out_path.write_text(row["document_text"], encoding="utf-8")
    return out_path


def export_videoprompts(project_id: int, episode_id: int, db_path: Path,
                        exports_dir: Path) -> Optional[Path]:
    """Write video prompt guide to exports/ in structured format. Returns path."""
    from memory import get_conn
    conn = get_conn(db_path)

    ep = conn.execute(
        "SELECT episode_number, title FROM episodes WHERE id=? AND project_id=?",
        (episode_id, project_id),
    ).fetchone()
    if not ep:
        conn.close()
        return None

    # Get all video prompts for this episode through the chain:
    # episodes -> screenplays -> scenes -> shots -> video_prompts
    rows = conn.execute(
        """SELECT vp.*, sh.shot_number, sh.duration_seconds as shot_duration,
                  sh.shot_type, sh.camera_movement, sc.scene_number, sc.slugline
           FROM video_prompts vp
           JOIN shots sh ON vp.shot_id = sh.id
           JOIN scenes sc ON sh.scene_id = sc.id
           JOIN screenplays sp ON sc.screenplay_id = sp.id
           WHERE sp.episode_id = ?
           ORDER BY sc.scene_number, sh.shot_number""",
        (episode_id,),
    ).fetchall()
    conn.close()

    if not rows:
        return None

    lines = [
        f"# Episode {ep['episode_number']}: {ep['title'] or 'Untitled'}",
        f"# Video Prompt Guide",
        "",
    ]

    current_scene = None
    for r in rows:
        r = dict(r)
        if r["scene_number"] != current_scene:
            current_scene = r["scene_number"]
            lines.append(f"\n## Scene {current_scene} — {r['slugline']}")
            if r.get("style_notes"):
                lines.append(f"Style: {r['style_notes']}")
            lines.append("")

        lines.append(f"### Shot {current_scene}.{r['shot_number']}")
        lines.append(f"Est. Duration: {r.get('shot_duration', r.get('duration_seconds', '?'))}s")
        lines.append(f"Shot Type: {r.get('shot_type', 'MEDIUM')}")
        lines.append(f"Camera: {r.get('camera_movement', 'STATIC')}")
        lines.append(f"\nPrompt: {r['full_prompt']}")
        if r.get("camera_instruction"):
            lines.append(f"\nCamera Instruction: {r['camera_instruction']}")
        if r.get("lighting_notes"):
            lines.append(f"Lighting: {r['lighting_notes']}")
        if r.get("character_refs"):
            lines.append(f"Character Refs: {r['character_refs']}")
        if r.get("transition_notes"):
            lines.append(f"Transition: {r['transition_notes']}")
        lines.append("")

    exports_dir = Path(exports_dir)
    exports_dir.mkdir(parents=True, exist_ok=True)
    filename = f"ep{ep['episode_number']:02d}_videoprompts.txt"
    out_path = exports_dir / filename
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path
