"""
composite_scorer.py — Multi-signal edit quality aggregation with confidence dampening.

Adapted from the trading bot's composite_score.py pattern. Computes six independent
quality signals for each edit proposal and aggregates them into a weighted composite
score. Short texts trigger confidence dampening, which re-normalizes weights so that
unreliable signals carry less influence.

Signals:
  1. voice_preservation (25%) — via voice.py score_against_profile()
  2. thesis_alignment   (25%) — SequenceMatcher similarity to thesis statement
  3. readability_delta   (15%) — Flesch-Kincaid before/after
  4. information_preservation (15%) — proper noun / named entity retention
  5. narrative_flow      (10%) — sentence boundary alignment + transition words
  6. word_economy        (10%) — word count reduction ratio
"""
import re
import math
from difflib import SequenceMatcher
from typing import Optional

from core.voice import score_against_profile


# ── Constants ────────────────────────────────────────────────────────────────

SIGNAL_WEIGHTS = {
    "voice_preservation": 0.25,
    "thesis_alignment": 0.25,
    "readability_delta": 0.15,
    "information_preservation": 0.15,
    "narrative_flow": 0.10,
    "word_economy": 0.10,
}

TIER_THRESHOLDS = [(0.90, 4), (0.75, 3), (0.60, 2), (0.40, 1)]
TIER_VERDICTS = {0: "KILL", 1: "WEAK", 2: "ACCEPTABLE", 3: "STRONG", 4: "PRISTINE"}

MIN_WORDS_FOR_CONFIDENCE = 20

TRANSITION_WORDS = {
    "however", "moreover", "furthermore", "meanwhile", "nevertheless",
    "consequently", "therefore", "additionally", "although", "instead",
    "regardless", "similarly", "likewise", "accordingly", "besides",
    "still", "yet", "then", "thus", "hence", "also", "finally",
}


# ── Helpers ──────────────────────────────────────────────────────────────────

def _tokenize_words(text: str) -> list:
    """Extract lowercase word tokens."""
    return re.findall(r"\b[a-zA-Z']+\b", text.lower())


def _tokenize_sentences(text: str) -> list:
    """Split text into sentences."""
    sentences = re.split(r'(?<=[.!?])\s+', text.strip())
    return [s for s in sentences if s.strip()]


def _count_syllables(word: str) -> int:
    """Estimate syllable count using a vowel-group heuristic."""
    word = word.lower().rstrip("e")
    if not word:
        return 1
    count = len(re.findall(r'[aeiouy]+', word))
    return max(count, 1)


def _flesch_kincaid(text: str) -> float:
    """Compute Flesch-Kincaid reading ease score (0-100+).
    Formula: 206.835 - 1.015*(words/sentences) - 84.6*(syllables/words)
    """
    words = _tokenize_words(text)
    sentences = _tokenize_sentences(text)
    if not words or not sentences:
        return 50.0  # neutral default
    total_syllables = sum(_count_syllables(w) for w in words)
    wps = len(words) / max(len(sentences), 1)
    spw = total_syllables / max(len(words), 1)
    return 206.835 - 1.015 * wps - 84.6 * spw


def _extract_proper_nouns(text: str) -> set:
    """Extract capitalized words that are likely proper nouns or named entities.
    Skips sentence-starting capitals by checking mid-sentence position."""
    sentences = _tokenize_sentences(text)
    proper = set()
    for sent in sentences:
        words = sent.split()
        for i, w in enumerate(words):
            clean = re.sub(r'[^a-zA-Z]', '', w)
            if clean and clean[0].isupper() and len(clean) > 1:
                if i > 0:  # not sentence-start
                    proper.add(clean.lower())
                elif len(clean) > 1 and clean.isupper():
                    proper.add(clean.lower())  # acronyms anywhere
    return proper


# ── Signal Computation ───────────────────────────────────────────────────────

