"""
Financial Reporting API — Wiggleworm Media Ecosystem
Port: 8091

Multi-entity double-entry bookkeeping, P&L, balance sheets, tax prep,
inter-company revenue sharing, payroll schema, 12-month forecasting.

Usage:
    uvicorn main:app --host 0.0.0.0 --port 8091
"""
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from db.session import init_all_databases, seed_chart_of_accounts, VALID_ENTITIES
from routers import (
    transactions, financials, tax, intercompany, payroll,
    consolidated, projections, market, capital, audit, import_data,
    stripe_webhooks,
)

FINANCIAL_BEARER_TOKEN = os.getenv("FINANCIAL_BEARER_TOKEN", "")
security = HTTPBearer()


def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if FINANCIAL_BEARER_TOKEN and credentials.credentials != FINANCIAL_BEARER_TOKEN:
        raise HTTPException(401, "Invalid bearer token")
    return credentials.credentials


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize all entity databases on startup
    result = init_all_databases()
    print(f"[Financial Reporting] Initialized DBs: {result['initialized']}")

    # Seed default chart of accounts for any empty entity DB
    for entity in VALID_ENTITIES:
        seed_result = seed_chart_of_accounts(entity)
        if not seed_result.get("skipped"):
            print(f"[Financial Reporting] Seeded accounts for {entity}: {seed_result.get('seeded')} accounts")

    # Start consuming cross-pollination insights from Memory Cortex
    try:
        import sys as _sys
        _pt = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
        if _pt not in _sys.path:
            _sys.path.insert(0, _pt)
        from memory.client import MemoryClient
        _mc_consumer = MemoryClient("financial_reporting")
        _mc_consumer.start_consuming()
        print("[Financial Reporting] Memory push consumer started")
    except Exception as e:
        print(f"[Financial Reporting] Memory push consumer failed: {e}")

    yield
    print("[Financial Reporting] Shutdown.")


app = FastAPI(
    title="Wiggleworm Financial Reporting",
    description="Multi-entity financial platform for the Wiggleworm Media ecosystem",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8092"],  # EZ Report Rendering only
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

# All routers protected by bearer token
dependencies = [Depends(verify_token)] if FINANCIAL_BEARER_TOKEN else []

app.include_router(transactions.router, dependencies=dependencies, tags=["Transactions"])
app.include_router(financials.router, dependencies=dependencies, tags=["Financials"])
app.include_router(tax.router, dependencies=dependencies, tags=["Tax"])
app.include_router(intercompany.router, dependencies=dependencies, tags=["Inter-company"])
app.include_router(payroll.router, dependencies=dependencies, tags=["Payroll"])
app.include_router(capital.router, dependencies=dependencies, tags=["Capital"])
app.include_router(consolidated.router, dependencies=dependencies, tags=["Consolidated"])
app.include_router(projections.router, dependencies=dependencies, tags=["Projections"])
app.include_router(market.router, dependencies=dependencies, tags=["Market"])
app.include_router(audit.router, dependencies=dependencies, tags=["Audit"])
app.include_router(import_data.router, dependencies=dependencies, tags=["Import"])
# Stripe webhooks — NO auth (Stripe signs its own payloads)
app.include_router(stripe_webhooks.router, tags=["Webhooks"])


@app.get("/health")
def health():
    return {
        "service": "financial_reporting",
        "status": "ok",
        "port": 8091,
        "entities": sorted(VALID_ENTITIES),
    }


@app.post("/entity/{entity}/seed")
def seed_entity(entity: str, credentials=Depends(verify_token)):
    """Re-seed chart of accounts for an entity (idempotent)."""
    if entity not in VALID_ENTITIES:
        raise HTTPException(400, f"Unknown entity '{entity}'")
    return seed_chart_of_accounts(entity)
