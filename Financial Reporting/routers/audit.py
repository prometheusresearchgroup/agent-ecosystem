"""
Audit trail endpoint.
"""
from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from db.session import get_session, VALID_ENTITIES
from db.schema import AuditLog

router = APIRouter()


@router.get("/entity/{entity}/audit")
def get_audit_log(
    entity: str,
    from_date: Optional[date] = Query(None, alias="from"),
    to_date: Optional[date] = Query(None, alias="to"),
    actor: Optional[str] = None,
    limit: int = Query(200, ge=1, le=2000),
    offset: int = Query(0, ge=0),
):
    if entity not in VALID_ENTITIES:
        raise HTTPException(400, f"Unknown entity '{entity}'")

    session = get_session(entity)
    try:
        q = session.query(AuditLog)
        if from_date:
            q = q.filter(AuditLog.created_at >= from_date)
        if to_date:
            q = q.filter(AuditLog.created_at <= to_date)
        if actor:
            q = q.filter(AuditLog.actor == actor)

        total = q.count()
        logs = q.order_by(AuditLog.created_at.desc()).offset(offset).limit(limit).all()

        return {
            "entity": entity,
            "total": total,
            "logs": [
                {
                    "id": l.id,
                    "table": l.table_name,
                    "record_id": l.record_id,
                    "action": l.action,
                    "actor": l.actor,
                    "details": l.details,
                    "timestamp": l.created_at.isoformat(),
                }
                for l in logs
            ],
        }
    finally:
        session.close()
