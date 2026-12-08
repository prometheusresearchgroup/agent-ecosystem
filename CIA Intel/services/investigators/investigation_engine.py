"""
CIA Intel — Investigation Engine

Systematically processes all collected articles/transcripts in chronological order.
Extracts claims, opens investigations, and seeks independent verification.

Design principles:
- NO value matrix — every claim gets investigated, no prioritization
- Chronological processing — oldest to newest, knowledge compounds
- Trifecta verification — 3 independent sources/methods required
- Close the loop — internal search first, external fetch only if needed
- Empirical standard — opinions don't count as evidence, only verifiable facts
"""

import json
import logging
import re
import uuid
import time
import sys
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests
from sqlalchemy import select, update, insert, and_, func, text

from db.session import get_db
from db.schema import articles, investigations, investigation_evidence

# ── Path setup for ai_router + memory imports ────────────────────────────────
_PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
if _PT_ROOT not in sys.path:
    sys.path.insert(0, _PT_ROOT)

logger = logging.getLogger("cia.investigations")

CORTEX_URL = "http://localhost:8101"


def _now():
    return datetime.now(timezone.utc)


def _extract_json(content: str, container: str = "array"):
    """Extract JSON array or object from LLM response text."""
    if container == "array":
        match = re.search(r'\[.*\]', content, re.DOTALL)
    else:
        match = re.search(r'\{.*\}', content, re.DOTALL)
    if match:
        return json.loads(match.group(0))
    return [] if container == "array" else {}


# ── 1. Get Unprocessed Articles ───────────────────────────────────────────────

def get_unprocessed_articles(limit: int = 50) -> list[dict]:
    """
    Query articles table for articles where content_type = 'unclassified'.
    Returns oldest first so knowledge compounds chronologically.
    """
    engine = get_db()
    with engine.connect() as conn:
        rows = conn.execute(
            select(articles)
            .where(articles.c.content_type == "unclassified")
            .where(articles.c.dismissed == False)
            .order_by(articles.c.published_at.asc())
            .limit(limit)
        ).mappings().all()
    return [dict(r) for r in rows]


# ── 2. Parse Claims ──────────────────────────────────────────────────────────

CLAIM_EXTRACTION_PROMPT = """You are a forensic fact-checker. Read the following article and extract EVERY distinct claim.

For each claim:
1. Quote or closely paraphrase the specific claim
2. Classify it as "factual" (verifiable statement about reality) or "commentary" (opinion, prediction, interpretation)
3. For factual claims: list what specific evidence would be needed to verify or refute it
4. For commentary: list what factual premises the opinion rests on (these become the verifiable items)

Be thorough — extract ALL claims, not just the headline claim. Include:
- Statistical claims ("unemployment rose 3%")
- Attribution claims ("Country X did Y")
- Causal claims ("A caused B")
- Temporal claims ("this happened before/after that")
- Sourcing claims ("according to officials" — who? which officials?)

Return a JSON array:
[{
  "claim_text": "the specific claim",
  "claim_type": "factual" | "commentary",
  "evidence_needed": ["specific evidence 1", "specific evidence 2"]
}]

If the article contains no verifiable claims at all (pure editorial with no factual premises), return an empty array."""


def parse_claims(article: dict) -> list[dict]:
    """
    Use AI Router to extract every claim from an article body.
    After parsing, marks the article's content_type as 'commentary'.
    Returns list of claim dicts.
    """
    from ai_router import route

    body = article.get("body") or article.get("summary") or ""
    headline = article.get("headline", "")
    if not body and not headline:
        return []

    article_text = f"Headline: {headline}\n\n{body[:6000]}"

    try:
        result = route(
            task_type="analyze",
            messages=[{"role": "user", "content": f"Article:\n{article_text}"}],
            system=CLAIM_EXTRACTION_PROMPT,
            entity="basement_productions",
        )
        content = result.get("content", "")
        claims = _extract_json(content, "array")
    except Exception as e:
        logger.error("[Investigation] Claim parsing failed for article %s: %s",
                     article.get("id", "?")[:8], e)
        claims = []

    # Validate claim structure
    valid_claims = []
    for c in claims:
        if not isinstance(c, dict):
            continue
        claim_text = c.get("claim_text", "").strip()
        claim_type = c.get("claim_type", "commentary")
        if claim_type not in ("factual", "commentary"):
            claim_type = "commentary"
        evidence_needed = c.get("evidence_needed", [])
        if not isinstance(evidence_needed, list):
            evidence_needed = [str(evidence_needed)]
        if claim_text:
            valid_claims.append({
                "claim_text": claim_text,
                "claim_type": claim_type,
                "evidence_needed": evidence_needed,
            })

    # Update article content_type — most articles are commentary
    engine = get_db()
    with engine.begin() as conn:
        conn.execute(
            update(articles)
            .where(articles.c.id == article["id"])
            .values(content_type="commentary")
        )

    logger.info("[Investigation] Parsed %d claims from article %s (%s)",
                len(valid_claims), article.get("id", "?")[:8], headline[:60])
    return valid_claims


