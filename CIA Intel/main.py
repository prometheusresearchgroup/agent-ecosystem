"""
DengJen CIA Intelligence Aggregator
Port: 8102

Aggregates global news from 90+ sources, detects propaganda & coordinated
messaging, maps correlations geographically, and produces daily Intel Briefs.

Usage:
    uvicorn main:app --host 0.0.0.0 --port 8102
"""
import logging
import os
import sys
import uuid
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from services.log_config import setup_logging

setup_logging()
logger = logging.getLogger("cia.main")

from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse
from pathlib import Path

from db.session import init_database, get_db
from db.schema import sources as sources_table
from config import INITIAL_SOURCES

CIA_BEARER_TOKEN = os.getenv("CIA_INTEL_BEARER_TOKEN", "")
security = HTTPBearer(auto_error=False)

_PT_ROOT = Path(__file__).parent.parent
if str(_PT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PT_ROOT))


def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if not CIA_BEARER_TOKEN:
        return None
    if not credentials or credentials.credentials != CIA_BEARER_TOKEN:
        raise HTTPException(401, "Invalid or missing bearer token")
    return credentials.credentials


def _seed_sources():
    """Insert initial sources if the table is empty."""
    engine = get_db()
    from sqlalchemy import select, func
    with engine.connect() as conn:
        count = conn.execute(
            select(func.count()).select_from(sources_table)
        ).scalar()
    if count > 0:
        return count

    now = datetime.now(timezone.utc)
    rows = []
    for src in INITIAL_SOURCES:
        rows.append({
            "id": str(uuid.uuid4()),
            "name": src["name"],
            "url": src["url"],
            "connector_type": src["connector_type"],
            "category": src["category"],
            "reliability_score": src["reliability_score"],
            "political_flag": src.get("political_flag"),
            "country": src.get("country"),
            "language": src.get("language", "en"),
            "poll_interval_min": src.get("poll_interval_min", 60),
            "active": True,
            "article_count": 0,
            "created_at": now,
            "updated_at": now,
            "config_json": src.get("config_json"),
        })
    with engine.begin() as conn:
        conn.execute(sources_table.insert(), rows)
    return len(rows)


@asynccontextmanager
async def lifespan(app: FastAPI):
    result = init_database()
    logger.info("DB ready: %s", result)
    seeded = _seed_sources()
    logger.info("Sources: %s", seeded)

    # Start scheduler
    from services.scheduler import start_scheduler, stop_scheduler
    start_scheduler()

    # Start Living Memory consumer with cross-domain insight handler
    try:
        import sys as _sys
        _pt = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
        if _pt not in _sys.path:
            _sys.path.insert(0, _pt)
        from memory.client import MemoryClient
        _mc = MemoryClient("cia_intel")

        def _handle_cross_domain_insight(insight: dict):
            source = insight.get("source_service", "unknown")
            text = insight.get("text", "")[:200]
            relevance = insight.get("relevance", 0.0)
            lesson_id = insight.get("lesson_id", "")
            logger.info("Cross-domain insight from %s (rel=%.3f): %s",
                       source, relevance, text)
            if lesson_id:
                try:
                    _mc.feedback(lesson_id, "accepted")
                except Exception:
                    pass

        _mc.on_insight(_handle_cross_domain_insight)
        app.state.memory_client = _mc
        logger.info("Memory push consumer started (custom handler)")
    except Exception as e:
        app.state.memory_client = None
        logger.error("Memory consumer failed: %s", e)

    yield

    stop_scheduler()
    logger.info("Shutdown.")


app = FastAPI(
    title="DengJen CIA Intelligence Aggregator",
    description="Global news aggregation, propaganda detection, correlation mapping, and daily Intel Briefs",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:8100",   # Wiggleworm Hub
        "http://localhost:8102",   # Self (dashboard)
        "https://dengjen.com",     # DengJen production domain
        "https://www.dengjen.com",
    ],
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["*"],
)

# Static files for dashboard
static_dir = Path(__file__).parent / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


@app.get("/health")
def health():
    from sqlalchemy import select, func
    engine = get_db()
    with engine.connect() as conn:
        src_count = conn.execute(
            select(func.count()).select_from(sources_table)
        ).scalar()
    return {
        "service": "cia_intel",
        "status": "ok",
        "port": 8102,
        "sources": src_count,
    }


# ── Routers ──────────────────────────────────────────────────────────────────
from routers.sources import router as sources_router
from routers.articles import router as articles_router
from routers.analysis import router as analysis_router
from routers.events import router as events_router
from routers.correlations import router as correlations_router
from routers.briefs import router as briefs_router
from routers.hypotheses import router as hypotheses_router
from routers.dashboard import router as dashboard_router
from routers.youtube import router as youtube_router
from routers.investigations import router as investigations_router

dependencies = [Depends(verify_token)] if CIA_BEARER_TOKEN else []
app.include_router(sources_router, dependencies=dependencies, tags=["Sources"])
app.include_router(articles_router, dependencies=dependencies, tags=["Articles"])
app.include_router(analysis_router, dependencies=dependencies, tags=["Analysis"])
app.include_router(events_router, dependencies=dependencies, tags=["Events"])
app.include_router(correlations_router, dependencies=dependencies, tags=["Correlations"])
app.include_router(briefs_router, dependencies=dependencies, tags=["Briefs"])
app.include_router(hypotheses_router, dependencies=dependencies, tags=["Hypotheses"])
app.include_router(dashboard_router, dependencies=dependencies, tags=["Dashboard"])
app.include_router(youtube_router, dependencies=dependencies, tags=["YouTube"])
app.include_router(investigations_router, dependencies=dependencies, tags=["Investigations"])


# ── Stats endpoint ────────────────────────────────────────────────────────────
@app.get("/stats")
def system_stats():
    """System-wide statistics."""
    from sqlalchemy import select, func
    engine = get_db()
    from db.schema import articles, events as events_table, correlations as corr_table, analyses as analyses_table
    with engine.connect() as conn:
        return {
            "sources": conn.execute(select(func.count()).select_from(sources_table)).scalar(),
            "articles": conn.execute(select(func.count()).select_from(articles)).scalar(),
            "events": conn.execute(select(func.count()).select_from(events_table)).scalar(),
            "correlations": conn.execute(select(func.count()).select_from(corr_table)).scalar(),
            "analyses": conn.execute(select(func.count()).select_from(analyses_table)).scalar(),
        }
