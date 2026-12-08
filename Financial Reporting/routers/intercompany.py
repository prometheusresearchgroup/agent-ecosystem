"""
Inter-company transaction endpoints.
Revenue sharing, resource rentals, loans between entities.
"""
from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from db.session import get_session, VALID_ENTITIES
from db.schema import IntercompanyTransaction, IntercompanyType, IntercompanyStatus
from services.revenue_sharing import calculate_revenue_sharing, create_revenue_share_invoices

router = APIRouter()


class IntercompanyTransactionIn(BaseModel):
    from_entity: str
    to_entity: str
    date: date
    amount: float
    description: str
    type: str = "OTHER"  # REVENUE_SHARE | RESOURCE_RENTAL | LOAN | OTHER
    approved_by: str = "system"


@router.post("/intercompany/transfer")
def record_intercompany(body: IntercompanyTransactionIn):
    """Record an inter-company transaction. Stored in from_entity's DB."""
    if body.from_entity not in VALID_ENTITIES:
        raise HTTPException(400, f"Unknown from_entity '{body.from_entity}'")
    if body.to_entity not in VALID_ENTITIES:
        raise HTTPException(400, f"Unknown to_entity '{body.to_entity}'")

    try:
        ic_type = IntercompanyType[body.type.upper()]
    except KeyError:
        raise HTTPException(400, f"Invalid type '{body.type}'")

    session = get_session(body.from_entity)
    try:
        txn = IntercompanyTransaction(
            from_entity=body.from_entity,
            to_entity=body.to_entity,
            date=body.date,
            amount=body.amount,
            description=body.description,
            type=ic_type,
            status=IntercompanyStatus.PENDING,
        )
        session.add(txn)
        session.commit()
        return {
            "id": txn.id,
            "from_entity": txn.from_entity,
            "to_entity": txn.to_entity,
            "amount": txn.amount,
            "type": txn.type.value,
            "status": txn.status.value,
        }
    except Exception as e:
        session.rollback()
        raise HTTPException(500, str(e))
    finally:
        session.close()


@router.get("/intercompany/summary")
def get_intercompany_summary(
    from_date: Optional[date] = Query(None, alias="from"),
    to_date: Optional[date] = Query(None, alias="to"),
):
    """All inter-entity flows across all entity DBs."""
    all_txns = []
    for entity in VALID_ENTITIES:
        session = get_session(entity)
        try:
            q = session.query(IntercompanyTransaction)
            if from_date:
                q = q.filter(IntercompanyTransaction.date >= from_date)
            if to_date:
                q = q.filter(IntercompanyTransaction.date <= to_date)
            txns = q.all()
            for t in txns:
                all_txns.append({
                    "id": t.id,
                    "source_db": entity,
                    "from_entity": t.from_entity,
                    "to_entity": t.to_entity,
                    "date": str(t.date),
                    "amount": t.amount,
                    "type": t.type.value,
                    "status": t.status.value,
                    "description": t.description,
                })
        finally:
            session.close()

    total_volume = sum(t["amount"] for t in all_txns)
    pending = [t for t in all_txns if t["status"] == "PENDING"]

    return {
        "total_transactions": len(all_txns),
        "total_volume": round(total_volume, 2),
        "pending_count": len(pending),
        "transactions": sorted(all_txns, key=lambda x: x["date"], reverse=True),
    }


@router.get("/intercompany/revenue_sharing")
def get_revenue_sharing(
    from_date: date = Query(..., alias="from"),
    to_date: date = Query(..., alias="to"),
):
    """
    Auto-calculate 20% revenue shares owed.
    Returns draft invoices — requires Jonathan's approval before recording as paid.
    """
    result = calculate_revenue_sharing(from_date, to_date)
    return result


@router.post("/intercompany/revenue_sharing/approve")
def approve_revenue_sharing(
    from_date: date = Query(..., alias="from"),
    to_date: date = Query(..., alias="to"),
    approved_by: str = Query("jonathan"),
):
    """
    Record approved revenue share invoices as pending transactions.
    Requires explicit approval (approved_by=jonathan).
    """
    if approved_by.lower() != "jonathan":
        raise HTTPException(403, "Revenue sharing invoices require Jonathan's approval")

    created = create_revenue_share_invoices(from_date, to_date, approved_by=approved_by)
    return {
        "approved_by": approved_by,
        "invoices_created": len(created),
        "invoices": created,
    }
