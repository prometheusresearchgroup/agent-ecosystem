"""
db/session.py — Per-project SQLite database management.

Each project gets its own SQLite database at projects/{slug}/memory.db.
Also provides a master registry database for cross-project queries.
"""
import logging
import sqlite3
import threading
from pathlib import Path
from typing import Optional

logger = logging.getLogger("we.db.session")

_WE_ROOT = Path(__file__).resolve().parent.parent
PROJECTS_DIR = _WE_ROOT / "projects"
MASTER_DB_PATH = _WE_ROOT / "data" / "writing_engine.db"

# Thread-local connection cache
_local = threading.local()
_write_lock = threading.Lock()


def _ensure_dirs():
    """Create base directories if they don't exist."""
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    MASTER_DB_PATH.parent.mkdir(parents=True, exist_ok=True)


def get_conn(db_path: Path) -> sqlite3.Connection:
    """Get a SQLite connection with WAL mode and row factory."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def get_master_conn() -> sqlite3.Connection:
    """Get connection to the master registry database."""
    _ensure_dirs()
    return get_conn(MASTER_DB_PATH)


def get_project_db_path(slug: str) -> Path:
    """Return the path to a project's SQLite database."""
    return PROJECTS_DIR / slug / "memory.db"


def get_project_conn(slug: str) -> sqlite3.Connection:
    """Get connection to a specific project's database."""
    db_path = get_project_db_path(slug)
    return get_conn(db_path)


