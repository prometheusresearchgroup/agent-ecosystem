"""
Trading bot data import service.
Syncs trading bot logs into market_app.db.

Source files (from trading bot):
  - logs/tax_events.json   (JSONL: one trade event per line)
  - logs/profit_allocations.json (JSONL: profit allocation events)
"""
import json
import logging
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Optional

logger = logging.getLogger("financial_reporting")

from db.session import get_session
from db.schema import Account, AccountType, JournalEntry, JournalLine, CashEvent, CashDirection, Capital, CapitalType, CryptoHolding, AuditLog
from services.double_entry import create_journal_entry

ENTITY = "market_app"
BOT_ROOT = Path("/root/wiggleworm/Market App/trading_bot")
TAX_EVENTS_FILE = BOT_ROOT / "logs" / "tax_events.json"
PROFIT_ALLOC_FILE = BOT_ROOT / "logs" / "profit_allocations.json"


def _get_or_create_account(session, code: str, name: str, acct_type: AccountType) -> Account:
    acct = session.query(Account).filter_by(code=code, entity=ENTITY).first()
    if not acct:
        acct = Account(code=code, name=name, type=acct_type, entity=ENTITY)
        session.add(acct)
        session.flush()
    return acct


def import_tax_events(file_path: Optional[Path] = None) -> dict:
    """
    Import trading bot tax events (JSONL) into market_app.db.
    Expected format per line:
      {"date": "2026-01-15", "asset": "SOL", "type": "SELL", "quantity": 1.5,
       "proceeds": 225.00, "cost_basis": 180.00, "gain_loss": 45.00, "source": "drift"}
    """
    path = file_path or TAX_EVENTS_FILE
    if not path.exists():
        return {"error": f"File not found: {path}", "imported": 0}

    session = get_session(ENTITY)
    imported = 0
    skipped = 0
    errors = []

    try:
        with open(path, "r") as f:
            lines = [l.strip() for l in f if l.strip()]

        for i, raw in enumerate(lines):
            try:
                event = json.loads(raw)
                event_date = datetime.strptime(event["date"], "%Y-%m-%d").date()
                asset = event.get("asset", "SOL")
                event_type = event.get("type", "TRADE")
                proceeds = float(event.get("proceeds", 0))
                cost_basis = float(event.get("cost_basis", 0))
                gain_loss = float(event.get("gain_loss", 0))

                # Check for duplicate (by reference)
                ref = f"BOT-TAX-{event.get('date')}-{i}"
                existing = session.query(JournalEntry).filter_by(reference=ref).first()
                if existing:
                    skipped += 1
                    continue

                description = f"Trading bot {event_type}: {event.get('quantity', '')} {asset} @ ${proceeds:.2f}"

                # Simple journal entry: debit Cash (proceeds), credit Trading Revenue (gain/loss)
                cash_acct = _get_or_create_account(session, "1000", "Cash and Cash Equivalents", AccountType.ASSET)
                revenue_acct = _get_or_create_account(session, "4200", "Trading Revenue", AccountType.REVENUE)
                cost_acct = _get_or_create_account(session, "5000", "Operating Expenses", AccountType.EXPENSE)

                if gain_loss >= 0:
                    # Profitable trade: debit cash for proceeds, credit revenue for gain
                    entry_lines = [
                        {"account_id": cash_acct.id, "debit": proceeds, "memo": description,
                         "is_cash": True, "cash_date": event_date, "cash_category": "trading"},
                        {"account_id": revenue_acct.id, "credit": gain_loss, "memo": f"Gain: {asset}"},
                        {"account_id": cost_acct.id, "debit": cost_basis, "memo": f"Cost basis: {asset}"},
                        # Balance: credit cost_acct to offset (asset reduction)
                        {"account_id": cash_acct.id, "credit": cost_basis, "memo": "Cost of asset sold"},
                    ] if proceeds > 0 else [
                        {"account_id": revenue_acct.id, "credit": gain_loss},
                        {"account_id": cash_acct.id, "debit": gain_loss},
                    ]
                else:
                    # Loss: record as expense
                    loss_amount = abs(gain_loss)
                    entry_lines = [
                        {"account_id": cost_acct.id, "debit": loss_amount, "memo": f"Trading loss: {asset}"},
                        {"account_id": cash_acct.id, "credit": loss_amount, "memo": description},
                    ]

                entry = JournalEntry(
                    date=event_date,
                    description=description,
                    reference=ref,
                    created_by="trading_bot_sync",
                )
                session.add(entry)
                session.flush()

                for ld in entry_lines:
                    jl = JournalLine(
                        entry_id=entry.id,
                        account_id=ld["account_id"],
                        debit=ld.get("debit", 0.0),
                        credit=ld.get("credit", 0.0),
                        memo=ld.get("memo"),
                    )
                    session.add(jl)
                    session.flush()
                    if ld.get("is_cash"):
                        ce = CashEvent(
                            journal_line_id=jl.id,
                            cash_date=ld.get("cash_date", event_date),
                            amount=ld.get("debit", 0) or ld.get("credit", 0),
                            direction=CashDirection.IN if ld.get("debit", 0) > 0 else CashDirection.OUT,
                            category=ld.get("cash_category", "trading"),
                        )
                        session.add(ce)

                imported += 1

            except Exception as e:
                errors.append({"line": i, "error": str(e)})

        session.commit()
    finally:
        session.close()

    return {
        "source": str(path),
        "imported": imported,
        "skipped": skipped,
        "errors": errors,
    }


