"""
Narrative Regime Detector for Book Editor V2.

Classifies narrative sections into pacing/style regimes based on text metrics.
Adapted from trading bot regime detection — applies statistical classification
to prose instead of market data.

Regimes:
    fast_paced      — short sentences, high dialog, action verbs
    reflective      — long sentences, low dialog, introspective vocabulary
    dense_exposition — low dialog, high proper noun density, long paragraphs
    chaotic         — high variance, tense shifts, POV changes

Uses hysteresis (2-of-3 consecutive agreement) to prevent regime flicker.

Dependencies: stdlib + numpy only. No external API calls.
"""

import re
import math
from collections import Counter
from typing import Optional

import numpy as np

# ---------------------------------------------------------------------------
# Word lists for heuristic classification
# ---------------------------------------------------------------------------

ACTION_VERBS = frozenset({
    "ran", "jumped", "grabbed", "hit", "threw", "pulled", "pushed", "kicked",
    "slammed", "darted", "lunged", "sprinted", "dodged", "swung", "punched",
    "charged", "shoved", "yanked", "bolted", "ducked", "hurled", "ripped",
    "smashed", "tackled", "dove", "leapt", "fired", "shot", "stabbed",
    "crashed", "dragged", "raced", "chased", "fled", "scrambled", "wrestled",
})

INTROSPECTIVE_WORDS = frozenset({
    "felt", "wondered", "thought", "remembered", "realized", "considered",
    "pondered", "reflected", "imagined", "recalled", "sensed", "wished",
    "hoped", "feared", "believed", "understood", "dreamed", "suspected",
    "questioned", "doubted", "contemplated", "mused", "brooded", "yearned",
    "ached", "longed", "reminisced", "meditated", "deliberated", "grieved",
})

POV_PRONOUNS = {"i", "me", "my", "mine", "we", "us", "our",
                "he", "him", "his", "she", "her", "hers",
                "they", "them", "their", "theirs"}

TENSE_MARKERS_PRESENT = frozenset({"is", "are", "am", "do", "does", "has", "goes"})
TENSE_MARKERS_PAST = frozenset({"was", "were", "did", "had", "went", "been"})


# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------

def _split_sentences(text: str) -> list[str]:
    """Split text on sentence-ending punctuation followed by whitespace + capital."""
    parts = re.split(r'(?<=[.!?])\s+(?=[A-Z"\u201c])', text.strip())
    return [s.strip() for s in parts if s.strip()]


def _count_dialog_lines(text: str) -> tuple[int, int]:
    """Count lines that start with or contain dialog markers.

    Returns (dialog_line_count, total_line_count).
    """
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    total = len(lines) if lines else 1
    dialog = sum(
        1 for l in lines
        if l.startswith('"') or l.startswith("\u201c")
        or '"\u00a0' in l or re.search(r'["\u201c][A-Za-z]', l)
    )
    return dialog, total


def _estimate_action_verbs(words: list[str]) -> float:
    """Return fraction of words that are action verbs."""
    if not words:
        return 0.0
    count = sum(1 for w in words if w in ACTION_VERBS)
    return count / len(words)


def _estimate_proper_nouns(text: str) -> float:
    """Estimate proper noun density: capitalized words NOT at sentence start."""
    sentences = _split_sentences(text)
    total_words = 0
    proper_count = 0
    for sent in sentences:
        words = sent.split()
        if len(words) < 2:
            continue
        # Skip first word (always capitalized)
        for w in words[1:]:
            clean = re.sub(r"[^A-Za-z']", "", w)
            if not clean:
                continue
            total_words += 1
            if clean[0].isupper() and len(clean) > 1:
                proper_count += 1
    return proper_count / max(total_words, 1)


def _estimate_tense_shift_ratio(words: list[str]) -> float:
    """Estimate how much the text oscillates between present and past tense."""
    present = sum(1 for w in words if w in TENSE_MARKERS_PRESENT)
    past = sum(1 for w in words if w in TENSE_MARKERS_PAST)
    total = present + past
    if total < 4:
        return 0.0
    minority = min(present, past)
    return minority / total


