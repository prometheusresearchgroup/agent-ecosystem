"""
ml_gate.py — Rule-based edit filtering gate with ML upgrade path.

Lightweight gatekeeper that decides whether an edit proposal should
PASS (auto-approvable), be FLAGGED for review, or BLOCKED.

Phase 1: Pure rule-based logic using composite score + voice score + kill conditions.
Phase 2 (future): After 100+ approved/rejected edits, train XGBoost classifier.

Dependencies: stdlib only. No external API calls.
"""
from typing import Optional


# Gate decision constants
PASS = "PASS"
FLAG = "FLAG_FOR_REVIEW"
BLOCK = "BLOCK"


# Kill conditions: any of these forces BLOCK regardless of scores
KILL_CONDITIONS = {
    "VOICE_ALERT",
    "EXTREME_LENGTH_CHANGE",
    "ALL_CONFIDENCE_ZERO",
}


def extract_features(
    composite_result: dict,
    proposal_type: str,
    learner_multiplier: float = 1.0,
    chapter_regime: str = "reflective",
) -> dict:
    """Extract gate features from a composite scoring result.

    Args:
        composite_result: Output from composite_scorer.score_edit()
        proposal_type: CUT, THESIS, GRAMMAR, etc.
        learner_multiplier: From live_learner.get_multiplier()
        chapter_regime: From regime_detector

    Returns:
        Feature dict for gate evaluation.
    """
    signals = composite_result.get("signals", {})
    voice_sig = signals.get("voice_preservation", {})
    thesis_sig = signals.get("thesis_alignment", {})

    return {
        "composite_score": composite_result.get("composite_score", 0.0),
        "tier": composite_result.get("tier", 0),
        "voice_score": voice_sig.get("score", 0.0),
        "voice_confidence": voice_sig.get("confidence", 0.0),
        "thesis_alignment": thesis_sig.get("score", 0.0),
        "proposal_type": proposal_type,
        "learner_multiplier": learner_multiplier,
        "chapter_regime": chapter_regime,
        "flags": composite_result.get("flags", []),
        "has_kill_condition": bool(set(composite_result.get("flags", [])) & KILL_CONDITIONS),
    }


def evaluate(features: dict) -> dict:
    """Run the gate evaluation on extracted features.

    Returns:
        {
            "decision": "PASS" | "FLAG_FOR_REVIEW" | "BLOCK",
            "reason": str,
            "adjusted_tier": int,
        }
    """
    # Kill condition check
    if features.get("has_kill_condition"):
        kill_flags = set(features.get("flags", [])) & KILL_CONDITIONS
        return {
            "decision": BLOCK,
            "reason": f"Kill condition triggered: {', '.join(kill_flags)}",
            "adjusted_tier": 0,
        }

    composite = features.get("composite_score", 0.0)
    voice = features.get("voice_score", 0.0)
    multiplier = features.get("learner_multiplier", 1.0)

    # Apply learner multiplier to composite score for tier adjustment
    adjusted = min(1.0, composite * multiplier)

    # Determine adjusted tier
    if adjusted >= 0.90:
        adj_tier = 4
    elif adjusted >= 0.75:
        adj_tier = 3
    elif adjusted >= 0.60:
        adj_tier = 2
    elif adjusted >= 0.40:
        adj_tier = 1
    else:
        adj_tier = 0

    # Gate rules (Phase 1)
    # PASS: high composite + adequate voice
    if adjusted >= 0.75 and voice >= 0.70:
        return {
            "decision": PASS,
            "reason": f"Composite {adjusted:.2f} >= 0.75, voice {voice:.2f} >= 0.70",
            "adjusted_tier": adj_tier,
        }

    # FLAG: borderline composite or voice
    if adjusted >= 0.60 and voice >= 0.50:
        return {
            "decision": FLAG,
            "reason": f"Borderline: composite {adjusted:.2f}, voice {voice:.2f}",
            "adjusted_tier": adj_tier,
        }

    # BLOCK: everything else
    return {
        "decision": BLOCK,
        "reason": f"Below thresholds: composite {adjusted:.2f}, voice {voice:.2f}",
        "adjusted_tier": adj_tier,
    }


def gate_proposal(
    composite_result: dict,
    proposal_type: str,
    learner_multiplier: float = 1.0,
    chapter_regime: str = "reflective",
) -> dict:
    """Full gate pipeline: extract features -> evaluate -> return decision.

    Convenience wrapper combining extract_features() and evaluate().
    """
    features = extract_features(
        composite_result, proposal_type, learner_multiplier, chapter_regime,
    )
    result = evaluate(features)
    result["features"] = features
    return result