def import_profit_allocations(file_path: Optional[Path] = None) -> dict:
    """
    Import profit allocation events from the trading bot.
    Expected format per line:
      {"date": "2026-01-19", "type": "SWEEP", "amount": 150.00,
       "destination": "cold_wallet", "fund": "short_term"}
    """
    path = file_path or PROFIT_ALLOC_FILE
    if not path.exists():
        return {"error": f"File not found: {path}", "imported": 0}

    session = get_session(ENTITY)
    imported = 0
    skipped = 0

    try:
        with open(path, "r") as f:
            lines = [l.strip() for l in f if l.strip()]

        for i, raw in enumerate(lines):
            event = json.loads(raw)
            event_date = datetime.strptime(event["date"], "%Y-%m-%d").date()
            amount = float(event.get("amount", 0))
            alloc_type = event.get("type", "ALLOCATION")
            fund = event.get("fund", "unknown")

            ref = f"BOT-ALLOC-{event['date']}-{i}"
            existing = session.query(JournalEntry).filter_by(reference=ref).first()
            if existing:
                skipped += 1
                continue

            if alloc_type == "SWEEP":
                capital_event = Capital(
                    date=event_date,
                    amount=amount,
                    contributor="trading_bot",
                    type=CapitalType.DRAW,
                    notes=f"Profit sweep to cold wallet — fund: {fund}",
                )
                session.add(capital_event)
            imported += 1

        session.commit()
    finally:
        session.close()

    return {"source": str(path), "imported": imported, "skipped": skipped}


def _notify_sync_complete(result: dict):
    """Push completion event to Hub (port 8100) after daily sync."""
    payload = json.dumps({
        "service": "financial_reporting",
        "event": "daily_sync_complete",
        "timestamp": datetime.now().isoformat(),
        "details": result,
    }).encode()
    try:
        req = urllib.request.Request(
            "http://localhost:8100/events",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=3)
    except Exception as e:
        logger.debug(f"Hub notification failed (non-fatal): {e}")


def sync_all() -> dict:
    """Run all sync operations and notify Hub on completion."""
    tax_result = import_tax_events()
    alloc_result = import_profit_allocations()
    combined = {
        "tax_events": tax_result,
        "profit_allocations": alloc_result,
        "sync_time": datetime.now().isoformat(),
    }
    _notify_sync_complete(combined)
    return combined


def sync_crypto_holdings(holdings: list[dict]) -> dict:
    """
    Update crypto holdings snapshot in market_app.db.
    holdings: [{"asset": "SOL", "quantity": 10.5, "cost_basis_usd": 1575.0,
                "acquired_date": "2026-01-01", "source": "TRADE"}]
    """
    session = get_session(ENTITY)
    try:
        for h in holdings:
            acq_date = datetime.strptime(h["acquired_date"], "%Y-%m-%d").date()
            holding = CryptoHolding(
                asset=h["asset"],
                quantity=h["quantity"],
                cost_basis_usd=h["cost_basis_usd"],
                acquired_date=acq_date,
                source=h.get("source", "TRADE"),
                notes=h.get("notes"),
            )
            session.add(holding)
        session.commit()
        return {"synced": len(holdings)}
    finally:
        session.close()
