"""
Approval Hub — Wiggleworm Media Operator Console
Port: 8096

Jonathan's central queue for reviewing and actioning all bot proposals
across every Wiggleworm entity. Immutable audit log of every decision.

Usage:
    uvicorn main:app --host 0.0.0.0 --port 8096
"""
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.staticfiles import StaticFiles

from db.session import init_database, VALID_ENTITIES
from routers import proposals, decisions

APPROVAL_HUB_BEARER_TOKEN = os.getenv("APPROVAL_HUB_BEARER_TOKEN", "")
security = HTTPBearer(auto_error=False)


def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if not APPROVAL_HUB_BEARER_TOKEN:
        return None  # No auth configured — open access (localhost only)
    if not credentials or credentials.credentials != APPROVAL_HUB_BEARER_TOKEN:
        raise HTTPException(401, "Invalid or missing bearer token")
    return credentials.credentials


@asynccontextmanager
async def lifespan(app: FastAPI):
    result = init_database()
    print(f"[Approval Hub] DB ready: {result}")
    # Start consuming cross-pollination insights from Memory Cortex
    try:
        import sys as _sys
        _pt = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
        if _pt not in _sys.path:
            _sys.path.insert(0, _pt)
        from memory.client import MemoryClient
        _mc_consumer = MemoryClient("approval_hub")
        _mc_consumer.start_consuming()
        print("[Approval Hub] Memory push consumer started")
    except Exception as e:
        print(f"[Approval Hub] Memory push consumer failed: {e}")
    yield
    print("[Approval Hub] Shutdown.")


app = FastAPI(
    title="Wiggleworm Approval Hub",
    description="Jonathan's operator console — central queue for all bot proposals across entities",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],   # Accessible from localhost / internal network
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

# Static UI
static_dir = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


@app.get("/", include_in_schema=False)
def ui():
    return FileResponse(str(static_dir / "index.html"))


# Health — no auth required
@app.get("/health")
def health():
    return {
        "service": "approval_hub",
        "status": "ok",
        "port": 8096,
        "entities": sorted(VALID_ENTITIES),
        "auth_enabled": bool(APPROVAL_HUB_BEARER_TOKEN),
    }


# All queue/decision endpoints
dependencies = [Depends(verify_token)] if APPROVAL_HUB_BEARER_TOKEN else []

app.include_router(proposals.router, dependencies=dependencies, tags=["Proposals"])
app.include_router(decisions.router, dependencies=dependencies, tags=["Decisions"])