def _estimate_pov_shifts(text: str) -> float:
    """Estimate POV consistency. Returns ratio of minority POV pronoun class."""
    words = re.findall(r"[a-z]+", text.lower())
    first = sum(1 for w in words if w in {"i", "me", "my", "mine", "we", "us", "our"})
    third = sum(1 for w in words if w in {"he", "him", "his", "she", "her", "hers", "they", "them", "their"})
    total = first + third
    if total < 5:
        return 0.0
    return min(first, third) / total


# ---------------------------------------------------------------------------
# Core public functions
# ---------------------------------------------------------------------------

def compute_section_metrics(text: str) -> dict:
    """Extract statistical metrics from a narrative section.

    Returns dict with keys:
        avg_sentence_length, sentence_length_variance, dialog_ratio,
        action_verb_density, proper_noun_density, paragraph_length_avg,
        introspective_density, tense_shift_ratio, pov_shift_ratio
    """
    sentences = _split_sentences(text)
    sent_lengths = [len(s.split()) for s in sentences] if sentences else [0]
    arr = np.array(sent_lengths, dtype=float)

    mean_len = float(np.mean(arr)) if len(arr) > 0 else 0.0
    std_len = float(np.std(arr)) if len(arr) > 0 else 0.0
    variance_ratio = std_len / mean_len if mean_len > 0 else 0.0

    dialog_count, total_lines = _count_dialog_lines(text)
    dialog_ratio = dialog_count / max(total_lines, 1)

    words_lower = re.findall(r"[a-z]+", text.lower())
    action_density = _estimate_action_verbs(words_lower)
    proper_density = _estimate_proper_nouns(text)

    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    para_lengths = [len(p.split()) for p in paragraphs] if paragraphs else [0]
    para_avg = float(np.mean(para_lengths))

    introspective_count = sum(1 for w in words_lower if w in INTROSPECTIVE_WORDS)
    introspective_density = introspective_count / max(len(words_lower), 1)

    tense_ratio = _estimate_tense_shift_ratio(words_lower)
    pov_ratio = _estimate_pov_shifts(text)

    return {
        "avg_sentence_length": round(mean_len, 2),
        "sentence_length_variance": round(variance_ratio, 3),
        "dialog_ratio": round(dialog_ratio, 3),
        "action_verb_density": round(action_density, 4),
        "proper_noun_density": round(proper_density, 4),
        "paragraph_length_avg": round(para_avg, 1),
        "introspective_density": round(introspective_density, 4),
        "tense_shift_ratio": round(tense_ratio, 3),
        "pov_shift_ratio": round(pov_ratio, 3),
    }


def classify_regime(metrics: dict) -> tuple[str, float]:
    """Classify a single section into a narrative regime.

    Returns (regime_name, confidence) where confidence is 0.0-1.0.
    """
    scores: dict[str, float] = {
        "fast_paced": 0.0,
        "reflective": 0.0,
        "dense_exposition": 0.0,
        "chaotic": 0.0,
    }

    avg_sl = metrics.get("avg_sentence_length", 15)
    var = metrics.get("sentence_length_variance", 0.3)
    dr = metrics.get("dialog_ratio", 0.1)
    av = metrics.get("action_verb_density", 0.0)
    pn = metrics.get("proper_noun_density", 0.0)
    intro = metrics.get("introspective_density", 0.0)
    tense = metrics.get("tense_shift_ratio", 0.0)
    pov = metrics.get("pov_shift_ratio", 0.0)

    # fast_paced: short sentences, high dialog, action verbs
    if avg_sl < 15:
        scores["fast_paced"] += 0.35
    elif avg_sl < 20:
        scores["fast_paced"] += 0.15
    if dr > 0.3:
        scores["fast_paced"] += 0.35
    elif dr > 0.2:
        scores["fast_paced"] += 0.15
    if av > 0.05:
        scores["fast_paced"] += 0.30
    elif av > 0.02:
        scores["fast_paced"] += 0.15

    # reflective: long sentences, low dialog, introspective vocabulary
    if avg_sl > 25:
        scores["reflective"] += 0.30
    elif avg_sl > 20:
        scores["reflective"] += 0.15
    if dr < 0.1:
        scores["reflective"] += 0.25
    elif dr < 0.15:
        scores["reflective"] += 0.10
    if intro > 0.02:
        scores["reflective"] += 0.30
    elif intro > 0.01:
        scores["reflective"] += 0.15
    # Bonus for low action
    if av < 0.01:
        scores["reflective"] += 0.15

    # dense_exposition: low dialog, high proper nouns, long paragraphs
    if dr < 0.15:
        scores["dense_exposition"] += 0.25
    if pn > 0.03:
        scores["dense_exposition"] += 0.35
    elif pn > 0.015:
        scores["dense_exposition"] += 0.15
    para = metrics.get("paragraph_length_avg", 50)
    if para > 100:
        scores["dense_exposition"] += 0.25
    elif para > 60:
        scores["dense_exposition"] += 0.15

    # chaotic: high variance, tense shifts, POV changes
    if var > 0.8:
        scores["chaotic"] += 0.35
    elif var > 0.5:
        scores["chaotic"] += 0.15
    if tense > 0.25:
        scores["chaotic"] += 0.30
    elif tense > 0.15:
        scores["chaotic"] += 0.15
    if pov > 0.2:
        scores["chaotic"] += 0.35
    elif pov > 0.1:
        scores["chaotic"] += 0.15

    # Pick winner
    best = max(scores, key=scores.get)  # type: ignore[arg-type]
    best_score = scores[best]
    total = sum(scores.values())
    confidence = best_score / total if total > 0 else 0.25

    return best, round(min(confidence, 1.0), 3)


