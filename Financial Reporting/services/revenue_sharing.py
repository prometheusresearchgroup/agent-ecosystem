"""
Inter-company revenue sharing calculator.
Rule: Subsidiaries pay 20% of their revenue to WW Media; WW Media returns 80% owed.
"""
from datetime import date
from typing import Optional

from sqlalchemy.orm import Session

from db.schema import Account, AccountType, JournalEntry, JournalLine, IntercompanyTransaction, IntercompanyType, IntercompanyStatus
from db.session import get_session, VALID_ENTITIES

SUBSIDIARIES = {"dengjen", "lizard_brain", "basement_productions"}
PARENT = "wiggleworm"
import os
REVENUE_SHARE_RATE = float(os.getenv("REVENUE_SHARE_RATE", "0.20"))  # subsidiaries owe 20% of revenue to parent


def _get_total_revenue(session: Session, entity: str, from_date: date, to_date: date) -> float:
    """Sum credits on REVENUE accounts within the date range."""
    revenue_accounts = session.query(Account).filter(
        Account.type == AccountType.REVENUE,
        Account.entity == entity,
        Account.is_active == True,
    ).all()

    account_ids = [a.id for a in revenue_accounts]
    if not account_ids:
        return 0.0

    total = 0.0
    lines = (
        session.query(JournalLine)
        .join(JournalEntry)
        .filter(
            JournalLine.account_id.in_(account_ids),
            JournalEntry.date >= from_date,
            JournalEntry.date <= to_date,
        )
        .all()
    )
    for line in lines:
        total += line.credit - line.debit  # revenue is credit-normal
    return max(0.0, total)


def calculate_revenue_sharing(from_date: date, to_date: date) -> dict:
    """
    Calculate the 20% revenue share owed from each subsidiary to WW Media.
    Returns a summary dict with draft inter-company invoice data.
    Requires Jonathan's approval before recording as paid.
    """
    results = {
        "period_from": str(from_date),
        "period_to": str(to_date),
        "rule": "subsidiaries pay 20% of revenue to wiggleworm",
        "subsidiaries": {},
        "total_owed_to_wiggleworm": 0.0,
        "status": "DRAFT — requires Jonathan approval",
    }

    for entity in SUBSIDIARIES:
        session = get_session(entity)
        try:
            revenue = _get_total_revenue(session, entity, from_date, to_date)
            share_owed = revenue * REVENUE_SHARE_RATE
            results["subsidiaries"][entity] = {
                "total_revenue": revenue,
                "share_rate": REVENUE_SHARE_RATE,
                "amount_owed_to_wiggleworm": share_owed,
                "retained_by_entity": revenue - share_owed,
            }
            results["total_owed_to_wiggleworm"] += share_owed
        finally:
            session.close()

    return results


def create_revenue_share_invoices(from_date: date, to_date: date, approved_by: str = "jonathan") -> list[dict]:
    """
    Record pending inter-company revenue share transactions.
    Must only be called after Jonathan's approval.
    """
    summary = calculate_revenue_sharing(from_date, to_date)
    created = []

    for entity, data in summary["subsidiaries"].items():
        amount = data["amount_owed_to_wiggleworm"]
        if amount <= 0:
            continue

        # Record in subsidiary DB (payable side)
        sub_session = get_session(entity)
        try:
            txn = IntercompanyTransaction(
                from_entity=entity,
                to_entity=PARENT,
                date=to_date,
                amount=amount,
                description=f"Revenue share {from_date} to {to_date}: 20% of ${data['total_revenue']:.2f}",
                type=IntercompanyType.REVENUE_SHARE,
                status=IntercompanyStatus.PENDING,
            )
            sub_session.add(txn)
            sub_session.commit()
            created.append({
                "entity": entity,
                "transaction_id": txn.id,
                "amount": amount,
                "status": "PENDING",
            })
        finally:
            sub_session.close()

    return created
