"""
CIA Intel — Geocoding Enrichment Pipeline

Backfills lat/lon for events with NULL coordinates.
Uses Gemini CLI ($0) to extract location from event summaries,
then resolves to lat/lon coordinates.

Handles:
- Events with existing location_text (geocode directly)
- Events without location_text (extract location from summary first)
- Non-geographic events (science papers, general statements) -> skip
- Rate limiting (0.5s pause between Gemini calls)
- Thread safety for database writes
"""
import json
import logging
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timezone

logger = logging.getLogger("cia.geocoding")
from typing import Optional

from sqlalchemy import select, update, func, and_

from db.session import get_db
from db.schema import events
from services.geo_local import _LOCATIONS as _KNOWN_LOCATIONS, geocode_local


_db_write_lock = threading.Lock()


# Categories that are unlikely to have meaningful geographic locations
_NON_GEO_CATEGORIES = {"cosmology", "physics", "materials_science"}

# Keywords that suggest the event is non-geographic (abstract research, etc.)
_NON_GEO_KEYWORDS = [
    "arXiv:", "arxiv.org", "doi:", "preprint",
    "we propose", "we present", "we show", "we demonstrate",
    "theoretical framework", "numerical simulation",
    "lattice calculation", "cross-section measurement",
]


def _is_likely_non_geographic(summary: str, category: str) -> bool:
    """Check if an event is likely non-geographic (abstract science, etc.)."""
    lower = summary.lower()

    # Science categories with abstract summaries are usually non-geographic
    if category in _NON_GEO_CATEGORIES:
        for kw in _NON_GEO_KEYWORDS:
            if kw.lower() in lower:
                return True

    return False


def _try_known_locations(location_text: str) -> tuple[float, float, str] | None:
    """Fast lookup against the known locations table."""
    key = location_text.strip().lower()
    if key in _KNOWN_LOCATIONS:
        lat, lon = _KNOWN_LOCATIONS[key]
        return (lat, lon, location_text.strip())
    return None


def _call_gemini(prompt: str, timeout: int = 30) -> str | None:
    """Call Gemini CLI and return stdout, or None on failure."""
    if not os.path.exists(GEMINI_CLI):
        return None
    try:
        result = subprocess.run(
            [GEMINI_CLI, "-p", prompt],
            capture_output=True, text=True, timeout=timeout,
            env={**os.environ, "TERM": "dumb"},
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    except (subprocess.TimeoutExpired, Exception):
        pass
    return None


def _extract_json(text: str) -> dict | None:
    """Extract the first JSON object from LLM response text."""
    # Try to find a JSON block (possibly in markdown code fence)
    # First try ```json ... ``` blocks
    fence_match = re.search(r'```(?:json)?\s*(\{[^`]*\})\s*```', text, re.DOTALL)
    if fence_match:
        try:
            return json.loads(fence_match.group(1))
        except json.JSONDecodeError:
            pass

    # Then try bare JSON object
    match = re.search(r'\{[^{}]*\}', text)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            pass

    return None


def geocode_event(
    summary: str,
    location_text: str = None,
    category: str = "",
) -> tuple[float, float, str] | None:
    """
    Geocode a single event.

    Strategy:
    1. If location_text is already set, try known locations then Gemini geocode
    2. If not, ask Gemini to extract the most specific location from the summary
    3. Return (lat, lon, location_name) or None

    Returns None for:
    - Non-geographic events (abstract science papers, general statements)
    - Events where no location can be determined
    - Gemini failures
    """
    # Skip events that are clearly non-geographic
    if _is_likely_non_geographic(summary, category):
        return None

    # ── Path A: location_text already exists ─────────────────────────────
    if location_text and location_text.strip():
        lat, lon, name = geocode_local(location_text)
        if lat is not None:
            return (lat, lon, name)
        return None

    # ── Path B: extract location from summary text ──────────────────────
    # Scan summary for known location names (longest match first)
    summary_lower = summary.lower()
    from services.geo_local import _SORTED_KEYS, _LOCATIONS
    for loc_key in _SORTED_KEYS:
        if len(loc_key) >= 4 and loc_key in summary_lower:
            lat, lon = _LOCATIONS[loc_key]
            return (lat, lon, loc_key.title())

    return None


def geocode_batch(limit: int = 100) -> dict:
    """
    Find events with NULL lat/lon and geocode them in batches.

    Args:
        limit: Maximum number of events to process in this batch.

    Returns:
        Stats dict with geocoded, skipped, failed, total_processed counts.
    """
    engine = get_db()

    # Find events with NULL coordinates
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                events.c.id,
                events.c.summary,
                events.c.location_text,
                events.c.category,
            )
            .where(and_(
                events.c.lat.is_(None),
                events.c.lon.is_(None),
                events.c.dismissed == False,
            ))
            .order_by(events.c.last_updated.desc())
            .limit(limit)
        ).mappings().all()

    if not rows:
        return {
            "total_processed": 0,
            "geocoded": 0,
            "skipped": 0,
            "failed": 0,
            "remaining": 0,
        }

    rows = [dict(r) for r in rows]

    geocoded = 0
    skipped = 0
    failed = 0

    for i, row in enumerate(rows):
        event_id = row["id"]
        summary = row["summary"]
        location_text = row.get("location_text")
        category = row.get("category", "")

        try:
            result = geocode_event(
                summary=summary,
                location_text=location_text,
                category=category,
            )

            if result is None:
                skipped += 1
                continue

            lat, lon, location_name = result

            # Thread-safe database write
            with _db_write_lock:
                with engine.begin() as conn:
                    conn.execute(
                        update(events)
                        .where(events.c.id == event_id)
                        .values(
                            lat=lat,
                            lon=lon,
                            location_text=location_name,
                            last_updated=datetime.now(timezone.utc),
                        )
                    )

            geocoded += 1

        except Exception as e:
            logger.error("Error on event %s: %s", event_id, e, exc_info=True)
            failed += 1

        # Rate limit: 0.5s between Gemini calls
        if i < len(rows) - 1:
            time.sleep(0.5)

    # Count remaining
    with engine.connect() as conn:
        remaining = conn.execute(
            select(func.count())
            .select_from(events)
            .where(and_(
                events.c.lat.is_(None),
                events.c.lon.is_(None),
                events.c.dismissed == False,
            ))
        ).scalar()

    stats = {
        "total_processed": len(rows),
        "geocoded": geocoded,
        "skipped": skipped,
        "failed": failed,
        "remaining": remaining,
    }

    logger.info("Batch complete: %s", stats)
    return stats
