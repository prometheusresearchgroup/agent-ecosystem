"""
CIA Intel — X/Twitter search connector via Grok x_search (AI Router).

Uses the AI Router's x_search task_type to query X via Grok.
Cached with 6h TTL to avoid excessive API costs.
"""
import json
import hashlib
import sys
import os
import time
from datetime import datetime, timezone

from services.retry import retry_on_network_error

_PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
if _PT_ROOT not in sys.path:
    sys.path.insert(0, _PT_ROOT)

# In-memory cache: {query_str: (timestamp, content)}
_cache: dict[str, tuple[float, str]] = {}
_CACHE_TTL = 6 * 3600  # 6 hours — matches poll_interval_min
_MAX_CACHE_SIZE = 50


def _evict_cache():
    """Remove oldest entries if cache exceeds _MAX_CACHE_SIZE."""
    while len(_cache) > _MAX_CACHE_SIZE:
        oldest_key = min(_cache, key=lambda k: _cache[k][0])
        del _cache[oldest_key]


def _content_hash(headline: str, body: str) -> str:
    raw = f"{headline.strip().lower()}|{(body or '').strip().lower()}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def _get_cached(query: str) -> str | None:
    entry = _cache.get(query)
    if entry is None:
        return None
    if (time.time() - entry[0]) >= _CACHE_TTL:
        del _cache[query]  # Expired — remove from dict
        return None
    return entry[1]


@retry_on_network_error()
def poll(source: dict) -> list[dict]:
    """
    Poll X via Grok x_search and return article-like dicts.

    Source config_json should contain {"queries": ["query1", "query2"]}.
    """
    source_id = source["id"]
    config = {}
    if source.get("config_json"):
        try:
            config = json.loads(source["config_json"])
        except json.JSONDecodeError:
            pass

    queries = config.get("queries", ["breaking news geopolitics"])
    results = []

    from ai_router import route
    from services.retry import RETRYABLE_EXCEPTIONS

    for query in queries[:3]:  # limit to 3 queries per poll
        # Check cache first
        cached = _get_cached(query)
        if cached is not None:
            content = cached
        else:
            try:
                result = route(
                    task_type="x_search",
                    messages=[{"role": "user", "content": f"Search X/Twitter for the latest posts about: {query}. Return the top 5 most relevant posts with their text content."}],
                    entity="basement_productions",
                    system="You are a social media intelligence analyst. Extract key posts from X/Twitter search results.",
                )
                content = result.get("content", "")
                if content:
                    _cache[query] = (time.time(), content)
                    _evict_cache()
            except RETRYABLE_EXCEPTIONS:
                raise  # Let retry decorator handle network errors
            except Exception as e:
                return [{"error": f"X search failed: {e}"}]

        if not content:
            continue

        results.append({
            "source_id": source_id,
            "headline": f"X Signal: {query}",
            "body": content[:2000],
            "url": f"https://x.com/search?q={query.replace(' ', '+')}",
            "author": "X/Grok Search",
            "published_at": datetime.now(timezone.utc),
            "content_hash": _content_hash(f"x_search:{query}", content[:500]),
        })

    return results
