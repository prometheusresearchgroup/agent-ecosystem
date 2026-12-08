"""
Approval Hub — DB session management.
Single shared SQLite DB for the hub (all entities, separated by 'entity' column).
"""
import os
from pathlib import Path

from sqlalchemy import text

from .schema import get_engine, proposals, audit_log  # noqa: F401

VALID_ENTITIES = {
    "wiggleworm",
    "dengjen",
    "lizard_brain",
    "basement_productions",
}

_engine = None


def get_db():
    global _engine
    if _engine is None:
        db_dir = Path(__file__).parent.parent / "data"
        db_dir.mkdir(exist_ok=True)
        _engine = get_engine(str(db_dir / "approval_hub.db"))
    return _engine


def init_database():
    engine = get_db()
    with engine.connect() as conn:
        # WAL mode for better concurrency
        conn.execute(text("PRAGMA journal_mode=WAL"))
        conn.commit()
    return {"status": "ok", "db": "approval_hub.db"}
