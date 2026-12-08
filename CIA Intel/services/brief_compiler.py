"""
CIA Intel — Bot 5: Brief Compiler (Claude coordinate)

Compiles the weekly intelligence brief from:
- Event summaries grouped by category
- Correlation findings
- Propaganda detection results
- Narrative analysis
- Omission findings
"""
import json
import sys
import os
import uuid
from datetime import datetime, timezone, timedelta

from sqlalchemy import select, func, and_, desc

from db.session import get_db
from db.schema import events, correlations, analyses, intel_briefs, provenance

_PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
if _PT_ROOT not in sys.path:
    sys.path.insert(0, _PT_ROOT)


def _now():
    return datetime.now(timezone.utc)


def _repair_truncated_json(text: str) -> dict:
    """Attempt to repair truncated JSON by closing open brackets/braces."""
    import re
    # Count open brackets/braces
    opens = []
    in_string = False
    escape = False
    for c in text:
        if escape:
            escape = False
            continue
        if c == '\\':
            escape = True
            continue
        if c == '"' and not escape:
            in_string = not in_string
            continue
        if in_string:
            continue
        if c in ('{', '['):
            opens.append(c)
        elif c == '}' and opens and opens[-1] == '{':
            opens.pop()
        elif c == ']' and opens and opens[-1] == '[':
            opens.pop()

    # Build closing sequence
    closers = {'[': ']', '{': '}'}
    suffix = ''.join(closers[o] for o in reversed(opens))

    # Trim to last complete value (find last complete key-value or array element)
    # Remove trailing partial string/number
    trimmed = re.sub(r',\s*"[^"]*$', '', text)  # trailing partial key
    trimmed = re.sub(r',\s*$', '', trimmed)       # trailing comma
    trimmed = re.sub(r':\s*"[^"]*$', ': null', trimmed)  # trailing partial value
    trimmed = re.sub(r':\s*$', ': null', trimmed)  # trailing colon with no value

    # Recount after trimming
    opens2 = []
    in_string2 = False
    escape2 = False
    for c in trimmed:
        if escape2:
            escape2 = False
            continue
        if c == '\\':
            escape2 = True
            continue
        if c == '"' and not escape2:
            in_string2 = not in_string2
            continue
        if in_string2:
            continue
        if c in ('{', '['):
            opens2.append(c)
        elif c == '}' and opens2 and opens2[-1] == '{':
            opens2.pop()
        elif c == ']' and opens2 and opens2[-1] == '[':
            opens2.pop()

    suffix2 = ''.join(closers[o] for o in reversed(opens2))
    repaired = trimmed + suffix2

    try:
        return json.loads(repaired)
    except json.JSONDecodeError:
        return {"raw_brief": text}


