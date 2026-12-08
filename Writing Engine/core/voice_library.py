"""
voice_library.py — Global, searchable voice profile library stored in a central SQLite database.

Allows saving, searching, retrieving, and borrowing voice profiles across projects.
Each profile entry stores the full voice metrics JSON, sample text, tags, and
provenance (source title/author, entity, project slug).
"""
import json
import logging
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

log = logging.getLogger("we.voice_library")

_DEFAULT_DB_DIR = Path(__file__).resolve().parent.parent / "data"
_DEFAULT_DB_PATH = _DEFAULT_DB_DIR / "voice_library.db"


class VoiceLibrary:
    """Global voice profile library backed by SQLite."""

    def __init__(self, db_path: Path = None):
        """Initialize with path to voice_library.db.

        If db_path is None, defaults to Writing Engine/data/voice_library.db.
        Creates the database and tables if they do not exist.
        """
        self.db_path = Path(db_path) if db_path else _DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()
        log.info("VoiceLibrary initialized at %s", self.db_path)

    # ── Schema ───────────────────────────────────────────────────────────────

    def init_db(self) -> None:
        """Create voice_entries and voice_borrowings tables if they don't exist."""
        conn = self._conn()
        try:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS voice_entries (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT,
                    source_title TEXT,
                    source_author TEXT,
                    entity TEXT,
                    project_slug TEXT,
                    profile_mode TEXT NOT NULL DEFAULT 'full',
                    metrics_json TEXT NOT NULL,
                    sample_text TEXT,
                    tags_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT
                );

                CREATE TABLE IF NOT EXISTS voice_borrowings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug TEXT NOT NULL,
                    voice_entry_id TEXT NOT NULL,
                    purpose TEXT DEFAULT 'reference',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (voice_entry_id) REFERENCES voice_entries(id)
                );

                CREATE INDEX IF NOT EXISTS idx_ve_name ON voice_entries(name);
                CREATE INDEX IF NOT EXISTS idx_ve_entity ON voice_entries(entity);
                CREATE INDEX IF NOT EXISTS idx_ve_project ON voice_entries(project_slug);
                CREATE INDEX IF NOT EXISTS idx_vb_project ON voice_borrowings(project_slug);
                CREATE INDEX IF NOT EXISTS idx_vb_entry ON voice_borrowings(voice_entry_id);
            """)
            conn.commit()
        finally:
            conn.close()

    # ── Connection helper ────────────────────────────────────────────────────

    def _conn(self) -> sqlite3.Connection:
        """Open a connection with row_factory set."""
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    # ── CRUD ─────────────────────────────────────────────────────────────────

    def save_profile(
        self,
        name: str,
        profile: dict,
        sample_text: str = "",
        tags: list = None,
        entity: str = None,
        project_slug: str = None,
        source_title: str = "",
        source_author: str = "",
        description: str = "",
        profile_mode: str = "full",
    ) -> str:
        """Save a voice profile to the library.

        Args:
            name: Display name for the voice (e.g., "Hemingway", "Project X Original").
            profile: Dict of voice metrics (from voice.compute_voice_profile()).
            sample_text: Optional representative text sample.
            tags: Optional list of string tags for categorization.
            entity: Optional entity name (e.g., "Wiggle Worm Media").
            project_slug: Optional project slug this voice was derived from.
            source_title: Title of the source work.
            source_author: Author of the source work.
            description: Free-text description of the voice.
            profile_mode: "full" or "partial" — indicates completeness.

        Returns:
            The UUID string of the newly created entry.
        """
        entry_id = str(uuid.uuid4())
        now = self._now()
        tags_json = json.dumps(tags or [])
        metrics_json = json.dumps(profile)

        conn = self._conn()
        try:
            conn.execute(
                """INSERT INTO voice_entries
                   (id, name, description, source_title, source_author,
                    entity, project_slug, profile_mode, metrics_json,
                    sample_text, tags_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (entry_id, name, description, source_title, source_author,
                 entity, project_slug, profile_mode, metrics_json,
                 sample_text, tags_json, now, now),
            )
            conn.commit()
            log.info("Saved voice profile '%s' as %s", name, entry_id)
        finally:
            conn.close()

        return entry_id

    def search(
        self,
        query: str = "",
        tags: list = None,
        entity: str = None,
        limit: int = 20,
    ) -> list[dict]:
        """Search voice profiles by name, tags, or entity.

        Args:
            query: Free-text search against name, description, source_title, source_author.
            tags: Filter to entries whose tags_json contains ALL of these tags.
            entity: Filter to entries belonging to this entity.
            limit: Max results to return (default 20).

        Returns:
            List of dicts with all entry fields plus parsed tags and metrics.
        """
        conn = self._conn()
        try:
            conditions = []
            params = []

            if query:
                conditions.append(
                    "(name LIKE ? OR description LIKE ? "
                    "OR source_title LIKE ? OR source_author LIKE ?)"
                )
                like_q = f"%{query}%"
                params.extend([like_q, like_q, like_q, like_q])

            if entity:
                conditions.append("entity = ?")
                params.append(entity)

            where = ""
            if conditions:
                where = "WHERE " + " AND ".join(conditions)

            sql = f"""SELECT * FROM voice_entries {where}
                      ORDER BY updated_at DESC LIMIT ?"""
            params.append(limit)

            rows = conn.execute(sql, params).fetchall()
            results = [self._row_to_dict(r) for r in rows]

            # Post-filter by tags (SQLite JSON support varies, so filter in Python)
            if tags:
                tag_set = set(t.lower() for t in tags)
                results = [
                    r for r in results
                    if tag_set.issubset(set(t.lower() for t in r.get("tags", [])))
                ]

            return results
        finally:
            conn.close()

    def get(self, entry_id: str) -> Optional[dict]:
        """Get a single voice profile entry by its UUID.

        Returns:
            Dict with all entry fields, or None if not found.
        """
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT * FROM voice_entries WHERE id = ?", (entry_id,)
            ).fetchone()
            if not row:
                return None
            return self._row_to_dict(row)
        finally:
            conn.close()

    def delete(self, entry_id: str) -> bool:
        """Remove a voice profile from the library.

        Also removes any borrowing records referencing this entry.

        Returns:
            True if the entry existed and was deleted, False otherwise.
        """
        conn = self._conn()
        try:
            # Check existence
            row = conn.execute(
                "SELECT id FROM voice_entries WHERE id = ?", (entry_id,)
            ).fetchone()
            if not row:
                return False

            conn.execute(
                "DELETE FROM voice_borrowings WHERE voice_entry_id = ?", (entry_id,)
            )
            conn.execute(
                "DELETE FROM voice_entries WHERE id = ?", (entry_id,)
            )
            conn.commit()
            log.info("Deleted voice profile %s", entry_id)
            return True
        finally:
            conn.close()

    # ── Borrowings ───────────────────────────────────────────────────────────

    def borrow(
        self,
        project_slug: str,
        entry_id: str,
        purpose: str = "reference",
    ) -> None:
        """Record that a project is borrowing a voice profile.

        Args:
            project_slug: The borrowing project's slug identifier.
            entry_id: UUID of the voice entry being borrowed.
            purpose: Why it's being borrowed (e.g., "reference", "style_match", "contrast").

        Raises:
            ValueError: If the voice entry does not exist.
        """
        conn = self._conn()
        try:
            # Verify entry exists
            row = conn.execute(
                "SELECT id FROM voice_entries WHERE id = ?", (entry_id,)
            ).fetchone()
            if not row:
                raise ValueError(f"Voice entry {entry_id} not found")

            # Prevent duplicate borrowings for same project+entry+purpose
            existing = conn.execute(
                """SELECT id FROM voice_borrowings
                   WHERE project_slug = ? AND voice_entry_id = ? AND purpose = ?""",
                (project_slug, entry_id, purpose),
            ).fetchone()
            if existing:
                log.debug(
                    "Borrowing already exists: project=%s entry=%s purpose=%s",
                    project_slug, entry_id, purpose,
                )
                return

            conn.execute(
                """INSERT INTO voice_borrowings
                   (project_slug, voice_entry_id, purpose, created_at)
                   VALUES (?, ?, ?, ?)""",
                (project_slug, entry_id, purpose, self._now()),
            )
            conn.commit()
            log.info(
                "Project '%s' borrowed voice %s (purpose: %s)",
                project_slug, entry_id, purpose,
            )
        finally:
            conn.close()

    def get_borrowings(self, project_slug: str) -> list[dict]:
        """Get all voice profiles borrowed by a project.

        Returns:
            List of dicts, each containing the borrowing record joined with
            the voice entry's name, entity, and metrics.
        """
        conn = self._conn()
        try:
            rows = conn.execute(
                """SELECT vb.id AS borrowing_id, vb.project_slug, vb.purpose,
                          vb.created_at AS borrowed_at,
                          ve.id AS entry_id, ve.name, ve.entity,
                          ve.source_title, ve.source_author,
                          ve.metrics_json, ve.tags_json
                   FROM voice_borrowings vb
                   JOIN voice_entries ve ON ve.id = vb.voice_entry_id
                   WHERE vb.project_slug = ?
                   ORDER BY vb.created_at DESC""",
                (project_slug,),
            ).fetchall()

            results = []
            for r in rows:
                d = dict(r)
                d["metrics"] = json.loads(d.pop("metrics_json", "{}"))
                d["tags"] = json.loads(d.pop("tags_json", "[]"))
                results.append(d)
            return results
        finally:
            conn.close()

    # ── Internal ─────────────────────────────────────────────────────────────

    def _row_to_dict(self, row: sqlite3.Row) -> dict:
        """Convert a sqlite3.Row to a plain dict with parsed JSON fields."""
        d = dict(row)
        d["metrics"] = json.loads(d.pop("metrics_json", "{}"))
        d["tags"] = json.loads(d.pop("tags_json", "[]"))
        return d
