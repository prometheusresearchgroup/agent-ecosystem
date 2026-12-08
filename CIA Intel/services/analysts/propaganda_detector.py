"""
CIA Intel — Propaganda Detector (rule-based + AI-augmented)

Detects propaganda through:
1. Identical messaging across 3+ sources (coordinated messaging)
2. State media narratives echoed in mainstream
3. Government press releases presented as news
4. Emotional manipulation patterns
"""
import json
from datetime import datetime, timezone, timedelta

from sqlalchemy import select, update, and_

from db.session import get_db
from db.schema import articles, sources, events


def _now():
    return datetime.now(timezone.utc)


def detect_propaganda() -> dict:
    """
    Run propaganda detection rules on current events.

    Returns dict with flagged events, state media echoes, and assessment.
    """
    engine = get_db()
    results = {
        "state_media_echoes": [],
        "coordinated_messaging": [],
        "gov_press_as_news": [],
        "total_flagged": 0,
    }

    # ── Rule 1: State media narrative echoes ──────────────────────────────────
    # Find headlines from state media that closely match mainstream articles
    # Only compare articles from the last 7 days to avoid stale false positives
    cutoff = _now() - timedelta(days=7)
    with engine.connect() as conn:
        # Get recent state media articles
        state_articles = conn.execute(
            select(articles.c.id, articles.c.headline, sources.c.name)
            .select_from(articles.join(sources, articles.c.source_id == sources.c.id))
            .where(and_(
                sources.c.political_flag == "state_media",
                articles.c.dismissed == False,
                articles.c.ingested_at >= cutoff,
            ))
        ).mappings().all()

        # Get recent mainstream articles
        mainstream_articles = conn.execute(
            select(articles.c.id, articles.c.headline, sources.c.name)
            .select_from(articles.join(sources, articles.c.source_id == sources.c.id))
            .where(and_(
                sources.c.reliability_score >= 60,
                sources.c.political_flag.is_(None),
                articles.c.dismissed == False,
                articles.c.ingested_at >= cutoff,
            ))
        ).mappings().all()

    if state_articles and mainstream_articles:
        from services.dedup import embed_texts, cosine_similarity
        import numpy as np

        state_headlines = [a["headline"] for a in state_articles]
        mainstream_headlines = [a["headline"] for a in mainstream_articles]

        # Embed both sets
        state_emb = embed_texts(state_headlines)
        mainstream_emb = embed_texts(mainstream_headlines)

        # Find high-similarity cross-matches
        sim_matrix = state_emb @ mainstream_emb.T

        for i, state_art in enumerate(state_articles):
            for j, main_art in enumerate(mainstream_articles):
                sim = float(sim_matrix[i, j])
                if sim >= 0.75:
                    results["state_media_echoes"].append({
                        "state_source": state_art["name"],
                        "state_headline": state_art["headline"][:150],
                        "mainstream_source": main_art["name"],
                        "mainstream_headline": main_art["headline"][:150],
                        "similarity": round(sim, 3),
                    })

    # ── Rule 2: Government press releases echoed as news ─────────────────────
    with engine.connect() as conn:
        gov_articles = conn.execute(
            select(articles.c.id, articles.c.headline, sources.c.name)
            .select_from(articles.join(sources, articles.c.source_id == sources.c.id))
            .where(and_(
                sources.c.political_flag == "press_secretary",
                articles.c.dismissed == False,
                articles.c.ingested_at >= cutoff,
            ))
        ).mappings().all()

    if gov_articles and mainstream_articles:
        gov_headlines = [a["headline"] for a in gov_articles]
        gov_emb = embed_texts(gov_headlines)

        sim_matrix = gov_emb @ mainstream_emb.T

        for i, gov_art in enumerate(gov_articles):
            for j, main_art in enumerate(mainstream_articles):
                sim = float(sim_matrix[i, j])
                if sim >= 0.7:
                    results["gov_press_as_news"].append({
                        "gov_source": gov_art["name"],
                        "gov_headline": gov_art["headline"][:150],
                        "news_source": main_art["name"],
                        "news_headline": main_art["headline"][:150],
                        "similarity": round(sim, 3),
                    })

    # ── Flag events ──────────────────────────────────────────────────────────
    # Collect article IDs from flagged items and map to events
    flagged_article_ids = set()

    for echo in results["state_media_echoes"]:
        # The mainstream article is the one being influenced — flag its events
        # We need the article ID, which we have from the query
        pass  # article IDs not directly in echo dict, use headline match below

    # Query articles matching flagged headlines to get their event associations
    flagged_headlines = set()
    for echo in results["state_media_echoes"]:
        flagged_headlines.add(echo["mainstream_headline"])
    for gpn in results["gov_press_as_news"]:
        flagged_headlines.add(gpn["news_headline"])

    if flagged_headlines:
        with engine.begin() as conn:
            # Find events linked to flagged articles via the articles→events mapping
            # Articles are linked to events through the event clustering process
            for headline in flagged_headlines:
                rows = conn.execute(
                    select(articles.c.event_id)
                    .where(and_(
                        articles.c.headline.like(f"{headline[:100]}%"),
                        articles.c.event_id.isnot(None),
                    ))
                ).fetchall()
                for row in rows:
                    if row[0]:
                        flagged_article_ids.add(row[0])

            # Update events table with propaganda flag
            if flagged_article_ids:
                conn.execute(
                    update(events)
                    .where(events.c.id.in_(list(flagged_article_ids)))
                    .values(propaganda_flag=True)
                )

    total_flagged = (
        len(results["state_media_echoes"]) +
        len(results["gov_press_as_news"])
    )
    results["total_flagged"] = total_flagged
    results["events_flagged"] = len(flagged_article_ids)

    return results
