"""
Consolidated reporting across all entities.
"""
from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from db.session import get_session, VALID_ENTITIES
from db.schema import Account, AccountType, JournalEntry, JournalLine, CashEvent, CashDirection

router = APIRouter()


def _entity_pnl(entity: str, from_date: date, to_date: date) -> dict:
    session = get_session(entity)
    try:
        def _sum_type(acct_type: AccountType, credit_normal: bool) -> float:
            accounts = session.query(Account).filter(
                Account.type == acct_type, Account.entity == entity, Account.is_active == True
            ).all()
            total = 0.0
            for acct in accounts:
                lines = (session.query(JournalLine).join(JournalEntry)
                         .filter(JournalLine.account_id == acct.id,
                                 JournalEntry.date >= from_date,
                                 JournalEntry.date <= to_date).all())
                if credit_normal:
                    total += sum(l.credit - l.debit for l in lines)
                else:
                    total += sum(l.debit - l.credit for l in lines)
            return max(0.0, total)

        revenue = _sum_type(AccountType.REVENUE, True)
        expenses = _sum_type(AccountType.EXPENSE, False)
        return {
            "revenue": round(revenue, 2),
            "expenses": round(expenses, 2),
            "net": round(revenue - expenses, 2),
        }
    finally:
        session.close()


@router.get("/consolidated/pnl")
def consolidated_pnl(
    from_date: date = Query(..., alias="from"),
    to_date: date = Query(..., alias="to"),
):
    results = {}
    total_rev = 0.0
    total_exp = 0.0

    for entity in VALID_ENTITIES:
        pnl = _entity_pnl(entity, from_date, to_date)
        results[entity] = pnl
        total_rev += pnl["revenue"]
        total_exp += pnl["expenses"]

    return {
        "period_from": str(from_date),
        "period_to": str(to_date),
        "entities": results,
        "total_revenue": round(total_rev, 2),
        "total_expenses": round(total_exp, 2),
        "consolidated_net": round(total_rev - total_exp, 2),
    }


@router.get("/consolidated/balance_sheet")
def consolidated_balance_sheet(as_of: Optional[date] = Query(None)):
    if not as_of:
        as_of = date.today()

    total_assets = 0.0
    total_liabilities = 0.0
    total_equity = 0.0
    entities = {}

    for entity in VALID_ENTITIES:
        session = get_session(entity)
        try:
            def _sum_type_bs(acct_type: AccountType, credit_normal: bool) -> float:
                accounts = session.query(Account).filter(
                    Account.type == acct_type, Account.entity == entity, Account.is_active == True
                ).all()
                total = 0.0
                for acct in accounts:
                    lines = (session.query(JournalLine).join(JournalEntry)
                             .filter(JournalLine.account_id == acct.id,
                                     JournalEntry.date <= as_of).all())
                    if credit_normal:
                        total += sum(l.credit - l.debit for l in lines)
                    else:
                        total += sum(l.debit - l.credit for l in lines)
                return round(max(0.0, total), 2)

            assets = _sum_type_bs(AccountType.ASSET, False)
            liabs = _sum_type_bs(AccountType.LIABILITY, True)
            equity = _sum_type_bs(AccountType.EQUITY, True)

            entities[entity] = {"assets": assets, "liabilities": liabs, "equity": equity}
            total_assets += assets
            total_liabilities += liabs
            total_equity += equity
        finally:
            session.close()

    return {
        "as_of": str(as_of),
        "entities": entities,
        "total_assets": round(total_assets, 2),
        "total_liabilities": round(total_liabilities, 2),
        "total_equity": round(total_equity, 2),
    }


@router.get("/consolidated/health")
def ecosystem_health(
    from_date: Optional[date] = Query(None, alias="from"),
    to_date: Optional[date] = Query(None, alias="to"),
):
    """
    Ecosystem health score and flags.
    Returns a high-level summary of financial health across all entities.
    """
    if not from_date:
        # Default: current month
        today = date.today()
        from_date = today.replace(day=1)
        to_date = today

    entity_health = {}
    flags = []
    total_net = 0.0

    for entity in VALID_ENTITIES:
        pnl = _entity_pnl(entity, from_date, to_date)
        net = pnl["net"]
        total_net += net

        health = "green"
        if net < 0:
            health = "red"
            flags.append(f"{entity}: negative net income (${net:.2f})")
        elif net < 100:
            health = "yellow"
            flags.append(f"{entity}: low net income (${net:.2f})")

        entity_health[entity] = {
            "revenue": pnl["revenue"],
            "expenses": pnl["expenses"],
            "net": pnl["net"],
            "health": health,
        }

    # Overall score (0-100)
    profitable_count = sum(1 for v in entity_health.values() if v["net"] > 0)
    score = int((profitable_count / len(VALID_ENTITIES)) * 100)

    return {
        "period_from": str(from_date),
        "period_to": str(to_date),
        "ecosystem_score": score,
        "total_ecosystem_net": round(total_net, 2),
        "entities": entity_health,
        "flags": flags,
        "status": "healthy" if score >= 75 else ("caution" if score >= 50 else "critical"),
    }
