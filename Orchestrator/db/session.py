"""Orchestrator — DB session singleton."""
from pathlib import Path
from sqlalchemy import text
from .schema import get_engine, workflow_definitions, workflow_runs, tasks, run_logs  # noqa: F401

VALID_ENTITIES = {
    "wiggleworm", "dengjen", "lizard_brain", "basement_productions",
}

_engine = None


def get_db():
    global _engine
    if _engine is None:
        db_dir = Path(__file__).parent.parent / "data"
        db_dir.mkdir(exist_ok=True)
        _engine = get_engine(str(db_dir / "orchestrator.db"))
    return _engine


def init_database():
    engine = get_db()
    with engine.connect() as conn:
        conn.execute(text("PRAGMA journal_mode=WAL"))
        # Add completion_callback_url column if missing (migration for existing DBs)
        cols = [r[1] for r in conn.execute(text("PRAGMA table_info(workflow_runs)"))]
        if "completion_callback_url" not in cols:
            conn.execute(text(
                "ALTER TABLE workflow_runs ADD COLUMN completion_callback_url TEXT"
            ))
        conn.commit()
    return {"status": "ok", "db": "orchestrator.db"}
