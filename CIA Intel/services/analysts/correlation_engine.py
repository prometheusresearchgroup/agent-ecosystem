"""
CIA Intel — Correlation Engine (v2 — Three Musketeers Optimized)

Multi-signal correlation with entity salience scoring.

A correlation is CONFIRMED only when:
  - 2+ independent signal types match (e.g., entity overlap + temporal proximity), OR
  - 1 signal type confirmed by 3+ independent sources

Otherwise it's saved as PROVISIONAL for analyst review.

Signal types:
  - entity_overlap: 2+ shared salient entities (TF-IDF weighted)
  - geographic: events within 500km, same category
  - temporal: same category within 48h + keyword overlap
  - keyword: Jaccard similarity > 0.3

Entity salience: common entities (>15% of events) are downweighted via TF-IDF
to prevent "Trump" and "United States" from creating false correlations.

Confidence decay: -0.05/week for unreinforced correlations; archive at <0.3.
"""
import json
import math
import uuid
import sys
import os
from datetime import datetime, timezone, timedelta
from itertools import combinations
from collections import Counter

from sqlalchemy import select, update, and_

from db.session import get_db
from db.schema import events, correlations, articles
from config import (
    CORRELATION_TYPES,
    MIN_SIGNAL_TYPES_CONFIRMED,
    MIN_SOURCES_SINGLE_SIGNAL,
    ENTITY_HIGH_FREQUENCY_THRESHOLD,
    MIN_ENTITY_SALIENCE,
    CORRELATION_DECAY_PER_WEEK,
    CORRELATION_ARCHIVE_THRESHOLD,
)

_PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
if _PT_ROOT not in sys.path:
    sys.path.insert(0, _PT_ROOT)


def _now():
    return datetime.now(timezone.utc)


def _haversine_km(lat1, lon1, lat2, lon2):
    """Calculate distance between two points in km."""
    R = 6371
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
         math.sin(dlon / 2) ** 2)
    return R * 2 * math.asin(math.sqrt(a))


def _jaccard(set_a: set, set_b: set) -> float:
    if not set_a or not set_b:
        return 0.0
    return len(set_a & set_b) / len(set_a | set_b)


# ── Entity Salience via TF-IDF ─────────────────────────────────────────────

def _compute_entity_salience(event_data: dict[str, dict]) -> dict[str, float]:
    """
    Compute TF-IDF-like salience for all entities across the event corpus.
    Entities appearing in >15% of events get downweighted.
    Returns {entity: salience_score} where 0.0 = ubiquitous, 1.0 = unique.
    """
    total_events = len(event_data)
    if total_events == 0:
        return {}

    # Count how many events each entity appears in (document frequency)
    entity_doc_freq = Counter()
    for data in event_data.values():
        for entity in data["entities"]:
            entity_doc_freq[entity] += 1

    # Calculate salience: proper IDF (inverse document frequency)
    # log(N / df) normalized to [0, 1] range
    # Rare entities → high salience, ubiquitous entities → low salience
    # But never zero — even "United States" still has some signal value
    salience = {}
    max_idf = math.log(total_events) if total_events > 1 else 1.0
    for entity, doc_count in entity_doc_freq.items():
        idf = math.log(total_events / doc_count) if doc_count > 0 else max_idf
        # Normalize to [0.05, 1.0] — floor at 0.05 so no entity is fully invisible
        salience[entity] = max(0.05, idf / max_idf)

    return salience


def _get_salient_entities(entities: set, salience: dict[str, float]) -> set:
    """Filter entities to only those with sufficient salience."""
    return {e for e in entities if salience.get(e, 1.0) >= MIN_ENTITY_SALIENCE}


# ── Signal Detection Functions ──────────────────────────────────────────────

def _check_entity_overlap(data_a: dict, data_b: dict, salience: dict) -> dict | None:
    """Check for salient entity overlap between two events."""
    salient_a = _get_salient_entities(data_a["entities"], salience)
    salient_b = _get_salient_entities(data_b["entities"], salience)
    shared = salient_a & salient_b

    if len(shared) >= 2:
        # Weight confidence by average salience of shared entities
        avg_salience = sum(salience.get(e, 1.0) for e in shared) / len(shared)
        confidence = min(0.9, (0.3 + len(shared) * 0.1) * avg_salience)
        return {
            "signal_type": "entity_overlap",
            "confidence": confidence,
            "evidence": {
                "shared_entities": list(shared)[:10],
                "avg_salience": round(avg_salience, 3),
                "method": "entity_overlap_salient",
            },
        }
    return None


