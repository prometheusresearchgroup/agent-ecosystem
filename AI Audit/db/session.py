"""AI Audit Department — DB session singleton."""
from pathlib import Path
from sqlalchemy import text
from .schema import get_engine, audit_runs, audit_findings, audit_reports  # noqa: F401

_engine = None


def get_db():
    global _engine
    if _engine is None:
        db_dir = Path(__file__).parent.parent / "data"
        db_dir.mkdir(exist_ok=True)
        _engine = get_engine(str(db_dir / "ai_audit.db"))
    return _engine


def init_database():
    engine = get_db()
    with engine.connect() as conn:
        conn.execute(text("PRAGMA journal_mode=WAL"))
        conn.commit()
    return {"status": "ok", "db": "ai_audit.db"}
