"""
Grok-powered market assessment service.
Fetches macro market commentary on-demand via Grok API.
"""
import os
import json
import httpx
from datetime import datetime

GROK_API_KEY = os.getenv("GROK_API_KEY", "")
GROK_API_URL = "https://api.x.ai/v1/chat/completions"
GROK_MODEL = "grok-2-latest"


async def get_market_assessment(include_trading_summary: bool = True) -> dict:
    """
    Call Grok API for macro market commentary.
    Optionally includes trading bot equity curve summary from bot logs.
    """
    if not GROK_API_KEY:
        return {
            "error": "GROK_API_KEY not configured",
            "assessment": None,
            "timestamp": datetime.utcnow().isoformat(),
        }

    trading_context = ""
    if include_trading_summary:
        trading_context = _load_trading_summary()

    prompt = f"""You are a concise financial analyst. Provide a brief macro market assessment covering:
1. Current crypto market conditions (BTC, SOL, DeFi)
2. Macro economic factors affecting crypto
3. Key risks to watch in the next 30 days
4. Overall sentiment: bearish/neutral/bullish with confidence %

{f'Trading bot context: {trading_context}' if trading_context else ''}

Be concise — 4 bullet points max per section. Use plain text, no markdown."""

    headers = {
        "Authorization": f"Bearer {GROK_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": GROK_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.3,
        "max_tokens": 500,
    }

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(GROK_API_URL, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            assessment_text = data["choices"][0]["message"]["content"]
    except Exception as e:
        return {
            "error": str(e),
            "assessment": None,
            "timestamp": datetime.utcnow().isoformat(),
        }

    return {
        "assessment": assessment_text,
        "model": GROK_MODEL,
        "trading_context_included": bool(trading_context),
        "timestamp": datetime.utcnow().isoformat(),
    }


def _load_trading_summary() -> str:
    """Load a short summary from trading bot logs for Grok context."""
    from pathlib import Path
    summary_parts = []

    profit_file = Path("/root/wiggleworm/Market App/trading_bot/logs/profit_allocations.json")
    if profit_file.exists():
        try:
            with open(profit_file) as f:
                lines = [json.loads(l) for l in f if l.strip()]
            if lines:
                last = lines[-1]
                summary_parts.append(f"Last profit sweep: ${last.get('amount', 0):.2f} on {last.get('date', 'unknown')}")
        except Exception:
            pass

    tax_file = Path("/root/wiggleworm/Market App/trading_bot/logs/tax_events.json")
    if tax_file.exists():
        try:
            with open(tax_file) as f:
                events = [json.loads(l) for l in f if l.strip()]
            if events:
                gains = [e.get("gain_loss", 0) for e in events[-10:]]
                total_recent = sum(gains)
                summary_parts.append(f"Last 10 trades P&L: ${total_recent:.2f}")
        except Exception:
            pass

    return "; ".join(summary_parts) if summary_parts else ""