def _check_geographic(ev_a: dict, ev_b: dict) -> dict | None:
    """Check geographic proximity (<500km, same category)."""
    if not (ev_a.get("lat") and ev_b.get("lat")):
        return None

    dist = _haversine_km(ev_a["lat"], ev_a["lon"], ev_b["lat"], ev_b["lon"])
    if dist < 500 and ev_a["category"] == ev_b["category"]:
        confidence = min(0.8, 0.3 + (500 - dist) / 1000)
        return {
            "signal_type": "geographic",
            "confidence": confidence,
            "evidence": {
                "distance_km": round(dist, 1),
                "shared_category": ev_a["category"],
                "method": "geographic_proximity",
            },
        }
    return None


def _check_temporal(ev_a: dict, ev_b: dict, data_a: dict, data_b: dict) -> dict | None:
    """Check temporal proximity (<48h, same category, keyword overlap)."""
    if not (ev_a.get("first_seen") and ev_b.get("first_seen")):
        return None

    try:
        time_diff = abs((ev_a["first_seen"] - ev_b["first_seen"]).total_seconds())
        if time_diff < 48 * 3600 and ev_a["category"] == ev_b["category"]:
            kw_sim = _jaccard(data_a["keywords"], data_b["keywords"])
            if kw_sim > 0.2:
                confidence = min(0.7, 0.2 + kw_sim)
                return {
                    "signal_type": "temporal",
                    "confidence": confidence,
                    "evidence": {
                        "time_diff_hours": round(time_diff / 3600, 1),
                        "keyword_similarity": round(kw_sim, 3),
                        "shared_category": ev_a["category"],
                        "method": "temporal_proximity",
                    },
                }
    except (TypeError, AttributeError):
        pass
    return None


def _check_keyword(data_a: dict, data_b: dict) -> dict | None:
    """Check keyword Jaccard similarity > 0.3."""
    kw_sim = _jaccard(data_a["keywords"], data_b["keywords"])
    if kw_sim > 0.3:
        shared_kw = data_a["keywords"] & data_b["keywords"]
        return {
            "signal_type": "keyword",
            "confidence": min(0.8, kw_sim),
            "evidence": {
                "keyword_similarity": round(kw_sim, 3),
                "shared_keywords": list(shared_kw)[:10],
                "method": "keyword_overlap",
            },
        }
    return None


def _check_structural_analogy(data_a: dict, data_b: dict) -> dict | None:
    """Check if two events share structural patterns (analogical reasoning)."""
    try:
        from memory.structural_store import find_analogies
        from memory.extractor import extract_triples
    except ImportError:
        return None

    summary_a = data_a["event"].get("summary", "")
    summary_b = data_b["event"].get("summary", "")

    if len(summary_a) < 30 or len(summary_b) < 30:
        return None

    # Extract triples from event A, then check if B matches structurally
    try:
        triples_a = extract_triples(summary_a)
        if not triples_a:
            return None

        # Search for structural analogies using event A's triples
        # find_analogies returns matches with structural_score
        analogies = find_analogies(triples_a, k=3)
        if not analogies:
            return None

        # Check if any analogy involves similar structural patterns
        best_score = 0.0
        best_match = None
        for match in analogies:
            score = match.get("structural_score", 0)
            if score > best_score:
                best_score = score
                best_match = match

        if best_score >= 0.5:
            confidence = min(0.75, best_score * 0.8)
            return {
                "signal_type": "structural_analogy",
                "confidence": confidence,
                "evidence": {
                    "analogy_score": round(best_score, 3),
                    "method": "structural_analogy",
                    "pattern": best_match.get("relation", "") if best_match else "",
                },
            }
    except Exception:
        pass
    return None


# ── Main Correlation Logic ──────────────────────────────────────────────────