# ── 3. Open Investigation ────────────────────────────────────────────────────

def open_investigation(claim: dict, article_id: str) -> str:
    """
    Insert a new investigation for a claim. Creates a corresponding assumption
    in Memory Cortex for the living memory system to track.
    Returns the investigation ID.
    """
    inv_id = str(uuid.uuid4())
    now = _now()
    expires = now + timedelta(hours=168)  # 7 days

    # Create assumption in Memory Cortex
    assumption_id = None
    try:
        resp = requests.post(
            f"{CORTEX_URL}/assumptions",
            json={
                "statement": claim["claim_text"][:300],
                "provenance": "event",
                "provenance_id": article_id,
                "provenance_detail": f"Investigation claim from article {article_id[:8]}",
                "domain": "geopolitical",
                "source_service": "cia_intel_investigator",
                "max_age_hours": 168.0,
                "tags": json.dumps(["investigation", claim["claim_type"]]),
            },
            timeout=10,
        )
        if resp.status_code == 200:
            data = resp.json()
            assumption_id = data.get("id") or data.get("assumption_id")
            logger.info("[Investigation] Created assumption %s for claim",
                        (assumption_id or "?")[:8])
    except Exception as e:
        logger.warning("[Investigation] Could not create assumption in Cortex: %s", e)

    assumptions_json = json.dumps([assumption_id]) if assumption_id else "[]"

    engine = get_db()
    with engine.begin() as conn:
        conn.execute(
            insert(investigations).values(
                id=inv_id,
                source_article_id=article_id,
                claim_text=claim["claim_text"],
                claim_type=claim["claim_type"],
                status="open",
                verification_count=0,
                independent_sources_json="[]",
                assumptions_json=assumptions_json,
                context_gathered_json=json.dumps({
                    "evidence_needed": claim.get("evidence_needed", []),
                }),
                created_at=now,
                updated_at=now,
                expires_at=expires,
            )
        )

    logger.info("[Investigation] Opened investigation %s for claim: %s",
                inv_id[:8], claim["claim_text"][:60])
    return inv_id


# ── 4. Seek Evidence ─────────────────────────────────────────────────────────

INDEPENDENCE_CHECK_PROMPT = """You are an evidence independence auditor. Given a set of evidence items
gathered for a claim, determine which pieces of evidence are truly INDEPENDENT.

Independence criteria:
- Different original source (not just different outlets citing the same press release)
- Different methodology (one is satellite imagery, another is financial records, another is witness testimony)
- Not derived from the same underlying dataset or report
- Different organizational perspective (government vs NGO vs academic vs journalistic investigation)

CRITICAL: Three news articles all quoting the same press release = 1 source, not 3.
A Reuters wire story republished by 10 outlets = 1 source, not 10.
Two studies using the same dataset = 1 source, not 2.

For each evidence item, evaluate:
1. Is it truly independent from the others?
2. Does it SUPPORT or REFUTE the claim?
3. Is it EMPIRICAL (based on verifiable data/observation) or OPINION (editorial/commentary)?

Only empirical, independent evidence counts toward verification.

Return JSON:
{
  "independent_groups": [
    {
      "group_id": 1,
      "original_source": "description of the true original source",
      "evidence_indices": [0, 3],
      "supports_claim": true,
      "is_empirical": true
    }
  ],
  "independence_assessment": "summary of how many truly independent sources exist",
  "verified_independent_count": 2
}"""


