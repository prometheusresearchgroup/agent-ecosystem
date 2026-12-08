"""
Approval Hub — Proposals Router

POST /propose              — bot submits a new proposal
GET  /queue                — list all pending proposals (optional ?entity=)
GET  /proposal/{id}        — get full proposal detail
"""
import json
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, desc

from db.session import get_db, VALID_ENTITIES
from db.schema import proposals, audit_log

router = APIRouter()


class ProposeRequest(BaseModel):
    entity: str
    bot_name: str
    output_type: str = "generic"   # generic | file | http_post | log | post
    draft_content: str             # JSON string or plain text — the bot's proposed output
    destination: Optional[str] = None  # JSON string describing routing target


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


@router.post("/propose", status_code=201)
def propose(req: ProposeRequest):
    if req.entity not in VALID_ENTITIES:
        raise HTTPException(400, f"Unknown entity '{req.entity}'. Valid: {sorted(VALID_ENTITIES)}")
    if not req.bot_name.strip():
        raise HTTPException(400, "bot_name required")
    if not req.draft_content.strip():
        raise HTTPException(400, "draft_content required")

    proposal_id = str(uuid.uuid4())
    now = _now()

    with get_db().begin() as conn:
        conn.execute(proposals.insert().values(
            id=proposal_id,
            entity=req.entity,
            bot_name=req.bot_name.strip(),
            output_type=req.output_type,
            draft_content=req.draft_content,
            destination=req.destination,
            status="pending",
            created_at=now,
        ))
        _log_event(conn, proposal_id, "proposed", req.bot_name,
                   {"entity": req.entity, "output_type": req.output_type})

    return {
        "proposal_id": proposal_id,
        "status": "pending",
        "created_at": now.isoformat(),
    }


@router.get("/queue")
def get_queue(entity: Optional[str] = Query(None)):
    if entity and entity not in VALID_ENTITIES:
        raise HTTPException(400, f"Unknown entity '{entity}'")

    stmt = (
        select(proposals)
        .where(proposals.c.status == "pending")
        .order_by(proposals.c.created_at)
    )
    if entity:
        stmt = stmt.where(proposals.c.entity == entity)

    with get_db().connect() as conn:
        rows = conn.execute(stmt).mappings().all()

    return {
        "count": len(rows),
        "entity_filter": entity,
        "proposals": [_format_proposal(r) for r in rows],
    }


@router.get("/proposal/{proposal_id}")
def get_proposal(proposal_id: str):
    with get_db().connect() as conn:
        row = conn.execute(
            select(proposals).where(proposals.c.id == proposal_id)
        ).mappings().first()

    if not row:
        raise HTTPException(404, "Proposal not found")
    return _format_proposal(row)


def _format_proposal(row) -> dict:
    return {
        "id":               row["id"],
        "entity":           row["entity"],
        "bot_name":         row["bot_name"],
        "output_type":      row["output_type"],
        "draft_content":    row["draft_content"],
        "destination":      row["destination"],
        "status":           row["status"],
        "created_at":       row["created_at"].isoformat() if row["created_at"] else None,
        "reviewed_at":      row["reviewed_at"].isoformat() if row["reviewed_at"] else None,
        "reviewed_by":      row["reviewed_by"],
        "reviewer_comment": row["reviewer_comment"],
    }
