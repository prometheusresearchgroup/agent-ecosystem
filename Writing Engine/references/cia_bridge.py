"""
Writer — CIA Intel Bridge

Pulls investigation results and briefs from CIA Intel (port 8102)
for use as reference material in research writing.

Converts CIA investigations into writer references with full
evidence chains, claim verification status, and source tracking.
"""
import json
import logging
from datetime import datetime, timezone

import requests

logger = logging.getLogger(__name__)

CIA_INTEL_URL = "http://localhost:8102"
REQUEST_TIMEOUT = 15


def _cia_get(endpoint, params=None):
    """GET from CIA Intel API with error handling."""
    try:
        resp = requests.get(
            f"{CIA_INTEL_URL}{endpoint}",
            params=params or {},
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        return resp.json()
    except requests.RequestException as e:
        logger.warning("CIA Intel request failed (%s): %s", endpoint, e)
        return None


def check_cia_health():
    """Check if CIA Intel is reachable."""
    data = _cia_get("/health")
    return data is not None and data.get("status") == "ok"


def pull_investigations(status=None, limit=50):
    """Pull investigations from CIA Intel.

    Args:
        status: Filter by status (open, verified, refuted, etc.)
        limit: Max investigations to pull

    Returns list of investigation dicts.
    """
    params = {"limit": limit}
    if status:
        params["status"] = status
    data = _cia_get("/investigations", params)
    if not data:
        return []
    return data.get("investigations", [])


def pull_investigation_detail(investigation_id):
    """Pull full investigation with evidence."""
    data = _cia_get(f"/investigations/{investigation_id}")
    return data


def pull_verified_investigations(limit=100):
    """Pull only verified investigations (trifecta-confirmed claims)."""
    return pull_investigations(status="verified", limit=limit)


def pull_latest_brief():
    """Pull the most recent compiled intelligence brief."""
    data = _cia_get("/briefs", {"limit": 1})
    if not data or not data.get("briefs"):
        return None
    brief = data["briefs"][0]
    brief_id = brief.get("id")
    if brief_id:
        detail = _cia_get(f"/briefs/{brief_id}")
        return detail or brief
    return brief


def pull_events(category=None, limit=50):
    """Pull clustered events from CIA Intel."""
    params = {"limit": limit}
    if category:
        params["category"] = category
    data = _cia_get("/events", params)
    if not data:
        return []
    return data.get("events", [])


def pull_correlations(limit=50):
    """Pull confirmed correlations between events."""
    data = _cia_get("/correlations", {"limit": limit})
    if not data:
        return []
    return data.get("correlations", [])


def investigation_to_reference(investigation, db_path=None, project_id=None):
    """Convert a CIA investigation into a writer reference.

    If db_path and project_id are provided, stores in the reference DB.
    Returns a reference dict suitable for the writer system.
    """
    claim = investigation.get("claim_text", "")
    claim_type = investigation.get("claim_type", "unknown")
    status = investigation.get("status", "unknown")
    evidence = investigation.get("evidence", [])
    source_article = investigation.get("source_article", {}) or {}

    # Build content from investigation evidence
    content_parts = [
        f"CLAIM: {claim}",
        f"Type: {claim_type} | Status: {status}",
        f"Source: {source_article.get('headline', 'Unknown')}",
        f"URL: {source_article.get('url', 'N/A')}",
        "",
        "EVIDENCE:",
    ]
    for i, ev in enumerate(evidence, 1):
        content_parts.append(
            f"  [{i}] ({ev.get('evidence_type', '?')}) "
            f"{'SUPPORTS' if ev.get('supports_claim') else 'REFUTES' if ev.get('supports_claim') is False else 'NEUTRAL'} "
            f"(confidence: {ev.get('confidence', 0):.2f})"
        )
        content_parts.append(f"      Source: {ev.get('source_description', 'unknown')}")
        content_parts.append(f"      {(ev.get('content', '') or '')[:500]}")
        content_parts.append("")

    # Resolution
    resolution = investigation.get("resolution_summary")
    if resolution:
        content_parts.append(f"RESOLUTION: {resolution}")

    content = "\n".join(content_parts)

    # Map verification count to reliability
    verification_count = investigation.get("verification_count", 0)
    reliability = min(95.0, 30.0 + (verification_count * 20.0))
    if status == "verified":
        reliability = max(reliability, 80.0)
    elif status == "refuted":
        reliability = max(reliability, 70.0)  # Still useful as counter-evidence
    elif status == "inconclusive":
        reliability = min(reliability, 50.0)

    ref = {
        "title": f"CIA Investigation: {claim[:100]}",
        "authors": "CIA Intel Investigation Engine",
        "source_url": source_article.get("url", ""),
        "source_type": "cia_investigation",
        "content": content,
        "reliability_score": reliability,
        "metadata": {
            "investigation_id": investigation.get("id"),
            "claim_type": claim_type,
            "status": status,
            "verification_count": verification_count,
            "evidence_count": len(evidence),
            "created_at": investigation.get("created_at"),
            "resolved_at": investigation.get("resolved_at"),
        },
    }

    if db_path and project_id:
        from core.reference_manager import add_reference
        ref_id = add_reference(
            db_path, project_id,
            title=ref["title"],
            content=ref["content"],
            source_type="cia_investigation",
            authors=ref["authors"],
            source_url=ref["source_url"],
            metadata=ref["metadata"],
        )
        ref["reference_id"] = ref_id
        logger.info("CIA investigation %s stored as reference %s",
                     investigation.get("id", "?")[:8], ref_id)

    return ref


def brief_to_reference(brief, db_path=None, project_id=None):
    """Convert a CIA brief into a writer reference."""
    brief_json = brief.get("brief_json")
    if isinstance(brief_json, str):
        try:
            brief_data = json.loads(brief_json)
        except (json.JSONDecodeError, TypeError):
            brief_data = {}
    else:
        brief_data = brief_json or {}

    content = json.dumps(brief_data, indent=2) if brief_data else "Brief content unavailable"
    title = f"CIA Intel Brief: {brief.get('week_start', 'unknown')} to {brief.get('week_end', 'unknown')}"

    ref = {
        "title": title,
        "authors": "CIA Intel Brief Compiler",
        "source_url": "",
        "source_type": "cia_brief",
        "content": content[:200000],
        "reliability_score": 75.0,
        "metadata": {
            "brief_id": brief.get("id"),
            "status": brief.get("status"),
            "total_events": brief.get("total_events"),
            "total_correlations": brief.get("total_correlations"),
            "compiled_at": brief.get("compiled_at"),
        },
    }

    if db_path and project_id:
        from core.reference_manager import add_reference
        ref_id = add_reference(
            db_path, project_id,
            title=ref["title"],
            content=ref["content"],
            source_type="cia_brief",
            authors=ref["authors"],
            metadata=ref["metadata"],
        )
        ref["reference_id"] = ref_id
        logger.info("CIA brief %s stored as reference %s",
                     brief.get("id", "?")[:8], ref_id)

    return ref


def import_cia_for_project(db_path, project_id, include_verified=True,
                           include_brief=True, include_events=False,
                           event_category=None):
    """Bulk import CIA Intel data as references for a writing project.

    Args:
        include_verified: Import verified investigations
        include_brief: Import latest brief
        include_events: Import clustered events
        event_category: Filter events by category

    Returns stats dict.
    """
    stats = {
        "cia_available": False,
        "investigations_imported": 0,
        "briefs_imported": 0,
        "events_imported": 0,
    }

    if not check_cia_health():
        logger.warning("CIA Intel not available at %s", CIA_INTEL_URL)
        return stats
    stats["cia_available"] = True

    if include_verified:
        investigations = pull_verified_investigations(limit=100)
        for inv in investigations:
            detail = pull_investigation_detail(inv.get("id"))
            if detail:
                investigation_to_reference(detail, db_path, project_id)
                stats["investigations_imported"] += 1

    if include_brief:
        brief = pull_latest_brief()
        if brief:
            brief_to_reference(brief, db_path, project_id)
            stats["briefs_imported"] += 1

    if include_events:
        events = pull_events(category=event_category, limit=50)
        for ev in events:
            from core.reference_manager import add_reference
            add_reference(
                db_path, project_id,
                title=f"Event: {(ev.get('summary', '') or '')[:150]}",
                content=json.dumps(ev, indent=2, default=str),
                source_type="cia_event",
                authors="CIA Intel Event Clustering",
                metadata={
                    "event_id": ev.get("id"),
                    "category": ev.get("category"),
                    "article_count": ev.get("article_count"),
                    "source_count": ev.get("source_count"),
                },
            )
            stats["events_imported"] += 1

    logger.info("CIA import complete: %s", stats)
    return stats
