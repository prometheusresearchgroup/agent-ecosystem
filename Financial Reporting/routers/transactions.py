"""
Transaction recording and retrieval endpoints.
"""
import logging
from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from db.session import get_session, VALID_ENTITIES
from db.schema import JournalEntry, JournalLine, Account, AccountType, CashEvent
from services.double_entry import create_journal_entry, record_revenue, record_expense

logger = logging.getLogger("financial_reporting")

# Living Memory integration
try:
    import sys, os
    _pt = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if _pt not in sys.path:
        sys.path.insert(0, _pt)
    from memory.client import MemoryClient
    _mc = MemoryClient("financial_reporting")
except Exception:
    _mc = None

router = APIRouter()


class TransactionLineIn(BaseModel):
    account_id: Optional[int] = None
    account_code: Optional[str] = None
    debit: float = 0.0
    credit: float = 0.0
    memo: Optional[str] = None
    is_cash: bool = False
    cash_date: Optional[date] = None
    cash_category: Optional[str] = None
    cash_tags: list[str] = []


class TransactionIn(BaseModel):
    date: date
    description: str
    reference: Optional[str] = None
    created_by: str = "system"
    lines: list[TransactionLineIn]


class QuickRevenueIn(BaseModel):
    date: date
    amount: float
    description: str
    cash: bool = True
    revenue_account_code: str = "4000"
    cash_account_code: str = "1000"
    created_by: str = "system"


class QuickExpenseIn(BaseModel):
    date: date
    amount: float
    description: str
    cash: bool = True
    expense_account_code: str = "5000"
    cash_account_code: str = "1000"
    created_by: str = "system"


def _validate_entity(entity: str):
    if entity not in VALID_ENTITIES:
        raise HTTPException(400, f"Unknown entity '{entity}'. Valid: {sorted(VALID_ENTITIES)}")


@router.post("/entity/{entity}/transaction")
def create_transaction(entity: str, body: TransactionIn):
    _validate_entity(entity)
    session = get_session(entity)
    try:
        lines = []
        for l in body.lines:
            ld = l.model_dump()
            ld["entity"] = entity
            lines.append(ld)

        entry = create_journal_entry(
            session=session,
            entry_date=body.date,
            description=body.description,
            lines=lines,
            reference=body.reference,
            created_by=body.created_by,
            actor=body.created_by,
        )
        # Publish to Living Memory
        if _mc:
            try:
                total_debit = sum(l.debit for l in body.lines)
                _mc.publish_insight(
                    f"Transaction recorded: {entity} — {body.description} "
                    f"({len(body.lines)} lines, ${total_debit:.2f})",
                    context={"entity": entity, "description": body.description,
                             "amount": total_debit, "created_by": body.created_by},
                    tier="DEPARTMENT", tier_name="wiggleworm_financial", entity="wiggleworm",
                    tags=["transaction", entity],
                )
            except Exception:
                pass

        return {
            "id": entry.id,
            "date": str(entry.date),
            "description": entry.description,
            "reference": entry.reference,
            "lines": len(entry.lines),
        }
    except Exception as e:
        session.rollback()
        raise HTTPException(400, str(e))
    finally:
        session.close()


@router.post("/entity/{entity}/transaction/revenue")
def quick_revenue(entity: str, body: QuickRevenueIn):
    """Convenience endpoint: record a simple revenue transaction."""
    _validate_entity(entity)
    session = get_session(entity)
    try:
        entry = record_revenue(
            session=session,
            entity=entity,
            amount=body.amount,
            description=body.description,
            entry_date=body.date,
            cash=body.cash,
            revenue_account_code=body.revenue_account_code,
            cash_account_code=body.cash_account_code,
            created_by=body.created_by,
        )
        return {"id": entry.id, "date": str(entry.date), "amount": body.amount, "type": "revenue"}
    except Exception as e:
        session.rollback()
        raise HTTPException(400, str(e))
    finally:
        session.close()


@router.post("/entity/{entity}/transaction/expense")
def quick_expense(entity: str, body: QuickExpenseIn):
    """Convenience endpoint: record a simple expense transaction."""
    _validate_entity(entity)
    session = get_session(entity)
    try:
        entry = record_expense(
            session=session,
            entity=entity,
            amount=body.amount,
            description=body.description,
            entry_date=body.date,
            cash=body.cash,
            expense_account_code=body.expense_account_code,
            cash_account_code=body.cash_account_code,
            created_by=body.created_by,
        )
        return {"id": entry.id, "date": str(entry.date), "amount": body.amount, "type": "expense"}
    except Exception as e:
        session.rollback()
        raise HTTPException(400, str(e))
    finally:
        session.close()


@router.get("/entity/{entity}/transactions")
def list_transactions(
    entity: str,
    from_date: Optional[date] = Query(None, alias="from"),
    to_date: Optional[date] = Query(None, alias="to"),
    account_id: Optional[int] = None,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    _validate_entity(entity)
    session = get_session(entity)
    try:
        q = session.query(JournalEntry)
        if from_date:
            q = q.filter(JournalEntry.date >= from_date)
        if to_date:
            q = q.filter(JournalEntry.date <= to_date)
        if account_id:
            q = q.join(JournalLine).filter(JournalLine.account_id == account_id)

        total = q.count()
        entries = q.order_by(JournalEntry.date.desc()).offset(offset).limit(limit).all()

        return {
            "entity": entity,
            "total": total,
            "offset": offset,
            "limit": limit,
            "transactions": [
                {
                    "id": e.id,
                    "date": str(e.date),
                    "description": e.description,
                    "reference": e.reference,
                    "created_by": e.created_by,
                    "lines": [
                        {
                            "account_id": jl.account_id,
                            "account_name": jl.account.name if jl.account else None,
                            "debit": jl.debit,
                            "credit": jl.credit,
                            "memo": jl.memo,
                        }
                        for jl in e.lines
                    ],
                }
                for e in entries
            ],
        }
    finally:
        session.close()


@router.get("/entity/{entity}/accounts")
def list_accounts(entity: str, type: Optional[str] = None):
    _validate_entity(entity)
    session = get_session(entity)
    try:
        q = session.query(Account).filter_by(entity=entity, is_active=True)
        if type:
            try:
                acct_type = AccountType[type.upper()]
                q = q.filter(Account.type == acct_type)
            except KeyError:
                raise HTTPException(400, f"Invalid account type '{type}'")
        accounts = q.order_by(Account.code).all()
        return {
            "entity": entity,
            "accounts": [
                {
                    "id": a.id,
                    "code": a.code,
                    "name": a.name,
                    "type": a.type.value,
                    "parent_id": a.parent_id,
                }
                for a in accounts
            ],
        }
    finally:
        session.close()
