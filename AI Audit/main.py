"""
AI Audit Department — Wiggleworm Media
Port: 8099

Three-reviewer audit chain: accuracy (Claude) → bias (Gemini) → slant (Grok)
→ Lead synthesis (Claude) → Approval Hub proposal for Jonathan's sign-off.

All four calls fall back to Grok via FALLBACK_CHAIN when Claude/Gemini keys are unset.

Usage:
    uvicorn main:app --host 0.0.0.0 --port 8099
"""
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from db.session import init_database
from routers.audits import router as audits_router

AI_AUDIT_BEARER_TOKEN = os.getenv("AI_AUDIT_BEARER_TOKEN", "")
security = HTTPBearer(auto_error=False)


def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if not AI_AUDIT_BEARER_TOKEN:
        return None
    if not credentials or credentials.credentials != AI_AUDIT_BEARER_TOKEN:
        raise HTTPException(401, "Invalid or missing bearer token")
    return credentials.credentials


@asynccontextmanager
async def lifespan(app: FastAPI):
    result = init_database()
    print(f"[AI Audit] DB ready: {result}")
    # Start consuming cross-pollination insights from Memory Cortex
    try:
        import sys as _sys
        _pt = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
        if _pt not in _sys.path:
            _sys.path.insert(0, _pt)
        from memory.client import MemoryClient
        _mc_consumer = MemoryClient("ai_audit")
        _mc_consumer.start_consuming()
        print("[AI Audit] Memory push consumer started")
    except Exception as e:
        print(f"[AI Audit] Memory push consumer failed: {e}")
    yield
    print("[AI Audit] Shutdown.")


app = FastAPI(
    title="Wiggleworm AI Audit Department",
    description="Three-reviewer AI audit chain with lead synthesis and Approval Hub integration",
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
        "service":   "ai_audit",
        "status":    "ok",
        "port":      8099,
        "reviewers": ["accuracy (analyze)", "bias (bias_check)", "slant (research)"],
        "lead":      "coordinate",
    }


dependencies = [Depends(verify_token)] if AI_AUDIT_BEARER_TOKEN else []
app.include_router(audits_router, dependencies=dependencies, tags=["Audits"])
