"""
AI Audit — Individual Reviewer Functions

Three reviewers + one lead synthesizer:
  accuracy_reviewer  → Claude  (task_type="analyze")
  bias_reviewer      → Gemini  (task_type="bias_check")
  slant_reviewer     → Grok    (task_type="research")
  lead_synthesizer   → Claude  (task_type="coordinate")

All fall back via FALLBACK_CHAIN if primary provider key is not set.
Each returns a structured dict; JSON is parsed from the AI response.
"""
import json
import re
import sys
from pathlib import Path

# Import shared AI Router
_PT_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(_PT_ROOT))
from ai_router import route  # noqa: E402

MAX_CONTENT_LEN = 6000  # characters sent to each reviewer


def _extract_json(text: str) -> dict:
    """Extract the first JSON object from a response string."""
    # Try a code-fenced block first
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1))
        except Exception:
            pass
    # Try raw JSON anywhere in the response
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            pass
    return {}


def _safe_score(val) -> float:
    """Clamp score to 0.0–1.0."""
    try:
        return max(0.0, min(1.0, float(val)))
    except Exception:
        return 0.5


_JSON_FORMAT = """
Return ONLY a JSON object with this exact structure — no other text:
{
  "verdict": "pass" | "warn" | "fail",
  "score": <float 0.0-1.0 where 1.0=no issues, 0.0=critical issues>,
  "summary": "<one paragraph assessment>",
  "flagged_items": ["<specific concern>", ...]
}"""


# ── Reviewer 1: Accuracy ──────────────────────────────────────────────────────

def accuracy_reviewer(entity: str, doc_type: str, subject: str, content: str) -> dict:
    """
    Claude (analyze) — checks factual accuracy, consistency, and logical coherence.
    """
    system = (
        "You are an expert factual accuracy auditor for Wiggleworm Media LLC. "
        "Your job is to review documents for factual errors, internal inconsistencies, "
        "misleading statements, and logical fallacies. Be precise and cite specifics."
        + _JSON_FORMAT
    )
    user = (
        f"AUDIT REQUEST\n"
        f"Entity: {entity}\n"
        f"Document type: {doc_type}\n"
        f"Subject: {subject}\n\n"
        f"CONTENT TO AUDIT:\n{content[:MAX_CONTENT_LEN]}"
        + ("\n[...truncated]" if len(content) > MAX_CONTENT_LEN else "")
    )
    try:
        result = route(
            task_type="analyze",
            messages=[{"role": "user", "content": user}],
            entity=entity,
            system=system,
            max_tokens=1024,
        )
        parsed = _extract_json(result["content"])
        return {
            "reviewer":      "accuracy",
            "task_type":     "analyze",
            "verdict":       parsed.get("verdict", "warn"),
            "score":         _safe_score(parsed.get("score", 0.5)),
            "summary":       parsed.get("summary") or result["content"][:1000],
            "flagged_items": parsed.get("flagged_items", []),
            "raw_response":  result["content"],
            "model_used":    result["model"],
            "provider_used": result["provider"],
            "fallback_used": result["fallback_used"],
            "cost_usd":      result["cost_usd"],
        }
    except Exception as e:
        return {
            "reviewer": "accuracy", "task_type": "analyze",
            "verdict": "error", "score": None,
            "summary": f"Reviewer error: {e}", "flagged_items": [],
            "raw_response": str(e), "model_used": None,
            "provider_used": None, "fallback_used": False, "cost_usd": 0.0,
        }


# ── Reviewer 2: Bias ──────────────────────────────────────────────────────────

def bias_reviewer(entity: str, doc_type: str, subject: str, content: str) -> dict:
    """
    Gemini (bias_check) — checks for ideological bias, unfair framing, one-sided coverage.
    """
    system = (
        "You are an independent bias auditor for Wiggleworm Media LLC. "
        "Review documents for ideological bias, unfair or one-sided framing, "
        "loaded language, and unbalanced presentation of perspectives. "
        "Flag anything that could expose the company to credibility risk."
        + _JSON_FORMAT
    )
    user = (
        f"BIAS AUDIT REQUEST\n"
        f"Entity: {entity}\n"
        f"Document type: {doc_type}\n"
        f"Subject: {subject}\n\n"
        f"CONTENT TO AUDIT:\n{content[:MAX_CONTENT_LEN]}"
        + ("\n[...truncated]" if len(content) > MAX_CONTENT_LEN else "")
    )
    try:
        result = route(
            task_type="bias_check",
            messages=[{"role": "user", "content": user}],
            entity=entity,
            system=system,
            max_tokens=1024,
        )
        parsed = _extract_json(result["content"])
        return {
            "reviewer":      "bias",
            "task_type":     "bias_check",
            "verdict":       parsed.get("verdict", "warn"),
            "score":         _safe_score(parsed.get("score", 0.5)),
            "summary":       parsed.get("summary") or result["content"][:1000],
            "flagged_items": parsed.get("flagged_items", []),
            "raw_response":  result["content"],
            "model_used":    result["model"],
            "provider_used": result["provider"],
            "fallback_used": result["fallback_used"],
            "cost_usd":      result["cost_usd"],
        }
    except Exception as e:
        return {
            "reviewer": "bias", "task_type": "bias_check",
            "verdict": "error", "score": None,
            "summary": f"Reviewer error: {e}", "flagged_items": [],
            "raw_response": str(e), "model_used": None,
            "provider_used": None, "fallback_used": False, "cost_usd": 0.0,
        }


