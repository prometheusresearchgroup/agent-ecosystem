"""
CIA Intel — YouTube channel connector with direct transcript extraction.

Polls YouTube channel RSS feeds for new videos, then pulls verbatim
transcripts directly from YouTube's caption system (no LLM involved).

Uses youtube-transcript-api for zero-cost, zero-bias transcript extraction.
No API key needed, no quota limits, returns YouTube's own captions verbatim.

Source category: "video"
Connector type: "youtube"
Poll interval: 120min (default), configurable per source
"""
import hashlib
import json
import logging
from datetime import datetime, timezone
from time import mktime
from typing import Optional

import feedparser

from services.retry import retry_on_network_error

logger = logging.getLogger("cia.youtube")

# YouTube RSS template
YT_RSS_TEMPLATE = "https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"

# Proxy config cache
_proxy_config_cache = {"config": None, "loaded": False}


def _get_proxy_config():
    """Load Webshare proxy config from environment (cached).

    Looks for WEBSHARE_PROXY_USER and WEBSHARE_PROXY_PASS in env or .env file.
    Returns a WebshareProxyConfig if credentials exist, None otherwise.
    """
    if _proxy_config_cache["loaded"]:
        return _proxy_config_cache["config"]

    import os
    _PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"

    user = os.environ.get("WEBSHARE_PROXY_USER", "")
    pw = os.environ.get("WEBSHARE_PROXY_PASS", "")

    if not user or not pw:
        env_path = os.path.join(_PT_ROOT, ".env")
        if os.path.exists(env_path):
            try:
                with open(env_path) as f:
                    for line in f:
                        line = line.strip()
                        if line.startswith("WEBSHARE_PROXY_USER="):
                            user = line.split("=", 1)[1].strip().strip('"').strip("'")
                        elif line.startswith("WEBSHARE_PROXY_PASS="):
                            pw = line.split("=", 1)[1].strip().strip('"').strip("'")
            except Exception as e:
                logger.warning("Failed to read .env for Webshare proxy: %s", e)

    config = None
    if user and pw:
        from youtube_transcript_api.proxies import WebshareProxyConfig
        config = WebshareProxyConfig(proxy_username=user, proxy_password=pw)
        logger.info("Webshare residential proxy configured for YouTube transcripts")
    else:
        logger.warning("WEBSHARE_PROXY_USER/PASS not set — YouTube transcript "
                        "extraction will likely fail from cloud IPs")

    _proxy_config_cache["config"] = config
    _proxy_config_cache["loaded"] = True
    return config


def _parse_date(entry) -> Optional[datetime]:
    """Extract published date from feedparser entry."""
    for attr in ("published_parsed", "updated_parsed"):
        parsed = getattr(entry, attr, None)
        if parsed:
            try:
                return datetime.fromtimestamp(mktime(parsed), tz=timezone.utc)
            except (ValueError, OverflowError):
                pass
    return None


def _content_hash(headline: str, body: str) -> str:
    """SHA-256 of headline+body for dedup."""
    raw = f"{headline.strip().lower()}|{(body or '').strip().lower()}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def _extract_video_id(url: str) -> str:
    """Extract YouTube video ID from a URL."""
    if "watch?v=" in url:
        return url.split("watch?v=")[1].split("&")[0]
    if "youtu.be/" in url:
        return url.split("youtu.be/")[1].split("?")[0]
    if "/shorts/" in url:
        return url.split("/shorts/")[1].split("?")[0]
    return ""


def _is_short(url: str) -> bool:
    """Check if a YouTube URL is a Short."""
    return "/shorts/" in url


_ytt_api_cache = {"api": None}
_ytt_api_created_at: float = 0.0
_YTT_API_MAX_AGE = 3600  # Recreate hourly to flush internal caches


def _get_ytt_api():
    """Get or create a cached YouTubeTranscriptApi instance with proxy.

    Recreates the instance hourly to flush internal caches and prevent
    memory growth from accumulated session data.
    """
    import time as _time
    global _ytt_api_created_at

    now = _time.time()
    if _ytt_api_cache["api"] is not None and (now - _ytt_api_created_at) >= _YTT_API_MAX_AGE:
        # Expired — delete old instance before creating new one
        del _ytt_api_cache["api"]
        _ytt_api_cache["api"] = None

    if _ytt_api_cache["api"] is None:
        from youtube_transcript_api import YouTubeTranscriptApi
        proxy = _get_proxy_config()
        _ytt_api_cache["api"] = (
            YouTubeTranscriptApi(proxy_config=proxy) if proxy
            else YouTubeTranscriptApi()
        )
        _ytt_api_created_at = now

    return _ytt_api_cache["api"]


