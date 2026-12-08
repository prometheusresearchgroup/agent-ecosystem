"""
Orchestrator — Wiggleworm Bot Workflow Engine
Port: 8097

Multi-step bot chain coordinator. Bots register workflows, start runs,
claim tasks, complete/fail steps. Engine auto-advances to next step.
Failed steps retry N times then escalate to Approval Hub.

Usage:
    uvicorn main:app --host 0.0.0.0 --port 8097
"""
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from db.session import init_database, VALID_ENTITIES
from routers import workflows, runs, task_actions

ORCHESTRATOR_BEARER_TOKEN = os.getenv("ORCHESTRATOR_BEARER_TOKEN", "")
security = HTTPBearer(auto_error=False)


def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if not ORCHESTRATOR_BEARER_TOKEN:
        return None
    if not credentials or credentials.credentials != ORCHESTRATOR_BEARER_TOKEN:
        raise HTTPException(401, "Invalid or missing bearer token")
    return credentials.credentials


@asynccontextmanager
async def lifespan(app: FastAPI):
    result = init_database()
    print(f"[Orchestrator] DB ready: {result}")
    # Start consuming cross-pollination insights from Memory Cortex
    try:
        import sys as _sys
        _pt = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
        if _pt not in _sys.path:
            _sys.path.insert(0, _pt)
        from memory.client import MemoryClient
        _mc_consumer = MemoryClient("orchestrator")
        _mc_consumer.start_consuming()
        print("[Orchestrator] Memory push consumer started")
    except Exception as e:
        print(f"[Orchestrator] Memory push consumer failed: {e}")
    yield
    print("[Orchestrator] Shutdown.")


app = FastAPI(
    title="Wiggleworm Bot Orchestrator",
    description="Multi-step workflow engine for bot chains across Wiggleworm entities",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["*"],
)


@app.get("/health")
def health():
    return {
        "service": "orchestrator",
        "status": "ok",
        "port": 8097,
        "entities": sorted(VALID_ENTITIES),
        "auth_enabled": bool(ORCHESTRATOR_BEARER_TOKEN),
    }


dependencies = [Depends(verify_token)] if ORCHESTRATOR_BEARER_TOKEN else []

app.include_router(workflows.router,    dependencies=dependencies, tags=["Workflows"])
app.include_router(runs.router,         dependencies=dependencies, tags=["Runs"])
app.include_router(task_actions.router, dependencies=dependencies, tags=["Tasks"])
