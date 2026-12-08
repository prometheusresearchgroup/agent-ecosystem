"""
Content Pipeline — Content Items Router

POST /content               — create content item (draft)
GET  /content               — list/filter content items
GET  /content/{id}          — get full item detail
PATCH /content/{id}         — update draft fields
POST /content/{id}/submit   — submit draft for bot review → Approval Hub
POST /content/{id}/approved — callback from Approval Hub on approval
POST /content/{id}/rejected — callback from Approval Hub on rejection
POST /content/{id}/assets   — attach an asset record
GET  /calendar              — items grouped by scheduled_for date
"""
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, update, desc

from db.session import get_db, VALID_ENTITIES, CONTENT_TYPES, VALID_PLATFORMS
from db.schema import content_items, content_assets
from services.workflow import submit_for_review, on_orchestrator_complete, mark_approved, mark_rejected

router = APIRouter()


def _now():
    return datetime.now(timezone.utc)


class ContentCreateRequest(BaseModel):
    entity: str
    content_type: str
    title: str
    body: Optional[str] = None
    summary: Optional[str] = None
    platforms: Optional[list[str]] = None
    tags: Optional[list[str]] = None
    scheduled_for: Optional[datetime] = None
    created_by: Optional[str] = "system"


class ContentUpdateRequest(BaseModel):
    title: Optional[str] = None
    body: Optional[str] = None
    summary: Optional[str] = None
    platforms: Optional[list[str]] = None
    tags: Optional[list[str]] = None
    scheduled_for: Optional[datetime] = None


class AssetRequest(BaseModel):
    asset_type: str           # script|image|video|audio|thumbnail|document
    filename: str
    file_path: Optional[str] = None
    size_bytes: Optional[int] = None
    mime_type: Optional[str] = None


class ApprovalCallback(BaseModel):
    """Payload sent by Approval Hub routing engine on approve/reject."""
    proposal_id: Optional[str] = None
    reviewer_comment: Optional[str] = None
    reason: Optional[str] = None


@router.post("/content", status_code=201)
def create_content(req: ContentCreateRequest):
    if req.entity not in VALID_ENTITIES:
        raise HTTPException(400, f"Unknown entity '{req.entity}'")
    valid_types = CONTENT_TYPES.get(req.entity, [])
    if req.content_type not in valid_types:
        raise HTTPException(400, f"Invalid content_type '{req.content_type}' for {req.entity}. Valid: {valid_types}")

    if req.platforms:
        bad = [p for p in req.platforms if p not in VALID_PLATFORMS]
        if bad:
            raise HTTPException(400, f"Unknown platforms: {bad}. Valid: {sorted(VALID_PLATFORMS)}")

    item_id = str(uuid.uuid4())
    now = _now()

    with get_db().begin() as conn:
        conn.execute(content_items.insert().values(
            id=item_id,
            entity=req.entity,
            content_type=req.content_type,
            title=req.title.strip(),
            body=req.body,
            summary=req.summary,
            status="draft",
            platforms=json.dumps(req.platforms or []),
            tags=json.dumps(req.tags or []),
            scheduled_for=req.scheduled_for,
            created_by=req.created_by,
            created_at=now,
            updated_at=now,
        ))

    return {"id": item_id, "status": "draft", "entity": req.entity,
            "content_type": req.content_type, "title": req.title}


@router.get("/content")
def list_content(
    entity: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    content_type: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    stmt = (
        select(content_items)
        .order_by(desc(content_items.c.created_at))
        .limit(limit).offset(offset)
    )
    if entity:
        stmt = stmt.where(content_items.c.entity == entity)
    if status:
        stmt = stmt.where(content_items.c.status == status)
    if content_type:
        stmt = stmt.where(content_items.c.content_type == content_type)

    with get_db().connect() as conn:
        rows = conn.execute(stmt).mappings().all()

    return {"count": len(rows), "items": [_fmt(r) for r in rows]}


@router.get("/content/{item_id}")
def get_content(item_id: str):
    with get_db().connect() as conn:
        item = conn.execute(
            select(content_items).where(content_items.c.id == item_id)
        ).mappings().first()
        if not item:
            raise HTTPException(404, "Content item not found")

        assets = conn.execute(
            select(content_assets).where(content_assets.c.item_id == item_id)
        ).mappings().all()

    result = _fmt(item)
    result["assets"] = [_fmt_asset(a) for a in assets]
    return result


@router.patch("/content/{item_id}")
def update_content(item_id: str, req: ContentUpdateRequest):
    with get_db().connect() as conn:
        item = conn.execute(
            select(content_items).where(content_items.c.id == item_id)
        ).mappings().first()
    if not item:
        raise HTTPException(404, "Content item not found")
    if item["status"] not in ("draft", "rejected"):
        raise HTTPException(409, f"Cannot edit item with status '{item['status']}'")

    updates = {"updated_at": _now()}
    if req.title is not None:    updates["title"] = req.title.strip()
    if req.body is not None:     updates["body"] = req.body
    if req.summary is not None:  updates["summary"] = req.summary
    if req.platforms is not None:
        bad = [p for p in req.platforms if p not in VALID_PLATFORMS]
        if bad:
            raise HTTPException(400, f"Unknown platforms: {bad}")
        updates["platforms"] = json.dumps(req.platforms)
    if req.tags is not None:        updates["tags"] = json.dumps(req.tags)
    if req.scheduled_for is not None: updates["scheduled_for"] = req.scheduled_for
    # If rejected and editing → back to draft
    if item["status"] == "rejected":
        updates["status"] = "draft"
        updates["rejection_reason"] = None

    with get_db().begin() as conn:
        conn.execute(update(content_items).where(content_items.c.id == item_id).values(**updates))

    return {"id": item_id, "updated": list(updates.keys())}


@router.post("/content/{item_id}/submit")
def submit(item_id: str):
    """Submit a draft for bot review → Orchestrator → Approval Hub."""
    try:
        result = submit_for_review(item_id)
        return {"id": item_id, **result}
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, str(e))


