"""
CIA Intel — Source Provenance Analyzer

For each event, traces the full provenance chain:
1. SOURCE EVENT — What actually happened in the physical world
2. PRIMARY SOURCE — Who reported first (wire dispatch, press release, leak, eyewitness)
3. SOURCE DOCUMENT — The study/report/data being referenced (if any)
4. NARRATIVE MUTATIONS — How each outlet modified the story
5. POLITICAL SPIN — What agenda each framing serves

Uses a two-phase approach:
  Phase 1 (Gemini CLI $0): Comparative analysis of article texts within event
  Phase 2 (AI Router): Deep provenance tracing for high-value events

This bot answers: "What actually happened vs. what's being said?"
"""
import json
import logging
import re
import uuid
import sys
import os
from datetime import datetime, timezone

logger = logging.getLogger("cia.analysis")

from sqlalchemy import select, and_

from db.session import get_db
from db.schema import articles, sources, events, provenance

_PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
if _PT_ROOT not in sys.path:
    sys.path.insert(0, _PT_ROOT)


def _now():
    return datetime.now(timezone.utc)


def _extract_json_from_response(text: str) -> dict:
    """Extract JSON from an LLM response."""
    # Try fenced block
    match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            pass
    # Try largest JSON object
    matches = list(re.finditer(r'\{', text))
    for m in matches:
        start = m.start()
        depth = 0
        for i in range(start, len(text)):
            if text[i] == '{':
                depth += 1
            elif text[i] == '}':
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except json.JSONDecodeError:
                        break
    return {}


def _build_article_dossier(event_id: str) -> list[dict]:
    """Load all articles for an event with their source metadata."""
    engine = get_db()
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                articles.c.id,
                articles.c.headline,
                articles.c.body,
                articles.c.url,
                articles.c.author,
                articles.c.published_at,
                articles.c.summary,
                sources.c.name.label("source_name"),
                sources.c.category.label("source_category"),
                sources.c.reliability_score,
                sources.c.political_flag,
                sources.c.country,
            )
            .select_from(articles.join(sources, articles.c.source_id == sources.c.id))
            .where(articles.c.event_id == event_id)
            .order_by(articles.c.published_at.asc().nulls_last())
        ).mappings().all()
    return [dict(r) for r in rows]