# ── Reviewer 3: Slant ─────────────────────────────────────────────────────────

def slant_reviewer(entity: str, doc_type: str, subject: str, content: str) -> dict:
    """
    Grok (research) — checks for perspective slant, missing context, reputational risk.
    """
    system = (
        "You are a media slant auditor for Wiggleworm Media LLC. "
        "Review content for perspective slants — missing context, cherry-picked data, "
        "narratives that favor specific parties, and reputational risk to the company or its entities. "
        "Consider how this would look to an outside observer or journalist."
        + _JSON_FORMAT
    )
    user = (
        f"SLANT AUDIT REQUEST\n"
        f"Entity: {entity}\n"
        f"Document type: {doc_type}\n"
        f"Subject: {subject}\n\n"
        f"CONTENT TO AUDIT:\n{content[:MAX_CONTENT_LEN]}"
        + ("\n[...truncated]" if len(content) > MAX_CONTENT_LEN else "")
    )
    try:
        result = route(
            task_type="research",
            messages=[{"role": "user", "content": user}],
            entity=entity,
            system=system,
            max_tokens=1024,
        )
        parsed = _extract_json(result["content"])
        return {
            "reviewer":      "slant",
            "task_type":     "research",
            "verdict":       parsed.get("verdict", "warn"),
            "score":         _safe_score(parsed.get("score", 0.5)),
            "summary":       parsed.get("summary") or result["content"][:1000],
            "flagged_items": parsed.get("flagged_items", []),
            "raw_response":  result["content"],
            "model_used":    result["model"],
            "provider_used": result["provider"],
            "fallback_used": result["fallback_used"],
            "cost_usd":      result["cost_usd"],
        }
    except Exception as e:
        return {
            "reviewer": "slant", "task_type": "research",
            "verdict": "error", "score": None,
            "summary": f"Reviewer error: {e}", "flagged_items": [],
            "raw_response": str(e), "model_used": None,
            "provider_used": None, "fallback_used": False, "cost_usd": 0.0,
        }


# ── Lead Synthesizer ──────────────────────────────────────────────────────────

def lead_synthesizer(entity: str, subject: str,
                     accuracy: dict, bias: dict, slant: dict) -> dict:
    """
    Claude (coordinate) — synthesizes all three reviewer findings into a final report.
    """
    system = (
        "You are the Lead Audit Coordinator for Wiggleworm Media LLC. "
        "You receive findings from three specialist reviewers and produce a synthesized audit report. "
        "Your output protects Jonathan (the owner) from legal, reputational, and financial risk."
        "\n\nReturn ONLY a JSON object with this exact structure — no other text:\n"
        "{\n"
        '  "risk_level": "low" | "medium" | "high" | "critical",\n'
        '  "summary": "<2-3 sentence overall assessment>",\n'
        '  "key_concerns": ["<concern 1>", "<concern 2>", ...],\n'
        '  "recommendation": "<clear action: approve | revise | reject | escalate>"\n'
        "}"
    )
    findings_block = json.dumps({
        "accuracy_review": {
            "verdict": accuracy["verdict"], "score": accuracy["score"],
            "summary": accuracy["summary"], "flags": accuracy["flagged_items"],
        },
        "bias_review": {
            "verdict": bias["verdict"], "score": bias["score"],
            "summary": bias["summary"], "flags": bias["flagged_items"],
        },
        "slant_review": {
            "verdict": slant["verdict"], "score": slant["score"],
            "summary": slant["summary"], "flags": slant["flagged_items"],
        },
    }, indent=2)

    user = (
        f"SYNTHESIS REQUEST\n"
        f"Entity: {entity}\n"
        f"Subject: {subject}\n\n"
        f"REVIEWER FINDINGS:\n{findings_block}"
    )
    try:
        result = route(
            task_type="coordinate",
            messages=[{"role": "user", "content": user}],
            entity=entity,
            system=system,
            max_tokens=1024,
        )
        parsed = _extract_json(result["content"])
        risk = parsed.get("risk_level", "medium")
        if risk not in ("low", "medium", "high", "critical"):
            risk = "medium"
        return {
            "risk_level":     risk,
            "summary":        parsed.get("summary", "Synthesis unavailable."),
            "key_concerns":   parsed.get("key_concerns", []),
            "recommendation": parsed.get("recommendation", "review"),
            "raw_response":   result["content"],
            "cost_usd":       result["cost_usd"],
        }
    except Exception as e:
        # Fallback: derive risk from individual verdicts
        fail_count = sum(1 for r in [accuracy, bias, slant] if r["verdict"] == "fail")
        warn_count = sum(1 for r in [accuracy, bias, slant] if r["verdict"] == "warn")
        risk = "high" if fail_count >= 2 else "high" if fail_count == 1 else "medium" if warn_count >= 2 else "low"
        return {
            "risk_level":     risk,
            "summary":        f"Lead synthesis failed ({e}). Derived from individual verdicts.",
            "key_concerns":   [],
            "recommendation": "review",
            "raw_response":   str(e),
            "cost_usd":       0.0,
        }