def extract_transcript(video_url: str, title: str = "") -> str:
    """Extract verbatim transcript from YouTube captions.

    Pulls captions directly from YouTube via residential proxy — no LLM,
    no interpretation. Returns the raw spoken words or empty string.
    Skips YouTube Shorts (< 60s, not worth transcribing).

    Prefers manual captions over auto-generated when available.
    """
    if _is_short(video_url):
        logger.debug("Skipping Short: %s", title[:50] if title else video_url)
        return ""

    video_id = _extract_video_id(video_url)
    if not video_id:
        logger.warning("Could not extract video ID from: %s", video_url)
        return ""

    ytt_api = _get_ytt_api()

    try:
        # Try English captions first (manual preferred over auto)
        transcript = ytt_api.fetch(video_id, languages=["en"])
        text = " ".join(seg.text for seg in transcript)
        logger.info("Transcript extracted for: %s (%d chars, video_id=%s)",
                     title[:50] if title else video_url, len(text), video_id)
        return text

    except Exception as e:
        logger.debug("English transcript not available for %s: %s", video_id, e)

    try:
        # Fall back to any available language
        transcript = ytt_api.fetch(video_id)
        text = " ".join(seg.text for seg in transcript)
        logger.info("Transcript extracted (non-en) for: %s (%d chars, video_id=%s)",
                     title[:50] if title else video_url, len(text), video_id)
        return text

    except Exception as e:
        logger.warning("No transcript available for %s (%s): %s",
                        title[:50] if title else video_id, video_id, e)
        return ""


@retry_on_network_error()
def poll(source: dict) -> list[dict]:
    """Poll a YouTube channel RSS feed.

    Args:
        source: source row from DB (must have 'url', 'id', 'name', optionally 'config_json')

    Returns:
        list of dicts with keys: headline, body, url, author,
        published_at, content_hash, source_id
    """
    url = source["url"]
    source_id = source["id"]
    config = {}
    if source.get("config_json"):
        try:
            config = json.loads(source["config_json"])
        except (json.JSONDecodeError, TypeError):
            pass

    # If the URL is a channel page URL, convert to RSS
    if "/channel/" in url and "/feeds/" not in url:
        channel_id = url.rstrip("/").split("/")[-1]
        url = YT_RSS_TEMPLATE.format(channel_id=channel_id)

    extract_transcripts = config.get("extract_transcripts", True)

    from services.retry import RETRYABLE_EXCEPTIONS
    try:
        feed = feedparser.parse(url)
    except RETRYABLE_EXCEPTIONS:
        raise  # Let retry decorator handle network errors
    except Exception as e:
        return [{"error": str(e)}]

    if feed.bozo and not feed.entries:
        return [{"error": f"Feed parse error: {feed.bozo_exception}"}]

    results = []
    for entry in feed.entries:
        title = getattr(entry, "title", "") or ""
        if not title:
            continue

        # YouTube RSS provides media:description or summary
        description = ""
        if hasattr(entry, "media_group") and entry.media_group:
            for mg in entry.media_group:
                if hasattr(mg, "media_description"):
                    desc_content = mg.media_description
                    if isinstance(desc_content, list) and desc_content:
                        description = desc_content[0].get("content", "")
                    elif isinstance(desc_content, str):
                        description = desc_content
                    break
        if not description:
            description = getattr(entry, "summary", "") or ""

        link = getattr(entry, "link", "") or ""
        author = getattr(entry, "author", "") or feed.feed.get("title", "")
        published = _parse_date(entry)

        body = description.strip()

        if extract_transcripts and link:
            transcript = extract_transcript(link, title)
            if transcript:
                body = f"[VIDEO DESCRIPTION]\n{body}\n\n[TRANSCRIPT]\n{transcript}"

        results.append({
            "source_id": source_id,
            "headline": title.strip(),
            "body": body,
            "url": link.strip(),
            "author": author.strip(),
            "published_at": published,
            "content_hash": _content_hash(title, description),
        })

    return results