def analyze_event_provenance(event_id: str, use_ai: bool = True) -> dict:
    """
    Trace the full provenance chain for a single event.

    Returns dict with: source_event, primary_source, source_document,
    narrative_mutations, spin_analysis.
    """
    engine = get_db()

    # Load event
    with engine.connect() as conn:
        event = conn.execute(
            select(events).where(events.c.id == event_id)
        ).mappings().first()
    if not event:
        return {"error": "Event not found"}
    event = dict(event)

    # Load all articles for this event
    article_dossier = _build_article_dossier(event_id)
    if not article_dossier:
        return {"error": "No articles for event"}

    # ── Phase 1: Rule-based provenance signals ───────────────────────────
    # Determine earliest article (likely closest to primary source)
    earliest = article_dossier[0]  # already sorted by published_at asc
    wire_articles = [a for a in article_dossier if a["source_category"] == "wire_service"]
    gov_articles = [a for a in article_dossier if a.get("political_flag") in ("press_secretary", "state_media")]
    alt_articles = [a for a in article_dossier if a["source_category"] == "alternative"]

    # Heuristic: if wire service was first, it's a wire dispatch origin
    primary_source_type = "unknown"
    primary_source_name = earliest["source_name"]
    if earliest["source_category"] == "wire_service":
        primary_source_type = "wire_dispatch"
    elif earliest.get("political_flag") == "press_secretary":
        primary_source_type = "gov_press_release"
    elif earliest.get("political_flag") == "state_media":
        primary_source_type = "state_media_report"
    elif earliest["source_category"] == "alternative":
        primary_source_type = "investigative_report"
    elif earliest["source_category"] == "academic":
        primary_source_type = "academic_study"
    elif earliest["source_category"] == "social":
        primary_source_type = "social_media_post"

    # ── Phase 2: AI-powered deep analysis ────────────────────────────────
    if not use_ai or len(article_dossier) < 2:
        # Return rule-based results only
        result = {
            "event_id": event_id,
            "source_event": event["summary"],
            "source_event_confidence": event["confidence"],
            "primary_source_type": primary_source_type,
            "primary_source_name": primary_source_name,
            "primary_source_url": earliest.get("url"),
            "narrative_mutations": _basic_mutation_analysis(article_dossier),
            "spin_analysis": None,
            "source_document": None,
            "method": "rule_based",
        }
        _save_provenance(result)
        return result

    # Build comparative context for AI
    article_texts = []
    for i, a in enumerate(article_dossier[:8]):  # cap at 8 articles
        body_snippet = (a.get("body") or "")[:600]
        article_texts.append(
            f"--- Article {i+1}: {a['source_name']} ({a['source_category']}, "
            f"reliability={a['reliability_score']}, country={a['country']}"
            f"{', flag=' + a['political_flag'] if a.get('political_flag') else ''}) ---\n"
            f"Headline: {a['headline']}\n"
            f"Body excerpt: {body_snippet}\n"
        )

    comparative_text = "\n".join(article_texts)

    prompt = (
        "You are an intelligence analyst performing SOURCE PROVENANCE ANALYSIS. "
        "Multiple outlets covered the same event. Your job is to trace backwards "
        "to determine what ACTUALLY happened, separate from editorial spin.\n\n"
        f"EVENT SUMMARY: {event['summary']}\n"
        f"CATEGORY: {event['category']}\n"
        f"NUMBER OF SOURCES: {len(article_dossier)}\n\n"
        f"ARTICLES FROM DIFFERENT SOURCES:\n{comparative_text}\n\n"
        "Analyze and return JSON with these fields:\n"
        "1. \"source_event\": What actually happened in the real world, stripped of "
        "all editorial framing. Just the facts. 2-3 sentences max.\n"
        "2. \"primary_source_type\": One of: wire_dispatch, gov_press_release, "
        "leaked_document, eyewitness, social_media_post, academic_study, ngo_report, unknown\n"
        "3. \"primary_source_name\": Who/what was the original information source\n"
        "4. \"source_document\": If the story references a study, report, or official "
        "document, what is it? (null if none)\n"
        "5. \"cited_accurately\": If a source document exists, is it cited accurately across outlets? (true/false/null)\n"
        "6. \"citation_issues\": If cited inaccurately, what's wrong?\n"
        "7. \"narrative_mutations\": Array of objects, one per article, with:\n"
        "   - \"source\": outlet name\n"
        "   - \"framing\": How this outlet framed the story (1 sentence)\n"
        "   - \"spin_direction\": neutral | left_lean | right_lean | pro_gov | anti_gov | sensationalist | minimizing\n"
        "   - \"omissions\": Key facts this outlet left out\n"
        "   - \"additions\": Editorial content this outlet added beyond facts\n"
        "   - \"loaded_language\": Emotionally charged words used\n"
        "8. \"spin_analysis\": Object with:\n"
        "   - \"consensus_facts\": Facts all outlets agree on\n"
        "   - \"contested_claims\": Claims only some outlets make\n"
        "   - \"editorial_techniques\": Spin techniques observed (framing, omission, emphasis, loaded language)\n"
        "   - \"who_benefits\": Who benefits from each framing\n"
        "   - \"truth_assessment\": Your best assessment of what's actually true\n"
    )

    cost = 0
    model_used = None
    provider_used = None

    try:
        from ai_router import route
        ai_result = route(
            task_type="analyze",
            messages=[{"role": "user", "content": prompt}],
            entity="basement_productions",
            system=(
                "You are a CIA source provenance analyst. Your specialty is tracing "
                "news stories back to their origin event, identifying the primary source, "
                "and documenting how narratives mutate as they pass through different "
                "editorial lenses. Be ruthlessly factual. Identify spin from ALL sides."
            ),
        )
        content = ai_result.get("content", "")
        cost = ai_result.get("cost_usd", 0)
        model_used = ai_result.get("model")
        provider_used = ai_result.get("provider")

        parsed = _extract_json_from_response(content)

        result = {
            "event_id": event_id,
            "source_event": parsed.get("source_event", event["summary"]),
            "source_event_confidence": event["confidence"],
            "primary_source_type": parsed.get("primary_source_type", primary_source_type),
            "primary_source_name": parsed.get("primary_source_name", primary_source_name),
            "primary_source_url": earliest.get("url"),
            "source_document": parsed.get("source_document"),
            "source_document_url": None,
            "cited_accurately": parsed.get("cited_accurately"),
            "citation_issues": parsed.get("citation_issues"),
            "narrative_mutations": parsed.get("narrative_mutations", []),
            "spin_analysis": parsed.get("spin_analysis"),
            "method": "ai_provenance",
            "cost_usd": cost,
            "model_used": model_used,
            "provider_used": provider_used,
        }

    except Exception as e:
        # Fallback to rule-based
        result = {
            "event_id": event_id,
            "source_event": event["summary"],
            "source_event_confidence": event["confidence"],
            "primary_source_type": primary_source_type,
            "primary_source_name": primary_source_name,
            "primary_source_url": earliest.get("url"),
            "narrative_mutations": _basic_mutation_analysis(article_dossier),
            "spin_analysis": None,
            "source_document": None,
            "method": "rule_based_fallback",
            "error": str(e),
            "cost_usd": 0,
        }

    _save_provenance(result)
    return result


