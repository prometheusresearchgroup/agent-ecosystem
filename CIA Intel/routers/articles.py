"""CIA Intel — Article browsing and search endpoints."""
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select, func, desc

from db.session import get_db
from db.schema import articles, sources

router = APIRouter(prefix="/articles")


@router.get("")
def list_articles(
    source_id: Optional[str] = None,
    dismissed: Optional[bool] = None,
    event_id: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = Query(50, le=500),
    offset: int = 0,
    cursor: Optional[str] = Query(None, description="Cursor (ingested_at ISO timestamp) for stable pagination"),
):
    engine = get_db()
    q = select(articles).order_by(desc(articles.c.ingested_at))
    count_q = select(func.count()).select_from(articles)

    if source_id:
        q = q.where(articles.c.source_id == source_id)
        count_q = count_q.where(articles.c.source_id == source_id)
    if dismissed is not None:
        q = q.where(articles.c.dismissed == dismissed)
        count_q = count_q.where(articles.c.dismissed == dismissed)
    if event_id:
        q = q.where(articles.c.event_id == event_id)
        count_q = count_q.where(articles.c.event_id == event_id)
    if search:
        pattern = f"%{search}%"
        q = q.where(articles.c.headline.like(pattern))
        count_q = count_q.where(articles.c.headline.like(pattern))

    # Cursor-based pagination (preferred) — stable across inserts
    if cursor:
        from datetime import datetime
        try:
            cursor_dt = datetime.fromisoformat(cursor)
            q = q.where(articles.c.ingested_at < cursor_dt)
        except ValueError:
            pass  # Fall back to offset if cursor is invalid
    elif offset > 0:
        q = q.offset(offset)

    q = q.limit(limit)

    with engine.connect() as conn:
        rows = conn.execute(q).mappings().all()
        total = conn.execute(count_q).scalar()

    results = [dict(r) for r in rows]
    next_cursor = None
    if results:
        last = results[-1].get("ingested_at")
        if last:
            next_cursor = last.isoformat() if hasattr(last, 'isoformat') else str(last)

    return {"total": total, "articles": results, "next_cursor": next_cursor}


@router.get("/stats")
def article_stats():
    engine = get_db()
    with engine.connect() as conn:
        total = conn.execute(
            select(func.count()).select_from(articles)
        ).scalar()
        dismissed = conn.execute(
            select(func.count()).select_from(articles)
            .where(articles.c.dismissed == True)
        ).scalar()
        clustered = conn.execute(
            select(func.count()).select_from(articles)
            .where(articles.c.event_id.isnot(None))
        ).scalar()
        by_source = conn.execute(
            select(
                sources.c.name,
                sources.c.category,
                func.count(articles.c.id).label("count"),
            )
            .select_from(articles.join(sources, articles.c.source_id == sources.c.id))
            .group_by(sources.c.name, sources.c.category)
            .order_by(desc("count"))
        ).mappings().all()

    return {
        "total": total,
        "dismissed": dismissed,
        "clustered": clustered,
        "unclustered": total - dismissed - clustered,
        "by_source": [dict(r) for r in by_source],
    }


@router.get("/{article_id}")
def get_article(article_id: str):
    engine = get_db()
    with engine.connect() as conn:
        row = conn.execute(
            select(articles).where(articles.c.id == article_id)
        ).mappings().first()
    if not row:
        raise HTTPException(404, "Article not found")
    return dict(row)
