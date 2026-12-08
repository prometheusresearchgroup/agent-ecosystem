"""
CIA Intel — Bot 2: Narrative Scanner (Gemini bias_check)

Detects coordinated messaging patterns across mainstream sources.
Identifies when multiple outlets push identical narratives simultaneously.
"""
import json
import sys
import os

_PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
if _PT_ROOT not in sys.path:
    sys.path.insert(0, _PT_ROOT)


def scan_narratives(events_data: list[dict]) -> dict:
    """
    Analyze events for coordinated narrative patterns.

    Args:
        events_data: list of event dicts with metadata_json containing sources/headlines

    Returns:
        dict with findings: coordinated narratives, suspicious patterns, assessment
    """
    from ai_router import route

    # Build context from events
    event_summaries = []
    for e in events_data[:30]:
        meta = json.loads(e.get("metadata_json") or "{}")
        sources = meta.get("sources", [])
        event_summaries.append(
            f"- [{e['category']}] {e['summary'][:150]} "
            f"(sources: {', '.join(sources[:5])}, articles: {e['article_count']})"
        )

    if not event_summaries:
        return {"findings": [], "assessment": "No events to analyze", "cost_usd": 0}

    prompt = (
        "You are a media intelligence analyst. Analyze these news events for "
        "coordinated messaging patterns — cases where multiple mainstream outlets "
        "push the same narrative simultaneously, which may indicate propaganda, "
        "coordinated PR campaigns, or manufactured consent.\n\n"
        "Events from the past week:\n" + "\n".join(event_summaries) + "\n\n"
        "For each suspicious pattern found, provide:\n"
        "1. The narrative being pushed\n"
        "2. Which sources are coordinated\n"
        "3. Why it's suspicious (timing, identical framing, missing context)\n"
        "4. Confidence level (low/medium/high)\n\n"
        "Return JSON: {\"patterns\": [{\"narrative\": str, \"sources\": [str], "
        "\"suspicion_reason\": str, \"confidence\": str}], "
        "\"overall_assessment\": str}"
    )

    try:
        result = route(
            task_type="bias_check",
            messages=[{"role": "user", "content": prompt}],
            entity="basement_productions",
            system="You are a media intelligence analyst specializing in propaganda detection and coordinated messaging analysis.",
        )
        content = result.get("content", "")
        cost = result.get("cost_usd", 0)

        # Parse JSON from response
        import re
        match = re.search(r'\{.*\}', content, re.DOTALL)
        if match:
            try:
                parsed = json.loads(match.group(0))
                return {
                    "patterns": parsed.get("patterns", []),
                    "assessment": parsed.get("overall_assessment", ""),
                    "cost_usd": cost,
                    "model_used": result.get("model"),
                    "provider_used": result.get("provider"),
                }
            except json.JSONDecodeError:
                pass

        return {
            "patterns": [],
            "assessment": content[:500],
            "cost_usd": cost,
            "model_used": result.get("model"),
            "provider_used": result.get("provider"),
        }
    except Exception as e:
        return {"patterns": [], "assessment": f"Error: {e}", "cost_usd": 0}