def compile_brief() -> dict:
    """
    Compile a weekly intelligence brief from all available data.
    Returns the brief dict and saves to DB.
    """
    engine = get_db()
    now = _now()
    week_end = now
    week_start = now - timedelta(days=1)  # Daily brief — last 24 hours

    # ── Gather data ──────────────────────────────────────────────────────────
    with engine.connect() as conn:
        # Events by category
        event_rows = conn.execute(
            select(events)
            .where(and_(
                events.c.dismissed == False,
                events.c.last_updated >= week_start,
            ))
            .order_by(desc(events.c.confidence))
        ).mappings().all()

        # Correlations
        corr_rows = conn.execute(
            select(correlations)
            .where(correlations.c.discovered_at >= week_start)
            .order_by(desc(correlations.c.confidence))
            .limit(50)
        ).mappings().all()

        # Analyses
        analysis_rows = conn.execute(
            select(analyses)
            .where(analyses.c.created_at >= week_start)
            .order_by(desc(analyses.c.created_at))
        ).mappings().all()

        # Provenance records
        prov_rows = conn.execute(
            select(provenance)
            .where(provenance.c.created_at >= week_start)
            .order_by(desc(provenance.c.created_at))
            .limit(20)
        ).mappings().all()

    events_data = [dict(e) for e in event_rows]
    corrs_data = [dict(c) for c in corr_rows]
    analysis_data = [dict(a) for a in analysis_rows]
    prov_data = [dict(p) for p in prov_rows]

    # Group events by category
    by_category = {}
    for e in events_data:
        cat = e["category"]
        by_category.setdefault(cat, []).append(e)

    # Extract analysis results
    narrative_findings = []
    omission_findings = []
    propaganda_findings = []
    for a in analysis_data:
        result = json.loads(a.get("result_json") or "{}")
        if a["analysis_type"] == "narrative_scan":
            narrative_findings.extend(result.get("patterns", []))
        elif a["analysis_type"] == "omission_hunt":
            omission_findings.extend(result.get("omissions", []))
        elif a["analysis_type"] == "propaganda_check":
            propaganda_findings.append(result)

    # ── Build context for AI compiler ────────────────────────────────────────
    context_parts = []

    context_parts.append(f"PERIOD: {week_start.strftime('%Y-%m-%d')} to {week_end.strftime('%Y-%m-%d')}")
    context_parts.append(f"TOTAL EVENTS: {len(events_data)}")
    context_parts.append(f"CORRELATIONS: {len(corrs_data)}")

    for cat, cat_events in sorted(by_category.items(), key=lambda x: -len(x[1])):
        context_parts.append(f"\n--- {cat.upper()} ({len(cat_events)} events) ---")
        for e in cat_events[:10]:
            meta = json.loads(e.get("metadata_json") or "{}")
            sources = meta.get("sources", [])
            context_parts.append(
                f"  [{e['confidence']:.0%}] {e['summary'][:150]} "
                f"(sources: {', '.join(sources[:3])})"
            )

    if narrative_findings:
        context_parts.append("\n--- COORDINATED MESSAGING ALERTS ---")
        for p in narrative_findings[:5]:
            context_parts.append(f"  ! {p.get('narrative', '')[:150]} ({p.get('confidence', '')})")

    if omission_findings:
        context_parts.append("\n--- COVERAGE GAPS ---")
        for o in omission_findings[:5]:
            context_parts.append(f"  ? {o.get('topic', '')}: {o.get('why_significant', '')[:100]}")

    if propaganda_findings:
        for pf in propaganda_findings[:1]:
            echoes = pf.get("state_media_echoes", [])
            if echoes:
                context_parts.append(f"\n--- PROPAGANDA WATCH ({len(echoes)} state media echoes) ---")
                for echo in echoes[:5]:
                    context_parts.append(
                        f"  ! {echo.get('state_source', '')}: \"{echo.get('state_headline', '')[:80]}\" "
                        f"→ echoed by {echo.get('mainstream_source', '')}"
                    )

    # Provenance findings
    spin_events = [p for p in prov_data if p.get("spin_detected")]
    if prov_data:
        context_parts.append(f"\n--- SOURCE PROVENANCE ({len(prov_data)} events traced, {len(spin_events)} with spin) ---")
        for p in prov_data[:10]:
            mutations = json.loads(p.get("narrative_mutations_json") or "[]")
            context_parts.append(
                f"  Event: {(p.get('source_event') or '')[:100]}\n"
                f"    Primary source: {p.get('primary_source_type', '?')} — {p.get('primary_source_name', '?')}\n"
                f"    Source document: {p.get('source_document') or 'none'}\n"
                f"    Cited accurately: {p.get('cited_accurately', 'N/A')}\n"
                f"    Mutations: {len(mutations)} outlets tracked"
                f"{', SPIN DETECTED' if p.get('spin_detected') else ''}"
            )
            if p.get("citation_issues"):
                context_parts.append(f"    ⚠ Citation issues: {p['citation_issues'][:150]}")

    full_context = "\n".join(context_parts)

    # ── AI Brief Compilation ─────────────────────────────────────────────────
    prompt = (
        "You are the CIA Intelligence Director for Basement Productions. "
        "Compile a structured intelligence brief from this week's data.\n\n"
        "Raw intelligence:\n" + full_context + "\n\n"
        "Produce a structured brief in JSON with these sections:\n"
        "1. \"executive_summary\" — 2-3 paragraph overview of the week\n"
        "2. \"key_developments\" — top 5-10 most significant events with analysis\n"
        "3. \"threat_matrix\" — emerging threats categorized by region/type\n"
        "4. \"propaganda_alerts\" — coordinated messaging and state media echoes\n"
        "5. \"coverage_gaps\" — stories that should be getting more attention\n"
        "6. \"correlation_highlights\" — non-obvious connections between events\n"
        "7. \"provenance_findings\" — source events vs reported narratives, citation accuracy, spin analysis\n"
        "8. \"outlook\" — what to watch for next week\n\n"
        "Each key_development should have: headline, category, significance (1-10), analysis, sources.\n"
        "Write in an authoritative intelligence briefing style — concise, factual, analytical."
    )

    brief_json = None
    cost = 0

    try:
        from ai_router import route
        result = route(
            task_type="coordinate",
            messages=[{"role": "user", "content": prompt}],
            entity="basement_productions",
            system="You are the CIA Intelligence Director for Basement Productions, compiling the weekly Black Ops / Grey Man Intel Report.",
            memory_context=True,
            memory_tiers=["master", "project"],
            memory_tier_names=["cia_intel"],
        )
        content = result.get("content", "")
        cost = result.get("cost_usd", 0)

        import re
        # Strip code fences (```json ... ```)
        clean = re.sub(r'^```(?:json)?\s*', '', content.strip())
        clean = re.sub(r'```\s*$', '', clean.strip())

        # Try full parse first
        try:
            brief_json = json.loads(clean)
        except json.JSONDecodeError:
            # Try extracting the outermost JSON object
            match = re.search(r'\{', clean)
            if match:
                start = match.start()
                depth = 0
                last_valid = 0
                for i, c in enumerate(clean[start:]):
                    if c == '{': depth += 1
                    elif c == '}':
                        depth -= 1
                        if depth == 0:
                            last_valid = start + i + 1
                            break
                if last_valid > 0:
                    try:
                        brief_json = json.loads(clean[start:last_valid])
                    except json.JSONDecodeError:
                        brief_json = {"raw_brief": content}
                else:
                    # Truncated JSON — try to close it
                    brief_json = _repair_truncated_json(clean[start:])
            else:
                brief_json = {"raw_brief": content}

    except Exception as e:
        brief_json = {
            "executive_summary": f"Brief compilation error: {e}",
            "key_developments": [{"headline": e["summary"], "category": e["category"]}
                                  for e in events_data[:10]],
            "error": str(e),
        }

    # ── Save brief to DB ─────────────────────────────────────────────────────
    brief_id = str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(intel_briefs.insert().values(
            id=brief_id,
            week_start=week_start,
            week_end=week_end,
            brief_json=json.dumps(brief_json),
            status="compiled",
            total_events=len(events_data),
            total_correlations=len(corrs_data),
            total_cost_usd=cost,
            created_at=now,
            compiled_at=now,
        ))

    return {
        "brief_id": brief_id,
        "week": f"{week_start.strftime('%Y-%m-%d')} to {week_end.strftime('%Y-%m-%d')}",
        "events": len(events_data),
        "correlations": len(corrs_data),
        "cost_usd": cost,
        "status": "compiled",
    }
