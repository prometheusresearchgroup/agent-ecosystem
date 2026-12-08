"""
composite_scorer.py — Multi-signal production quality scoring.
Adapted from book editor's composite scorer for production pipeline outputs.
"""
import re
from typing import Optional

from voice import score_against_profile


# ── Signal weights (production-adapted) ─────────────────────────────────────

SIGNAL_WEIGHTS = {
    "voice_preservation":     0.30,
    "narrative_coherence":    0.25,
    "format_compliance":      0.20,
    "visual_specificity":     0.15,
    "character_consistency":  0.10,
}

TIER_THRESHOLDS = [(0.90, 4), (0.75, 3), (0.60, 2), (0.40, 1)]
TIER_VERDICTS = {0: "REJECT", 1: "WEAK", 2: "ACCEPTABLE", 3: "STRONG", 4: "PRISTINE"}

# Visual specificity vocabulary
VISUAL_TERMS = {
    "wide", "medium", "close-up", "closeup", "close", "push", "zoom", "orbit", "pan",
    "tilt", "dolly", "tracking", "static", "dissolve", "fade", "cut",
    "left", "right", "center", "frame", "foreground", "background", "midground",
    "bright", "dim", "shadow", "silhouette", "backlit", "warm", "cool",
    "red", "blue", "green", "gold", "silver", "dark", "light", "glow", "neon",
    "seconds", "second", "duration", "slow", "fast", "gradual",
}

# Screenplay format markers
SCREENPLAY_MARKERS = {
    "slugline": re.compile(r'^(INT|EXT|INT/EXT)\.\s+', re.MULTILINE),
    "character_cue": re.compile(r'^[A-Z]{2,}(?:\s+\(CONT\'D\))?$', re.MULTILINE),
    "parenthetical": re.compile(r'^\(.+\)$', re.MULTILINE),
    "transition": re.compile(r'^(FADE|CUT|DISSOLVE)\s', re.MULTILINE),
}

# Video prompt required fields
PROMPT_MARKERS = {
    "est_duration": re.compile(r'Est\.\s*Duration|duration.*\d+s', re.IGNORECASE),
    "prompt_field": re.compile(r'Prompt:', re.IGNORECASE),
    "shot_type": re.compile(r'(WIDE|MEDIUM|CLOSE.?UP|CUTAWAY|INSERT)', re.IGNORECASE),
}


def _tokenize_words(text: str) -> list:
    return re.findall(r"\b[a-zA-Z']+\b", text.lower())


# ── Signal computation ──────────────────────────────────────────────────────

def _sig_voice_preservation(text: str, voice_profile: dict) -> tuple:
    """Score voice preservation. Returns (score_0_to_1, confidence)."""
    if not text.strip() or not voice_profile:
        return 0.5, 0.3
    raw = score_against_profile(text, voice_profile)
    score = max(0.0, min(1.0, raw / 100.0))
    words = len(_tokenize_words(text))
    confidence = min(1.0, words / 200)
    return score, confidence


def _sig_narrative_coherence(text: str, logline: str = "") -> tuple:
    """Check if text advances the story (basic heuristic)."""
    if not text.strip():
        return 0.0, 0.3
    words = _tokenize_words(text)
    # Basic: longer text = more coherent (crude proxy)
    length_score = min(1.0, len(words) / 500)
    # Check for story progression markers
    progression = sum(1 for w in words if w in {
        "then", "next", "after", "because", "therefore", "suddenly",
        "meanwhile", "later", "before", "during", "finally"
    })
    progression_score = min(1.0, progression / 5)
    score = 0.6 * length_score + 0.4 * progression_score
    return score, 0.7


def _sig_format_compliance(text: str, stage: str = "screenplay") -> tuple:
    """Check structural formatting compliance."""
    if not text.strip():
        return 0.0, 0.5

    if stage == "screenplay":
        markers = SCREENPLAY_MARKERS
    elif stage in ("videoprompt", "video_prompt"):
        markers = PROMPT_MARKERS
    else:
        return 0.5, 0.3

    hits = sum(1 for _, pattern in markers.items() if pattern.search(text))
    score = hits / max(len(markers), 1)
    return score, 0.9  # format checks are reliable


def _sig_visual_specificity(text: str) -> tuple:
    """Measure density of concrete visual terms."""
    words = set(_tokenize_words(text))
    if not words:
        return 0.0, 0.3
    visual_count = len(words & VISUAL_TERMS)
    score = min(1.0, visual_count / 8)  # 8+ visual terms = perfect score
    return score, 0.8


def _sig_character_consistency(text: str, character_names: list = None) -> tuple:
    """Check if known characters appear consistently."""
    if not character_names:
        return 0.5, 0.3
    text_lower = text.lower()
    present = sum(1 for name in character_names if name.lower() in text_lower)
    score = present / max(len(character_names), 1)
    return score, 0.6


# ── Public API ──────────────────────────────────────────────────────────────

def classify_tier(composite_score: float) -> int:
    for threshold, tier in TIER_THRESHOLDS:
        if composite_score >= threshold:
            return tier
    return 0


def get_verdict(tier: int) -> str:
    return TIER_VERDICTS.get(tier, "REJECT")


def score_production(
    text: str,
    voice_profile: dict = None,
    logline: str = "",
    stage: str = "screenplay",
    character_names: list = None,
) -> dict:
    """Score a production artifact across five quality signals."""
    signal_funcs = {
        "voice_preservation": lambda: _sig_voice_preservation(text, voice_profile or {}),
        "narrative_coherence": lambda: _sig_narrative_coherence(text, logline),
        "format_compliance": lambda: _sig_format_compliance(text, stage),
        "visual_specificity": lambda: _sig_visual_specificity(text),
        "character_consistency": lambda: _sig_character_consistency(text, character_names),
    }

    signals = {}
    flags = []
    total_effective_weight = 0.0

    for name, func in signal_funcs.items():
        score, confidence = func()
        raw_weight = SIGNAL_WEIGHTS[name]
        effective_weight = raw_weight * confidence
        total_effective_weight += effective_weight
        signals[name] = {
            "score": round(score, 4),
            "confidence": round(confidence, 4),
            "raw_weight": raw_weight,
            "effective_weight": round(effective_weight, 4),
        }

    composite = 0.0
    if total_effective_weight > 0:
        for name, sig in signals.items():
            normalized_weight = sig["effective_weight"] / total_effective_weight
            sig["normalized_weight"] = round(normalized_weight, 4)
            composite += sig["score"] * normalized_weight

    composite = round(max(0.0, min(1.0, composite)), 4)

    if signals["voice_preservation"]["score"] < 0.40:
        flags.append("VOICE_ALERT")
    if signals["format_compliance"]["score"] < 0.50:
        flags.append("FORMAT_ISSUES")

    tier = classify_tier(composite)
    verdict = get_verdict(tier)

    return {
        "composite_score": composite,
        "tier": tier,
        "verdict": verdict,
        "signals": signals,
        "flags": flags,
    }
