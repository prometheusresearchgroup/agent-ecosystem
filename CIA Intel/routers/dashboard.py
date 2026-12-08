"""CIA Intel — Dashboard data endpoints + HTML serve."""
import json
from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse
from sqlalchemy import select, func, desc, and_
from pathlib import Path

from db.session import get_db
from db.schema import sources, articles, events, correlations, analyses

router = APIRouter()


def _now():
    return datetime.now(timezone.utc)


@router.get("/dashboard", response_class=HTMLResponse)
def serve_dashboard():
    """Serve the live intelligence dashboard."""
    html_path = Path(__file__).parent.parent / "static" / "dashboard.html"
    if html_path.exists():
        return html_path.read_text()
    return "<h1>Dashboard not found</h1>"


@router.get("/dashboard/data")
def dashboard_data():
    """Aggregated data for the live dashboard. Polled every 60s."""
    engine = get_db()
    cutoff_24h = _now() - timedelta(hours=24)

    with engine.connect() as conn:
        # Source health
        source_rows = conn.execute(
            select(
                sources.c.id,
                sources.c.name,
                sources.c.category,
                sources.c.reliability_score,
                sources.c.last_polled_at,
                sources.c.last_error,
                sources.c.article_count,
                sources.c.active,
            ).order_by(desc(sources.c.reliability_score))
        ).mappings().all()

        # Events with locations for map
        event_rows = conn.execute(
            select(events)
            .where(events.c.dismissed == False)
            .order_by(desc(events.c.last_updated))
            .limit(300)
        ).mappings().all()

        # Correlations for graph
        corr_rows = conn.execute(
            select(correlations)
            .where(correlations.c.confidence >= 0.3)
            .order_by(desc(correlations.c.confidence))
            .limit(150)
        ).mappings().all()

        # Stats
        total_articles = conn.execute(
            select(func.count()).select_from(articles)
        ).scalar()
        dismissed_articles = conn.execute(
            select(func.count()).select_from(articles).where(articles.c.dismissed == True)
        ).scalar()
        total_events = conn.execute(
            select(func.count()).select_from(events).where(events.c.dismissed == False)
        ).scalar()
        total_correlations = conn.execute(
            select(func.count()).select_from(correlations)
        ).scalar()

        # Recent articles (last 24h)
        recent_articles = conn.execute(
            select(func.count()).select_from(articles)
            .where(articles.c.ingested_at >= cutoff_24h)
        ).scalar()

        # Category breakdown
        cat_counts = conn.execute(
            select(events.c.category, func.count(events.c.id).label("count"))
            .where(events.c.dismissed == False)
            .group_by(events.c.category)
            .order_by(desc("count"))
        ).mappings().all()

        # Propaganda flags
        propaganda_events = conn.execute(
            select(func.count()).select_from(events)
            .where(events.c.propaganda_flag == True)
        ).scalar()
        coordinated_events = conn.execute(
            select(func.count()).select_from(events)
            .where(events.c.coordinated_flag == True)
        ).scalar()

    # Build map events (with lat/lon)
    map_events = []
    for e in event_rows:
        meta = json.loads(e.get("metadata_json") or "{}")
        map_events.append({
            "id": e["id"],
            "summary": e["summary"][:120],
            "category": e["category"],
            "lat": e.get("lat"),
            "lon": e.get("lon"),
            "confidence": e["confidence"],
            "article_count": e["article_count"],
            "source_count": e["source_count"],
            "sources": meta.get("sources", [])[:3],
            "coordinated": e.get("coordinated_flag", False),
            "propaganda": e.get("propaganda_flag", False),
        })

    # Build correlation graph
    event_ids_in_corr = set()
    edges = []
    for c in corr_rows:
        event_ids_in_corr.add(c["event_a_id"])
        event_ids_in_corr.add(c["event_b_id"])
        edges.append({
            "source": c["event_a_id"],
            "target": c["event_b_id"],
            "type": c["correlation_type"],
            "confidence": c["confidence"],
        })

    nodes = []
    for e in event_rows:
        if e["id"] in event_ids_in_corr:
            nodes.append({
                "id": e["id"],
                "label": e["summary"][:50],
                "category": e["category"],
                "confidence": e["confidence"],
            })

    return {
        "stats": {
            "total_articles": total_articles,
            "dismissed": dismissed_articles,
            "active_articles": total_articles - dismissed_articles,
            "total_events": total_events,
            "total_correlations": total_correlations,
            "recent_24h": recent_articles,
            "active_sources": sum(1 for s in source_rows if s["active"]),
            "propaganda_flagged": propaganda_events,
            "coordinated_flagged": coordinated_events,
        },
        "categories": {r["category"]: r["count"] for r in cat_counts},
        "map_events": map_events,
        "graph": {"nodes": nodes, "edges": edges},
        "sources": [dict(s) for s in source_rows],
        "timestamp": _now().isoformat(),
    }