def _basic_mutation_analysis(article_dossier: list[dict]) -> list[dict]:
    """Rule-based narrative mutation detection — compare headlines across outlets."""
    mutations = []
    for a in article_dossier:
        spin = "neutral"
        if a.get("political_flag") == "state_media":
            spin = "pro_gov"
        elif a.get("political_flag") == "press_secretary":
            spin = "pro_gov"

        mutations.append({
            "source": a["source_name"],
            "framing": a["headline"],
            "spin_direction": spin,
            "omissions": None,
            "additions": None,
            "loaded_language": None,
        })
    return mutations


def _save_provenance(result: dict):
    """Save provenance analysis to DB."""
    engine = get_db()
    with engine.begin() as conn:
        conn.execute(provenance.insert().values(
            id=str(uuid.uuid4()),
            event_id=result["event_id"],
            source_event=result.get("source_event"),
            source_event_confidence=result.get("source_event_confidence"),
            primary_source_type=result.get("primary_source_type"),
            primary_source_name=result.get("primary_source_name"),
            primary_source_url=result.get("primary_source_url"),
            source_document=result.get("source_document"),
            source_document_url=result.get("source_document_url"),
            cited_accurately=result.get("cited_accurately"),
            citation_issues=result.get("citation_issues"),
            narrative_mutations_json=json.dumps(result.get("narrative_mutations", [])),
            mutation_count=len(result.get("narrative_mutations", [])),
            spin_analysis_json=json.dumps(result.get("spin_analysis")) if result.get("spin_analysis") else None,
            spin_detected=bool(result.get("spin_analysis")),
            analyst="provenance_analyzer",
            model_used=result.get("model_used"),
            provider_used=result.get("provider_used"),
            cost_usd=result.get("cost_usd"),
            created_at=_now(),
        ))


def analyze_top_events(max_events: int = 10, min_articles: int = 2) -> dict:
    """
    Run provenance analysis on the top multi-source events.
    Only analyzes events with 2+ articles (where comparison is meaningful).
    """
    engine = get_db()

    # Find events with multiple articles that haven't been analyzed yet
    with engine.connect() as conn:
        # Get events already analyzed
        analyzed_ids = set()
        existing = conn.execute(select(provenance.c.event_id)).fetchall()
        analyzed_ids = {r[0] for r in existing}

        # Get multi-source events
        event_rows = conn.execute(
            select(events)
            .where(and_(
                events.c.dismissed == False,
                events.c.article_count >= min_articles,
            ))
            .order_by(events.c.confidence.desc())
            .limit(max_events * 2)  # fetch extra to filter
        ).mappings().all()

    # Filter out already-analyzed
    candidates = [dict(e) for e in event_rows if e["id"] not in analyzed_ids][:max_events]

    if not candidates:
        return {"analyzed": 0, "message": "No unanalyzed multi-source events"}

    results = []
    total_cost = 0
    for event in candidates:
        logger.info("Provenance: analyzing '%s...'", event['summary'][:60])
        result = analyze_event_provenance(event["id"], use_ai=True)
        results.append({
            "event_id": event["id"],
            "summary": event["summary"][:100],
            "source_event": result.get("source_event", "")[:150],
            "primary_source_type": result.get("primary_source_type"),
            "mutations": len(result.get("narrative_mutations", [])),
            "spin_detected": bool(result.get("spin_analysis")),
            "cost_usd": result.get("cost_usd", 0),
        })
        total_cost += result.get("cost_usd", 0)

    return {
        "analyzed": len(results),
        "total_cost_usd": total_cost,
        "events": results,
    }