EVIDENCE_EVALUATION_PROMPT = """You are a research analyst evaluating whether the following information
constitutes genuine evidence for or against a specific claim.

Evaluate this evidence against these criteria:
1. EMPIRICAL: Is it based on verifiable facts, data, or direct observation? Or is it opinion/commentary?
2. RELEVANCE: Does it directly address the claim, or is it tangentially related?
3. SOURCE QUALITY: Is the source credible and in a position to know?
4. INDEPENDENCE: Could this information have come from the same original source as other evidence?

Return JSON:
{
  "is_empirical": true/false,
  "is_relevant": true/false,
  "supports_claim": true/false/null,
  "confidence": 0.0-1.0,
  "source_type": "primary_data|official_record|journalistic_investigation|wire_report|press_release|opinion|social_media",
  "likely_original_source": "description of where this information probably originated",
  "reasoning": "brief explanation"
}"""


def seek_evidence(investigation_id: str) -> dict:
    """
    Close-the-loop evidence gathering for an investigation.

    Step 1: Search Memory Cortex for relevant memories
    Step 2: Search CIA Intel articles DB for corroborating/refuting articles
    Step 3: Only if internal evidence insufficient, fetch externally
    Step 4: Evaluate independence rigorously — 3 truly independent sources needed

    Returns stats dict with evidence_found, independent_count, new_status.
    """
    engine = get_db()

    # Load the investigation
    with engine.connect() as conn:
        inv_row = conn.execute(
            select(investigations).where(investigations.c.id == investigation_id)
        ).mappings().first()
    if not inv_row:
        return {"error": "investigation not found"}

    inv = dict(inv_row)
    claim_text = inv["claim_text"]
    stats = {
        "investigation_id": investigation_id,
        "evidence_found": 0,
        "independent_count": 0,
        "new_status": inv["status"],
    }

    # Update status to seeking_evidence
    with engine.begin() as conn:
        conn.execute(
            update(investigations)
            .where(investigations.c.id == investigation_id)
            .values(status="seeking_evidence", updated_at=_now())
        )

    evidence_items = []

    # ── Step 1: Search Memory Cortex ──────────────────────────────────────
    try:
        # Extract key terms from claim for search
        search_query = claim_text[:200]
        resp = requests.get(
            f"{CORTEX_URL}/query",
            params={"q": search_query, "k": "10"},
            timeout=10,
        )
        if resp.status_code == 200:
            memories = resp.json()
            if isinstance(memories, list):
                for mem in memories:
                    mem_text = mem.get("text", "") or mem.get("content", "")
                    if not mem_text or len(mem_text) < 20:
                        continue
                    evidence_items.append({
                        "evidence_type": "internal_memory",
                        "source_description": f"Memory Cortex: {mem.get('store', 'unknown')} store",
                        "content": mem_text[:2000],
                        "raw_source": "memory_cortex",
                    })
            logger.info("[Investigation] Cortex returned %d memories for %s",
                        len(memories) if isinstance(memories, list) else 0,
                        investigation_id[:8])
    except Exception as e:
        logger.warning("[Investigation] Cortex query failed: %s", e)

    # ── Step 2: Search CIA articles DB ────────────────────────────────────
    try:
        # Extract keywords for DB search
        keywords = _extract_search_keywords(claim_text)
        if keywords:
            with engine.connect() as conn:
                for kw in keywords[:5]:  # Search up to 5 keywords
                    kw_rows = conn.execute(
                        select(articles)
                        .where(articles.c.body.like(f"%{kw}%"))
                        .where(articles.c.id != inv["source_article_id"])
                        .where(articles.c.dismissed == False)
                        .order_by(articles.c.published_at.desc())
                        .limit(5)
                    ).mappings().all()
                    for row in kw_rows:
                        row = dict(row)
                        # Avoid duplicates
                        if any(e.get("article_id") == row["id"] for e in evidence_items):
                            continue
                        body_snippet = (row.get("body") or row.get("summary") or "")[:2000]
                        evidence_items.append({
                            "evidence_type": "internal_article",
                            "source_description": f"CIA Intel article: {row.get('headline', '')[:100]}",
                            "content": body_snippet,
                            "raw_source": row.get("url", ""),
                            "article_id": row["id"],
                            "source_id": row.get("source_id", ""),
                        })
        logger.info("[Investigation] DB search found %d candidate articles for %s",
                    sum(1 for e in evidence_items if e["evidence_type"] == "internal_article"),
                    investigation_id[:8])
    except Exception as e:
        logger.warning("[Investigation] DB search failed: %s", e)

    # ── Step 3: External fetch (only if internal evidence insufficient) ───
    internal_count = len(evidence_items)
    if internal_count < 3:
        logger.info("[Investigation] Only %d internal items for %s — fetching externally",
                    internal_count, investigation_id[:8])

        # 3a: Gemini for factual research
        try:
            from ai_router import route
            gemini_result = route(
                task_type="research",
                messages=[{"role": "user", "content": (
                    f"Research the following claim and provide ONLY verifiable facts, "
                    f"data, and primary sources. Do NOT provide opinions.\n\n"
                    f"Claim: {claim_text}\n\n"
                    f"For each piece of evidence you find:\n"
                    f"1. State the fact\n"
                    f"2. Cite the original source (who published it, when)\n"
                    f"3. Explain how it can be independently verified\n\n"
                    f"Return JSON array:\n"
                    f'[{{"fact": "...", "source": "...", "verification_method": "..."}}]'
                )}],
                entity="basement_productions",
                prefer_provider="gemini_cli",
            )
            ext_content = gemini_result.get("content", "")
            ext_facts = _extract_json(ext_content, "array")
            for fact in ext_facts[:5]:
                if isinstance(fact, dict) and fact.get("fact"):
                    evidence_items.append({
                        "evidence_type": "external_fetch",
                        "source_description": f"Gemini research: {fact.get('source', 'unknown')[:200]}",
                        "content": fact.get("fact", "")[:2000],
                        "raw_source": fact.get("source", ""),
                    })
        except Exception as e:
            logger.warning("[Investigation] Gemini research failed: %s", e)

        # 3b: Anthropic for analytical research
        try:
            from ai_router import route
            claude_result = route(
                task_type="analyze",
                messages=[{"role": "user", "content": (
                    f"Analyze the following claim from an intelligence perspective. "
                    f"Provide verifiable evidence FOR and AGAINST.\n\n"
                    f"Claim: {claim_text}\n\n"
                    f"Focus on:\n"
                    f"1. Official records or data that confirm or contradict\n"
                    f"2. Historical precedent (has this type of claim been accurate before?)\n"
                    f"3. Known motivations of the sources involved\n"
                    f"4. What evidence is conspicuously ABSENT?\n\n"
                    f"Return JSON array:\n"
                    f'[{{"evidence": "...", "direction": "supports|refutes|neutral", '
                    f'"source_type": "...", "confidence": 0.0-1.0}}]'
                )}],
                entity="basement_productions",
                prefer_provider="claude",
            )
            ana_content = claude_result.get("content", "")
            ana_items = _extract_json(ana_content, "array")
            for item in ana_items[:5]:
                if isinstance(item, dict) and item.get("evidence"):
                    evidence_items.append({
                        "evidence_type": "external_fetch",
                        "source_description": f"Claude analysis: {item.get('source_type', 'analytical')[:200]}",
                        "content": item.get("evidence", "")[:2000],
                        "raw_source": "anthropic_analysis",
                        "direction": item.get("direction", "neutral"),
                    })
        except Exception as e:
            logger.warning("[Investigation] Claude analysis failed: %s", e)

    # ── Step 4: Evaluate each piece of evidence ──────────────────────────
    evaluated_evidence = []
    for ev in evidence_items:
        evaluation = _evaluate_single_evidence(claim_text, ev)
        evaluated_evidence.append({**ev, **evaluation})

    # ── Step 5: Check independence rigorously ─────────────────────────────
    independence_result = _check_independence(claim_text, evaluated_evidence)
    independent_count = independence_result.get("verified_independent_count", 0)

    # ── Step 6: Store evidence in DB ─────────────────────────────────────
    now = _now()
    stored_count = 0
    independent_sources = []

    for i, ev in enumerate(evaluated_evidence):
        ev_id = str(uuid.uuid4())
        is_independent = False
        supports = ev.get("supports_claim")

        # Check if this evidence item is in an independent group
        for group in independence_result.get("independent_groups", []):
            if i in group.get("evidence_indices", []):
                is_independent = True
                if supports is None:
                    supports = group.get("supports_claim")
                break

        try:
            with engine.begin() as conn:
                conn.execute(
                    insert(investigation_evidence).values(
                        id=ev_id,
                        investigation_id=investigation_id,
                        evidence_type=ev.get("evidence_type", "external_fetch"),
                        source_description=ev.get("source_description", "")[:500],
                        content=ev.get("content", "")[:5000],
                        is_independent=is_independent,
                        supports_claim=supports,
                        confidence=ev.get("confidence", 0.5),
                        fetched_at=now,
                    )
                )
            stored_count += 1
            if is_independent and ev.get("is_empirical", False):
                independent_sources.append(ev.get("source_description", "")[:200])
        except Exception as e:
            logger.warning("[Investigation] Failed to store evidence: %s", e)

    # ── Step 7: Update investigation status ──────────────────────────────
    # Count truly independent, empirical sources
    empirical_independent = len(independent_sources)
    new_status = "seeking_evidence"

    if empirical_independent >= 3:
        # Check if evidence predominantly supports or refutes
        supporting = sum(1 for g in independence_result.get("independent_groups", [])
                         if g.get("supports_claim") is True and g.get("is_empirical", False))
        refuting = sum(1 for g in independence_result.get("independent_groups", [])
                       if g.get("supports_claim") is False and g.get("is_empirical", False))

        if supporting >= 3:
            new_status = "verified"
        elif refuting >= 3:
            new_status = "refuted"
        elif supporting + refuting >= 3:
            new_status = "inconclusive"

    with engine.begin() as conn:
        update_vals = {
            "verification_count": empirical_independent,
            "independent_sources_json": json.dumps(independent_sources),
            "updated_at": now,
            "status": new_status,
        }
        if new_status in ("verified", "refuted", "inconclusive"):
            update_vals["resolved_at"] = now
            update_vals["resolution_summary"] = (
                f"Resolved as {new_status} with {empirical_independent} independent "
                f"empirical sources. {independence_result.get('independence_assessment', '')}"
            )
        conn.execute(
            update(investigations)
            .where(investigations.c.id == investigation_id)
            .values(**update_vals)
        )

    stats["evidence_found"] = stored_count
    stats["independent_count"] = empirical_independent
    stats["new_status"] = new_status
    stats["internal_evidence"] = internal_count
    stats["external_evidence"] = len(evidence_items) - internal_count

    logger.info("[Investigation] %s: %d evidence items, %d independent empirical → %s",
                investigation_id[:8], stored_count, empirical_independent, new_status)
    return stats