def enrich_article_transcript(article_id: str, video_url: str,
                              title: str = "",
                              force: bool = False) -> Optional[str]:
    """Enrich an existing article with verbatim YouTube transcript.

    Pulls captions directly from YouTube — no LLM involved.

    Args:
        force: If True, replace existing transcript/analysis with fresh pull.

    Returns the transcript text if successful, None otherwise.
    """
    transcript = extract_transcript(video_url, title)
    if not transcript:
        return None

    from db.session import get_db
    from db.schema import articles
    from sqlalchemy import select, update

    engine = get_db()
    with engine.connect() as conn:
        row = conn.execute(
            select(articles.c.body).where(articles.c.id == article_id)
        ).first()

    if not row:
        return None

    current_body = row[0] or ""

    has_old = "[GEMINI TRANSCRIPT ANALYSIS]" in current_body
    has_new = "[TRANSCRIPT]" in current_body

    if has_new or has_old:
        if not force:
            return None  # Already has transcript
        # Strip old content and replace
        if has_new:
            current_body = current_body.split("[TRANSCRIPT]")[0].rstrip()
        elif has_old:
            current_body = current_body.split("[GEMINI TRANSCRIPT ANALYSIS]")[0].rstrip()

    new_body = f"{current_body}\n\n[TRANSCRIPT]\n{transcript}"

    with engine.begin() as conn:
        conn.execute(
            update(articles).where(articles.c.id == article_id)
            .values(body=new_body[:500000])  # Large cap for full transcripts
        )

    logger.info("Transcript enriched for %s (%d chars)",
                article_id[:8], len(transcript))
    return transcript


def backfill_channel_catalog(source: dict, limit: int = 0) -> dict:
    """Fetch ALL videos from a YouTube channel's history using scrapetube.

    RSS feeds only return ~15 most recent videos. This uses YouTube's browse API
    to get the complete back-catalog, creates article entries for videos not
    already in the DB, and leaves transcript extraction to the enrichment pipeline.

    Args:
        source: source row from DB (needs 'id', 'name', 'url', 'config_json')
        limit: max videos to fetch (0 = unlimited)

    Returns stats dict with counts.
    """
    import uuid as uuid_mod
    from db.session import get_db
    from db.schema import articles, sources
    from sqlalchemy import select, update

    engine = get_db()
    source_id = source["id"]
    source_name = source.get("name", "unknown")

    # Extract channel_id from URL or config
    config = {}
    if source.get("config_json"):
        try:
            config = json.loads(source["config_json"])
        except (json.JSONDecodeError, TypeError):
            pass

    channel_id = config.get("channel_id", "")
    if not channel_id:
        url = source.get("url", "")
        if "channel_id=" in url:
            channel_id = url.split("channel_id=")[1].split("&")[0]

    if not channel_id:
        return {"error": f"No channel_id found for source {source_name}"}

    stats = {"channel": source_name, "channel_id": channel_id,
             "fetched": 0, "new": 0, "skipped_existing": 0, "skipped_shorts": 0}

    # Get existing video URLs for this source to skip duplicates
    with engine.connect() as conn:
        existing_urls = {
            r[0] for r in conn.execute(
                select(articles.c.url).where(articles.c.source_id == source_id)
            ).fetchall()
            if r[0]
        }

    logger.info("Backfilling %s (%s): %d existing videos in DB",
                source_name, channel_id, len(existing_urls))

    try:
        import scrapetube
    except ImportError:
        return {"error": "scrapetube not installed — pip install scrapetube"}

    try:
        videos = scrapetube.get_channel(
            channel_id,
            content_type="videos",
            limit=limit if limit > 0 else None,
        )
    except Exception as e:
        return {"error": f"scrapetube failed: {e}"}

    batch = []
    now = datetime.now(timezone.utc)

    for video in videos:
        stats["fetched"] += 1
        vid_id = video.get("videoId", "")
        if not vid_id:
            continue

        video_url = f"https://www.youtube.com/watch?v={vid_id}"

        # Skip if already in DB
        if video_url in existing_urls:
            stats["skipped_existing"] += 1
            continue

        # Extract title
        title_runs = video.get("title", {}).get("runs", [{}])
        title = title_runs[0].get("text", "") if title_runs else ""
        if not title:
            title = f"Video {vid_id}"

        # Extract description snippet
        desc_runs = video.get("descriptionSnippet", {}).get("runs", [])
        description = " ".join(r.get("text", "") for r in desc_runs) if desc_runs else ""

        # Check if it's a Short by duration
        length_text = video.get("lengthText", {}).get("simpleText", "")
        if length_text:
            # Shorts are typically under 1 minute
            parts = length_text.split(":")
            if len(parts) == 1:
                # Just seconds, definitely a short
                stats["skipped_shorts"] += 1
                continue
            if len(parts) == 2:
                try:
                    minutes = int(parts[0])
                    if minutes == 0:
                        stats["skipped_shorts"] += 1
                        continue
                except ValueError:
                    pass

        body = f"[VIDEO DESCRIPTION]\n{description}" if description else ""

        batch.append({
            "id": str(uuid_mod.uuid4()),
            "source_id": source_id,
            "headline": title.strip(),
            "body": body,
            "url": video_url,
            "author": source_name,
            "published_at": None,  # scrapetube gives relative time only
            "ingested_at": now,
            "content_hash": _content_hash(title, description),
            "dismissed": False,
        })
        existing_urls.add(video_url)  # Prevent duplicates within batch

        # Insert in batches of 100
        if len(batch) >= 100:
            with engine.begin() as conn:
                conn.execute(articles.insert(), batch)
            stats["new"] += len(batch)
            logger.info("Backfill %s: inserted %d (total %d fetched)",
                        source_name, stats["new"], stats["fetched"])
            batch = []

    # Insert remaining
    if batch:
        with engine.begin() as conn:
            conn.execute(articles.insert(), batch)
        stats["new"] += len(batch)

    # Update source article_count
    with engine.begin() as conn:
        current = conn.execute(
            select(sources.c.article_count).where(sources.c.id == source_id)
        ).scalar() or 0
        conn.execute(update(sources).where(sources.c.id == source_id).values(
            article_count=current + stats["new"],
            updated_at=now,
        ))

    logger.info("Backfill complete for %s: %d fetched, %d new, %d existing, %d shorts skipped",
                source_name, stats["fetched"], stats["new"],
                stats["skipped_existing"], stats["skipped_shorts"])

    return stats


