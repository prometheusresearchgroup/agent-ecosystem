"""
Market assessment endpoint — Grok-powered macro commentary.
"""
from fastapi import APIRouter, Query

from services.grok_assessment import get_market_assessment

router = APIRouter()


@router.get("/market/assessment")
async def market_assessment(include_trading: bool = Query(True)):
    """
    Grok-powered macro market assessment.
    Includes trading bot equity curve summary if available.
    Requires GROK_API_KEY in environment.
    """
    return await get_market_assessment(include_trading_summary=include_trading)