def detect_regimes(chapters: list[dict]) -> list[dict]:
    """Classify regimes across a sequence of chapters with hysteresis.

    Args:
        chapters: list of {"chapter_number": int, "text": str} dicts,
                  ordered by chapter_number.

    Returns:
        list of {"chapter_number": int, "regime": str, "metrics": dict,
                 "confidence": float} dicts.

    Hysteresis rule: a regime change is only committed when 2 of the last 3
    raw classifications agree on the new regime.
    """
    if not chapters:
        return []

    # First pass: raw classification
    raw_results = []
    for ch in chapters:
        metrics = compute_section_metrics(ch.get("text", ""))
        regime, confidence = classify_regime(metrics)
        raw_results.append({
            "chapter_number": ch.get("chapter_number", 0),
            "raw_regime": regime,
            "metrics": metrics,
            "confidence": confidence,
        })

    # Second pass: hysteresis smoothing
    smoothed: list[dict] = []
    current_regime: Optional[str] = None

    for i, raw in enumerate(raw_results):
        candidate = raw["raw_regime"]

        if current_regime is None:
            # First chapter — accept raw
            current_regime = candidate
        else:
            # Look at window of up to 3 most recent raw classifications
            # (including current)
            window_start = max(0, i - 2)
            window = [raw_results[j]["raw_regime"] for j in range(window_start, i + 1)]
            counts = Counter(window)

            # Require 2 of 3 to agree on candidate for regime change
            if candidate != current_regime:
                if counts.get(candidate, 0) >= 2:
                    current_regime = candidate
                # else: stick with current regime (hysteresis holds)

        smoothed.append({
            "chapter_number": raw["chapter_number"],
            "regime": current_regime,
            "metrics": raw["metrics"],
            "confidence": raw["confidence"],
        })

    return smoothed


def get_regime_weight_adjustments(regime: str) -> dict:
    """Return composite scorer weight adjustments for the given regime.

    These multipliers are applied to the base scoring weights so that
    metrics unreliable in a given regime are down-weighted and metrics
    that are most meaningful are amplified.

    Returns dict with keys: voice, thesis, readability, pacing, continuity.
    """
    adjustments = {
        "fast_paced": {
            "voice": 1.2,
            "thesis": 0.8,
            "readability": 1.0,
            "pacing": 1.3,
            "continuity": 1.0,
        },
        "reflective": {
            "voice": 1.5,
            "thesis": 1.0,
            "readability": 0.8,
            "pacing": 0.7,
            "continuity": 1.2,
        },
        "dense_exposition": {
            "voice": 0.8,
            "thesis": 1.2,
            "readability": 1.2,
            "pacing": 0.9,
            "continuity": 1.1,
        },
        "chaotic": {
            "voice": 1.0,
            "thesis": 0.5,
            "readability": 0.5,
            "pacing": 0.6,
            "continuity": 0.5,
        },
    }
    return adjustments.get(regime, {
        "voice": 1.0, "thesis": 1.0, "readability": 1.0,
        "pacing": 1.0, "continuity": 1.0,
    })
