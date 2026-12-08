"""
voice.py — Creative voice fingerprint for Production Studio.
Wraps the book editor's statistical voice metrics and adds LLM-generated creative descriptors.
"""
import re
import json
import math
from collections import Counter
from typing import Optional


# ── Prose metrics (same as book editor voice.py) ────────────────────────────

FUNCTION_WORDS = {
    "the", "a", "an", "and", "but", "or", "so", "yet", "for", "nor",
    "in", "on", "at", "to", "of", "with", "by", "from", "as",
    "is", "was", "are", "were", "be", "been", "being", "have", "has",
    "had", "do", "does", "did", "will", "would", "could", "should",
    "may", "might", "shall", "must", "can", "it", "this", "that",
    "not", "i", "he", "she", "they", "we", "you",
}

TRACKED_FUNCTION_WORDS = ["the", "a", "and", "but", "so", "i", "it", "not", "is", "was"]


def tokenize_sentences(text: str) -> list:
    sentences = re.split(r'(?<=[.!?])\s+', text.strip())
    return [s for s in sentences if len(s.split()) > 2]


def tokenize_words(text: str) -> list:
    return re.findall(r"\b[a-zA-Z']+\b", text.lower())


def compute_voice_profile(text: str) -> dict:
    """Compute statistical voice fingerprint metrics from raw text."""
    words = tokenize_words(text)
    sentences = tokenize_sentences(text)

    # Sentence lengths
    sent_lengths = [len(tokenize_words(s)) for s in sentences] or [0]
    avg_sentence_length = sum(sent_lengths) / len(sent_lengths)
    variance = sum((x - avg_sentence_length) ** 2 for x in sent_lengths) / max(len(sent_lengths), 1)
    sentence_length_stddev = math.sqrt(variance)

    # Vocabulary richness (TTR on first 1000 words)
    word_count = max(len(words), 1)
    sample = words[:1000] if len(words) >= 1000 else words
    ttr = len(set(sample)) / max(len(sample), 1)

    # Dialog ratio
    dialog_lines = sum(
        1 for s in sentences if s.strip().startswith('"') or s.strip().startswith("\u2018")
    )
    dialog_ratio = dialog_lines / max(len(sentences), 1)

    # Adverb density
    adverbs = [w for w in words if w.endswith("ly") and len(w) > 4]
    adverb_density = len(adverbs) / word_count

    # Characteristic phrases (common trigrams)
    trigrams = []
    for i in range(len(words) - 2):
        trigrams.append(f"{words[i]} {words[i+1]} {words[i+2]}")
    common_trigrams = [phrase for phrase, _ in Counter(trigrams).most_common(20)]

    return {
        "avg_sentence_length": round(avg_sentence_length, 2),
        "sentence_length_stddev": round(sentence_length_stddev, 2),
        "vocabulary_richness": round(ttr, 4),
        "dialog_ratio": round(dialog_ratio, 4),
        "adverb_density": round(adverb_density, 5),
        "characteristic_phrases": common_trigrams,
        "baseline_score": 100.0,
    }


def compute_creative_voice(text: str, llm_descriptors: dict = None) -> dict:
    """
    Combine statistical prose metrics with LLM-generated creative descriptors.

    llm_descriptors comes from the ingestion analysis pass:
    {
        "tone_descriptor": "dry wit with cosmic wonder",
        "humor_style": "absurdist deadpan",
        "pacing_feel": "contemplative with punchy interruptions",
        "genre_markers": ["sci-fi", "talk show", "mockumentary"],
    }
    """
    prose_metrics = compute_voice_profile(text)
    desc = llm_descriptors or {}

    return {
        **prose_metrics,
        "tone_descriptor": desc.get("tone_descriptor", ""),
        "humor_style": desc.get("humor_style", ""),
        "pacing_feel": desc.get("pacing_feel", ""),
        "genre_markers": desc.get("genre_markers", []),
    }


def score_against_profile(new_text: str, profile: dict) -> int:
    """
    Score new_text against baseline voice profile.
    Returns 0-100 (100 = identical voice, lower = more drift).
    Short-text calibration applied.
    """
    new_metrics = compute_voice_profile(new_text)
    words = tokenize_words(new_text)
    word_count = len(words)

    reliability = min(1.0, max(0.0, (word_count - 10) / 490))

    deductions = []

    def pct_diff(a, b):
        if b == 0:
            return 0 if a == 0 else 50
        return abs(a - b) / b * 100

    # Sentence length (weight 25)
    sl_diff = pct_diff(new_metrics["avg_sentence_length"], profile.get("avg_sentence_length", 15))
    sl_reliability = min(1.0, max(0.2, (word_count - 5) / 100))
    deductions.append(min(25, sl_diff * 0.5) * sl_reliability)

    # TTR vocabulary richness (weight 25)
    ttr_diff = pct_diff(new_metrics["vocabulary_richness"], profile.get("vocabulary_richness", 0.5))
    deductions.append(min(25, ttr_diff * 0.5) * reliability)

    # Dialog ratio (weight 25)
    dr_diff = pct_diff(new_metrics["dialog_ratio"], profile.get("dialog_ratio", 0.3))
    deductions.append(min(25, dr_diff * 0.5) * reliability)

    # Adverb density (weight 25)
    ad_diff = pct_diff(new_metrics["adverb_density"], profile.get("adverb_density", 0.01))
    deductions.append(min(25, ad_diff * 0.5) * reliability)

    score = max(0, 100 - sum(deductions))
    return round(score)


def score_production_output(new_text: str, profile: dict) -> dict:
    """
    Score generated content (episode text, screenplay dialogue) against baseline.
    Returns both a prose_score and a voice_warning string.
    """
    prose_score = score_against_profile(new_text, profile)
    return {
        "prose_score": prose_score,
        "warning": get_voice_warning(prose_score),
    }


def get_voice_warning(score: int) -> str:
    if score >= 90:
        return "clean"
    elif score >= 80:
        return "minor_drift"
    elif score >= 70:
        return "moderate_drift"
    else:
        return "voice_alert"
