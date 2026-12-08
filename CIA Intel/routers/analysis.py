"""CIA Intel — Analysis trigger endpoints (NLP, filtering, dedup, clustering, provenance)."""
import logging
import threading
import json
from datetime import datetime, timezone

logger = logging.getLogger("cia.analysis")

from fastapi import APIRouter, Query
from sqlalchemy import select, update, func, and_, desc

from db.session import get_db
from db.schema import articles, sources, provenance

router = APIRouter(prefix="/analyze")


def _now():
    return datetime.now(timezone.utc)


@router.post("/filter")
def run_filter():
    """Run filtering rules on all unprocessed articles."""
    from services.filtering import run_filtering_pass
    result = run_filtering_pass()
    return result


@router.post("/nlp")
def run_nlp(limit: int = Query(100, le=1000)):
    """Run NLP (entity extraction + keywords) on articles missing entities."""
    from services.nlp_local import extract_entities_and_keywords  # local, zero API cost
    from services.geo import geocode

    engine = get_db()

    # Get articles without entities that aren't dismissed
    with engine.connect() as conn:
        rows = conn.execute(
            select(articles.c.id, articles.c.headline, articles.c.body)
            .where(and_(
                articles.c.entities_json.is_(None),
                articles.c.dismissed == False,
            ))
            .limit(limit)
        ).mappings().all()

    processed = 0
    for row in rows:
        row = dict(row)
        result = extract_entities_and_keywords(
            row["headline"], row.get("body") or ""
        )

        # Geocode the location
        lat, lon = geocode(result.get("location"))

        with engine.begin() as conn:
            conn.execute(update(articles).where(articles.c.id == row["id"]).values(
                entities_json=json.dumps(result.get("entities", [])),
                keywords_json=json.dumps(result.get("keywords", [])),
                summary=result.get("summary"),
                location_text=result.get("location"),
                lat=lat,
                lon=lon,
            ))
        processed += 1

    return {"processed": processed, "remaining": len(rows) - processed}


@router.post("/dedup")
def run_dedup(threshold: float = Query(0.9, ge=0.5, le=1.0)):
    """Find and flag duplicate articles by headline similarity."""
    from services.dedup import find_duplicates

    engine = get_db()

    with engine.connect() as conn:
        rows = conn.execute(
            select(articles.c.id, articles.c.headline)
            .where(and_(
                articles.c.dismissed == False,
                articles.c.headline.isnot(None),
            ))
            .order_by(articles.c.ingested_at.desc())
            .limit(2000)
        ).mappings().all()

    if len(rows) < 2:
        return {"duplicates_found": 0}

    headlines = [r["headline"] for r in rows]
    ids = [r["id"] for r in rows]

    duplicates = find_duplicates(headlines, ids, threshold=threshold)

    # Mark the second article in each pair as dismissed
    dismissed_ids = set()
    for id_a, id_b, sim in duplicates:
        dismissed_ids.add(id_b)

    if dismissed_ids:
        with engine.begin() as conn:
            for did in dismissed_ids:
                conn.execute(update(articles).where(articles.c.id == did).values(
                    dismissed=True,
                    dismiss_reason="duplicate",
                ))

    return {
        "compared": len(rows),
        "duplicate_pairs": len(duplicates),
        "dismissed": len(dismissed_ids),
    }


@router.post("/coordinated-messaging")
def detect_coordinated():
    """Detect coordinated messaging across mainstream sources."""
    from services.filtering import detect_coordinated_messaging
    results = detect_coordinated_messaging()
    return {"coordinated_clusters": len(results), "clusters": results}


@router.post("/full-cycle")
def run_full_cycle():
    """Run the full analysis pipeline (all bots). Background thread."""
    from services.pipeline import run_full_analysis
    import threading
    _result = {}

    def _run():
        _result.update(run_full_analysis())

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return {"status": "analysis_started", "message": "Full analysis cycle running in background. Check /analyze/stats for progress."}


@router.post("/correlations")
def run_correlations():
    """Run rule-based correlation discovery."""
    from services.analysts.correlation_engine import find_correlations_rule_based
    return find_correlations_rule_based()


@router.post("/propaganda")
def run_propaganda_detection():
    """Run propaganda detection."""
    from services.analysts.propaganda_detector import detect_propaganda
    return detect_propaganda()


@router.post("/provenance")
def run_provenance(max_events: int = Query(10, le=50), min_articles: int = Query(2)):
    """Run provenance analysis on top multi-source events."""
    from services.analysts.provenance_analyzer import analyze_top_events

    def _run():
        return analyze_top_events(max_events=max_events, min_articles=min_articles)

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return {"status": "provenance_started", "message": f"Analyzing up to {max_events} events with {min_articles}+ articles."}