def _extract_search_keywords(claim_text: str) -> list[str]:
    """Extract meaningful keywords from claim text for DB search."""
    # Remove common stop words and extract significant terms
    stop_words = {
        "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
        "have", "has", "had", "do", "does", "did", "will", "would", "could",
        "should", "may", "might", "shall", "can", "to", "of", "in", "for",
        "on", "with", "at", "by", "from", "as", "into", "through", "during",
        "before", "after", "about", "between", "under", "above", "that",
        "this", "these", "those", "it", "its", "and", "but", "or", "not",
        "no", "so", "if", "than", "too", "very", "just", "also", "more",
        "said", "says", "according", "sources", "officials", "which", "who",
        "what", "when", "where", "how", "why", "all", "each", "every",
        "both", "few", "many", "most", "other", "some", "such", "only",
        "own", "same", "there", "their", "they", "them", "he", "she",
    }
    words = re.findall(r'\b[A-Za-z]{3,}\b', claim_text)
    keywords = []
    seen = set()
    for w in words:
        w_lower = w.lower()
        if w_lower not in stop_words and w_lower not in seen:
            seen.add(w_lower)
            keywords.append(w)
    # Prioritize capitalized words (proper nouns) and longer words
    keywords.sort(key=lambda w: (not w[0].isupper(), -len(w)))
    return keywords[:10]