def _sig_voice_preservation(proposed_text: str, voice_profile: dict) -> tuple:
    """Returns (score_0_to_1, confidence_0_to_1)."""
    if not proposed_text.strip():
        return 1.0, 0.5  # deletion — no proposed text to score
    raw = score_against_profile(proposed_text, voice_profile)
    score = max(0.0, min(1.0, raw / 100.0))
    words = len(_tokenize_words(proposed_text))
    confidence = 1.0 if words >= MIN_WORDS_FOR_CONFIDENCE else words / MIN_WORDS_FOR_CONFIDENCE
    return score, confidence


def _sig_thesis_alignment(proposed_text: str, thesis: str) -> tuple:
    """Cosine-proxy via SequenceMatcher ratio against thesis statement."""
    if not thesis.strip() or not proposed_text.strip():
        return 0.5, 0.3
    ratio = SequenceMatcher(None, proposed_text.lower(), thesis.lower()).ratio()
    # Scale: 0.0 ratio -> 0.0, 0.3+ ratio -> 1.0 (most edits won't literally match thesis)
    score = min(1.0, ratio / 0.30)
    words = len(_tokenize_words(proposed_text))
    confidence = 1.0 if words >= MIN_WORDS_FOR_CONFIDENCE else words / MIN_WORDS_FOR_CONFIDENCE
    return score, confidence


def _sig_readability_delta(original_text: str, proposed_text: str) -> tuple:
    """Positive delta = more readable proposed text. Normalized to 0-1."""
    fk_orig = _flesch_kincaid(original_text)
    fk_prop = _flesch_kincaid(proposed_text) if proposed_text.strip() else fk_orig
    delta = fk_prop - fk_orig  # positive = more readable
    # Clamp to [-30, +30], then normalize: -30 -> 0.0, 0 -> 0.5, +30 -> 1.0
    clamped = max(-30.0, min(30.0, delta))
    score = (clamped + 30.0) / 60.0
    words = len(_tokenize_words(original_text))
    confidence = 1.0 if words >= MIN_WORDS_FOR_CONFIDENCE else words / MIN_WORDS_FOR_CONFIDENCE
    return score, confidence


def _sig_information_preservation(original_text: str, proposed_text: str) -> tuple:
    """Ratio of original proper nouns retained in proposed text."""
    orig_entities = _extract_proper_nouns(original_text)
    if not orig_entities:
        return 1.0, 0.5  # no entities to lose
    if not proposed_text.strip():
        return 0.0, 0.8  # deletion loses all entities
    prop_entities = _extract_proper_nouns(proposed_text)
    prop_words_lower = set(_tokenize_words(proposed_text))
    retained = sum(1 for e in orig_entities if e in prop_entities or e in prop_words_lower)
    score = retained / len(orig_entities)
    confidence = min(1.0, len(orig_entities) / 3.0)  # more entities = more confident
    return score, confidence


def _sig_narrative_flow(original_text: str, proposed_text: str) -> tuple:
    """Check sentence boundary alignment and transition word presence."""
    if not proposed_text.strip():
        return 0.5, 0.4  # deletion — neutral
    score = 0.0
    components = 0

    # Check if proposed text starts on a sentence boundary
    stripped = proposed_text.strip()
    if stripped and stripped[0].isupper():
        score += 0.35
    components += 1

    # Check if proposed text ends on a sentence boundary
    if stripped and stripped[-1] in '.!?':
        score += 0.35
    components += 1

    # Check for transition words
    words = set(_tokenize_words(proposed_text))
    has_transition = bool(words & TRANSITION_WORDS)
    if has_transition:
        score += 0.30
    components += 1

    words_count = len(_tokenize_words(proposed_text))
    confidence = 1.0 if words_count >= MIN_WORDS_FOR_CONFIDENCE else words_count / MIN_WORDS_FOR_CONFIDENCE
    return min(1.0, score), confidence


