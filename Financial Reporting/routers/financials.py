"""
P&L, balance sheet, and cash flow statement endpoints.
"""
from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from db.session import get_session, VALID_ENTITIES
from db.schema import Account, AccountType, JournalEntry, JournalLine, CashEvent, CashDirection

router = APIRouter()


def _validate_entity(entity: str):
    if entity not in VALID_ENTITIES:
        raise HTTPException(400, f"Unknown entity '{entity}'")


def _get_account_balances_by_type(session, entity: str, acct_type: AccountType,
                                   from_date: Optional[date], to_date: Optional[date],
                                   cash_basis: bool = False) -> dict:
    """Return {account_name: balance} for all accounts of the given type."""
    accounts = session.query(Account).filter(
        Account.type == acct_type,
        Account.entity == entity,
        Account.is_active == True,
    ).all()

    result = {}
    for acct in accounts:
        if cash_basis:
            # Cash basis: use cash_events
            q = (session.query(CashEvent)
                 .join(JournalLine)
                 .join(JournalEntry)
                 .filter(JournalLine.account_id == acct.id))
            if from_date:
                q = q.filter(CashEvent.cash_date >= from_date)
            if to_date:
                q = q.filter(CashEvent.cash_date <= to_date)
            events = q.all()
            balance = sum(
                e.amount if e.direction == CashDirection.IN else -e.amount
                for e in events
            )
        else:
            # Accrual basis: use journal lines
            q = session.query(JournalLine).filter(JournalLine.account_id == acct.id)
            q = q.join(JournalEntry)
            if from_date:
                q = q.filter(JournalEntry.date >= from_date)
            if to_date:
                q = q.filter(JournalEntry.date <= to_date)
            lines = q.all()
            total_debit = sum(l.debit for l in lines)
            total_credit = sum(l.credit for l in lines)
            if acct_type in (AccountType.ASSET, AccountType.EXPENSE):
                balance = total_debit - total_credit
            else:
                balance = total_credit - total_debit

        if balance != 0:
            result[acct.name] = round(balance, 2)
    return result


@router.get("/entity/{entity}/pnl")
def get_pnl(
    entity: str,
    from_date: date = Query(..., alias="from"),
    to_date: date = Query(..., alias="to"),
    method: str = Query("accrual", regex="^(cash|accrual)$"),
):
    _validate_entity(entity)
    session = get_session(entity)
    try:
        cash_basis = method == "cash"

        revenue = _get_account_balances_by_type(
            session, entity, AccountType.REVENUE, from_date, to_date, cash_basis
        )
        expenses = _get_account_balances_by_type(
            session, entity, AccountType.EXPENSE, from_date, to_date, cash_basis
        )

        total_revenue = sum(revenue.values())
        total_expenses = sum(expenses.values())
        net_income = total_revenue - total_expenses

        return {
            "entity": entity,
            "period_from": str(from_date),
            "period_to": str(to_date),
            "method": method,
            "revenue": revenue,
            "total_revenue": round(total_revenue, 2),
            "expenses": expenses,
            "total_expenses": round(total_expenses, 2),
            "net_income": round(net_income, 2),
        }
    finally:
        session.close()


@router.get("/entity/{entity}/balance_sheet")
def get_balance_sheet(
    entity: str,
    as_of: date = Query(None),
):
    _validate_entity(entity)
    session = get_session(entity)
    try:
        if not as_of:
            as_of = date.today()

        # Balance sheet = all-time balances as of date (no from_date filter)
        assets = _get_account_balances_by_type(
            session, entity, AccountType.ASSET, None, as_of, False
        )
        liabilities = _get_account_balances_by_type(
            session, entity, AccountType.LIABILITY, None, as_of, False
        )
        equity = _get_account_balances_by_type(
            session, entity, AccountType.EQUITY, None, as_of, False
        )

        total_assets = sum(assets.values())
        total_liabilities = sum(liabilities.values())
        total_equity = sum(equity.values())

        # Net income since inception (retained earnings not yet closed)
        revenue_all = _get_account_balances_by_type(
            session, entity, AccountType.REVENUE, None, as_of, False
        )
        expenses_all = _get_account_balances_by_type(
            session, entity, AccountType.EXPENSE, None, as_of, False
        )
        retained_earnings = sum(revenue_all.values()) - sum(expenses_all.values())

        return {
            "entity": entity,
            "as_of": str(as_of),
            "assets": assets,
            "total_assets": round(total_assets, 2),
            "liabilities": liabilities,
            "total_liabilities": round(total_liabilities, 2),
            "equity": equity,
            "current_period_net_income": round(retained_earnings, 2),
            "total_equity": round(total_equity + retained_earnings, 2),
            "balanced": abs(total_assets - (total_liabilities + total_equity + retained_earnings)) < 0.01,
        }
    finally:
        session.close()


@router.get("/entity/{entity}/cash_flow")
def get_cash_flow(
    entity: str,
    from_date: date = Query(..., alias="from"),
    to_date: date = Query(..., alias="to"),
):
    """Cash flow statement derived from CashEvents."""
    _validate_entity(entity)
    session = get_session(entity)
    try:
        q = (session.query(CashEvent)
             .filter(CashEvent.cash_date >= from_date, CashEvent.cash_date <= to_date))
        events = q.all()

        inflows = [e for e in events if e.direction == CashDirection.IN]
        outflows = [e for e in events if e.direction == CashDirection.OUT]

        # Group by category
        inflow_by_cat: dict = {}
        for e in inflows:
            cat = e.category or "uncategorized"
            inflow_by_cat[cat] = inflow_by_cat.get(cat, 0) + e.amount

        outflow_by_cat: dict = {}
        for e in outflows:
            cat = e.category or "uncategorized"
            outflow_by_cat[cat] = outflow_by_cat.get(cat, 0) + e.amount

        total_in = sum(e.amount for e in inflows)
        total_out = sum(e.amount for e in outflows)

        return {
            "entity": entity,
            "period_from": str(from_date),
            "period_to": str(to_date),
            "cash_inflows": {k: round(v, 2) for k, v in inflow_by_cat.items()},
            "total_cash_in": round(total_in, 2),
            "cash_outflows": {k: round(v, 2) for k, v in outflow_by_cat.items()},
            "total_cash_out": round(total_out, 2),
            "net_cash_flow": round(total_in - total_out, 2),
        }
    finally:
        session.close()
