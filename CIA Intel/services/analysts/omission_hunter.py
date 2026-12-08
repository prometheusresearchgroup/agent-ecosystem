"""
CIA Intel — Bot 3: Omission Hunter (Grok research + x_search)

Finds stories that SHOULD be covered but are missing from mainstream sources.
Uses Grok's x_search capability to find underreported events.
"""
import json
import sys
import os

_PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
if _PT_ROOT not in sys.path:
    sys.path.insert(0, _PT_ROOT)


def hunt_omissions(events_data: list[dict], x_signals: list[dict] = None) -> dict:
    """
    Identify potentially underreported or omitted stories.

    Args:
        events_data: current events from our database
        x_signals: optional X/social media signals from x_search connector

    Returns:
        dict with omissions found, assessment, and confidence levels
    """
    from ai_router import route

    # Summarize current coverage
    categories = {}
    for e in events_data:
        cat = e.get("category", "other")
        categories.setdefault(cat, []).append(e["summary"][:100])

    coverage_summary = ""
    for cat, summaries in categories.items():
        coverage_summary += f"\n{cat.upper()} ({len(summaries)} events):\n"
        for s in summaries[:5]:
            coverage_summary += f"  - {s}\n"

    prompt = (
        "You are an intelligence analyst specializing in information gaps. "
        "Review what mainstream news is covering and identify what might be MISSING.\n\n"
        "Current coverage:\n" + coverage_summary + "\n"
        "Look for:\n"
        "1. Geographic blind spots (regions with no coverage)\n"
        "2. Topics conspicuously absent (ongoing conflicts, economic crises)\n"
        "3. Stories that were covered briefly then disappeared\n"
        "4. Events in social media not picked up by mainstream\n\n"
        "Return JSON: {\"omissions\": [{\"topic\": str, \"region\": str, "
        "\"why_significant\": str, \"confidence\": str, "
        "\"search_queries\": [str]}], \"assessment\": str}"
    )

    try:
        result = route(
            task_type="research",
            messages=[{"role": "user", "content": prompt}],
            entity="basement_productions",
            system="You are a geopolitical intelligence analyst who specializes in finding what the news is NOT covering.",
        )
        content = result.get("content", "")
        cost = result.get("cost_usd", 0)

        import re
        match = re.search(r'\{.*\}', content, re.DOTALL)
        if match:
            try:
                parsed = json.loads(match.group(0))
                return {
                    "omissions": parsed.get("omissions", []),
                    "assessment": parsed.get("assessment", ""),
                    "cost_usd": cost,
                    "model_used": result.get("model"),
                    "provider_used": result.get("provider"),
                }
            except json.JSONDecodeError:
                pass

        return {
            "omissions": [],
            "assessment": content[:500],
            "cost_usd": cost,
            "model_used": result.get("model"),
            "provider_used": result.get("provider"),
        }
    except Exception as e:
        return {"omissions": [], "assessment": f"Error: {e}", "cost_usd": 0}