@router.post("/content/{item_id}/review-complete")
def review_complete_callback(item_id: str, body: dict = None):
    """
    Called by Orchestrator when the content_review workflow run finishes.
    Submits the reviewed item to Approval Hub for Jonathan's final sign-off.
    """
    try:
        run_output = (body or {}).get("output_data", "")
        result = on_orchestrator_complete(item_id, run_output)
        return result
    except Exception as e:
        raise HTTPException(500, str(e))


@router.post("/content/{item_id}/approved")
def approval_callback(item_id: str, body: ApprovalCallback = None):
    """
    Called by Approval Hub routing engine when Jonathan approves.
    This is the http_post destination registered when submitting to the Hub.
    """
    try:
        comment = (body.reviewer_comment if body else None)
        result = mark_approved(item_id, comment)
        return result
    except Exception as e:
        raise HTTPException(500, str(e))


@router.post("/content/{item_id}/rejected")
def rejection_callback(item_id: str, body: ApprovalCallback = None):
    """Called by Approval Hub on rejection (manual callback)."""
    reason = (body.reason if body else None)
    result = mark_rejected(item_id, reason)
    return result


@router.post("/content/{item_id}/assets", status_code=201)
def add_asset(item_id: str, req: AssetRequest):
    with get_db().connect() as conn:
        item = conn.execute(
            select(content_items).where(content_items.c.id == item_id)
        ).mappings().first()
    if not item:
        raise HTTPException(404, "Content item not found")

    asset_id = str(uuid.uuid4())
    with get_db().begin() as conn:
        conn.execute(content_assets.insert().values(
            id=asset_id,
            item_id=item_id,
            asset_type=req.asset_type,
            filename=req.filename,
            file_path=req.file_path,
            size_bytes=req.size_bytes,
            mime_type=req.mime_type,
            created_at=_now(),
        ))

    return {"asset_id": asset_id, "item_id": item_id, "filename": req.filename}


@router.get("/calendar")
def get_calendar(
    entity: Optional[str] = Query(None),
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
):
    """Return content items grouped by scheduled_for date."""
    stmt = select(content_items).order_by(content_items.c.scheduled_for)
    if entity:
        stmt = stmt.where(content_items.c.entity == entity)
    if from_date:
        stmt = stmt.where(content_items.c.scheduled_for >= from_date)
    if to_date:
        stmt = stmt.where(content_items.c.scheduled_for <= to_date)

    with get_db().connect() as conn:
        rows = conn.execute(stmt).mappings().all()

    # Group by date
    calendar: dict[str, list] = {}
    unscheduled = []
    for row in rows:
        if row["scheduled_for"]:
            day = row["scheduled_for"].strftime("%Y-%m-%d")
            calendar.setdefault(day, []).append(_fmt_brief(row))
        else:
            unscheduled.append(_fmt_brief(row))

    return {
        "entity_filter": entity,
        "scheduled_days": {day: calendar[day] for day in sorted(calendar)},
        "unscheduled": unscheduled,
        "total": len(rows),
    }


def _fmt(row) -> dict:
    return {
        "id":                   row["id"],
        "entity":               row["entity"],
        "content_type":         row["content_type"],
        "title":                row["title"],
        "body":                 row["body"],
        "summary":              row["summary"],
        "status":               row["status"],
        "platforms":            json.loads(row["platforms"] or "[]"),
        "tags":                 json.loads(row["tags"] or "[]"),
        "scheduled_for":        row["scheduled_for"].isoformat() if row["scheduled_for"] else None,
        "created_by":           row["created_by"],
        "created_at":           row["created_at"].isoformat() if row["created_at"] else None,
        "updated_at":           row["updated_at"].isoformat() if row["updated_at"] else None,
        "published_at":         row["published_at"].isoformat() if row["published_at"] else None,
        "orchestrator_run_id":  row["orchestrator_run_id"],
        "approval_proposal_id": row["approval_proposal_id"],
        "reviewer_comment":     row["reviewer_comment"],
        "rejection_reason":     row["rejection_reason"],
    }


def _fmt_brief(row) -> dict:
    return {
        "id": row["id"], "entity": row["entity"], "content_type": row["content_type"],
        "title": row["title"], "status": row["status"],
        "platforms": json.loads(row["platforms"] or "[]"),
        "scheduled_for": row["scheduled_for"].isoformat() if row["scheduled_for"] else None,
    }


def _fmt_asset(row) -> dict:
    return {
        "id": row["id"], "asset_type": row["asset_type"], "filename": row["filename"],
        "file_path": row["file_path"], "size_bytes": row["size_bytes"],
        "mime_type": row["mime_type"],
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
    }