def _evaluate_single_evidence(claim_text: str, evidence: dict) -> dict:
    """Evaluate a single evidence item for empirical quality and relevance."""
    try:
        from ai_router import route
        result = route(
            task_type="analyze",
            messages=[{"role": "user", "content": (
                f"Claim being investigated: {claim_text[:500]}\n\n"
                f"Evidence to evaluate:\n"
                f"Source: {evidence.get('source_description', 'unknown')}\n"
                f"Content: {evidence.get('content', '')[:1500]}\n"
            )}],
            system=EVIDENCE_EVALUATION_PROMPT,
            entity="basement_productions",
        )
        content = result.get("content", "")
        parsed = _extract_json(content, "object")
        return {
            "is_empirical": parsed.get("is_empirical", False),
            "is_relevant": parsed.get("is_relevant", False),
            "supports_claim": parsed.get("supports_claim"),
            "confidence": max(0.0, min(1.0, parsed.get("confidence", 0.5))),
            "source_type": parsed.get("source_type", "unknown"),
            "likely_original_source": parsed.get("likely_original_source", ""),
        }
    except Exception as e:
        logger.warning("[Investigation] Evidence evaluation failed: %s", e)
        return {
            "is_empirical": False,
            "is_relevant": True,
            "supports_claim": None,
            "confidence": 0.3,
            "source_type": "unknown",
            "likely_original_source": "",
        }


