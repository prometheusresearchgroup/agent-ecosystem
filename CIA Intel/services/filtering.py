"""
CIA Intel — Hardcoded filtering rules.

Applies automatic dismissal and flagging based on:
1. Political messaging from gov officials → auto-flagged, reliability=0
2. Identical messaging across 3+ mainstream sources → coordinated/propaganda
3. "Sources say" with no specifics → auto-dismissed
4. Source reliability < 30 → auto-dismissed (except state media for propaganda detection)
5. Duplicate stories (cosine > 0.9) → merged
6. No cited sources → auto-dismissed
"""
import json
import re
from datetime import datetime, timezone, timedelta

from sqlalchemy import select, update, and_

from config import (
    MIN_RELIABILITY_SCORE,
    UNSOURCED_PHRASES,
    COORDINATED_MESSAGING_MIN_SOURCES,
    COORDINATED_MESSAGING_WINDOW_HOURS,
    DEDUP_SIMILARITY_THRESHOLD,
)
from db.session import get_db
from db.schema import articles, sources


def _now():
    return datetime.now(timezone.utc)


def filter_article(article: dict, source: dict) -> dict:
    """
    Apply filtering rules to a single article.
    Returns {"dismissed": bool, "reason": str|None, "flags": list}.
    """
    flags = []
    dismiss_reason = None

    headline = (article.get("headline") or "").lower()
    body = (article.get("body") or "").lower()
    text = f"{headline} {body}"

    # Rule 1: Political messaging — flag, don't dismiss (kept for analysis)
    political_flag = source.get("political_flag")
    if political_flag in ("press_secretary", "party_aligned", "left_gov", "right_gov"):
        flags.append("political_messaging")

    # Rule 2: State media — flag for propaganda detection
    if political_flag == "state_media":
        flags.append("state_media")

    # Rule 3: Unsourced claims — dismiss
    # Split into sentences to check attribution within the SAME sentence
    sentences = re.split(r'[.!?]+', text)
    for phrase in UNSOURCED_PHRASES:
        if phrase in text:
            # Find the sentence containing the vague phrase
            vague_sentence = ""
            for sent in sentences:
                if phrase in sent:
                    vague_sentence = sent
                    break

            if not vague_sentence:
                continue

            # Check if the SAME sentence has specific attribution
            has_specific = bool(re.search(
                r'(?:minister|president|secretary|director|chief|ambassador|'
                r'spokesperson|spokesman|spokeswoman)\s+[A-Z]\w+', vague_sentence
            ))
            # Also check for quoted names (e.g., "John Smith said")
            has_named_source = bool(re.search(
                r'[A-Z][a-z]+\s+[A-Z][a-z]+\s+(?:said|told|confirmed|stated|added)',
                vague_sentence
            ))
            if not has_specific and not has_named_source:
                flags.append("unsourced_claim")
                break

    # Rule 4: Low reliability source — dismiss
    reliability = source.get("reliability_score", 50)
    if reliability < MIN_RELIABILITY_SCORE and political_flag != "state_media":
        dismiss_reason = "low_reliability"
        flags.append("low_reliability")

    # Rule 5: Government press releases — reliability=0 for analysis
    if source.get("category") == "government" and political_flag == "press_secretary":
        flags.append("gov_press_release")

    # Determine final dismissal
    if dismiss_reason:
        return {"dismissed": True, "reason": dismiss_reason, "flags": flags}

    # Unsourced claims from low-reliability sources get dismissed
    if "unsourced_claim" in flags and reliability < 60:
        return {"dismissed": True, "reason": "unsourced_low_reliability", "flags": flags}

    return {"dismissed": False, "reason": None, "flags": flags}


def detect_coordinated_messaging(
    window_hours: int = COORDINATED_MESSAGING_WINDOW_HOURS,
    min_sources: int = COORDINATED_MESSAGING_MIN_SOURCES,
) -> list[dict]:
    """
    Detect coordinated messaging: identical/near-identical headlines
    across multiple mainstream sources within a time window.

    Returns list of {"headline": str, "sources": list, "count": int}.
    """
    from services.dedup import embed_texts, cosine_similarity_matrix

    engine = get_db()
    cutoff = _now() - timedelta(hours=window_hours)

    # Get recent articles from mainstream sources (reliability >= 60)
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                articles.c.id,
                articles.c.headline,
                articles.c.source_id,
                articles.c.ingested_at,
                sources.c.name.label("source_name"),
                sources.c.category,
            )
            .select_from(articles.join(sources, articles.c.source_id == sources.c.id))
            .where(and_(
                articles.c.ingested_at >= cutoff,
                articles.c.dismissed == False,
                sources.c.reliability_score >= 60,
                sources.c.category.in_(["wire_service", "international", "financial"]),
            ))
            .order_by(articles.c.ingested_at.desc())
        ).mappings().all()

    if len(rows) < min_sources:
        return []

    rows = [dict(r) for r in rows]
    headlines = [r["headline"] for r in rows]
    embeddings = embed_texts(headlines)
    sim_matrix = cosine_similarity_matrix(embeddings)

    # Find clusters of near-identical headlines from different sources
    n = len(rows)
    visited = [False] * n
    coordinated = []

    for i in range(n):
        if visited[i]:
            continue
        cluster_sources = {rows[i]["source_name"]}
        cluster_articles = [rows[i]]
        visited[i] = True

        for j in range(i + 1, n):
            if visited[j]:
                continue
            if float(sim_matrix[i, j]) >= 0.85:  # high similarity
                if rows[j]["source_name"] not in cluster_sources:
                    cluster_sources.add(rows[j]["source_name"])
                    cluster_articles.append(rows[j])
                    visited[j] = True

        if len(cluster_sources) >= min_sources:
            coordinated.append({
                "headline": rows[i]["headline"],
                "sources": list(cluster_sources),
                "count": len(cluster_sources),
                "article_ids": [a["id"] for a in cluster_articles],
            })

    return coordinated


def run_filtering_pass():
    """
    Run filtering rules on all unprocessed articles.
    Updates dismissed flag and dismiss_reason in DB.
    """
    engine = get_db()

    # Get undismissed articles with their source info
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                articles.c.id,
                articles.c.headline,
                articles.c.body,
                articles.c.source_id,
                sources.c.name.label("source_name"),
                sources.c.reliability_score,
                sources.c.political_flag,
                sources.c.category.label("source_category"),
            )
            .select_from(articles.join(sources, articles.c.source_id == sources.c.id))
            .where(articles.c.dismissed == False)
        ).mappings().all()

    dismissed_count = 0
    flagged_count = 0

    for row in rows:
        row = dict(row)
        source_info = {
            "reliability_score": row["reliability_score"],
            "political_flag": row["political_flag"],
            "category": row["source_category"],
        }
        result = filter_article(row, source_info)

        if result["dismissed"]:
            with engine.begin() as conn:
                conn.execute(update(articles).where(articles.c.id == row["id"]).values(
                    dismissed=True,
                    dismiss_reason=result["reason"],
                ))
            dismissed_count += 1

        if result["flags"]:
            flagged_count += 1

    return {
        "processed": len(rows),
        "dismissed": dismissed_count,
        "flagged": flagged_count,
    }
