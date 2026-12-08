"""CIA Intel — Source polling and article ingestion engine."""
import logging
import uuid
from datetime import datetime, timedelta, timezone

logger = logging.getLogger("cia.ingestion")

from sqlalchemy import select, update, func

from db.session import get_db
from db.schema import sources, articles
from services.connectors import rss as rss_connector
from services.connectors import x_search as x_search_connector
from services.connectors import youtube as youtube_connector


def _now():
    return datetime.now(timezone.utc)


# Connector dispatch — add new connectors here
CONNECTORS = {
    "rss": rss_connector,
    "x_search": x_search_connector,
    "youtube": youtube_connector,
}


def poll_single_source(source: dict) -> dict:
    """
    Poll a single source, ingest new articles, update source metadata.
    Returns summary dict.
    """
    engine = get_db()
    source_id = source["id"]
    connector_type = source["connector_type"]

    connector = CONNECTORS.get(connector_type)
    if not connector:
        error = f"No connector for type: {connector_type}"
        with engine.begin() as conn:
            conn.execute(update(sources).where(sources.c.id == source_id).values(
                last_polled_at=_now(), last_error=error
            ))
        return {"source": source["name"], "error": error, "new_articles": 0}

    try:
        raw_articles = connector.poll(source)
    except Exception as e:
        error = f"Poll failed: {e}"
        with engine.begin() as conn:
            conn.execute(update(sources).where(sources.c.id == source_id).values(
                last_polled_at=_now(), last_error=error
            ))
        return {"source": source["name"], "error": error, "new_articles": 0}

    # Check for connector-level errors
    if raw_articles and "error" in raw_articles[0]:
        error = raw_articles[0]["error"]
        with engine.begin() as conn:
            conn.execute(update(sources).where(sources.c.id == source_id).values(
                last_polled_at=_now(), last_error=error
            ))
        return {"source": source["name"], "error": error, "new_articles": 0}

    # Dedup by content_hash — skip articles already in DB
    hashes = [a["content_hash"] for a in raw_articles if a.get("content_hash")]
    existing_hashes = set()
    if hashes:
        with engine.connect() as conn:
            rows = conn.execute(
                select(articles.c.content_hash).where(
                    articles.c.content_hash.in_(hashes)
                )
            ).fetchall()
            existing_hashes = {r[0] for r in rows}

    new_count = 0
    for art in raw_articles:
        if art.get("content_hash") in existing_hashes:
            continue

        with engine.begin() as conn:
            conn.execute(articles.insert().values(
                id=str(uuid.uuid4()),
                source_id=source_id,
                headline=art["headline"],
                body=art.get("body"),
                url=art.get("url"),
                author=art.get("author"),
                published_at=art.get("published_at"),
                ingested_at=_now(),
                content_hash=art.get("content_hash"),
                dismissed=False,
            ))
        new_count += 1

    # Update source metadata
    with engine.begin() as conn:
        current = conn.execute(
            select(sources.c.article_count).where(sources.c.id == source_id)
        ).scalar() or 0
        conn.execute(update(sources).where(sources.c.id == source_id).values(
            last_polled_at=_now(),
            last_error=None,
            article_count=current + new_count,
            updated_at=_now(),
        ))

    return {
        "source": source["name"],
        "fetched": len(raw_articles),
        "new_articles": new_count,
        "duplicates_skipped": len(raw_articles) - new_count,
    }


def poll_all_sources():
    """Poll all active sources. Intended to run in a background thread."""
    engine = get_db()
    with engine.connect() as conn:
        rows = conn.execute(
            select(sources).where(sources.c.active == True)
            .order_by(sources.c.poll_interval_min.asc())
        ).mappings().all()

    now = _now()
    results = []
    for row in rows:
        src = dict(row)
        # Only poll connectors we have
        if src["connector_type"] not in CONNECTORS:
            continue
        # Respect per-source poll_interval_min — skip if polled too recently
        interval = src.get("poll_interval_min") or 30
        last_polled = src.get("last_polled_at")
        if last_polled:
            if hasattr(last_polled, 'tzinfo') and last_polled.tzinfo is None:
                last_polled = last_polled.replace(tzinfo=timezone.utc)
            next_poll = last_polled + timedelta(minutes=interval)
            if now < next_poll:
                continue  # not due yet
        try:
            result = poll_single_source(src)
            results.append(result)
            logger.info("Polled %s: +%d articles",
                        result['source'], result.get('new_articles', 0))
        except Exception as e:
            logger.error("Error polling %s: %s", src['name'], e, exc_info=True)
            results.append({"source": src["name"], "error": str(e)})

    total_new = sum(r.get("new_articles", 0) for r in results)
    logger.info("Poll complete: %d sources, %d new articles", len(results), total_new)
    return results
