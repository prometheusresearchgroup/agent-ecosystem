"""CIA Intel — YouTube channel monitoring endpoints.

Provides dedicated endpoints for managing YouTube channel sources,
triggering transcript enrichment, and viewing YouTube-specific stats.
"""
import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger("cia.youtube")

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, update, func, and_

from db.session import get_db
from db.schema import sources, articles

router = APIRouter(prefix="/youtube")


def _now():
    return datetime.now(timezone.utc)


class YouTubeChannelAdd(BaseModel):
    channel_id: str
    name: str = ""
    category: str = "video"
    reliability_score: float = 65.0
    country: Optional[str] = None
    extract_transcripts: bool = True
    poll_interval_min: int = 120


@router.get("/channels")
def list_youtube_channels():
    """List all monitored YouTube channels."""
    engine = get_db()
    with engine.connect() as conn:
        rows = conn.execute(
            select(sources).where(sources.c.connector_type == "youtube")
            .order_by(sources.c.created_at.desc())
        ).mappings().all()

    channels = []
    for r in rows:
        r = dict(r)
        config = {}
        if r.get("config_json"):
            try:
                config = json.loads(r["config_json"])
            except (json.JSONDecodeError, TypeError):
                pass

        # Extract channel_id from URL
        url = r.get("url", "")
        channel_id = ""
        if "channel_id=" in url:
            channel_id = url.split("channel_id=")[1].split("&")[0]
        elif "/channel/" in url:
            channel_id = url.rstrip("/").split("/")[-1]

        channels.append({
            "id": r["id"],
            "name": r["name"],
            "channel_id": channel_id,
            "url": url,
            "category": r["category"],
            "reliability_score": r["reliability_score"],
            "country": r.get("country"),
            "active": r["active"],
            "article_count": r["article_count"],
            "last_polled_at": r.get("last_polled_at"),
            "last_error": r.get("last_error"),
            "extract_transcripts": config.get("extract_transcripts", True),
            "created_at": r.get("created_at"),
        })

    return {"total": len(channels), "channels": channels}


@router.post("/channels")
def add_youtube_channel(body: YouTubeChannelAdd,
                        background_tasks: BackgroundTasks):
    """Add a YouTube channel to the monitoring list.

    The channel is added as a source with connector_type='youtube'.
    Its RSS feed URL is constructed from the channel_id.
    A background poll is triggered immediately to backfill recent videos.
    """
    engine = get_db()
    channel_id = body.channel_id.strip()

    if not channel_id.startswith("UC"):
        raise HTTPException(
            400,
            "Invalid channel_id. YouTube channel IDs start with 'UC' "
            "(e.g., 'UCxxxxxxxxxxxxxxxxxxxxxxxx'). "
            "Find it on the channel page URL or via https://commentpicker.com/youtube-channel-id.php"
        )

    # Check if already exists
    rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    with engine.connect() as conn:
        existing = conn.execute(
            select(sources.c.id).where(sources.c.url == rss_url)
        ).first()
    if existing:
        raise HTTPException(409, f"Channel {channel_id} already monitored (source_id: {existing[0]})")

    # Build config
    config = {
        "extract_transcripts": body.extract_transcripts,
        "channel_id": channel_id,
    }

    # Create source
    now = _now()
    source_id = str(uuid.uuid4())
    name = body.name or f"YouTube: {channel_id}"

    with engine.begin() as conn:
        conn.execute(sources.insert().values(
            id=source_id,
            name=name,
            url=rss_url,
            connector_type="youtube",
            category=body.category,
            reliability_score=body.reliability_score,
            country=body.country,
            language="en",
            poll_interval_min=body.poll_interval_min,
            active=True,
            article_count=0,
            created_at=now,
            updated_at=now,
            config_json=json.dumps(config),
        ))

    # Trigger immediate poll in background
    def _backfill():
        from services.ingestion import poll_single_source
        src = {
            "id": source_id,
            "name": name,
            "url": rss_url,
            "connector_type": "youtube",
            "config_json": json.dumps(config),
        }
        result = poll_single_source(src)
        logger.info("Backfill for %s: %s", name, result)

    background_tasks.add_task(_backfill)

    return {
        "status": "channel_added",
        "source_id": source_id,
        "name": name,
        "channel_id": channel_id,
        "rss_url": rss_url,
        "message": "Background poll started to backfill recent videos.",
    }


@router.delete("/channels/{source_id}")
def remove_youtube_channel(source_id: str):
    """Remove a YouTube channel from monitoring."""
    engine = get_db()
    with engine.connect() as conn:
        row = conn.execute(
            select(sources.c.id, sources.c.connector_type)
            .where(sources.c.id == source_id)
        ).first()

    if not row:
        raise HTTPException(404, "Source not found")
    if row[1] != "youtube":
        raise HTTPException(400, "Source is not a YouTube channel")

    from sqlalchemy import delete
    with engine.begin() as conn:
        conn.execute(delete(sources).where(sources.c.id == source_id))

    return {"deleted": source_id}


