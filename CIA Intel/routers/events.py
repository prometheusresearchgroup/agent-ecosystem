"""CIA Intel — Events endpoints: browse, search, trigger clustering."""
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select, func, desc

from db.session import get_db
from db.schema import events, articles

router = APIRouter(prefix="/events")


@router.get("")
def list_events(
    category: Optional[str] = None,
    dismissed: Optional[bool] = None,
    coordinated: Optional[bool] = None,
    propaganda: Optional[bool] = None,
    limit: int = Query(50, le=500),
    offset: int = 0,
):
    engine = get_db()
    q = select(events).order_by(desc(events.c.last_updated))
    count_q = select(func.count()).select_from(events)

    if category:
        q = q.where(events.c.category == category)
        count_q = count_q.where(events.c.category == category)
    if dismissed is not None:
        q = q.where(events.c.dismissed == dismissed)
        count_q = count_q.where(events.c.dismissed == dismissed)
    if coordinated is not None:
        q = q.where(events.c.coordinated_flag == coordinated)
        count_q = count_q.where(events.c.coordinated_flag == coordinated)
    if propaganda is not None:
        q = q.where(events.c.propaganda_flag == propaganda)
        count_q = count_q.where(events.c.propaganda_flag == propaganda)

    q = q.limit(limit).offset(offset)

    with engine.connect() as conn:
        rows = conn.execute(q).mappings().all()
        total = conn.execute(count_q).scalar()

    return {"total": total, "events": [dict(r) for r in rows]}


@router.get("/{event_id}")
def get_event(event_id: str):
    engine = get_db()
    with engine.connect() as conn:
        row = conn.execute(
            select(events).where(events.c.id == event_id)
        ).mappings().first()
        if not row:
            raise HTTPException(404, "Event not found")

        # Get associated articles
        arts = conn.execute(
            select(articles).where(articles.c.event_id == event_id)
            .order_by(articles.c.ingested_at.desc())
        ).mappings().all()

    result = dict(row)
    result["articles"] = [dict(a) for a in arts]
    return result


@router.post("/cluster")
def trigger_clustering(threshold: float = Query(0.7, ge=0.3, le=0.95)):
    """Run event clustering on unclustered articles."""
    from services.clustering import cluster_articles
    result = cluster_articles(threshold=threshold)
    return result


@router.get("/map-data")
def events_map_data(
    category: Optional[str] = None,
    limit: int = Query(200, le=1000),
):
    """Get events with lat/lon for map visualization."""
    engine = get_db()
    q = (
        select(events)
        .where(events.c.lat.isnot(None))
        .where(events.c.dismissed == False)
        .order_by(desc(events.c.last_updated))
        .limit(limit)
    )
    if category:
        q = q.where(events.c.category == category)

    with engine.connect() as conn:
        rows = conn.execute(q).mappings().all()

    return {"events": [dict(r) for r in rows]}
