"""
Approval Hub — Decisions Router

POST /proposal/{id}/approve  — Jonathan approves; triggers routing
POST /proposal/{id}/reject   — Jonathan rejects
POST /proposal/{id}/revise   — Jonathan requests revision with comment
GET  /audit                  — immutable audit log (optional ?proposal_id=)
"""
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, desc, update

from db.session import get_db
from db.schema import proposals, audit_log
from services.routing import route_approved_proposal

logger = logging.getLogger("approval_hub")

# Living Memory integration
try:
    import sys, os
    _pt = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if _pt not in sys.path:
        sys.path.insert(0, _pt)
    from memory.client import MemoryClient
    _mc = MemoryClient("approval_hub")
except Exception:
    _mc = None

router = APIRouter()


class DecisionRequest(BaseModel):
    reviewed_by: str = "jonathan"
    comment: Optional[str] = None


def _now():
    return datetime.now(timezone.utc)


def _log_event(conn, proposal_id: str, event_type: str, actor: str, detail: dict = None):
    conn.execute(audit_log.insert().values(
        id=str(uuid.uuid4()),
        proposal_id=proposal_id,
        event_type=event_type,
        actor=actor,
        detail=json.dumps(detail or {}),
        timestamp=_now(),
    ))


def _get_proposal_or_404(conn, proposal_id: str):
    row = conn.execute(
        select(proposals).where(proposals.c.id == proposal_id)
    ).mappings().first()
    if not row:
        raise HTTPException(404, "Proposal not found")
    return dict(row)


@router.post("/proposal/{proposal_id}/approve")
def approve(proposal_id: str, req: DecisionRequest):
    now = _now()
    with get_db().begin() as conn:
        proposal = _get_proposal_or_404(conn, proposal_id)
        if proposal["status"] != "pending":
            raise HTTPException(409, f"Proposal is already '{proposal['status']}'")

        conn.execute(
            update(proposals)
            .where(proposals.c.id == proposal_id)
            .values(
                status="approved",
                reviewed_at=now,
                reviewed_by=req.reviewed_by,
                reviewer_comment=req.comment,
            )
        )
        _log_event(conn, proposal_id, "approved", req.reviewed_by,
                   {"comment": req.comment, "entity": proposal["entity"]})

        # Attempt routing
        proposal["reviewed_at"] = now
        proposal["reviewed_by"] = req.reviewed_by
        try:
            route_detail = route_approved_proposal(proposal)
            _log_event(conn, proposal_id, "action_taken", "system", route_detail)
            routing_status = "ok"
            routing_detail = route_detail
        except Exception as exc:
            _log_event(conn, proposal_id, "action_failed", "system",
                       {"error": str(exc)})
            routing_status = "failed"
            routing_detail = {"error": str(exc)}

    # Publish to Living Memory (insight + outcome)
    if _mc:
        try:
            _mc.publish_insight(
                f"Proposal APPROVED: {proposal['bot_name']} ({proposal['entity']}) — "
                f"output_type={proposal['output_type']}, routing={routing_status}",
                context={"entity": proposal["entity"], "bot_name": proposal["bot_name"],
                         "output_type": proposal["output_type"], "routing_status": routing_status},
                tier="PROJECT", tier_name="approval_hub", entity="wiggleworm",
                tags=["approval", "decision", proposal["entity"]],
            )
            # Report outcome for feedback loop
            _mc.publish_outcome(
                memory_uuid="",  # Cortex will match or create standalone
                outcome_type="approved",
                score=1.0,
                details=f"APPROVED: {proposal['bot_name']} ({proposal['entity']}) "
                        f"output_type={proposal['output_type']} routing={routing_status}",
                tier="PROJECT", tier_name="approval_hub",
            )
        except Exception:
            pass

    return {
        "proposal_id": proposal_id,
        "status": "approved",
        "reviewed_at": now.isoformat(),
        "reviewed_by": req.reviewed_by,
        "routing_status": routing_status,
        "routing_detail": routing_detail,
    }


