"""
Wiggleworm Hub — Unified Dashboard
Port: 8100

Single pane of glass for all Wiggleworm services. Stateless proxy/aggregator.
Proxies API calls to 8 backend services. No local database.

Usage:
    uvicorn main:app --host 0.0.0.0 --port 8100
"""
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.staticfiles import StaticFiles

from config import SERVICES, DEPARTMENTS
from routers import proxy, aggregation, claude_stub, reports

HUB_BEARER_TOKEN = os.getenv("HUB_BEARER_TOKEN", "")
security = HTTPBearer(auto_error=False)


def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if not HUB_BEARER_TOKEN:
        return None
    if not credentials or credentials.credentials != HUB_BEARER_TOKEN:
        raise HTTPException(401, "Invalid or missing bearer token")
    return credentials.credentials


@asynccontextmanager
async def lifespan(app: FastAPI):
    print(f"[Hub] Starting — {len(SERVICES)} services, {len(DEPARTMENTS)} departments")
    yield
    print("[Hub] Shutdown.")


app = FastAPI(
    title="Wiggleworm Hub",
    description="Unified dashboard for all Wiggleworm services",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

static_dir = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


@app.get("/", include_in_schema=False)
def ui():
    return FileResponse(str(static_dir / "index.html"))


@app.get("/health")
def health():
    return {
        "service": "hub",
        "status": "ok",
        "port": 8100,
        "services_registered": len(SERVICES),
        "auth_enabled": bool(HUB_BEARER_TOKEN),
    }


dependencies = [Depends(verify_token)] if HUB_BEARER_TOKEN else []

app.include_router(proxy.router, dependencies=dependencies, tags=["Proxy"])
app.include_router(aggregation.router, dependencies=dependencies, tags=["Aggregation"])
app.include_router(claude_stub.router, dependencies=dependencies, tags=["Claude"])
app.include_router(reports.router, dependencies=dependencies, tags=["Reports"])