def enrich_unenriched_youtube_articles(limit: int = 50,
                                       force: bool = False) -> dict:
    """Find YouTube articles without transcripts and enrich them.

    Uses youtube-transcript-api (no LLM, no quota, fast).

    Args:
        force: If True, re-enrich ALL articles (replace old Gemini summaries).

    Returns stats dict.
    """
    from db.session import get_db
    from db.schema import articles, sources
    from sqlalchemy import select, and_

    engine = get_db()
    stats = {"checked": 0, "enriched": 0, "failed": 0, "skipped": 0}

    # Find YouTube sources
    with engine.connect() as conn:
        yt_source_ids = [
            r[0] for r in conn.execute(
                select(sources.c.id).where(sources.c.connector_type == "youtube")
            ).fetchall()
        ]

    if not yt_source_ids:
        return stats

    # Find articles from YouTube sources
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                articles.c.id,
                articles.c.headline,
                articles.c.url,
                articles.c.body,
            ).where(and_(
                articles.c.source_id.in_(yt_source_ids),
                articles.c.dismissed == False,
                articles.c.url.isnot(None),
            ))
            .order_by(articles.c.ingested_at.desc())
            .limit(limit * 3 if force else limit * 2)
        ).mappings().all()

    for row in rows:
        if stats["enriched"] >= limit:
            break

        row = dict(row)
        stats["checked"] += 1

        # Skip if already has transcript (unless force mode)
        body = row.get("body") or ""
        if not force and ("[TRANSCRIPT]" in body or "[GEMINI TRANSCRIPT ANALYSIS]" in body):
            stats["skipped"] += 1
            continue

        # Skip if no valid YouTube URL or is a Short
        url = row.get("url", "")
        if "youtube.com" not in url and "youtu.be" not in url:
            stats["skipped"] += 1
            continue
        if _is_short(url):
            stats["skipped"] += 1
            continue

        result = enrich_article_transcript(
            row["id"], url, row.get("headline", ""), force=force
        )

        # Brief pause between requests to avoid YouTube rate limiting
        import time
        time.sleep(2)

        if result:
            stats["enriched"] += 1
        else:
            stats["failed"] += 1

    return stats
