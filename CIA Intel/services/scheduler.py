"""
CIA Intel — Scheduler: periodic polling + daily analysis cycle.

Uses APScheduler for:
- Source polling every 30min
- Dedup + filtering every 30min
- Event clustering every hour
- Full analysis cycle daily at 02:00 UTC
- Brief compilation daily at 03:00 UTC
"""
import gc
import logging
import threading
from datetime import datetime, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from config import DAILY_ANALYSIS_CRON

logger = logging.getLogger("cia.scheduler")
scheduler = BackgroundScheduler(daemon=True)

# Job locks — prevent overlapping execution of the same job
_job_locks = {
    "poll_all": threading.Lock(),
    "filter_dedup": threading.Lock(),
    "cluster": threading.Lock(),
    "daily_analysis": threading.Lock(),
    "daily_brief": threading.Lock(),
    "youtube_enrich": threading.Lock(),
    "investigate": threading.Lock(),
    "correlation_decay": threading.Lock(),
    "geocode": threading.Lock(),
    "nlp_entities": threading.Lock(),
}


def _guarded(job_name: str, func):
    """Run a job only if it's not already running (skip if locked)."""
    lock = _job_locks.get(job_name)
    if lock and not lock.acquire(blocking=False):
        logger.warning("Skipping %s — previous run still in progress", job_name)
        return
    try:
        func()
    finally:
        if lock:
            lock.release()


def _now():
    return datetime.now(timezone.utc)


def _job_poll_all():
    """Poll all active RSS/YouTube sources."""
    try:
        from services.ingestion import poll_all_sources
        results = poll_all_sources()
        total_new = sum(r.get("new_articles", 0) for r in results)
        logger.info("Poll: %d new articles from %d sources", total_new, len(results))
    except Exception as e:
        logger.error("Poll error: %s", e, exc_info=True)
    finally:
        gc.collect()


def _job_filter_dedup():
    """Run filtering + dedup pass."""
    try:
        from services.filtering import run_filtering_pass
        from services.dedup import find_duplicates
        from sqlalchemy import select, update, and_
        from db.session import get_db
        from db.schema import articles

        # Filter
        filter_result = run_filtering_pass()
        logger.info("Filter: %d dismissed", filter_result.get('dismissed', 0))

        # Dedup
        engine = get_db()
        with engine.connect() as conn:
            rows = conn.execute(
                select(articles.c.id, articles.c.headline)
                .where(and_(
                    articles.c.dismissed == False,
                    articles.c.headline.isnot(None),
                ))
                .order_by(articles.c.ingested_at.desc())
                .limit(500)
            ).mappings().all()

        if len(rows) >= 2:
            headlines = [r["headline"] for r in rows]
            ids = [r["id"] for r in rows]
            duplicates = find_duplicates(headlines, ids, threshold=0.9)
            dismissed_ids = {id_b for _, id_b, _ in duplicates}
            if dismissed_ids:
                with engine.begin() as conn:
                    for did in dismissed_ids:
                        conn.execute(update(articles).where(articles.c.id == did).values(
                            dismissed=True, dismiss_reason="duplicate",
                        ))
                logger.info("Dedup: %d duplicates", len(dismissed_ids))

    except Exception as e:
        logger.error("Filter/dedup error: %s", e, exc_info=True)
    finally:
        gc.collect()


def _job_cluster():
    """Run event clustering."""
    try:
        from services.clustering import cluster_articles
        result = cluster_articles()
        logger.info("Cluster: %d events", result.get('events_created', 0))
    except Exception as e:
        logger.error("Cluster error: %s", e, exc_info=True)


def _job_daily_analysis():
    """Full analysis cycle — runs daily at 02:00 UTC."""
    try:
        from services.pipeline import run_full_analysis
        logger.info("Starting daily analysis cycle...")
        result = run_full_analysis()
        logger.info("Analysis complete. Cost: $%.4f", result.get('total_cost_usd', 0))
    except Exception as e:
        logger.error("Daily analysis error: %s", e, exc_info=True)
    finally:
        gc.collect()