@router.post("/provenance/{event_id}")
def run_provenance_single(event_id: str, use_ai: bool = Query(True)):
    """Run provenance analysis on a single event."""
    from services.analysts.provenance_analyzer import analyze_event_provenance
    result = analyze_event_provenance(event_id, use_ai=use_ai)
    return result


@router.get("/provenance")
def list_provenance(limit: int = Query(50, le=200)):
    """List all provenance analysis records."""
    engine = get_db()
    with engine.connect() as conn:
        rows = conn.execute(
            select(provenance)
            .order_by(desc(provenance.c.created_at))
            .limit(limit)
        ).mappings().all()

    results = []
    for r in rows:
        r = dict(r)
        r["narrative_mutations"] = json.loads(r.pop("narrative_mutations_json") or "[]")
        r["spin_analysis"] = json.loads(r.pop("spin_analysis_json") or "null")
        if r.get("created_at"):
            r["created_at"] = r["created_at"].isoformat()
        if r.get("primary_source_date"):
            r["primary_source_date"] = r["primary_source_date"].isoformat()
        results.append(r)

    return {"total": len(results), "records": results}


@router.get("/provenance/{event_id}")
def get_provenance(event_id: str):
    """Get provenance analysis for a specific event."""
    engine = get_db()
    with engine.connect() as conn:
        row = conn.execute(
            select(provenance).where(provenance.c.event_id == event_id)
            .order_by(desc(provenance.c.created_at))
        ).mappings().first()

    if not row:
        return {"error": "No provenance analysis found for this event"}

    r = dict(row)
    r["narrative_mutations"] = json.loads(r.pop("narrative_mutations_json") or "[]")
    r["spin_analysis"] = json.loads(r.pop("spin_analysis_json") or "null")
    if r.get("created_at"):
        r["created_at"] = r["created_at"].isoformat()
    if r.get("primary_source_date"):
        r["primary_source_date"] = r["primary_source_date"].isoformat()
    return r


@router.post("/geocode")
def run_geocode(limit: int = Query(100, le=1000)):
    """Geocode events with NULL lat/lon coordinates. Runs in background."""
    from services.geocoding import geocode_batch

    _result = {}

    def _run():
        try:
            _result.update(geocode_batch(limit=limit))
            logger.info("Geocode background batch done: %s", _result)
        except Exception as e:
            logger.error("Geocode background batch error: %s", e, exc_info=True)

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return {
        "status": "geocoding_started",
        "message": f"Geocoding up to {limit} events in background. Check /analyze/geocode/stats for progress.",
    }


@router.get("/geocode/stats")
def geocode_stats():
    """Get geocoding coverage statistics for events."""
    from db.schema import events as events_table
    engine = get_db()
    with engine.connect() as conn:
        total_events = conn.execute(
            select(func.count()).select_from(events_table)
            .where(events_table.c.dismissed == False)
        ).scalar()
        with_coords = conn.execute(
            select(func.count()).select_from(events_table)
            .where(and_(
                events_table.c.lat.isnot(None),
                events_table.c.lon.isnot(None),
                events_table.c.dismissed == False,
            ))
        ).scalar()
        without_coords = conn.execute(
            select(func.count()).select_from(events_table)
            .where(and_(
                events_table.c.lat.is_(None),
                events_table.c.lon.is_(None),
                events_table.c.dismissed == False,
            ))
        ).scalar()
    coverage_pct = (with_coords / total_events * 100) if total_events > 0 else 0
    return {
        "total_events": total_events,
        "with_coordinates": with_coords,
        "without_coordinates": without_coords,
        "coverage_pct": round(coverage_pct, 1),
    }


@router.get("/stats")
def analysis_stats():
    """Overview stats for the analysis pipeline."""
    engine = get_db()
    with engine.connect() as conn:
        total = conn.execute(
            select(func.count()).select_from(articles)
        ).scalar()
        dismissed = conn.execute(
            select(func.count()).select_from(articles)
            .where(articles.c.dismissed == True)
        ).scalar()
        with_entities = conn.execute(
            select(func.count()).select_from(articles)
            .where(articles.c.entities_json.isnot(None))
        ).scalar()
        with_location = conn.execute(
            select(func.count()).select_from(articles)
            .where(articles.c.lat.isnot(None))
        ).scalar()
        clustered = conn.execute(
            select(func.count()).select_from(articles)
            .where(articles.c.event_id.isnot(None))
        ).scalar()

        # Dismiss reasons breakdown
        reasons = conn.execute(
            select(
                articles.c.dismiss_reason,
                func.count(articles.c.id).label("count"),
            )
            .where(articles.c.dismissed == True)
            .group_by(articles.c.dismiss_reason)
        ).mappings().all()

    return {
        "total_articles": total,
        "dismissed": dismissed,
        "active": total - dismissed,
        "with_entities": with_entities,
        "with_location": with_location,
        "clustered": clustered,
        "dismiss_reasons": {r["dismiss_reason"]: r["count"] for r in reasons},
    }
