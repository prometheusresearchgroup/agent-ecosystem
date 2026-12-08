"""
main.py — Production Studio API (port 8104)
AI-assisted creative content pipeline: story -> episodes -> screenplay -> shots -> storyboard -> video prompts
"""
import os
from pathlib import Path

from dotenv import load_dotenv

# Load shared Productivity Tools .env
_pt_env = Path(__file__).parent.parent / ".env"
if _pt_env.resolve().exists():
    load_dotenv(_pt_env.resolve())
load_dotenv(Path(__file__).parent / ".env")

from contextlib import asynccontextmanager

from fastapi import FastAPI, Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from routers import projects, episodes, screenplays, shots, storyboards, videoprompts, material, pipeline


@asynccontextmanager
async def _lifespan(app: FastAPI):
    # Start consuming cross-pollination insights from Memory Cortex
    try:
        import importlib.util
        _client_path = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools/memory/client.py"
        _spec = importlib.util.spec_from_file_location("memory_client", _client_path)
        _mod = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        _mc = _mod.MemoryClient("production_studio")
        _mc.start_consuming()
        print("[Production Studio] Memory push consumer started")
    except Exception as e:
        print(f"[Production Studio] Memory push consumer failed: {e}")
    yield
    print("[Production Studio] Shutdown.")


app = FastAPI(
    title="Production Studio",
    description="Creative content pipeline: story -> episodes -> screenplay -> shot plan -> storyboard -> AI video prompts",
    version="1.0.0",
    lifespan=_lifespan,
)

PRODUCTION_STUDIO_TOKEN = os.getenv("PRODUCTION_STUDIO_TOKEN", "")
security = HTTPBearer(auto_error=False)


def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if not PRODUCTION_STUDIO_TOKEN:
        return
    if not credentials or credentials.credentials != PRODUCTION_STUDIO_TOKEN:
        raise HTTPException(401, "Invalid or missing bearer token")


_deps = [Depends(verify_token)] if PRODUCTION_STUDIO_TOKEN else []

for _router_mod in [projects, episodes, screenplays, shots, storyboards, videoprompts, material, pipeline]:
    app.include_router(_router_mod.router, dependencies=_deps)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "production-studio", "port": 8104}


@app.get("/")
async def root():
    return {
        "service": "Production Studio",
        "version": "1.0.0",
        "pipeline": "story -> episodes -> screenplay -> shot plan -> storyboard -> AI video prompts",
        "endpoints": {
            "create_project": "POST /projects",
            "list_projects": "GET /projects",
            "project_detail": "GET /projects/{id}",
            "ingest": "POST /projects/{id}/ingest",
            "ingest_status": "GET /projects/{id}/ingest/status",
            "analysis": "GET /projects/{id}/analysis",
            "voice": "GET /projects/{id}/voice",
            "episodes_generate": "POST /projects/{id}/episodes/generate",
            "episodes_import": "POST /projects/{id}/episodes/import",
            "episodes_list": "GET /projects/{id}/episodes",
            "screenplay": "POST /projects/{id}/episodes/{ep_id}/screenplay",
            "shots": "POST /projects/{id}/screenplays/{sp_id}/shots",
            "storyboard": "POST /projects/{id}/episodes/{ep_id}/storyboard",
            "videoprompts": "POST /projects/{id}/episodes/{ep_id}/videoprompts",
            "material": "GET /projects/{id}/material",
            "pipeline_status": "GET /projects/{id}/pipeline/status",
            "dashboard": "GET /projects/{id}/dashboard",
            "health": "GET /health",
        },
    }


# ── Memory search endpoints ─────────────────────────────────────────────────

from fastapi import Query as FastQuery
from typing import Optional as Opt


@app.get("/memory/search")
async def memory_search(
    q: str = FastQuery(..., description="Semantic search query"),
    k: int = FastQuery(5, ge=1, le=50),
):
    """Semantic search across production decisions in FAISS memory."""
    try:
        from memory_bridge import query_similar_productions
        results = query_similar_productions(q, k=k)
        return {"results": results, "count": len(results), "query": q}
    except Exception as e:
        return {"results": [], "count": 0, "query": q, "error": str(e)}