def _job_correlation_decay():
    """Run correlation confidence decay — weekly sweep."""
    try:
        from services.analysts.correlation_engine import decay_correlations
        result = decay_correlations()
        logger.info("Correlation decay: %d decayed, %d archived",
                    result.get('decayed', 0), result.get('archived', 0))
    except Exception as e:
        logger.error("Correlation decay error: %s", e, exc_info=True)


def _job_youtube_enrich():
    """Enrich YouTube articles with Gemini transcripts."""
    try:
        from services.connectors.youtube import enrich_unenriched_youtube_articles
        result = enrich_unenriched_youtube_articles(limit=40)
        enriched = result.get("enriched", 0)
        without = result.get("checked", 0) - result.get("skipped", 0) - enriched
        if enriched > 0:
            logger.info("YouTube enrich: %d transcripts extracted", enriched)
        # Once backlog is cleared, this just no-ops gracefully
        if enriched == 0 and without <= 0:
            logger.info("YouTube enrich: backlog clear, all videos have transcripts")
    except Exception as e:
        logger.error("YouTube enrich error: %s", e, exc_info=True)
    finally:
        gc.collect()


def _job_investigate():
    """Run investigation batch — process articles, parse claims, seek evidence.

    Offset 3 hours from Brain's pulse to avoid resource contention.
    Brain: INSPIRE(0-2h) → DIGEST(2-4h) → INTEGRATE(4-6h)
    CIA:   Investigations run at hours 5,8,11,14,17,20,23,2 (every 3h, offset)
    """
    try:
        from services.investigators.investigation_engine import process_batch, expire_stale_investigations
        logger.info("Investigation batch starting...")
        result = process_batch(max_articles=10, max_investigations_active=50)
        expired = expire_stale_investigations(max_age_hours=168)
        logger.info("Investigations: articles_processed=%d, claims_found=%d, "
                    "investigations_opened=%d, evidence_gathered=%d, "
                    "verified=%d, expired=%d",
                    result.get('articles_processed', 0),
                    result.get('claims_found', 0),
                    result.get('investigations_opened', 0),
                    result.get('evidence_gathered', 0),
                    result.get('verified', 0),
                    expired)
    except Exception as e:
        logger.error("Investigation error: %s", e, exc_info=True)
    finally:
        gc.collect()


def _job_nlp_entities():
    """Extract entities from articles missing entity data — every hour, limit 200."""
    try:
        from services.nlp_local import extract_entities_and_keywords  # local, zero API cost
        from sqlalchemy import select, update
        from db.session import get_db
        from db.schema import articles

        engine = get_db()
        with engine.connect() as conn:
            rows = conn.execute(
                select(articles.c.id, articles.c.headline, articles.c.body_text)
                .where(articles.c.entities_json.is_(None))
                .where(articles.c.dismissed == False)
                .order_by(articles.c.ingested_at.desc())
                .limit(200)
            ).mappings().all()

        if not rows:
            return

        extracted = 0
        for row in rows:
            text = f"{row['headline'] or ''}\n{row['body_text'] or ''}"
            if len(text.strip()) < 20:
                continue
            result = extract_entities_and_keywords(text)
            if result:
                import json
                with engine.begin() as conn:
                    conn.execute(
                        update(articles)
                        .where(articles.c.id == row["id"])
                        .values(entities_json=json.dumps(result))
                    )
                extracted += 1

        remaining = engine.connect().execute(
            select(articles.c.id).where(articles.c.entities_json.is_(None))
            .where(articles.c.dismissed == False)
        ).fetchall()

        logger.info("NLP entities: %d extracted, %d remaining", extracted, len(remaining))

    except Exception as e:
        logger.error("NLP entity extraction error: %s", e, exc_info=True)
    finally:
        gc.collect()


