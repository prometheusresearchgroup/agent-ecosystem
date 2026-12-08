"""CIA Intel — Correlations browsing endpoints."""
from typing import Optional

from fastapi import APIRouter, Query
from sqlalchemy import select, func, desc

from db.session import get_db
from db.schema import correlations, events

router = APIRouter(prefix="/correlations")


@router.get("")
def list_correlations(
    correlation_type: Optional[str] = None,
    status: Optional[str] = Query(None, description="confirmed|provisional|archived"),
    min_confidence: float = Query(0.0, ge=0.0, le=1.0),
    limit: int = Query(50, le=500),
    offset: int = 0,
):
    engine = get_db()
    q = select(correlations).order_by(desc(correlations.c.confidence))
    count_q = select(func.count()).select_from(correlations)

    # Default: exclude archived
    if status:
        q = q.where(correlations.c.status == status)
        count_q = count_q.where(correlations.c.status == status)
    else:
        q = q.where(correlations.c.status != "archived")
        count_q = count_q.where(correlations.c.status != "archived")

    if correlation_type:
        q = q.where(correlations.c.correlation_type == correlation_type)
        count_q = count_q.where(correlations.c.correlation_type == correlation_type)
    if min_confidence > 0:
        q = q.where(correlations.c.confidence >= min_confidence)
        count_q = count_q.where(correlations.c.confidence >= min_confidence)

    q = q.limit(limit).offset(offset)

    with engine.connect() as conn:
        rows = conn.execute(q).mappings().all()
        total = conn.execute(count_q).scalar()

    return {"total": total, "correlations": [dict(r) for r in rows]}


@router.get("/graph")
def correlation_graph(min_confidence: float = Query(0.3, ge=0.0, le=1.0)):
    """Get correlations as nodes + edges for D3.js visualization."""
    engine = get_db()

    with engine.connect() as conn:
        corr_rows = conn.execute(
            select(correlations)
            .where(correlations.c.confidence >= min_confidence)
            .where(correlations.c.status != "archived")
            .order_by(desc(correlations.c.confidence))
            .limit(200)
        ).mappings().all()

    # Collect unique event IDs
    event_ids = set()
    for c in corr_rows:
        event_ids.add(c["event_a_id"])
        event_ids.add(c["event_b_id"])

    # Load event data for nodes
    nodes = []
    if event_ids:
        with engine.connect() as conn:
            event_rows = conn.execute(
                select(events).where(events.c.id.in_(list(event_ids)))
            ).mappings().all()

        for e in event_rows:
            nodes.append({
                "id": e["id"],
                "label": e["summary"][:60],
                "category": e["category"],
                "lat": e.get("lat"),
                "lon": e.get("lon"),
                "confidence": e["confidence"],
                "article_count": e["article_count"],
            })

    edges = []
    for c in corr_rows:
        edges.append({
            "source": c["event_a_id"],
            "target": c["event_b_id"],
            "type": c["correlation_type"],
            "confidence": c["confidence"],
        })

    return {"nodes": nodes, "edges": edges}
