"""
voice.py — Compute voice fingerprint from original manuscript text.
Voice profile is sacred: computed once from original, never recomputed unless explicitly requested.
"""
import re
import json
import math
from collections import Counter
from typing import Optional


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
    """Compute all voice fingerprint metrics from raw text."""
    words = tokenize_words(text)
    sentences = tokenize_sentences(text)
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]

    # Sentence lengths
    sent_lengths = [len(tokenize_words(s)) for s in sentences] or [0]
    avg_sentence_length = sum(sent_lengths) / len(sent_lengths)
    variance = sum((x - avg_sentence_length) ** 2 for x in sent_lengths) / max(len(sent_lengths), 1)
    sentence_length_stddev = math.sqrt(variance)

    # Paragraph lengths
    para_lengths = [len(tokenize_words(p)) for p in paragraphs] or [0]
    avg_paragraph_length = sum(para_lengths) / max(len(para_lengths), 1)

    # Function word frequencies (per total word count)
    word_count = max(len(words), 1)
    func_freq = {}
    for fw in TRACKED_FUNCTION_WORDS:
        freq = words.count(fw) / word_count
        func_freq[fw] = round(freq, 5)

    # Punctuation patterns (per 1000 words)
    scale = 1000 / word_count
    punct_patterns = {
        "comma_rate": round(text.count(",") * scale, 2),
        "em_dash_rate": round(text.count("—") * scale, 2),
        "ellipsis_rate": round(text.count("...") * scale, 2),
        "semicolon_rate": round(text.count(";") * scale, 2),
        "exclamation_rate": round(text.count("!") * scale, 2),
    }

    # Vocabulary richness (type-token ratio on first 1000 words for consistency)
    sample = words[:1000] if len(words) >= 1000 else words
    ttr = len(set(sample)) / max(len(sample), 1)

    # Dialog ratio (sentences starting with quote mark)
    dialog_lines = sum(
        1 for s in sentences if s.strip().startswith('"') or s.strip().startswith("\u2018")
    )
    dialog_ratio = dialog_lines / max(len(sentences), 1)

    # Adverb density (words ending in -ly, length > 4)
    adverbs = [w for w in words if w.endswith("ly") and len(w) > 4]
    adverb_density = len(adverbs) / word_count

    # Passive voice (simple heuristic)
    passive_count = len(re.findall(
        r'\b(?:was|were|been|is|are|be)\s+\w+ed\b', text, re.IGNORECASE
    ))
    passive_voice_rate = passive_count / max(len(sentences), 1)

    # Characteristic phrases (most common 3-grams)
    trigrams = []
    for i in range(len(words) - 2):
        trigrams.append(f"{words[i]} {words[i+1]} {words[i+2]}")
    common_trigrams = [phrase for phrase, _ in Counter(trigrams).most_common(20)]

    return {
        "avg_sentence_length": round(avg_sentence_length, 2),
        "sentence_length_stddev": round(sentence_length_stddev, 2),
        "avg_paragraph_length": round(avg_paragraph_length, 2),
        "function_word_freq": func_freq,
        "punctuation_patterns": punct_patterns,
        "vocabulary_richness": round(ttr, 4),
        "dialog_ratio": round(dialog_ratio, 4),
        "adverb_density": round(adverb_density, 5),
        "passive_voice_rate": round(passive_voice_rate, 4),
        "characteristic_phrases": common_trigrams,
        "baseline_score": 100.0,
    }


def score_against_profile(new_text: str, profile: dict) -> int:
    """
    Score new_text against the baseline voice profile.
    Returns 0-100 (100 = identical voice, lower = more drift).

    Short-text calibration: statistical voice metrics are unreliable below
    ~200 words. We dampen deductions proportionally so that a 20-word grammar
    fix isn't penalized for having different TTR/function-word stats than a
    132K-word manuscript.
    """
    new_metrics = compute_voice_profile(new_text)
    words = tokenize_words(new_text)
    word_count = len(words)

    # Reliability factor: 0.0 at ≤10 words, 1.0 at ≥500 words, linear between
    reliability = min(1.0, max(0.0, (word_count - 10) / 490))

    deductions = []

    def pct_diff(a, b):
        if b == 0:
            return 0 if a == 0 else 50
        return abs(a - b) / b * 100

    # Sentence length (weight 20) — reliable even for short text
    sl_diff = pct_diff(new_metrics["avg_sentence_length"], profile.get("avg_sentence_length", 15))
    sl_reliability = min(1.0, max(0.2, (word_count - 5) / 100))
    deductions.append(min(20, sl_diff * 0.4) * sl_reliability)

    # TTR vocabulary richness (weight 15) — very unreliable for short text
    ttr_diff = pct_diff(new_metrics["vocabulary_richness"], profile.get("vocabulary_richness", 0.5))
    deductions.append(min(15, ttr_diff * 0.3) * reliability)

    # Dialog ratio (weight 10) — binary for short text, dampen
    dr_diff = pct_diff(new_metrics["dialog_ratio"], profile.get("dialog_ratio", 0.3))
    deductions.append(min(10, dr_diff * 0.2) * reliability)

    # Adverb density (weight 10) — unreliable for short text
    ad_diff = pct_diff(new_metrics["adverb_density"], profile.get("adverb_density", 0.01))
    deductions.append(min(10, ad_diff * 0.2) * reliability)

    # Function word frequencies (weight 25) — very unreliable for short text
    baseline_fw = profile.get("function_word_freq", {})
    if isinstance(baseline_fw, str):
        try:
            baseline_fw = json.loads(baseline_fw)
        except Exception:
            baseline_fw = {}
    fw_diffs = []
    for word, freq in new_metrics["function_word_freq"].items():
        if word in baseline_fw and baseline_fw[word] > 0:
            fw_diffs.append(pct_diff(freq, baseline_fw[word]))
    if fw_diffs:
        avg_fw_diff = sum(fw_diffs) / len(fw_diffs)
        deductions.append(min(25, avg_fw_diff * 0.5) * reliability)

    # Punctuation (weight 10) — somewhat reliable even for short text
    punct_baseline = profile.get("punctuation_patterns", {})
    if isinstance(punct_baseline, str):
        try:
            punct_baseline = json.loads(punct_baseline)
        except Exception:
            punct_baseline = {}
    punct_new = new_metrics["punctuation_patterns"]
    p_diffs = []
    for key in ["comma_rate", "em_dash_rate"]:
        if punct_baseline.get(key, 0) > 0:
            p_diffs.append(pct_diff(punct_new.get(key, 0), punct_baseline[key]))
    if p_diffs:
        avg_p_diff = sum(p_diffs) / len(p_diffs)
        punct_reliability = min(1.0, max(0.3, (word_count - 10) / 200))
        deductions.append(min(10, avg_p_diff * 0.2) * punct_reliability)

    score = max(0, 100 - sum(deductions))
    return round(score)


def get_voice_warning(score: int) -> str:
    if score >= 90:
        return "clean"
    elif score >= 80:
        return "minor_drift"
    elif score >= 70:
        return "moderate_drift"
    else:
        return "voice_alert"
