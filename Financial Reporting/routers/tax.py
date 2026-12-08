"""
Tax reporting endpoints — cash basis, CSV export, crypto tax prep.
"""
import csv
import io
from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from db.session import get_session, VALID_ENTITIES
from db.schema import Account, AccountType, CashEvent, CashDirection, JournalLine, CryptoHolding

router = APIRouter()


def _validate_entity(entity: str):
    if entity not in VALID_ENTITIES:
        raise HTTPException(400, f"Unknown entity '{entity}'")


@router.get("/entity/{entity}/tax/summary")
def get_tax_summary(
    entity: str,
    year: int = Query(None),
    from_date: date = Query(None, alias="from"),
    to_date: date = Query(None, alias="to"),
):
    """
    Cash-basis tax summary for the entity.
    Use year= OR from=/to= to define the period.
    """
    _validate_entity(entity)

    if year:
        from_date = date(year, 1, 1)
        to_date = date(year, 12, 31)
    elif not from_date or not to_date:
        raise HTTPException(400, "Provide year= or from= and to=")

    session = get_session(entity)
    try:
        q = (session.query(CashEvent)
             .filter(CashEvent.cash_date >= from_date, CashEvent.cash_date <= to_date))
        events = q.all()

        gross_income = sum(e.amount for e in events if e.direction == CashDirection.IN)
        total_expenses = sum(e.amount for e in events if e.direction == CashDirection.OUT)
        taxable_income = gross_income - total_expenses

        # Crypto gains (market_app only)
        crypto_gain_loss = 0.0
        if entity == "market_app":
            # Load from crypto_holdings cost basis vs current
            holdings = session.query(CryptoHolding).all()
            crypto_gain_loss = sum(
                (h.quantity * 1.0 - h.cost_basis_usd)  # placeholder: assume 1 USD/unit for paper
                for h in holdings
            )

        # Breakdown by category
        income_by_category: dict = {}
        expense_by_category: dict = {}
        for e in events:
            cat = e.category or "uncategorized"
            if e.direction == CashDirection.IN:
                income_by_category[cat] = income_by_category.get(cat, 0) + e.amount
            else:
                expense_by_category[cat] = expense_by_category.get(cat, 0) + e.amount

        return {
            "entity": entity,
            "tax_basis": "cash",
            "period_from": str(from_date),
            "period_to": str(to_date),
            "gross_income": round(gross_income, 2),
            "total_deductible_expenses": round(total_expenses, 2),
            "taxable_income": round(taxable_income, 2),
            "crypto_realized_gain_loss": round(crypto_gain_loss, 2) if entity == "market_app" else None,
            "income_by_category": {k: round(v, 2) for k, v in income_by_category.items()},
            "expense_by_category": {k: round(v, 2) for k, v in expense_by_category.items()},
            "note": "This is a preliminary cash-basis summary. Consult a CPA before filing.",
        }
    finally:
        session.close()


@router.get("/entity/{entity}/tax/csv")
def export_tax_csv(
    entity: str,
    year: int = Query(None),
    from_date: date = Query(None, alias="from"),
    to_date: date = Query(None, alias="to"),
):
    """
    Export tax-prep CSV (Koinly-compatible for crypto, standard for other entities).
    Returns a downloadable CSV file.
    """
    _validate_entity(entity)

    if year:
        from_date = date(year, 1, 1)
        to_date = date(year, 12, 31)
    elif not from_date or not to_date:
        raise HTTPException(400, "Provide year= or from= and to=")

    session = get_session(entity)
    try:
        output = io.StringIO()

        if entity == "market_app":
            # Koinly-style crypto CSV
            writer = csv.DictWriter(output, fieldnames=[
                "Date", "Sent Amount", "Sent Currency",
                "Received Amount", "Received Currency",
                "Fee Amount", "Fee Currency",
                "Net Worth Amount", "Net Worth Currency",
                "Label", "Description", "TxHash"
            ])
            writer.writeheader()

            holdings = session.query(CryptoHolding).filter(
                CryptoHolding.acquired_date >= from_date,
                CryptoHolding.acquired_date <= to_date,
            ).all()
            for h in holdings:
                writer.writerow({
                    "Date": str(h.acquired_date),
                    "Sent Amount": "",
                    "Sent Currency": "",
                    "Received Amount": h.quantity,
                    "Received Currency": h.asset,
                    "Fee Amount": "",
                    "Fee Currency": "",
                    "Net Worth Amount": h.cost_basis_usd,
                    "Net Worth Currency": "USD",
                    "Label": h.source.lower(),
                    "Description": h.notes or "",
                    "TxHash": "",
                })
        else:
            # Standard income/expense CSV
            q = (session.query(CashEvent)
                 .filter(CashEvent.cash_date >= from_date, CashEvent.cash_date <= to_date)
                 .order_by(CashEvent.cash_date))
            events = q.all()

            writer = csv.DictWriter(output, fieldnames=[
                "Date", "Type", "Amount", "Category", "Tags", "Description"
            ])
            writer.writeheader()
            for e in events:
                writer.writerow({
                    "Date": str(e.cash_date),
                    "Type": e.direction.value,
                    "Amount": e.amount,
                    "Category": e.category or "",
                    "Tags": e.tags or "",
                    "Description": "",
                })

        output.seek(0)
        filename = f"{entity}_tax_{from_date}_{to_date}.csv"
        return StreamingResponse(
            iter([output.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename={filename}"},
        )
    finally:
        session.close()
