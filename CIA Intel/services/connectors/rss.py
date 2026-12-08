"""CIA Intel — RSS/Atom feed connector using feedparser."""
import hashlib
import logging
from datetime import datetime, timezone
from typing import Optional
from time import mktime

import feedparser

from services.retry import retry_on_network_error

logger = logging.getLogger("cia.ingestion")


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


def _extract_body(entry) -> str:
    """Get best available body text from entry."""
    # Try content first (often has full HTML)
    if hasattr(entry, "content") and entry.content:
        return entry.content[0].get("value", "")
    # Fall back to summary
    return getattr(entry, "summary", "") or ""


@retry_on_network_error()
def poll(source: dict) -> list[dict]:
    """
    Poll an RSS/Atom feed and return raw article dicts.

    Args:
        source: source row from DB (must have 'url', 'id', 'name')

    Returns:
        list of dicts with keys: headline, body, url, author,
        published_at, content_hash, source_id
    """
    url = source["url"]
    source_id = source["id"]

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
        headline = getattr(entry, "title", "") or ""
        if not headline:
            continue

        body = _extract_body(entry)
        link = getattr(entry, "link", "") or ""
        author = getattr(entry, "author", "") or ""
        published = _parse_date(entry)

        results.append({
            "source_id": source_id,
            "headline": headline.strip(),
            "body": body.strip(),
            "url": link.strip(),
            "author": author.strip(),
            "published_at": published,
            "content_hash": _content_hash(headline, body),
        })

    return results
