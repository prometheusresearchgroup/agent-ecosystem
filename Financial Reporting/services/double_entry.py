"""
Double-entry bookkeeping engine.
Every transaction creates balanced journal entries (debits == credits).
"""
from datetime import date, datetime
from typing import Optional
import json

from sqlalchemy.orm import Session

from db.schema import (
    Account, AccountType, JournalEntry, JournalLine,
    CashEvent, CashDirection, AuditLog
)


class ImbalancedEntryError(Exception):
    pass


class AccountNotFoundError(Exception):
    pass


def _get_account_by_code(session: Session, entity: str, code: str) -> Account:
    acct = session.query(Account).filter_by(code=code, entity=entity, is_active=True).first()
    if not acct:
        raise AccountNotFoundError(f"Account code '{code}' not found for entity '{entity}'")
    return acct


def _get_account_by_id(session: Session, account_id: int) -> Account:
    acct = session.query(Account).filter_by(id=account_id, is_active=True).first()
    if not acct:
        raise AccountNotFoundError(f"Account id {account_id} not found")
    return acct


def create_journal_entry(
    session: Session,
    entry_date: date,
    description: str,
    lines: list[dict],
    reference: Optional[str] = None,
    created_by: str = "system",
    actor: str = "system",
) -> JournalEntry:
    """
    Create a balanced journal entry.

    lines: list of dicts with keys:
        - account_id OR account_code (str)
        - debit (float, default 0)
        - credit (float, default 0)
        - memo (str, optional)
        - is_cash (bool): if True, create a CashEvent for this line
        - cash_date (date): required if is_cash=True
        - cash_category (str): optional category tag
        - cash_tags (list[str]): optional tags
    """
    total_debit = sum(l.get("debit", 0.0) for l in lines)
    total_credit = sum(l.get("credit", 0.0) for l in lines)

    if abs(total_debit - total_credit) > 0.001:
        raise ImbalancedEntryError(
            f"Journal entry imbalanced: debits={total_debit:.2f}, credits={total_credit:.2f}"
        )

    entry = JournalEntry(
        date=entry_date,
        description=description,
        reference=reference,
        created_by=created_by,
    )
    session.add(entry)
    session.flush()  # get entry.id

    journal_lines = []
    for line_data in lines:
        account_id = line_data.get("account_id")
        account_code = line_data.get("account_code")

        if account_id:
            account = _get_account_by_id(session, account_id)
        elif account_code:
            # Need entity from the line or infer from session context
            entity = line_data.get("entity", "wiggleworm")
            account = _get_account_by_code(session, entity, account_code)
        else:
            raise ValueError("Each line must have account_id or account_code")

        jl = JournalLine(
            entry_id=entry.id,
            account_id=account.id,
            debit=line_data.get("debit", 0.0),
            credit=line_data.get("credit", 0.0),
            memo=line_data.get("memo"),
        )
        session.add(jl)
        session.flush()

        if line_data.get("is_cash"):
            cash_date = line_data.get("cash_date", entry_date)
            amount = line_data.get("debit", 0.0) or line_data.get("credit", 0.0)
            direction = CashDirection.IN if line_data.get("credit", 0) > 0 else CashDirection.OUT
            tags = line_data.get("cash_tags", [])
            ce = CashEvent(
                journal_line_id=jl.id,
                cash_date=cash_date,
                amount=amount,
                direction=direction,
                category=line_data.get("cash_category"),
                tags=json.dumps(tags),
            )
            session.add(ce)

        journal_lines.append(jl)

    # Audit log
    audit = AuditLog(
        table_name="journal_entries",
        record_id=entry.id,
        action="CREATE",
        actor=actor,
        details=json.dumps({
            "description": description,
            "date": str(entry_date),
            "reference": reference,
            "lines": len(lines),
            "total": total_debit,
        }),
    )
    session.add(audit)
    session.commit()
    session.refresh(entry)
    return entry


def record_revenue(
    session: Session,
    entity: str,
    amount: float,
    description: str,
    entry_date: date,
    cash: bool = True,
    revenue_account_code: str = "4000",
    cash_account_code: str = "1000",
    created_by: str = "system",
) -> JournalEntry:
    """Convenience: record revenue (debit Cash, credit Revenue)."""
    lines = [
        {
            "account_code": cash_account_code,
            "entity": entity,
            "debit": amount,
            "memo": description,
            "is_cash": cash,
            "cash_date": entry_date,
            "cash_category": "revenue",
        },
        {
            "account_code": revenue_account_code,
            "entity": entity,
            "credit": amount,
            "memo": description,
        },
    ]
    return create_journal_entry(
        session, entry_date, description, lines,
        created_by=created_by, actor=created_by
    )


def record_expense(
    session: Session,
    entity: str,
    amount: float,
    description: str,
    entry_date: date,
    cash: bool = True,
    expense_account_code: str = "5000",
    cash_account_code: str = "1000",
    created_by: str = "system",
) -> JournalEntry:
    """Convenience: record expense (debit Expense, credit Cash)."""
    lines = [
        {
            "account_code": expense_account_code,
            "entity": entity,
            "debit": amount,
            "memo": description,
        },
        {
            "account_code": cash_account_code,
            "entity": entity,
            "credit": amount,
            "memo": description,
            "is_cash": cash,
            "cash_date": entry_date,
            "cash_category": "expense",
        },
    ]
    return create_journal_entry(
        session, entry_date, description, lines,
        created_by=created_by, actor=created_by
    )


def get_account_balance(
    session: Session,
    account_id: int,
    as_of: Optional[date] = None,
) -> dict:
    """Return net balance for an account (debit-normal or credit-normal per account type)."""
    account = _get_account_by_id(session, account_id)
    query = session.query(JournalLine).filter_by(account_id=account_id)
    if as_of:
        query = query.join(JournalEntry).filter(JournalEntry.date <= as_of)

    total_debit = sum(jl.debit for jl in query.all())
    total_credit = sum(jl.credit for jl in query.all())

    # Debit-normal: ASSET, EXPENSE; Credit-normal: LIABILITY, EQUITY, REVENUE
    if account.type in (AccountType.ASSET, AccountType.EXPENSE):
        balance = total_debit - total_credit
    else:
        balance = total_credit - total_debit

    return {
        "account_id": account_id,
        "account_name": account.name,
        "account_code": account.code,
        "account_type": account.type.value,
        "total_debit": total_debit,
        "total_credit": total_credit,
        "balance": balance,
    }