@router.post("/channels/{source_id}/toggle")
def toggle_youtube_channel(source_id: str, active: bool = True):
    """Enable or disable a YouTube channel."""
    engine = get_db()
    with engine.begin() as conn:
        result = conn.execute(
            update(sources)
            .where(and_(sources.c.id == source_id, sources.c.connector_type == "youtube"))
            .values(active=active, updated_at=_now())
        )
    if result.rowcount == 0:
        raise HTTPException(404, "YouTube source not found")
    return {"source_id": source_id, "active": active}


@router.post("/poll")
def poll_youtube_channels(background_tasks: BackgroundTasks):
    """Poll all active YouTube channels for new videos (background)."""
    engine = get_db()
    with engine.connect() as conn:
        rows = conn.execute(
            select(sources)
            .where(and_(
                sources.c.connector_type == "youtube",
                sources.c.active == True,
            ))
        ).mappings().all()

    if not rows:
        return {"status": "no_channels", "channels": 0}

    def _poll():
        from services.ingestion import poll_single_source
        results = []
        for row in rows:
            try:
                result = poll_single_source(dict(row))
                results.append(result)
            except Exception as e:
                logger.error("Poll error for %s: %s", row['name'], e)
        total_new = sum(r.get("new_articles", 0) for r in results)
        logger.info("Poll complete: %d channels, %d new videos", len(results), total_new)

    background_tasks.add_task(_poll)
    return {"status": "polling_started", "channels": len(rows)}


@router.post("/backfill")
def backfill_youtube_catalogs(
    background_tasks: BackgroundTasks,
    source_id: Optional[str] = Query(None, description="Backfill a specific channel (omit for all)"),
    limit: int = Query(0, description="Max videos per channel (0 = unlimited)"),
):
    """Fetch full video catalog for YouTube channels using scrapetube.

    RSS feeds only return ~15 most recent videos. This fetches the entire
    channel history and creates article entries. Transcripts are NOT extracted
    here — run /youtube/enrich afterwards for that.
    """
    engine = get_db()

    if source_id:
        with engine.connect() as conn:
            row = conn.execute(
                select(sources)
                .where(and_(sources.c.id == source_id, sources.c.connector_type == "youtube"))
            ).mappings().first()
        if not row:
            raise HTTPException(404, "YouTube source not found")
        channels = [dict(row)]
    else:
        with engine.connect() as conn:
            rows = conn.execute(
                select(sources)
                .where(and_(sources.c.connector_type == "youtube", sources.c.active == True))
            ).mappings().all()
        channels = [dict(r) for r in rows]

    if not channels:
        return {"status": "no_channels", "channels": 0}

    def _run():
        from services.connectors.youtube import backfill_channel_catalog
        results = []
        for ch in channels:
            try:
                result = backfill_channel_catalog(ch, limit=limit)
                results.append(result)
                logger.info("Backfill %s: +%d new, %d total fetched",
                            ch['name'], result.get('new', 0),
                            result.get('fetched', 0))
            except Exception as e:
                logger.error("Backfill error for %s: %s", ch['name'], e)
                results.append({"channel": ch["name"], "error": str(e)})
        total_new = sum(r.get("new", 0) for r in results)
        logger.info("Backfill complete: %d channels, %d new videos", len(results), total_new)

    background_tasks.add_task(_run)
    return {
        "status": "backfill_started",
        "channels": len(channels),
        "limit_per_channel": limit if limit > 0 else "unlimited",
        "message": "Fetching full video catalogs. Check /youtube/stats for progress. "
                   "Run /youtube/enrich after backfill completes to extract transcripts.",
    }


@router.post("/enrich")
def enrich_transcripts(
    background_tasks: BackgroundTasks,
    limit: int = Query(50, le=500, description="Max articles to enrich per run"),
    force: bool = Query(False, description="Re-enrich all, replacing old summaries with real transcripts"),
):
    """Extract verbatim transcripts for YouTube articles missing them.

    Pulls captions directly from YouTube (no LLM, no quota).
    Use force=true to replace old Gemini summaries with real transcripts.
    """
    from services.connectors.youtube import enrich_unenriched_youtube_articles

    def _run():
        result = enrich_unenriched_youtube_articles(limit=limit, force=force)
        logger.info("Enrichment: %s", result)

    background_tasks.add_task(_run)
    return {
        "status": "enrichment_started",
        "limit": limit,
        "force": force,
        "message": "Check /youtube/stats for progress.",
    }


