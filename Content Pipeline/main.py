"""
Content Pipeline — Wiggleworm Media
Port: 8098

Content calendar, asset management, and publishing workflow.
draft → bot_review (Orchestrator) → pending_approval (Approval Hub) → approved → published

Usage:
    uvicorn main:app --host 0.0.0.0 --port 8098
"""
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from db.session import init_database, VALID_ENTITIES, CONTENT_TYPES
from routers import content, publishing
from services.workflow import ensure_workflow_registered

CONTENT_PIPELINE_BEARER_TOKEN = os.getenv("CONTENT_PIPELINE_BEARER_TOKEN", "")
security = HTTPBearer(auto_error=False)


def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if not CONTENT_PIPELINE_BEARER_TOKEN:
        return None
    if not credentials or credentials.credentials != CONTENT_PIPELINE_BEARER_TOKEN:
        raise HTTPException(401, "Invalid or missing bearer token")
    return credentials.credentials


@asynccontextmanager
async def lifespan(app: FastAPI):
    result = init_database()
    print(f"[Content Pipeline] DB ready: {result}")
    # Register content_review workflow in Orchestrator
    try:
        ensure_workflow_registered()
        print("[Content Pipeline] content_review workflow registered in Orchestrator")
    except Exception as e:
        print(f"[Content Pipeline] Warning: could not register workflow: {e}")
    # Start consuming cross-pollination insights from Memory Cortex
    try:
        import sys as _sys
        _pt = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
        if _pt not in _sys.path:
            _sys.path.insert(0, _pt)
        from memory.client import MemoryClient
        _mc_consumer = MemoryClient("content_pipeline")
        _mc_consumer.start_consuming()
        print("[Content Pipeline] Memory push consumer started")
    except Exception as e:
        print(f"[Content Pipeline] Memory push consumer failed: {e}")
    yield
    print("[Content Pipeline] Shutdown.")


app = FastAPI(
    title="Wiggleworm Content Pipeline",
    description="Content calendar, asset management, and publishing workflow for all entities",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["*"],
)


@app.get("/health")
def health():
    return {
        "service": "content_pipeline",
        "status": "ok",
        "port": 8098,
        "entities": sorted(VALID_ENTITIES),
        "content_types": CONTENT_TYPES,
    }


dependencies = [Depends(verify_token)] if CONTENT_PIPELINE_BEARER_TOKEN else []

app.include_router(content.router,    dependencies=dependencies, tags=["Content"])
app.include_router(publishing.router, dependencies=dependencies, tags=["Publishing"])