def find_correlations_rule_based(max_events: int = 200) -> dict:
    """
    Multi-signal correlation discovery with entity salience scoring.

    A correlation requires 2+ independent signal types for CONFIRMED status,
    or 1 signal type with 3+ corroborating sources. Otherwise PROVISIONAL.
    """
    engine = get_db()

    with engine.connect() as conn:
        event_rows = conn.execute(
            select(events)
            .where(events.c.dismissed == False)
            .order_by(events.c.last_updated.desc())
            .limit(max_events)
        ).mappings().all()

    if len(event_rows) < 2:
        return {"correlations_found": 0, "checked_pairs": 0, "confirmed": 0, "provisional": 0}

    event_rows = [dict(e) for e in event_rows]

    # Load entities/keywords for each event's articles
    event_data = {}
    for ev in event_rows:
        with engine.connect() as conn:
            arts = conn.execute(
                select(
                    articles.c.entities_json,
                    articles.c.keywords_json,
                    articles.c.source_id,
                )
                .where(articles.c.event_id == ev["id"])
            ).mappings().all()

        entities = set()
        keywords = set()
        source_ids = set()
        for a in arts:
            source_ids.add(a["source_id"])
            if a["entities_json"]:
                try:
                    entities.update(json.loads(a["entities_json"]))
                except (json.JSONDecodeError, TypeError):
                    pass
            if a["keywords_json"]:
                try:
                    keywords.update(json.loads(a["keywords_json"]))
                except (json.JSONDecodeError, TypeError):
                    pass

        event_data[ev["id"]] = {
            "event": ev,
            "entities": entities,
            "keywords": keywords,
            "source_ids": source_ids,
        }

    # Compute entity salience across the corpus
    entity_salience = _compute_entity_salience(event_data)

    # Check existing correlations to avoid duplicates
    with engine.connect() as conn:
        existing = conn.execute(select(
            correlations.c.event_a_id, correlations.c.event_b_id
        )).fetchall()
    existing_pairs = {(r[0], r[1]) for r in existing} | {(r[1], r[0]) for r in existing}

    # Find correlations with multi-signal scoring
    new_correlations = []
    checked = 0
    confirmed_count = 0
    provisional_count = 0

    for ev_a, ev_b in combinations(event_rows, 2):
        a_id, b_id = ev_a["id"], ev_b["id"]
        if (a_id, b_id) in existing_pairs:
            continue
        checked += 1

        data_a = event_data[a_id]
        data_b = event_data[b_id]

        # Collect ALL matching signals for this pair
        signals = []

        sig = _check_entity_overlap(data_a, data_b, entity_salience)
        if sig:
            signals.append(sig)

        sig = _check_geographic(ev_a, ev_b)
        if sig:
            signals.append(sig)

        sig = _check_temporal(ev_a, ev_b, data_a, data_b)
        if sig:
            signals.append(sig)

        sig = _check_keyword(data_a, data_b)
        if sig:
            signals.append(sig)

        sig = _check_structural_analogy(data_a, data_b)
        if sig:
            signals.append(sig)

        if not signals:
            continue

        # Determine status based on signal count and source diversity
        signal_types = list(set(s["signal_type"] for s in signals))
        num_signal_types = len(signal_types)

        # Count corroborating sources across both events
        combined_sources = data_a["source_ids"] | data_b["source_ids"]
        num_sources = len(combined_sources)

        # Confidence = average of individual signal confidences, boosted by multi-signal
        avg_confidence = sum(s["confidence"] for s in signals) / len(signals)
        multi_signal_boost = 0.1 * (num_signal_types - 1)  # +0.1 per extra signal type
        final_confidence = min(0.95, avg_confidence + multi_signal_boost)

        # Determine confirmed vs provisional
        if num_signal_types >= MIN_SIGNAL_TYPES_CONFIRMED:
            status = "confirmed"
            confirmed_count += 1
        elif num_sources >= MIN_SOURCES_SINGLE_SIGNAL:
            status = "confirmed"
            confirmed_count += 1
        else:
            status = "provisional"
            provisional_count += 1

        # Pick the strongest signal's type as the primary correlation_type
        best_signal = max(signals, key=lambda s: s["confidence"])
        corr_type_map = {
            "entity_overlap": "actor_overlap",
            "geographic": "geographic",
            "temporal": "temporal",
            "keyword": "thematic",
            "structural_analogy": "structural",
        }

        new_correlations.append({
            "event_a_id": a_id,
            "event_b_id": b_id,
            "correlation_type": corr_type_map.get(best_signal["signal_type"], "thematic"),
            "confidence": final_confidence,
            "initial_confidence": final_confidence,
            "signal_types": signal_types,
            "signal_count": num_signal_types,
            "corroborating_sources": num_sources,
            "status": status,
            "evidence": {
                "signals": [s["evidence"] for s in signals],
                "signal_types": signal_types,
                "source_count": num_sources,
            },
        })

    # Save new correlations
    now = _now()
    for corr in new_correlations:
        with engine.begin() as conn:
            conn.execute(correlations.insert().values(
                id=str(uuid.uuid4()),
                event_a_id=corr["event_a_id"],
                event_b_id=corr["event_b_id"],
                correlation_type=corr["correlation_type"],
                confidence=corr["confidence"],
                initial_confidence=corr["initial_confidence"],
                signal_types_json=json.dumps(corr["signal_types"]),
                signal_count=corr["signal_count"],
                corroborating_sources=corr["corroborating_sources"],
                status=corr["status"],
                evidence_json=json.dumps(corr["evidence"]),
                discovered_at=now,
                last_reinforced_at=now,
                analyst="rule_engine_v2",
            ))

    return {
        "checked_pairs": checked,
        "correlations_found": len(new_correlations),
        "confirmed": confirmed_count,
        "provisional": provisional_count,
        "by_type": _count_by_type(new_correlations),
        "entity_salience_computed": len(entity_salience),
        "high_frequency_entities": [
            e for e, s in sorted(entity_salience.items(), key=lambda x: x[1])[:10]
            if s < 0.5
        ],
    }