def init_master_db():
    """Initialize the master registry database with core tables."""
    _ensure_dirs()
    conn = get_master_conn()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            slug TEXT NOT NULL UNIQUE,
            entity TEXT NOT NULL,
            project_type TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            source_path TEXT,
            project_dir TEXT NOT NULL,
            db_path TEXT NOT NULL,
            pipeline_stage TEXT DEFAULT 'created',
            metadata_json TEXT DEFAULT '{}',
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            archived_at DATETIME
        );

        CREATE INDEX IF NOT EXISTS idx_projects_entity
            ON projects(entity);
        CREATE INDEX IF NOT EXISTS idx_projects_type
            ON projects(project_type);
        CREATE INDEX IF NOT EXISTS idx_projects_status
            ON projects(status);
    """)
    conn.commit()
    conn.close()
    logger.info("Master DB initialized at %s", MASTER_DB_PATH)


def init_project_db(slug: str):
    """Initialize a project's per-project database with standard tables."""
    conn = get_project_conn(slug)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS instruction_sets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            narration_type TEXT,
            tone TEXT,
            audience TEXT,
            style_references_json TEXT DEFAULT '[]',
            progression_arc TEXT,
            additional_guidance TEXT,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL
        );

        CREATE TABLE IF NOT EXISTS outlines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            structure_json TEXT NOT NULL DEFAULT '[]',
            style TEXT DEFAULT 'article',
            status TEXT DEFAULT 'draft',
            audit_results_json TEXT,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            outline_id INTEGER,
            heading TEXT NOT NULL,
            level INTEGER DEFAULT 2,
            content TEXT DEFAULT '',
            order_index INTEGER DEFAULT 0,
            status TEXT DEFAULT 'pending',
            word_count INTEGER DEFAULT 0,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            FOREIGN KEY (outline_id) REFERENCES outlines(id)
        );

        CREATE TABLE IF NOT EXISTS edit_proposals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            section_id INTEGER,
            proposal_type TEXT NOT NULL,
            original_text TEXT,
            proposed_text TEXT,
            rationale TEXT,
            voice_score INTEGER DEFAULT 0,
            status TEXT DEFAULT 'pending',
            approved_by TEXT,
            approved_at DATETIME,
            created_at DATETIME NOT NULL,
            FOREIGN KEY (section_id) REFERENCES sections(id)
        );

        CREATE TABLE IF NOT EXISTS references_ (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL DEFAULT 1,
            title TEXT NOT NULL DEFAULT '',
            authors TEXT DEFAULT '',
            source_url TEXT DEFAULT '',
            source_type TEXT DEFAULT 'article',
            content TEXT DEFAULT '',
            content_hash TEXT DEFAULT '',
            summary TEXT DEFAULT '',
            key_claims_json TEXT DEFAULT '[]',
            reliability_score REAL DEFAULT 50.0,
            citation_key TEXT DEFAULT '',
            metadata_json TEXT DEFAULT '{}',
            ingested_at TEXT DEFAULT '',
            indexed INTEGER DEFAULT 0,
            created_at DATETIME NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_references_project
            ON references_(project_id);
        CREATE INDEX IF NOT EXISTS idx_references_hash
            ON references_(content_hash);

        CREATE TABLE IF NOT EXISTS reference_claims (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reference_id INTEGER NOT NULL,
            claim_text TEXT NOT NULL,
            claim_type TEXT DEFAULT 'factual',
            page_or_section TEXT DEFAULT '',
            confidence REAL DEFAULT 0.5,
            verified INTEGER DEFAULT NULL,
            FOREIGN KEY (reference_id) REFERENCES references_(id)
        );

        CREATE INDEX IF NOT EXISTS idx_claims_reference
            ON reference_claims(reference_id);

        CREATE TABLE IF NOT EXISTS reference_chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reference_id INTEGER NOT NULL,
            chunk_index INTEGER NOT NULL,
            chunk_text TEXT NOT NULL,
            keywords TEXT DEFAULT '',
            FOREIGN KEY (reference_id) REFERENCES references_(id)
        );

        CREATE INDEX IF NOT EXISTS idx_chunks_ref
            ON reference_chunks(reference_id);

        CREATE TABLE IF NOT EXISTS voice_samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            label TEXT NOT NULL,
            sample_text TEXT NOT NULL,
            voice_profile_json TEXT DEFAULT '{}',
            created_at DATETIME NOT NULL
        );

        CREATE TABLE IF NOT EXISTS exports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stage TEXT NOT NULL,
            format TEXT NOT NULL DEFAULT 'docx',
            file_path TEXT NOT NULL,
            metadata_json TEXT DEFAULT '{}',
            created_at DATETIME NOT NULL
        );

        CREATE TABLE IF NOT EXISTS pipeline_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            from_stage TEXT,
            to_stage TEXT NOT NULL,
            action TEXT,
            details_json TEXT DEFAULT '{}',
            created_at DATETIME NOT NULL
        );

        CREATE TABLE IF NOT EXISTS analysis_sections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL DEFAULT 1,
            section_name TEXT NOT NULL,
            content TEXT,
            score REAL,
            generated_at DATETIME,
            model_used TEXT
        );

        CREATE TABLE IF NOT EXISTS chapters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL DEFAULT 1,
            number INTEGER NOT NULL,
            title TEXT,
            summary TEXT,
            word_count INTEGER DEFAULT 0,
            created_at DATETIME NOT NULL
        );

        CREATE TABLE IF NOT EXISTS material_feed (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL DEFAULT 1,
            category TEXT NOT NULL,
            name TEXT NOT NULL,
            file_path TEXT NOT NULL,
            description TEXT,
            tags TEXT DEFAULT '[]',
            added_at DATETIME NOT NULL,
            added_by TEXT DEFAULT 'manual'
        );

        CREATE TABLE IF NOT EXISTS writer_projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL DEFAULT 1,
            title TEXT NOT NULL,
            style TEXT NOT NULL DEFAULT 'research',
            topic TEXT NOT NULL DEFAULT '',
            stage TEXT NOT NULL DEFAULT 'outline_pending',
            outline_json TEXT DEFAULT NULL,
            sections_json TEXT DEFAULT NULL,
            audit_results_json TEXT DEFAULT NULL,
            metadata_json TEXT DEFAULT '{}',
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL
        );
    """)
    conn.commit()
    conn.close()
    logger.info("Project DB initialized for slug=%s", slug)
