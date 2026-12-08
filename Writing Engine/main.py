"""
Wiggle Worm Writing Engine
Port: 8095

Unified writing engine that consolidates Book Editor and Production Studio
into one service. Serves all entities in the Wiggle Worm ecosystem.

Supports five project faces:
  - book_editing: Full manuscript editing pipeline
  - article: Blog/news article writing
  - research_paper: Academic paper writing with citations
  - book_writing: Original book creation
  - screenplay: Screenplay + production pipeline

Usage:
    uvicorn main:app --host 0.0.0.0 --port 8095
"""
import logging
import os
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

# ── Path setup ────────────────────────────────────────────────────────────────
_WE_ROOT = Path(__file__).resolve().parent
_PT_ROOT = _WE_ROOT.parent
if str(_PT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PT_ROOT))
if str(_WE_ROOT) not in sys.path:
    sys.path.insert(0, str(_WE_ROOT))

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("we.main")

# ── Imports ───────────────────────────────────────────────────────────────────
from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.staticfiles import StaticFiles

from db.session import init_master_db, get_master_conn

# ── Auth ──────────────────────────────────────────────────────────────────────
WRITING_ENGINE_TOKEN = os.getenv("WRITING_ENGINE_TOKEN", "")
security = HTTPBearer(auto_error=False)


def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
    """Optional bearer token authentication.

    If WRITING_ENGINE_TOKEN is not set, all requests pass through.
    If set, requests must include a valid Authorization: Bearer <token> header.
    """
    if not WRITING_ENGINE_TOKEN:
        return None
    if not credentials or credentials.credentials != WRITING_ENGINE_TOKEN:
        raise HTTPException(401, "Invalid or missing bearer token")
    return credentials.credentials


# ── Lifespan ──────────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize master database
    init_master_db()
    logger.info("Master DB initialized")

    # Start Memory Cortex consumer
    try:
        from memory.client import MemoryClient
        _mc = MemoryClient("writing_engine")

        def _handle_cross_domain_insight(insight: dict):
            source = insight.get("source_service", "unknown")
            text = insight.get("text", "")[:200]
            relevance = insight.get("relevance", 0.0)
            logger.info(
                "Cross-domain insight from %s (rel=%.3f): %s",
                source, relevance, text,
            )

        _mc.on_insight(_handle_cross_domain_insight)
        app.state.memory_client = _mc
        logger.info("Memory Cortex consumer started")
    except Exception as e:
        app.state.memory_client = None
        logger.warning("Memory Cortex consumer unavailable: %s", e)

    logger.info(
        "Wiggle Worm Writing Engine started on port 8095 at %s",
        datetime.now(timezone.utc).isoformat(),
    )

    yield

    logger.info("Writing Engine shutting down")


# ── App ───────────────────────────────────────────────────────────────────────
app = FastAPI(
    title="Wiggle Worm Writing Engine",
    description=(
        "Unified writing engine for the Wiggle Worm ecosystem. "
        "Consolidates Book Editor and Production Studio into one service. "
        "Supports book editing, articles, research papers, book writing, and screenplays."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:8100",   # Wiggleworm Hub
        "http://localhost:8095",   # Self (dashboard)
        "https://dengjen.com",     # DengJen production domain
        "https://www.dengjen.com",
    ],
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["*"],
)

# Static files for dashboard
static_dir = _WE_ROOT / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


# ── Health ────────────────────────────────────────────────────────────────────
@app.get("/health")
def health():
    """Service health check."""
    try:
        conn = get_master_conn()
        project_count = conn.execute(
            "SELECT COUNT(*) FROM projects WHERE status != 'archived'"
        ).fetchone()[0]
        conn.close()
        db_status = "ok"
    except Exception as e:
        project_count = 0
        db_status = f"error: {e}"

    return {
        "service": "writing_engine",
        "status": "ok" if db_status == "ok" else "degraded",
        "port": 8095,
        "db": db_status,
        "active_projects": project_count,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# ── Stats ─────────────────────────────────────────────────────────────────────
@app.get("/stats")
def stats():
    """System-wide statistics: project counts by type and status."""
    try:
        conn = get_master_conn()

        # Count by project_type
        type_rows = conn.execute(
            "SELECT project_type, COUNT(*) as cnt FROM projects "
            "WHERE status != 'archived' GROUP BY project_type"
        ).fetchall()
        by_type = {row["project_type"]: row["cnt"] for row in type_rows}

        # Count by status
        status_rows = conn.execute(
            "SELECT status, COUNT(*) as cnt FROM projects GROUP BY status"
        ).fetchall()
        by_status = {row["status"]: row["cnt"] for row in status_rows}

        # Count by entity
        entity_rows = conn.execute(
            "SELECT entity, COUNT(*) as cnt FROM projects "
            "WHERE status != 'archived' GROUP BY entity"
        ).fetchall()
        by_entity = {row["entity"]: row["cnt"] for row in entity_rows}

        total = conn.execute(
            "SELECT COUNT(*) FROM projects WHERE status != 'archived'"
        ).fetchone()[0]

        conn.close()

        return {
            "total_active": total,
            "by_type": by_type,
            "by_status": by_status,
            "by_entity": by_entity,
        }
    except Exception as e:
        logger.error("Stats query failed: %s", e)
        return {
            "total_active": 0,
            "by_type": {},
            "by_status": {},
            "by_entity": {},
            "error": str(e),
        }


# ── Routers ───────────────────────────────────────────────────────────────────
from routers.projects import router as projects_router
from routers.instructions import router as instructions_router
from routers.outlines import router as outlines_router
from routers.writing import router as writing_router
from routers.editing import router as editing_router
from routers.references import router as references_router
from routers.voice_library import router as voice_library_router
from routers.output import router as output_router
from routers.production import router as production_router
from routers.flow import router as flow_router

dependencies = [Depends(verify_token)] if WRITING_ENGINE_TOKEN else []

app.include_router(projects_router, dependencies=dependencies, tags=["Projects"])
app.include_router(instructions_router, dependencies=dependencies, tags=["Instructions"])
app.include_router(outlines_router, dependencies=dependencies, tags=["Outlines"])
app.include_router(writing_router, dependencies=dependencies, tags=["Writing"])
app.include_router(editing_router, dependencies=dependencies, tags=["Editing"])
app.include_router(references_router, dependencies=dependencies, tags=["References"])
app.include_router(voice_library_router, dependencies=dependencies, tags=["Voice Library"])
app.include_router(output_router, dependencies=dependencies, tags=["Output"])
app.include_router(production_router, dependencies=dependencies, tags=["Production"])
app.include_router(flow_router, dependencies=dependencies, tags=["Pipeline Flow"])