def _check_independence(claim_text: str, evidence_items: list[dict]) -> dict:
    """
    Rigorously check evidence independence using AI.
    Three news articles all quoting the same press release = 1 source, not 3.
    """
    if not evidence_items:
        return {"independent_groups": [], "verified_independent_count": 0,
                "independence_assessment": "No evidence to evaluate"}

    # Build evidence summary for independence check
    evidence_summary = []
    for i, ev in enumerate(evidence_items):
        evidence_summary.append({
            "index": i,
            "type": ev.get("evidence_type", "unknown"),
            "source": ev.get("source_description", "unknown")[:200],
            "content_preview": ev.get("content", "")[:300],
            "likely_original_source": ev.get("likely_original_source", ""),
            "source_type": ev.get("source_type", "unknown"),
        })

    try:
        from ai_router import route
        result = route(
            task_type="analyze",
            messages=[{"role": "user", "content": (
                f"Claim: {claim_text[:500]}\n\n"
                f"Evidence items:\n{json.dumps(evidence_summary, indent=2)}\n\n"
                f"Assess the independence of these evidence items."
            )}],
            system=INDEPENDENCE_CHECK_PROMPT,
            entity="basement_productions",
        )
        content = result.get("content", "")
        parsed = _extract_json(content, "object")

        # Validate the parsed result
        groups = parsed.get("independent_groups", [])
        verified_count = parsed.get("verified_independent_count", 0)
        assessment = parsed.get("independence_assessment", "")

        # Sanity check: verified count cannot exceed number of groups
        if verified_count > len(groups):
            verified_count = len(groups)

        # Only count groups that are empirical
        empirical_groups = [g for g in groups if g.get("is_empirical", False)]
        verified_count = min(verified_count, len(empirical_groups))

        return {
            "independent_groups": groups,
            "verified_independent_count": verified_count,
            "independence_assessment": assessment,
        }
    except Exception as e:
        logger.warning("[Investigation] Independence check failed: %s", e)
        # Fallback: treat each unique evidence_type as independent
        types_seen = set()
        groups = []
        for i, ev in enumerate(evidence_items):
            et = ev.get("evidence_type", "unknown")
            src = ev.get("raw_source", "")
            group_key = f"{et}:{src}"
            if group_key not in types_seen:
                types_seen.add(group_key)
                groups.append({
                    "group_id": len(groups) + 1,
                    "original_source": ev.get("source_description", "unknown"),
                    "evidence_indices": [i],
                    "supports_claim": ev.get("supports_claim"),
                    "is_empirical": ev.get("is_empirical", False),
                })
        empirical = [g for g in groups if g.get("is_empirical", False)]
        return {
            "independent_groups": groups,
            "verified_independent_count": len(empirical),
            "independence_assessment": f"Fallback grouping: {len(groups)} groups, {len(empirical)} empirical",
        }


