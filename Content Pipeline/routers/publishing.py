"""
Content Pipeline — Publishing Router

POST /content/{id}/publish    — dispatch approved item to all target platforms
GET  /content/{id}/publish_log — view publish history
GET  /publish_log             — all publish events (optional filters)
"""
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select, update, desc

from db.session import get_db
from db.schema import content_items, content_assets, publish_log
from services.publishers import dispatch

logger = logging.getLogger("content_pipeline")

# Living Memory integration
try:
    import sys, os
    _pt = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if _pt not in sys.path:
        sys.path.insert(0, _pt)
    from memory.client import MemoryClient
    _mc = MemoryClient("content_pipeline")
except Exception:
    _mc = None

router = APIRouter()


def _now():
    return datetime.now(timezone.utc)


@router.post("/content/{item_id}/publish")
def publish_content(item_id: str, platforms_override: Optional[str] = Query(None)):
    """
    Dispatch approved content to all registered platforms.
    Item must be in 'approved' status.
    platforms_override: comma-separated list to override item's platform list
    """
    with get_db().connect() as conn:
        item = conn.execute(
            select(content_items).where(content_items.c.id == item_id)
        ).mappings().first()
        if not item:
            raise HTTPException(404, "Content item not found")
        if item["status"] != "approved":
            raise HTTPException(409, f"Item must be 'approved' to publish (current: '{item['status']}')")

        assets = conn.execute(
            select(content_assets).where(content_assets.c.item_id == item_id)
        ).mappings().all()

    item_dict = dict(item)
    item_dict["assets"] = [dict(a) for a in assets]

    if platforms_override:
        platforms = [p.strip() for p in platforms_override.split(",")]
    else:
        platforms = json.loads(item["platforms"] or "[]")

    if not platforms:
        platforms = ["file"]

    results = dispatch(item_dict, platforms)

    # Write to publish_log
    now = _now()
    overall_success = any(r["status"] == "success" for r in results.values())

    with get_db().begin() as conn:
        for platform, result in results.items():
            conn.execute(publish_log.insert().values(
                id=str(uuid.uuid4()),
                item_id=item_id,
                platform=platform,
                status=result["status"],
                detail=json.dumps(result["detail"]),
                timestamp=now,
            ))

        if overall_success:
            conn.execute(
                update(content_items).where(content_items.c.id == item_id).values(
                    status="published",
                    published_at=now,
                    updated_at=now,
                )
            )

    # Publish to Living Memory + record outcome
    if _mc:
        try:
            success_platforms = [p for p, r in results.items() if r["status"] == "success"]
            failed_platforms = [p for p, r in results.items() if r["status"] != "success"]
            _mc.publish_insight(
                f"Content PUBLISHED: {item['title']} ({item['entity']}/{item['content_type']}) "
                f"platforms=[{','.join(success_platforms)}]"
                + (f" failed=[{','.join(failed_platforms)}]" if failed_platforms else ""),
                context={"entity": item["entity"], "content_type": item["content_type"],
                         "title": item.get("title", ""), "platforms_success": success_platforms,
                         "platforms_failed": failed_platforms},
                tier="PROJECT", tier_name="content_pipeline", entity="wiggleworm",
                tags=["published", item["entity"], item["content_type"]],
            )
            # Record outcome so Cortex can track publish success rates
            outcome = "published" if overall_success else "partial_failure"
            score = len(success_platforms) / max(len(results), 1)
            _mc.publish_outcome(
                memory_uuid=item_id,
                outcome_type=outcome,
                score=score,
                details=f"platforms_ok={success_platforms} platforms_fail={failed_platforms}",
                tier="PROJECT", tier_name="content_pipeline",
            )
        except Exception:
            pass

    return {
        "item_id":    item_id,
        "status":     "published" if overall_success else "partial",
        "platforms":  results,
        "published_at": now.isoformat(),
    }


@router.get("/content/{item_id}/publish_log")
def get_item_publish_log(item_id: str):
    with get_db().connect() as conn:
        events = conn.execute(
            select(publish_log)
            .where(publish_log.c.item_id == item_id)
            .order_by(desc(publish_log.c.timestamp))
        ).mappings().all()

    return {
        "item_id": item_id,
        "count": len(events),
        "events": [_fmt_log(e) for e in events],
    }


@router.get("/publish_log")
def get_all_publish_log(
    platform: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=1000),
):
    stmt = (
        select(publish_log)
        .order_by(desc(publish_log.c.timestamp))
        .limit(limit)
    )
    if platform:
        stmt = stmt.where(publish_log.c.platform == platform)
    if status:
        stmt = stmt.where(publish_log.c.status == status)

    with get_db().connect() as conn:
        rows = conn.execute(stmt).mappings().all()

    return {"count": len(rows), "events": [_fmt_log(r) for r in rows]}


def _fmt_log(row) -> dict:
    return {
        "id":        row["id"],
        "item_id":   row["item_id"],
        "platform":  row["platform"],
        "status":    row["status"],
        "detail":    row["detail"],
        "timestamp": row["timestamp"].isoformat() if row["timestamp"] else None,
    }
