"""CIA Intel — Source CRUD + manual poll trigger."""
import uuid
import threading
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, update, delete, func

from db.session import get_db
from db.schema import sources, articles

router = APIRouter(prefix="/sources")


class SourceCreate(BaseModel):
    name: str
    url: str
    connector_type: str = "rss"
    category: str = "international"
    reliability_score: float = 50.0
    political_flag: Optional[str] = None
    country: Optional[str] = None
    language: str = "en"
    poll_interval_min: int = 60
    config_json: Optional[str] = None


class SourceUpdate(BaseModel):
    name: Optional[str] = None
    url: Optional[str] = None
    reliability_score: Optional[float] = None
    political_flag: Optional[str] = None
    active: Optional[bool] = None
    poll_interval_min: Optional[int] = None
    config_json: Optional[str] = None


def _now():
    return datetime.now(timezone.utc)


@router.get("")
def list_sources(
    category: Optional[str] = None,
    active: Optional[bool] = None,
    limit: int = Query(100, le=500),
    offset: int = 0,
):
    engine = get_db()
    q = select(sources).order_by(sources.c.reliability_score.desc())
    if category:
        q = q.where(sources.c.category == category)
    if active is not None:
        q = q.where(sources.c.active == active)
    q = q.limit(limit).offset(offset)

    count_q = select(func.count()).select_from(sources)
    if category:
        count_q = count_q.where(sources.c.category == category)
    if active is not None:
        count_q = count_q.where(sources.c.active == active)

    with engine.connect() as conn:
        rows = conn.execute(q).mappings().all()
        total = conn.execute(count_q).scalar()
    return {"total": total, "sources": [dict(r) for r in rows]}


@router.get("/{source_id}")
def get_source(source_id: str):
    engine = get_db()
    with engine.connect() as conn:
        row = conn.execute(
            select(sources).where(sources.c.id == source_id)
        ).mappings().first()
    if not row:
        raise HTTPException(404, "Source not found")
    return dict(row)


@router.post("")
def create_source(body: SourceCreate):
    engine = get_db()
    sid = str(uuid.uuid4())
    now = _now()
    with engine.begin() as conn:
        conn.execute(sources.insert().values(
            id=sid,
            name=body.name,
            url=body.url,
            connector_type=body.connector_type,
            category=body.category,
            reliability_score=body.reliability_score,
            political_flag=body.political_flag,
            country=body.country,
            language=body.language,
            poll_interval_min=body.poll_interval_min,
            active=True,
            article_count=0,
            created_at=now,
            updated_at=now,
            config_json=body.config_json,
        ))
    return {"id": sid, "name": body.name}


@router.put("/{source_id}")
def update_source(source_id: str, body: SourceUpdate):
    engine = get_db()
    vals = {k: v for k, v in body.dict().items() if v is not None}
    if not vals:
        raise HTTPException(400, "No fields to update")
    vals["updated_at"] = _now()
    with engine.begin() as conn:
        result = conn.execute(
            update(sources).where(sources.c.id == source_id).values(**vals)
        )
    if result.rowcount == 0:
        raise HTTPException(404, "Source not found")
    return {"updated": source_id}


@router.delete("/{source_id}")
def delete_source(source_id: str):
    engine = get_db()
    with engine.begin() as conn:
        result = conn.execute(
            delete(sources).where(sources.c.id == source_id)
        )
    if result.rowcount == 0:
        raise HTTPException(404, "Source not found")
    return {"deleted": source_id}


@router.post("/{source_id}/poll")
def poll_source(source_id: str):
    """Manually trigger a poll for a single source."""
    engine = get_db()
    with engine.connect() as conn:
        row = conn.execute(
            select(sources).where(sources.c.id == source_id)
        ).mappings().first()
    if not row:
        raise HTTPException(404, "Source not found")

    from services.ingestion import poll_single_source
    result = poll_single_source(dict(row))
    return result


@router.post("/poll-all")
def poll_all_sources():
    """Trigger background poll of all active sources."""
    from services.ingestion import poll_all_sources as _poll_all
    t = threading.Thread(target=_poll_all, daemon=True)
    t.start()
    return {"status": "polling_started"}
