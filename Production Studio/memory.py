"""
memory.py — SQLite memory store for Production Studio projects.
One memory.db per project, stored at projects/{project_slug}/memory.db
"""
import json
import sqlite3
from pathlib import Path
from datetime import datetime
from typing import Optional


def get_db_path(project_slug: str, base_dir: Path) -> Path:
    return base_dir / "projects" / project_slug / "memory.db"


def init_db(db_path: Path):
    """Create all tables if they don't exist."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    c = conn.cursor()
    c.executescript("""
        CREATE TABLE IF NOT EXISTS projects (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            slug              TEXT UNIQUE NOT NULL,
            name              TEXT NOT NULL,
            entity            TEXT NOT NULL,
            content_type      TEXT NOT NULL,
            source_path       TEXT NOT NULL,
            word_count        INTEGER,
            token_count       INTEGER,
            ingested_at       TEXT,
            status            TEXT DEFAULT 'pending',
            pipeline_stage    TEXT DEFAULT 'created'
        );

        CREATE TABLE IF NOT EXISTS creative_voice (
            id                        INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id                INTEGER UNIQUE NOT NULL,
            computed_at               TEXT NOT NULL,
            avg_sentence_length       REAL,
            sentence_length_stddev    REAL,
            vocabulary_richness       REAL,
            dialog_ratio              REAL,
            adverb_density            REAL,
            tone_descriptor           TEXT,
            humor_style               TEXT,
            pacing_feel               TEXT,
            characteristic_phrases    TEXT,
            genre_markers             TEXT,
            author_notes              TEXT,
            baseline_score            REAL DEFAULT 100.0,
            FOREIGN KEY (project_id) REFERENCES projects(id)
        );

        CREATE TABLE IF NOT EXISTS story_analysis (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id    INTEGER NOT NULL,
            section_name  TEXT NOT NULL,
            content       TEXT NOT NULL,
            score         INTEGER,
            generated_at  TEXT NOT NULL,
            model_used    TEXT,
            FOREIGN KEY (project_id) REFERENCES projects(id)
        );

        CREATE TABLE IF NOT EXISTS episodes (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id       INTEGER NOT NULL,
            episode_number   INTEGER NOT NULL,
            title            TEXT,
            logline          TEXT,
            act_structure    TEXT,
            target_runtime   INTEGER,
            word_count       INTEGER,
            source_file      TEXT,
            status           TEXT DEFAULT 'draft',
            approved_at      TEXT,
            approved_by      TEXT,
            FOREIGN KEY (project_id) REFERENCES projects(id)
        );

        CREATE TABLE IF NOT EXISTS episode_text (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            episode_id    INTEGER UNIQUE NOT NULL,
            raw_text      TEXT NOT NULL,
            voice_score   INTEGER,
            version       INTEGER DEFAULT 1,
            generated_at  TEXT,
            FOREIGN KEY (episode_id) REFERENCES episodes(id)
        );

        CREATE TABLE IF NOT EXISTS screenplays (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            episode_id     INTEGER UNIQUE NOT NULL,
            formatted_text TEXT NOT NULL,
            scene_count    INTEGER,
            voice_score    INTEGER,
            status         TEXT DEFAULT 'draft',
            approval_id    TEXT,
            approved_at    TEXT,
            approved_by    TEXT,
            FOREIGN KEY (episode_id) REFERENCES episodes(id)
        );

        CREATE TABLE IF NOT EXISTS scenes (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            screenplay_id    INTEGER NOT NULL,
            scene_number     INTEGER NOT NULL,
            slugline         TEXT NOT NULL,
            int_ext          TEXT,
            location         TEXT,
            time_of_day      TEXT,
            action_lines     TEXT,
            characters       TEXT,
            purpose          TEXT,
            estimated_runtime INTEGER,
            FOREIGN KEY (screenplay_id) REFERENCES screenplays(id)
        );

        CREATE TABLE IF NOT EXISTS shots (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            scene_id          INTEGER NOT NULL,
            shot_number       INTEGER NOT NULL,
            duration_seconds  INTEGER,
            shot_type         TEXT,
            camera_movement   TEXT,
            description       TEXT NOT NULL,
            dialogue_excerpt  TEXT,
            transition_in     TEXT,
            transition_out    TEXT,
            FOREIGN KEY (scene_id) REFERENCES scenes(id)
        );

        CREATE TABLE IF NOT EXISTS video_prompts (
            id                   INTEGER PRIMARY KEY AUTOINCREMENT,
            shot_id              INTEGER UNIQUE NOT NULL,
            provider_target      TEXT DEFAULT 'generic',
            full_prompt          TEXT NOT NULL,
            style_notes          TEXT,
            character_refs       TEXT,
            background_refs      TEXT,
            style_refs           TEXT,
            camera_instruction   TEXT,
            lighting_notes       TEXT,
            transition_notes     TEXT,
            duration_seconds     INTEGER,
            generation_status    TEXT DEFAULT 'pending',
            approval_id          TEXT,
            approved_at          TEXT,
            human_notes          TEXT,
            FOREIGN KEY (shot_id) REFERENCES shots(id)
        );

        CREATE TABLE IF NOT EXISTS storyboard (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            episode_id      INTEGER UNIQUE NOT NULL,
            document_text   TEXT NOT NULL,
            shot_count      INTEGER,
            generated_at    TEXT,
            exported_at     TEXT,
            FOREIGN KEY (episode_id) REFERENCES episodes(id)
        );

        CREATE TABLE IF NOT EXISTS material_feed (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id       INTEGER NOT NULL,
            category         TEXT NOT NULL,
            name             TEXT NOT NULL,
            description      TEXT,
            file_path        TEXT,
            tags             TEXT,
            usage_count      INTEGER DEFAULT 0,
            added_at         TEXT,
            added_by         TEXT DEFAULT 'auto',
            FOREIGN KEY (project_id) REFERENCES projects(id)
        );

        CREATE TABLE IF NOT EXISTS pipeline_runs (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id     INTEGER NOT NULL,
            stage          TEXT NOT NULL,
            started_at     TEXT NOT NULL,
            completed_at   TEXT,
            status         TEXT DEFAULT 'running',
            model_used     TEXT,
            tokens_used    INTEGER,
            error_msg      TEXT,
            FOREIGN KEY (project_id) REFERENCES projects(id)
        );

        CREATE TABLE IF NOT EXISTS project_context (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id      INTEGER UNIQUE NOT NULL,
            director_notes  TEXT DEFAULT '',
            auto_context    TEXT DEFAULT '',
            updated_at      TEXT,
            FOREIGN KEY (project_id) REFERENCES projects(id)
        );
    """)
    conn.commit()
    conn.close()


def get_conn(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def build_project_memory(project_id: int, db_path: Path) -> str:
    """Build a compact project memory block to prepend to every Claude API call.
    Includes logline, voice markers, production status, director's notes. Under ~2K tokens."""
    conn = get_conn(db_path)

    project = conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    if not project:
        conn.close()
        return ""
    project = dict(project)
    project_name = project["name"].replace("_", " ").title()

    # Logline
    logline_row = conn.execute(
        "SELECT content FROM story_analysis WHERE project_id=? AND section_name=?",
        (project_id, "logline"),
    ).fetchone()
    logline = logline_row["content"][:400] if logline_row else "(no logline yet)"

    # Voice profile key markers
    vp = conn.execute(
        "SELECT avg_sentence_length, vocabulary_richness, dialog_ratio, "
        "tone_descriptor, humor_style, pacing_feel, genre_markers "
        "FROM creative_voice WHERE project_id=?", (project_id,)
    ).fetchone()
    if vp:
        vp = dict(vp)
        voice_block = (
            f"avg sentence: {vp['avg_sentence_length']:.1f} words | "
            f"vocab richness: {vp['vocabulary_richness']:.3f} | "
            f"dialog ratio: {vp['dialog_ratio']:.2f}"
        )
        if vp.get("tone_descriptor"):
            voice_block += f"\ntone: {vp['tone_descriptor']}"
        if vp.get("humor_style"):
            voice_block += f" | humor: {vp['humor_style']}"
        if vp.get("genre_markers"):
            voice_block += f"\ngenre: {vp['genre_markers']}"
    else:
        voice_block = "(no voice profile yet)"

    # Episode count + stage counts
    ep_count = conn.execute(
        "SELECT COUNT(*) as cnt FROM episodes WHERE project_id=?", (project_id,)
    ).fetchone()["cnt"]
    sp_count = conn.execute(
        "SELECT COUNT(*) as cnt FROM screenplays s JOIN episodes e ON s.episode_id=e.id "
        "WHERE e.project_id=? AND s.status='approved'", (project_id,)
    ).fetchone()["cnt"]
    shot_count = conn.execute(
        "SELECT COUNT(DISTINCT sc.id) as cnt FROM scenes sc "
        "JOIN screenplays sp ON sc.screenplay_id=sp.id "
        "JOIN episodes e ON sp.episode_id=e.id WHERE e.project_id=?", (project_id,)
    ).fetchone()["cnt"]

    status_line = f"{ep_count} episodes"
    if sp_count:
        status_line += f" | {sp_count} screenplays approved"
    if shot_count:
        status_line += f" | {shot_count} scenes planned"

    # Director's notes
    ctx_row = conn.execute(
        "SELECT director_notes FROM project_context WHERE project_id=?", (project_id,)
    ).fetchone()
    director_notes = (ctx_row["director_notes"] or "").strip() if ctx_row else ""

    conn.close()

    lines = [
        f"=== PRODUCTION MEMORY: {project_name} ===",
        "",
        "LOGLINE:",
        logline,
        "",
        "CREATIVE VOICE:",
        voice_block,
        "",
        f"PRODUCTION STATUS: {status_line}",
        f"PIPELINE STAGE: {project['pipeline_stage']}",
    ]
    if director_notes:
        lines += ["", "DIRECTOR'S NOTES:", director_notes]
    lines += ["", "=== END PRODUCTION MEMORY ===", ""]

    return "\n".join(lines)
