"""
Data import endpoints — trading bot sync, manual data load.
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional

from services.trading_bot_sync import import_tax_events, import_profit_allocations, sync_crypto_holdings

router = APIRouter()


class CryptoHoldingIn(BaseModel):
    asset: str
    quantity: float
    cost_basis_usd: float
    acquired_date: str  # YYYY-MM-DD
    source: str = "TRADE"
    notes: Optional[str] = None


@router.post("/import/trading_bot")
def import_trading_bot_data():
    """
    Import all trading bot data from default log paths.
    Cron job calls this daily at 00:15 UTC.
    """
    tax_result = import_tax_events()
    alloc_result = import_profit_allocations()
    return {
        "tax_events": tax_result,
        "profit_allocations": alloc_result,
    }


@router.post("/import/trading_bot/tax_events")
def import_tax_events_endpoint():
    """Import just tax events from default path."""
    return import_tax_events()


@router.post("/import/trading_bot/profit_allocations")
def import_profit_allocations_endpoint():
    """Import just profit allocations from default path."""
    return import_profit_allocations()


@router.post("/import/crypto_holdings")
def import_crypto_holdings(holdings: list[CryptoHoldingIn]):
    """Sync crypto holdings snapshot into market_app.db."""
    data = [h.model_dump() for h in holdings]
    return sync_crypto_holdings(data)
