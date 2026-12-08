"""
EZ Report Rendering — Wiggleworm Media Ecosystem
Port: 8092

Consumes Financial Reporting API (port 8091) → renders HTML/PDF reports.
Thin service: Jinja2 templates + WeasyPrint PDF + Matplotlib charts.

Usage:
    uvicorn main:app --host 0.0.0.0 --port 8092
"""
import os
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

import httpx
from fastapi import FastAPI, HTTPException, Query, Depends
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.staticfiles import StaticFiles

from renderer import (
    render_pnl, render_balance_sheet, render_cash_flow,
    render_tax, render_revenue_sharing, render_consolidated,
    render_trading_performance, render_master_report,
    OUTPUTS_DIR,
)

EMAIL_API = os.getenv("EMAIL_API_URL", "http://localhost:8090")
EMAIL_TOKEN = os.getenv("EMAIL_BEARER_TOKEN", "")
EZ_BEARER_TOKEN = os.getenv("EZ_REPORT_BEARER_TOKEN", "")

security = HTTPBearer()

app = FastAPI(
    title="Wiggleworm EZ Report Rendering",
    description="HTML/PDF financial report rendering for the Wiggleworm ecosystem",
    version="1.0.0",
)

app.mount("/static", StaticFiles(directory="static"), name="static")


def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if EZ_BEARER_TOKEN and credentials.credentials != EZ_BEARER_TOKEN:
        raise HTTPException(401, "Invalid bearer token")
    return credentials.credentials


def _respond(html: str, pdf_path: Optional[Path], fmt: str):
    """Return HTML or PDF response."""
    if fmt == "pdf" and pdf_path and pdf_path.exists():
        return FileResponse(str(pdf_path), media_type="application/pdf")
    return HTMLResponse(html)


def _default_period():
    """Default: current month."""
    today = date.today()
    from_date = today.replace(day=1)
    return from_date, today


# ---- REPORT ENDPOINTS ----

@app.get("/render/pnl/{entity}")
def render_pnl_endpoint(
    entity: str,
    from_date: Optional[date] = Query(None, alias="from"),
    to_date: Optional[date] = Query(None, alias="to"),
    method: str = Query("accrual", regex="^(cash|accrual)$"),
    format: str = Query("html", alias="format", regex="^(html|pdf)$"),
    credentials=Depends(verify_token),
):
    if not from_date or not to_date:
        from_date, to_date = _default_period()
    try:
        html, pdf_path = render_pnl(entity, from_date, to_date, method=method, fmt=format)
        return _respond(html, pdf_path, format)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Financial API error: {e}")
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/render/balance_sheet/{entity}")
def render_balance_sheet_endpoint(
    entity: str,
    as_of: Optional[date] = Query(None),
    format: str = Query("html", alias="format", regex="^(html|pdf)$"),
    credentials=Depends(verify_token),
):
    if not as_of:
        as_of = date.today()
    try:
        html, pdf_path = render_balance_sheet(entity, as_of, fmt=format)
        return _respond(html, pdf_path, format)
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/render/cash_flow/{entity}")
def render_cash_flow_endpoint(
    entity: str,
    from_date: Optional[date] = Query(None, alias="from"),
    to_date: Optional[date] = Query(None, alias="to"),
    format: str = Query("html", alias="format", regex="^(html|pdf)$"),
    credentials=Depends(verify_token),
):
    if not from_date or not to_date:
        from_date, to_date = _default_period()
    try:
        html, pdf_path = render_cash_flow(entity, from_date, to_date, fmt=format)
        return _respond(html, pdf_path, format)
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/render/tax/{entity}")
def render_tax_endpoint(
    entity: str,
    from_date: Optional[date] = Query(None, alias="from"),
    to_date: Optional[date] = Query(None, alias="to"),
    format: str = Query("pdf", alias="format", regex="^(html|pdf)$"),
    credentials=Depends(verify_token),
):
    if not from_date or not to_date:
        today = date.today()
        from_date = date(today.year, 1, 1)
        to_date = today
    try:
        html, pdf_path = render_tax(entity, from_date, to_date, fmt=format)
        return _respond(html, pdf_path, format)
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/render/consolidated")
def render_consolidated_endpoint(
    from_date: Optional[date] = Query(None, alias="from"),
    to_date: Optional[date] = Query(None, alias="to"),
    format: str = Query("html", alias="format", regex="^(html|pdf)$"),
    credentials=Depends(verify_token),
):
    if not from_date or not to_date:
        from_date, to_date = _default_period()
    try:
        html, pdf_path = render_consolidated(from_date, to_date, fmt=format)
        return _respond(html, pdf_path, format)
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/render/trading_performance")
def render_trading_endpoint(
    from_date: Optional[date] = Query(None, alias="from"),
    to_date: Optional[date] = Query(None, alias="to"),
    format: str = Query("html", alias="format", regex="^(html|pdf)$"),
    credentials=Depends(verify_token),
):
    if not from_date or not to_date:
        from_date, to_date = _default_period()
    try:
        html, pdf_path = render_trading_performance(from_date, to_date, fmt=format)
        return _respond(html, pdf_path, format)
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/render/master")
def render_master_endpoint(
    from_date: Optional[date] = Query(None, alias="from"),
    to_date: Optional[date] = Query(None, alias="to"),
    format: str = Query("pdf", alias="format", regex="^(html|pdf)$"),
    deliver: Optional[str] = Query(None),  # "email" → send to Jonathan
    credentials=Depends(verify_token),
):
    """
    Full monthly master report (all entities, all sections).
    deliver=email → renders then sends via Email API to Jonathan.
    """
    if not from_date or not to_date:
        today = date.today()
        # Default to previous month (for monthly reports)
        last_month_end = today.replace(day=1) - timedelta(days=1)
        from_date = last_month_end.replace(day=1)
        to_date = last_month_end

    try:
        html, pdf_path = render_master_report(from_date, to_date, fmt=format)

        if deliver == "email" and pdf_path and pdf_path.exists():
            _deliver_master_report(pdf_path, from_date)

        return _respond(html, pdf_path, format)
    except Exception as e:
        raise HTTPException(500, str(e))


def _deliver_master_report(pdf_path: Path, report_month: date):
    """Send master report PDF to Jonathan via Email API."""
    report_name = report_month.strftime("%B %Y")
    headers = {}
    if EMAIL_TOKEN:
        headers["Authorization"] = f"Bearer {EMAIL_TOKEN}"

    payload = {
        "from": "admin",
        "to": ["jonathan@wiggleworm.com"],  # placeholder — uses entity email mapping
        "subject": f"Monthly Master Report — {report_name}",
        "body": f"Please find attached the monthly master financial report for {report_name}.\n\nRequires your review and approval.",
        "attachments": [str(pdf_path)],
    }
    try:
        httpx.post(f"{EMAIL_API}/email/send", json=payload, headers=headers, timeout=30)
    except Exception as e:
        # Non-fatal: log error but don't fail the render response
        print(f"[EZ Report] Email delivery failed: {e}")


@app.get("/health")
def health():
    return {
        "service": "ez_report_rendering",
        "status": "ok",
        "port": 8092,
        "financial_api": os.getenv("FINANCIAL_API_URL", "http://localhost:8091"),
    }