def _job_geocode():
    """Geocode events with NULL lat/lon — every 2 hours, limit 200."""
    try:
        from services.geocoding import geocode_batch
        result = geocode_batch(limit=200)
        geocoded = result.get("geocoded", 0)
        remaining = result.get("remaining", 0)
        if geocoded > 0 or remaining > 0:
            logger.info("Geocode: %d geocoded, %d skipped, %d failed, %d remaining",
                        geocoded, result.get('skipped', 0),
                        result.get('failed', 0), remaining)
        else:
            logger.info("Geocode: all events have coordinates")
    except Exception as e:
        logger.error("Geocode error: %s", e, exc_info=True)


def _job_daily_brief():
    """Compile daily brief — runs daily at 03:00 UTC."""
    try:
        from services.brief_compiler import compile_brief
        logger.info("Compiling daily brief...")
        result = compile_brief()
        logger.info("Brief compiled: %s", result.get('brief_id', '?'))
    except Exception as e:
        logger.error("Brief compilation error: %s", e, exc_info=True)


def start_scheduler():
    """Start all scheduled jobs with overlap protection."""
    # Poll all sources every 30 minutes
    scheduler.add_job(lambda: _guarded("poll_all", _job_poll_all),
                      IntervalTrigger(minutes=30),
                      id="poll_all", replace_existing=True)

    # Filter + dedup every 30 minutes (offset by 15 min from polling)
    scheduler.add_job(lambda: _guarded("filter_dedup", _job_filter_dedup),
                      IntervalTrigger(minutes=30, start_date="2026-01-01 00:15:00"),
                      id="filter_dedup", replace_existing=True)

    # Cluster every hour
    scheduler.add_job(lambda: _guarded("cluster", _job_cluster),
                      IntervalTrigger(hours=1),
                      id="cluster", replace_existing=True)

    # Daily analysis — every day at 02:00 UTC
    scheduler.add_job(lambda: _guarded("daily_analysis", _job_daily_analysis),
                      CronTrigger(hour=2, minute=0),
                      id="daily_analysis", replace_existing=True)

    # Daily brief — every day at 03:00 UTC
    scheduler.add_job(lambda: _guarded("daily_brief", _job_daily_brief),
                      CronTrigger(hour=3, minute=0),
                      id="daily_brief", replace_existing=True)

    # YouTube transcript enrichment — every 2 hours (accelerated for backlog)
    scheduler.add_job(lambda: _guarded("youtube_enrich", _job_youtube_enrich),
                      IntervalTrigger(hours=2),
                      id="youtube_enrich", replace_existing=True)

    # Correlation decay — weekly on Sundays at 04:00 UTC
    scheduler.add_job(lambda: _guarded("correlation_decay", _job_correlation_decay),
                      CronTrigger(day_of_week="sun", hour=4, minute=0),
                      id="correlation_decay", replace_existing=True)

    # Investigation batch — every 3 hours, offset from Brain's pulse
    scheduler.add_job(lambda: _guarded("investigate", _job_investigate),
                      CronTrigger(hour="2,5,8,11,14,17,20,23", minute=30),
                      id="investigate", replace_existing=True)

    # Geocoding enrichment — every 2 hours, 200 events per batch
    scheduler.add_job(lambda: _guarded("geocode", _job_geocode),
                      IntervalTrigger(hours=2, start_date="2026-01-01 00:45:00"),
                      id="geocode", replace_existing=True)

    # NLP entity extraction — every hour, 200 articles per batch
    scheduler.add_job(lambda: _guarded("nlp_entities", _job_nlp_entities),
                      IntervalTrigger(hours=1, start_date="2026-01-01 00:30:00"),
                      id="nlp_entities", replace_existing=True)

    scheduler.start()
    logger.info("Started: poll(30m), filter(30m), cluster(1h), nlp(1h), yt_enrich(2h), geocode(2h), "
                "analysis(daily 02:00), brief(daily 03:00), decay(Sun 04:00), investigate(3h offset)")


def stop_scheduler():
    """Stop the scheduler."""
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("Stopped.")