def _count_by_type(correlations_list: list[dict]) -> dict:
    counts = {}
    for c in correlations_list:
        t = c["correlation_type"]
        counts[t] = counts.get(t, 0) + 1
    return counts


# ── Confidence Decay ────────────────────────────────────────────────────────

def decay_correlations() -> dict:
    """
    Apply weekly confidence decay to unreinforced correlations.
    -0.05 per week since last_reinforced_at. Archive below 0.3.
    """
    engine = get_db()
    now = _now()
    decayed = 0
    archived = 0

    with engine.connect() as conn:
        rows = conn.execute(
            select(correlations)
            .where(correlations.c.status.in_(["confirmed", "provisional"]))
        ).mappings().all()

    for row in rows:
        row = dict(row)
        last_reinforced = row.get("last_reinforced_at") or row["discovered_at"]
        if last_reinforced is None:
            continue

        # Ensure timezone-aware (SQLite returns naive datetimes)
        if isinstance(last_reinforced, datetime) and last_reinforced.tzinfo is None:
            last_reinforced = last_reinforced.replace(tzinfo=timezone.utc)

        weeks_elapsed = (now - last_reinforced).total_seconds() / (7 * 24 * 3600)
        if weeks_elapsed < 1:
            continue

        initial = row.get("initial_confidence") or row["confidence"]
        decay = CORRELATION_DECAY_PER_WEEK * weeks_elapsed
        new_confidence = max(0.0, initial - decay)

        if new_confidence < CORRELATION_ARCHIVE_THRESHOLD:
            with engine.begin() as conn:
                conn.execute(
                    update(correlations)
                    .where(correlations.c.id == row["id"])
                    .values(confidence=new_confidence, status="archived")
                )
            archived += 1
        elif new_confidence != row["confidence"]:
            with engine.begin() as conn:
                conn.execute(
                    update(correlations)
                    .where(correlations.c.id == row["id"])
                    .values(confidence=new_confidence)
                )
            decayed += 1

    return {"decayed": decayed, "archived": archived, "total_checked": len(rows)}


# ── AI-Augmented Correlations (Three Musketeers) ───────────────────────────