@router.post("/enrich/{article_id}")
def enrich_single_article(article_id: str):
    """Manually trigger Gemini transcript extraction for a specific article."""
    engine = get_db()
    with engine.connect() as conn:
        row = conn.execute(
            select(articles.c.id, articles.c.url, articles.c.headline, articles.c.body)
            .where(articles.c.id == article_id)
        ).mappings().first()

    if not row:
        raise HTTPException(404, "Article not found")

    row = dict(row)
    url = row.get("url", "")
    if "youtube.com" not in url and "youtu.be" not in url:
        raise HTTPException(400, "Article is not a YouTube video")

    if row.get("body") and ("[TRANSCRIPT]" in (row["body"] or "") or "[GEMINI TRANSCRIPT ANALYSIS]" in (row["body"] or "")):
        return {"status": "already_enriched", "article_id": article_id}

    from services.connectors.youtube import enrich_article_transcript
    result = enrich_article_transcript(article_id, url, row.get("headline", ""))

    if result:
        return {
            "status": "enriched",
            "article_id": article_id,
            "transcript_length": len(result),
        }
    else:
        return {
            "status": "failed",
            "article_id": article_id,
            "message": "Gemini transcript extraction failed. Check logs.",
        }


@router.get("/stats")
def youtube_stats():
    """YouTube monitoring statistics."""
    engine = get_db()

    with engine.connect() as conn:
        # Count YouTube sources
        yt_sources = conn.execute(
            select(func.count()).select_from(sources)
            .where(sources.c.connector_type == "youtube")
        ).scalar()

        active_sources = conn.execute(
            select(func.count()).select_from(sources)
            .where(and_(
                sources.c.connector_type == "youtube",
                sources.c.active == True,
            ))
        ).scalar()

        # Get YouTube source IDs
        yt_ids = [
            r[0] for r in conn.execute(
                select(sources.c.id).where(sources.c.connector_type == "youtube")
            ).fetchall()
        ]

    if not yt_ids:
        return {
            "total_channels": 0,
            "active_channels": 0,
            "total_videos": 0,
            "with_transcripts": 0,
            "without_transcripts": 0,
        }

    with engine.connect() as conn:
        # Count total YouTube articles
        total_videos = conn.execute(
            select(func.count()).select_from(articles)
            .where(articles.c.source_id.in_(yt_ids))
        ).scalar()

        # Count articles with transcript (check both old and new markers)
        with_transcripts = conn.execute(
            select(func.count()).select_from(articles)
            .where(and_(
                articles.c.source_id.in_(yt_ids),
                articles.c.body.like("%[TRANSCRIPT]%"),
            ))
        ).scalar()
        # Also count legacy marker
        with_transcripts += conn.execute(
            select(func.count()).select_from(articles)
            .where(and_(
                articles.c.source_id.in_(yt_ids),
                articles.c.body.like("%[GEMINI TRANSCRIPT ANALYSIS]%"),
                ~articles.c.body.like("%[TRANSCRIPT]%"),
            ))
        ).scalar()

    return {
        "total_channels": yt_sources,
        "active_channels": active_sources,
        "total_videos": total_videos,
        "with_transcripts": with_transcripts,
        "without_transcripts": total_videos - with_transcripts,
    }


@router.get("/articles")
def list_youtube_articles(
    limit: int = Query(50, le=200),
    offset: int = 0,
    enriched_only: bool = False,
):
    """List YouTube articles with optional transcript filter."""
    engine = get_db()

    with engine.connect() as conn:
        yt_ids = [
            r[0] for r in conn.execute(
                select(sources.c.id).where(sources.c.connector_type == "youtube")
            ).fetchall()
        ]

    if not yt_ids:
        return {"total": 0, "articles": []}

    q = (
        select(
            articles.c.id,
            articles.c.headline,
            articles.c.url,
            articles.c.author,
            articles.c.published_at,
            articles.c.ingested_at,
            articles.c.source_id,
            articles.c.body,
        )
        .where(articles.c.source_id.in_(yt_ids))
        .order_by(articles.c.ingested_at.desc())
    )

    if enriched_only:
        from sqlalchemy import or_
        q = q.where(or_(
            articles.c.body.like("%[TRANSCRIPT]%"),
            articles.c.body.like("%[GEMINI TRANSCRIPT ANALYSIS]%"),
        ))

    q = q.limit(limit).offset(offset)

    with engine.connect() as conn:
        rows = conn.execute(q).mappings().all()

    results = []
    for r in rows:
        r = dict(r)
        body = r.pop("body", "") or ""
        has_transcript = "[TRANSCRIPT]" in body or "[GEMINI TRANSCRIPT ANALYSIS]" in body
        r["body_preview"] = body[:300] + "..." if len(body) > 300 else body
        r["has_transcript"] = has_transcript
        if "[TRANSCRIPT]" in body:
            r["transcript_length"] = len(body.split("[TRANSCRIPT]")[1])
        elif "[GEMINI TRANSCRIPT ANALYSIS]" in body:
            r["transcript_length"] = len(body.split("[GEMINI TRANSCRIPT ANALYSIS]")[1])
        else:
            r["transcript_length"] = 0
        results.append(r)

    return {"total": len(results), "articles": results}
