"""CIA Intel — Investigation management endpoints."""
import json
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select, func, desc, and_

from db.session import get_db
from db.schema import investigations, investigation_evidence, articles

router = APIRouter(prefix="/investigations")


@router.get("")
def list_investigations(
    status: Optional[str] = None,
    claim_type: Optional[str] = None,
    limit: int = Query(50, le=500),
    offset: int = 0,
):
    """List investigations with optional filtering."""
    engine = get_db()
    q = select(investigations).order_by(desc(investigations.c.created_at))
    count_q = select(func.count()).select_from(investigations)

    if status:
        q = q.where(investigations.c.status == status)
        count_q = count_q.where(investigations.c.status == status)
    if claim_type:
        q = q.where(investigations.c.claim_type == claim_type)
        count_q = count_q.where(investigations.c.claim_type == claim_type)

    q = q.limit(limit).offset(offset)

    with engine.connect() as conn:
        rows = conn.execute(q).mappings().all()
        total = conn.execute(count_q).scalar()

    return {"total": total, "investigations": [dict(r) for r in rows]}


@router.get("/stats")
def investigation_stats():
    """Investigation pipeline statistics."""
    engine = get_db()
    with engine.connect() as conn:
        total = conn.execute(
            select(func.count()).select_from(investigations)
        ).scalar()

        by_status = {}
        for row in conn.execute(
            select(investigations.c.status, func.count())
            .group_by(investigations.c.status)
        ).fetchall():
            by_status[row[0]] = row[1]

        by_type = {}
        for row in conn.execute(
            select(investigations.c.claim_type, func.count())
            .group_by(investigations.c.claim_type)
        ).fetchall():
            by_type[row[0]] = row[1]

        evidence_count = conn.execute(
            select(func.count()).select_from(investigation_evidence)
        ).scalar()

        # Unprocessed articles remaining
        unprocessed = conn.execute(
            select(func.count()).select_from(articles).where(and_(
                articles.c.content_type == "unclassified",
                articles.c.dismissed == False,
            ))
        ).scalar()

    return {
        "total_investigations": total,
        "by_status": by_status,
        "by_claim_type": by_type,
        "total_evidence_pieces": evidence_count,
        "unprocessed_articles": unprocessed,
    }


@router.get("/{investigation_id}")
def get_investigation(investigation_id: str):
    """Get investigation detail with evidence."""
    engine = get_db()
    with engine.connect() as conn:
        inv = conn.execute(
            select(investigations).where(investigations.c.id == investigation_id)
        ).mappings().first()

        if not inv:
            raise HTTPException(404, "Investigation not found")

        evidence = conn.execute(
            select(investigation_evidence)
            .where(investigation_evidence.c.investigation_id == investigation_id)
            .order_by(investigation_evidence.c.fetched_at)
        ).mappings().all()

        # Get source article info
        article = conn.execute(
            select(articles.c.id, articles.c.headline, articles.c.url, articles.c.source_id)
            .where(articles.c.id == inv["source_article_id"])
        ).mappings().first()

    result = dict(inv)
    result["evidence"] = [dict(e) for e in evidence]
    result["source_article"] = dict(article) if article else None
    return result


@router.post("/run-batch")
def run_investigation_batch(
    max_articles: int = Query(10, le=50),
    max_active: int = Query(50, le=100),
):
    """Manually trigger an investigation batch."""
    from services.investigators.investigation_engine import process_batch, expire_stale_investigations

    result = process_batch(max_articles=max_articles, max_investigations_active=max_active)
    expired = expire_stale_investigations(max_age_hours=168)
    result["expired"] = expired
    return result
