"""
Financial projection engine.
Generates 12-month forward projections using linear extrapolation with scenario modifiers.
"""
from datetime import date, timedelta
from dateutil.relativedelta import relativedelta
from typing import Optional

from sqlalchemy.orm import Session

from db.schema import Account, AccountType, JournalEntry, JournalLine
from db.session import get_session

SCENARIOS = {
    "bear": 0.75,    # 25% reduction from trend
    "base": 1.00,    # trend as-is
    "bull": 1.30,    # 30% growth from trend
}


def _get_monthly_revenue(session: Session, entity: str, months_back: int = 3) -> list[float]:
    """Get monthly revenue for the last N months as a list."""
    today = date.today()
    revenue_accounts = session.query(Account).filter(
        Account.type == AccountType.REVENUE,
        Account.entity == entity,
        Account.is_active == True,
    ).all()
    account_ids = [a.id for a in revenue_accounts]
    if not account_ids:
        return []

    monthly = []
    for i in range(months_back, 0, -1):
        period_start = (today - relativedelta(months=i)).replace(day=1)
        period_end = (period_start + relativedelta(months=1)) - timedelta(days=1)
        lines = (
            session.query(JournalLine)
            .join(JournalEntry)
            .filter(
                JournalLine.account_id.in_(account_ids),
                JournalEntry.date >= period_start,
                JournalEntry.date <= period_end,
            )
            .all()
        )
        total = sum(l.credit - l.debit for l in lines)
        monthly.append(max(0.0, total))
    return monthly


def _get_monthly_expenses(session: Session, entity: str, months_back: int = 3) -> list[float]:
    """Get monthly expenses for the last N months."""
    today = date.today()
    expense_accounts = session.query(Account).filter(
        Account.type == AccountType.EXPENSE,
        Account.entity == entity,
        Account.is_active == True,
    ).all()
    account_ids = [a.id for a in expense_accounts]
    if not account_ids:
        return []

    monthly = []
    for i in range(months_back, 0, -1):
        period_start = (today - relativedelta(months=i)).replace(day=1)
        period_end = (period_start + relativedelta(months=1)) - timedelta(days=1)
        lines = (
            session.query(JournalLine)
            .join(JournalEntry)
            .filter(
                JournalLine.account_id.in_(account_ids),
                JournalEntry.date >= period_start,
                JournalEntry.date <= period_end,
            )
            .all()
        )
        total = sum(l.debit - l.credit for l in lines)
        monthly.append(max(0.0, total))
    return monthly


def _linear_trend(values: list[float]) -> float:
    """Simple linear regression — returns projected next value."""
    if not values:
        return 0.0
    if len(values) == 1:
        return values[0]
    n = len(values)
    avg_x = (n - 1) / 2
    avg_y = sum(values) / n
    numerator = sum((i - avg_x) * (values[i] - avg_y) for i in range(n))
    denominator = sum((i - avg_x) ** 2 for i in range(n))
    slope = numerator / denominator if denominator != 0 else 0
    return avg_y + slope * (n / 2)  # project one period forward


def generate_forecast(entity: str, scenario: str = "base", months_ahead: int = 12) -> dict:
    """
    Generate a 12-month financial projection.
    Returns monthly revenue, expense, and net income projections.
    """
    if scenario not in SCENARIOS:
        raise ValueError(f"Invalid scenario '{scenario}'. Choose: {list(SCENARIOS.keys())}")

    multiplier = SCENARIOS[scenario]
    session = get_session(entity)

    try:
        monthly_revenue = _get_monthly_revenue(session, entity, months_back=6)
        monthly_expenses = _get_monthly_expenses(session, entity, months_back=6)

        base_revenue = _linear_trend(monthly_revenue) if monthly_revenue else 0.0
        base_expenses = _linear_trend(monthly_expenses) if monthly_expenses else 0.0

        today = date.today()
        months = []
        for i in range(1, months_ahead + 1):
            proj_month = today + relativedelta(months=i)
            rev = base_revenue * multiplier * (1 + 0.01 * i)  # 1% growth per month
            exp = base_expenses * (1 + 0.005 * i)  # 0.5% expense creep per month
            months.append({
                "month": proj_month.strftime("%Y-%m"),
                "projected_revenue": round(rev, 2),
                "projected_expenses": round(exp, 2),
                "projected_net": round(rev - exp, 2),
            })

        return {
            "entity": entity,
            "scenario": scenario,
            "multiplier": multiplier,
            "historical_months_used": len(monthly_revenue),
            "base_monthly_revenue": round(base_revenue, 2),
            "base_monthly_expenses": round(base_expenses, 2),
            "projection": months,
            "12_month_total_revenue": round(sum(m["projected_revenue"] for m in months), 2),
            "12_month_total_expenses": round(sum(m["projected_expenses"] for m in months), 2),
            "12_month_net": round(sum(m["projected_net"] for m in months), 2),
        }
    finally:
        session.close()