def _sig_word_economy(original_text: str, proposed_text: str) -> tuple:
    """Word count reduction ratio. Fewer words = higher score (if meaning preserved)."""
    orig_count = len(_tokenize_words(original_text))
    prop_count = len(_tokenize_words(proposed_text))
    if orig_count == 0:
        return 0.5, 0.3
    ratio = prop_count / orig_count
    # ratio < 1.0 means reduction (good), ratio > 1.0 means expansion
    # 0.5 ratio -> 1.0 score, 1.0 ratio -> 0.5 score, 1.5+ ratio -> 0.0 score
    if ratio <= 0.5:
        score = 1.0
    elif ratio <= 1.0:
        score = 1.0 - (ratio - 0.5)  # linear from 1.0 to 0.5
    elif ratio <= 1.5:
        score = 0.5 - (ratio - 1.0)  # linear from 0.5 to 0.0
    else:
        score = 0.0
    confidence = 1.0 if orig_count >= MIN_WORDS_FOR_CONFIDENCE else orig_count / MIN_WORDS_FOR_CONFIDENCE
    return max(0.0, min(1.0, score)), confidence


# ── Public API ───────────────────────────────────────────────────────────────

def classify_tier(composite_score: float) -> int:
    """Map a composite score (0.0-1.0) to a quality tier (0-4)."""
    for threshold, tier in TIER_THRESHOLDS:
        if composite_score >= threshold:
            return tier
    return 0


def get_verdict(tier: int) -> str:
    """Map a quality tier to a human-readable verdict string."""
    return TIER_VERDICTS.get(tier, "KILL")


def score_edit(
    original_text: str,
    proposed_text: str,
    thesis: str,
    voice_profile: dict,
) -> dict:
    """Score an edit proposal across six quality signals with confidence dampening.

    Args:
        original_text: The verbatim manuscript passage being edited.
        proposed_text: The proposed replacement text.
        thesis: The manuscript's central thesis statement.
        voice_profile: Dict from voice.compute_voice_profile() (baseline metrics).

    Returns:
        {
            composite_score: float (0.0-1.0),
            tier: int (0-4),
            verdict: str ("KILL"|"WEAK"|"ACCEPTABLE"|"STRONG"|"PRISTINE"),
            signals: {signal_name: {score, confidence, effective_weight, raw_weight}},
            flags: [str] — any warnings or notes,
        }
    """
    # Compute all six signals
    signal_funcs = {
        "voice_preservation": lambda: _sig_voice_preservation(proposed_text, voice_profile),
        "thesis_alignment": lambda: _sig_thesis_alignment(proposed_text, thesis),
        "readability_delta": lambda: _sig_readability_delta(original_text, proposed_text),
        "information_preservation": lambda: _sig_information_preservation(original_text, proposed_text),
        "narrative_flow": lambda: _sig_narrative_flow(original_text, proposed_text),
        "word_economy": lambda: _sig_word_economy(original_text, proposed_text),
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

    # Re-normalize effective weights and compute composite
    composite = 0.0
    if total_effective_weight > 0:
        for name, sig in signals.items():
            normalized_weight = sig["effective_weight"] / total_effective_weight
            sig["normalized_weight"] = round(normalized_weight, 4)
            composite += sig["score"] * normalized_weight
    else:
        # All confidence is zero — should not happen but handle gracefully
        composite = 0.0
        for sig in signals.values():
            sig["normalized_weight"] = 0.0
        flags.append("ALL_CONFIDENCE_ZERO")

    composite = round(max(0.0, min(1.0, composite)), 4)

    # Generate flags
    if signals["voice_preservation"]["score"] < 0.40:
        flags.append("VOICE_ALERT")
    if signals["voice_preservation"]["confidence"] < 0.5:
        flags.append("LOW_CONFIDENCE_VOICE")
    if signals["word_economy"]["score"] < 0.2:
        flags.append("WORD_COUNT_EXPANSION")
    orig_words = len(_tokenize_words(original_text))
    prop_words = len(_tokenize_words(proposed_text))
    if orig_words > 0 and (prop_words / orig_words > 3.0 or prop_words / orig_words < 0.1):
        flags.append("EXTREME_LENGTH_CHANGE")
    if orig_words < MIN_WORDS_FOR_CONFIDENCE:
        flags.append("SHORT_ORIGINAL_TEXT")

    tier = classify_tier(composite)
    verdict = get_verdict(tier)

    return {
        "composite_score": composite,
        "tier": tier,
        "verdict": verdict,
        "signals": signals,
        "flags": flags,
    }
