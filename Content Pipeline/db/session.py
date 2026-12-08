from pathlib import Path
from sqlalchemy import text
from .schema import get_engine, content_items, content_assets, publish_log  # noqa: F401

VALID_ENTITIES = {"wiggleworm", "dengjen", "lizard_brain", "basement_productions"}

CONTENT_TYPES = {
    "wiggleworm":          ["tweet", "article", "announcement", "press_release"],
    "dengjen":             ["tweet", "article", "video", "announcement", "short"],
    "lizard_brain":        ["episode", "short", "tweet", "article"],
    "basement_productions":["episode", "short", "tweet", "news_segment"],
}

VALID_PLATFORMS = {"x", "peertube", "odysee", "rumble", "vimeo", "file"}

_engine = None

def get_db():
    global _engine
    if _engine is None:
        db_dir = Path(__file__).parent.parent / "data"
        db_dir.mkdir(exist_ok=True)
        _engine = get_engine(str(db_dir / "content_pipeline.db"))
    return _engine

def init_database():
    engine = get_db()
    with engine.connect() as conn:
        conn.execute(text("PRAGMA journal_mode=WAL"))
        conn.commit()
    return {"status": "ok", "db": "content_pipeline.db"}
