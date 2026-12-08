"""
CIA Intel — Bot 4: Source Validator (Claude analyze)

Verifies credibility of events by cross-referencing source reliability,
checking for supporting evidence, and flagging unverifiable claims.
"""
import json
import sys
import os

_PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
if _PT_ROOT not in sys.path:
    sys.path.insert(0, _PT_ROOT)


def validate_sources(events_data: list[dict]) -> dict:
    """
    Validate event credibility based on source quality and evidence.

    Args:
        events_data: events with their article metadata

    Returns:
        dict with validation results per event, flagged items
    """
    from ai_router import route

    # Build validation context
    event_details = []
    for e in events_data[:20]:
        meta = json.loads(e.get("metadata_json") or "{}")
        event_details.append({
            "id": e["id"],
            "summary": e["summary"][:200],
            "category": e["category"],
            "sources": meta.get("sources", []),
            "source_count": e["source_count"],
            "article_count": e["article_count"],
            "confidence": e["confidence"],
            "coordinated_flag": e.get("coordinated_flag", False),
        })

    if not event_details:
        return {"validations": [], "assessment": "No events to validate", "cost_usd": 0}

    prompt = (
        "You are a source credibility analyst. Evaluate these events for reliability.\n\n"
        "Events:\n" + json.dumps(event_details, indent=2) + "\n\n"
        "For each event, assess:\n"
        "1. Source diversity (single source = low confidence, multiple independent = high)\n"
        "2. Source quality (wire services > mainstream > alternative > social)\n"
        "3. Whether claims are verifiable or based on anonymous sources\n"
        "4. Red flags (single anonymous source, state media origin, no corroboration)\n\n"
        "Return JSON: {\"validations\": [{\"event_id\": str, \"credibility\": "
        "\"high\"|\"medium\"|\"low\"|\"unverifiable\", \"reasoning\": str, "
        "\"red_flags\": [str]}], \"overall_assessment\": str}"
    )

    try:
        result = route(
            task_type="analyze",
            messages=[{"role": "user", "content": prompt}],
            entity="basement_productions",
            system="You are an intelligence analyst specializing in source credibility and verification.",
        )
        content = result.get("content", "")
        cost = result.get("cost_usd", 0)

        import re
        match = re.search(r'\{.*\}', content, re.DOTALL)
        if match:
            try:
                parsed = json.loads(match.group(0))
                return {
                    "validations": parsed.get("validations", []),
                    "assessment": parsed.get("overall_assessment", ""),
                    "cost_usd": cost,
                    "model_used": result.get("model"),
                    "provider_used": result.get("provider"),
                }
            except json.JSONDecodeError:
                pass

        return {
            "validations": [],
            "assessment": content[:500],
            "cost_usd": cost,
            "model_used": result.get("model"),
            "provider_used": result.get("provider"),
        }
    except Exception as e:
        return {"validations": [], "assessment": f"Error: {e}", "cost_usd": 0}