# ── 5. Process Batch ─────────────────────────────────────────────────────────

def process_batch(max_articles: int = 10, max_investigations_active: int = 50) -> dict:
    """
    Main batch processing loop.

    1. Check capacity — how many investigations are currently active
    2. If at capacity, only run seek_evidence on existing investigations
    3. If under capacity, process new articles (oldest first), parse claims, open investigations
    4. Then run seek_evidence on all active investigations

    Returns stats dict.
    """
    engine = get_db()
    stats = {
        "started_at": _now().isoformat(),
        "articles_processed": 0,
        "claims_extracted": 0,
        "investigations_opened": 0,
        "evidence_rounds": 0,
        "investigations_resolved": 0,
        "errors": [],
    }

    # Count active investigations
    with engine.connect() as conn:
        active_count = conn.execute(
            select(func.count())
            .select_from(investigations)
            .where(investigations.c.status.in_(["open", "seeking_evidence"]))
        ).scalar() or 0

    stats["active_investigations"] = active_count
    remaining_capacity = max(0, max_investigations_active - active_count)

    # ── Process new articles if under capacity ────────────────────────────
    if remaining_capacity > 0:
        unprocessed = get_unprocessed_articles(limit=max_articles)
        for article in unprocessed:
            if remaining_capacity <= 0:
                break
            try:
                claims = parse_claims(article)
                stats["articles_processed"] += 1
                stats["claims_extracted"] += len(claims)

                for claim in claims:
                    if remaining_capacity <= 0:
                        break
                    try:
                        inv_id = open_investigation(claim, article["id"])
                        stats["investigations_opened"] += 1
                        remaining_capacity -= 1
                    except Exception as e:
                        stats["errors"].append(
                            f"open_investigation({article['id'][:8]}): {e}")
            except Exception as e:
                stats["errors"].append(f"parse_claims({article['id'][:8]}): {e}")
    else:
        logger.info("[Investigation] At capacity (%d/%d active) — skipping new articles",
                    active_count, max_investigations_active)

    # ── Run seek_evidence on all active investigations ────────────────────
    with engine.connect() as conn:
        active_rows = conn.execute(
            select(investigations.c.id)
            .where(investigations.c.status.in_(["open", "seeking_evidence"]))
            .order_by(investigations.c.created_at.asc())
        ).fetchall()

    for row in active_rows:
        inv_id = row[0]
        try:
            ev_stats = seek_evidence(inv_id)
            stats["evidence_rounds"] += 1
            if ev_stats.get("new_status") in ("verified", "refuted", "inconclusive"):
                stats["investigations_resolved"] += 1
        except Exception as e:
            stats["errors"].append(f"seek_evidence({inv_id[:8]}): {e}")

    stats["completed_at"] = _now().isoformat()
    logger.info("[Investigation] Batch complete: %d articles, %d claims, "
                "%d opened, %d evidence rounds, %d resolved",
                stats["articles_processed"], stats["claims_extracted"],
                stats["investigations_opened"], stats["evidence_rounds"],
                stats["investigations_resolved"])
    return stats


# ── 6. Expire Stale Investigations ───────────────────────────────────────────

def expire_stale_investigations(max_age_hours: int = 168) -> int:
    """
    Mark investigations older than max_age_hours as 'expired' if still open
    or seeking_evidence. Returns count of expired investigations.
    """
    engine = get_db()
    cutoff = _now() - timedelta(hours=max_age_hours)
    now = _now()

    with engine.begin() as conn:
        result = conn.execute(
            update(investigations)
            .where(
                and_(
                    investigations.c.status.in_(["open", "seeking_evidence"]),
                    investigations.c.created_at < cutoff,
                )
            )
            .values(
                status="expired",
                updated_at=now,
                resolved_at=now,
                resolution_summary=f"Expired after {max_age_hours}h without sufficient verification",
            )
        )
        expired_count = result.rowcount

    if expired_count:
        logger.info("[Investigation] Expired %d stale investigations (>%dh old)",
                    expired_count, max_age_hours)
    return expired_count