def find_correlations_ai(max_events: int = 30) -> dict:
    """
    Level 2: AI-augmented correlation discovery using Three Musketeers ensemble.
    Called during daily analysis cycle.
    """
    try:
        from ai_router import route_ensemble
    except ImportError:
        return {"error": "AI Router not available", "correlations_found": 0}

    engine = get_db()

    with engine.connect() as conn:
        event_rows = conn.execute(
            select(events)
            .where(events.c.dismissed == False)
            .order_by(events.c.last_updated.desc())
            .limit(max_events)
        ).mappings().all()

    if len(event_rows) < 2:
        return {"correlations_found": 0}

    # Build event summary for ensemble
    event_summaries = []
    for e in event_rows:
        meta = json.loads(e.get("metadata_json") or "{}")
        event_summaries.append({
            "id": e["id"],
            "summary": e["summary"][:200],
            "category": e["category"],
            "location": e.get("location_text"),
            "sources": meta.get("sources", [])[:3],
            "confidence": e["confidence"],
        })

    prompt = (
        "You are a geopolitical intelligence analyst. Find non-obvious correlations "
        "between these world events. Look for:\n"
        "- Causal chains (A caused B)\n"
        "- Hidden financial connections\n"
        "- Actor overlap (same players in different events)\n"
        "- Geographic patterns\n"
        "- Temporal sequences suggesting coordination\n\n"
        "IMPORTANT: Only flag connections you are HIGHLY confident about. "
        "Each correlation must have clear, specific reasoning — not vague thematic links. "
        "Require at least 2 concrete evidence points per correlation.\n\n"
        "Events:\n" + json.dumps(event_summaries, indent=2) + "\n\n"
        "Return JSON: {\"correlations\": [{\"event_a_id\": str, \"event_b_id\": str, "
        "\"type\": \"causal\"|\"temporal\"|\"geographic\"|\"thematic\"|\"financial\"|\"actor_overlap\", "
        "\"confidence\": float, \"reasoning\": str, \"evidence_points\": [str]}]}"
    )

    try:
        n_sources = len({e.get("sources", ["?"])[0] for e in event_summaries if e.get("sources")})
        result = route_ensemble(
            task_type="research",
            messages=[{"role": "user", "content": prompt}],
            entity="basement_productions",
            providers=["grok", "gemini_cli"],
            arbiter="claude",
            constraints=[
                "Each correlation must have 2+ concrete evidence points — not thematic similarity",
                "Do not conflate geographic proximity with causal connection",
                "State media (reliability < 30) narratives are propaganda signals, not evidence",
            ],
            context_facts=[
                f"Analyzing {len(event_summaries)} events from {n_sources} distinct sources",
                "Correlation confidence decays -0.05/week; only high-confidence links persist",
            ],
            anti_patterns=[
                "Do not flag 'both happened in the same country' as a correlation without actor/timing evidence",
                "Do not treat coordinated state media echoes as corroboration — they are a single source",
            ],
        )
        content = result.get("content", "")
        cost = result.get("cost_usd", 0)

        import re
        match = re.search(r'\{.*\}', content, re.DOTALL)
        if match:
            parsed = json.loads(match.group(0))
            ai_correlations = parsed.get("correlations", [])

            valid_ids = {e["id"] for e in event_rows}
            saved = 0
            for corr in ai_correlations:
                if (corr.get("event_a_id") in valid_ids and
                        corr.get("event_b_id") in valid_ids and
                        corr.get("confidence", 0) >= 0.5):
                    now = _now()
                    with engine.begin() as conn:
                        conn.execute(correlations.insert().values(
                            id=str(uuid.uuid4()),
                            event_a_id=corr["event_a_id"],
                            event_b_id=corr["event_b_id"],
                            correlation_type=corr.get("type", "thematic"),
                            confidence=corr.get("confidence", 0.5),
                            initial_confidence=corr.get("confidence", 0.5),
                            signal_types_json=json.dumps(["ai_ensemble"]),
                            signal_count=1,
                            corroborating_sources=0,
                            status="confirmed",
                            evidence_json=json.dumps({
                                "reasoning": corr.get("reasoning", ""),
                                "evidence_points": corr.get("evidence_points", []),
                                "method": "three_musketeers_ensemble",
                            }),
                            discovered_at=now,
                            last_reinforced_at=now,
                            analyst="three_musketeers",
                        ))
                    saved += 1

            return {
                "correlations_found": saved,
                "cost_usd": cost,
            }

    except Exception as e:
        return {"error": str(e), "correlations_found": 0}

    return {"correlations_found": 0}