@router.post("/proposal/{proposal_id}/reject")
def reject(proposal_id: str, req: DecisionRequest):
    now = _now()
    with get_db().begin() as conn:
        proposal = _get_proposal_or_404(conn, proposal_id)
        if proposal["status"] != "pending":
            raise HTTPException(409, f"Proposal is already '{proposal['status']}'")

        conn.execute(
            update(proposals)
            .where(proposals.c.id == proposal_id)
            .values(
                status="rejected",
                reviewed_at=now,
                reviewed_by=req.reviewed_by,
                reviewer_comment=req.comment,
            )
        )
        _log_event(conn, proposal_id, "rejected", req.reviewed_by,
                   {"comment": req.comment, "entity": proposal["entity"]})

    # Publish to Living Memory (insight + outcome)
    if _mc:
        try:
            _mc.publish_insight(
                f"Proposal REJECTED: {proposal['bot_name']} ({proposal['entity']}) — "
                f"reason: {req.comment or 'no comment'}",
                context={"entity": proposal["entity"], "bot_name": proposal["bot_name"],
                         "output_type": proposal["output_type"], "reason": req.comment},
                tier="PROJECT", tier_name="approval_hub", entity="wiggleworm",
                tags=["rejection", "decision", proposal["entity"]],
            )
            # Report outcome for feedback loop
            _mc.publish_outcome(
                memory_uuid="",
                outcome_type="rejected",
                score=-1.0,
                details=f"REJECTED: {proposal['bot_name']} ({proposal['entity']}) "
                        f"output_type={proposal['output_type']} reason={req.comment or 'none'}",
                tier="PROJECT", tier_name="approval_hub",
            )
        except Exception:
            pass

    return {
        "proposal_id": proposal_id,
        "status": "rejected",
        "reviewed_at": now.isoformat(),
        "reviewed_by": req.reviewed_by,
    }


@router.post("/proposal/{proposal_id}/revise")
def request_revision(proposal_id: str, req: DecisionRequest):
    if not req.comment:
        raise HTTPException(400, "comment is required when requesting revision")
    now = _now()
    with get_db().begin() as conn:
        proposal = _get_proposal_or_404(conn, proposal_id)
        if proposal["status"] != "pending":
            raise HTTPException(409, f"Proposal is already '{proposal['status']}'")

        conn.execute(
            update(proposals)
            .where(proposals.c.id == proposal_id)
            .values(
                status="revision_requested",
                reviewed_at=now,
                reviewed_by=req.reviewed_by,
                reviewer_comment=req.comment,
            )
        )
        _log_event(conn, proposal_id, "revision_requested", req.reviewed_by,
                   {"comment": req.comment, "entity": proposal["entity"]})

    # Publish to Living Memory
    if _mc:
        try:
            _mc.publish_insight(
                f"Proposal REVISION REQUESTED: {proposal['bot_name']} ({proposal['entity']}) — "
                f"feedback: {req.comment}",
                context={"entity": proposal["entity"], "bot_name": proposal["bot_name"],
                         "output_type": proposal["output_type"], "feedback": req.comment},
                tier="PROJECT", tier_name="approval_hub", entity="wiggleworm",
                tags=["revision", "decision", "feedback", proposal["entity"]],
            )
        except Exception:
            pass

    return {
        "proposal_id": proposal_id,
        "status": "revision_requested",
        "reviewed_at": now.isoformat(),
        "reviewed_by": req.reviewed_by,
        "revision_notes": req.comment,
    }


@router.get("/audit")
def get_audit_log(
    proposal_id: Optional[str] = Query(None),
    limit: int = Query(200, ge=1, le=1000),
):
    stmt = (
        select(audit_log)
        .order_by(desc(audit_log.c.timestamp))
        .limit(limit)
    )
    if proposal_id:
        stmt = stmt.where(audit_log.c.proposal_id == proposal_id)

    with get_db().connect() as conn:
        rows = conn.execute(stmt).mappings().all()

    return {
        "count": len(rows),
        "proposal_filter": proposal_id,
        "events": [
            {
                "id":          r["id"],
                "proposal_id": r["proposal_id"],
                "event_type":  r["event_type"],
                "actor":       r["actor"],
                "detail":      r["detail"],
                "timestamp":   r["timestamp"].isoformat() if r["timestamp"] else None,
            }
            for r in rows
        ],
    }
