"""
Narrative Energy Analyzer for Book Editor V2.

Measures theme distribution and chapter entropy to assess narrative pacing,
thematic focus, and structural balance across a manuscript.

Adapted from Prometheus simulation's participation_ratio() and
spectral_entropy() — applies energy/entropy concepts to storytelling.

Dependencies: stdlib + numpy only. No external API calls.
"""

import re
import math
from typing import Optional

import numpy as np

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

# Rough POS heuristic word sets (no external NLP dependency)
_ADJECTIVE_SUFFIXES = ("ous", "ful", "ive", "ble", "ish", "ical", "less", "ent", "ant")
_ADVERB_SUFFIX = "ly"

_PLOT_SIGNALS = frozenset({
    "but", "however", "suddenly", "although", "yet", "nevertheless",
    "meanwhile", "unexpectedly", "instead", "despite", "regardless",
    "unfortunately", "fortunately", "ironically", "surprisingly",
})

_COMMON_VERBS = frozenset({
    "is", "are", "was", "were", "be", "been", "being", "have", "has", "had",
    "do", "does", "did", "will", "would", "could", "should", "might", "may",
    "shall", "can", "must", "get", "got", "go", "went", "gone", "come",
    "came", "make", "made", "take", "took", "taken", "give", "gave",
    "say", "said", "know", "knew", "think", "thought", "see", "saw",
    "want", "need", "tell", "told", "ask", "asked", "feel", "felt",
    "try", "tried", "leave", "left", "call", "called", "run", "ran",
    "move", "moved", "live", "lived", "turn", "turned", "start", "started",
    "show", "showed", "hear", "heard", "play", "played", "put", "stand",
    "stood", "lose", "lost", "pay", "paid", "meet", "met", "bring",
    "brought", "hold", "held", "write", "wrote", "sit", "sat", "open",
    "opened", "walk", "walked", "win", "won", "teach", "taught",
    "fall", "fell", "reach", "reached", "pull", "pulled", "push", "pushed",
    "throw", "threw", "catch", "caught", "break", "broke", "hit", "cut",
    "kill", "killed", "die", "died", "send", "sent", "build", "built",
    "keep", "kept", "set", "stop", "stopped", "watch", "watched",
    "speak", "spoke", "read", "drive", "drove", "fight", "fought",
    "jump", "jumped", "grab", "grabbed", "look", "looked",
})


def _extract_keywords(text: str) -> list[str]:
    """Extract lowercased words, stripping punctuation."""
    return re.findall(r"[a-z]+", text.lower())


def _is_likely_adjective(word: str) -> bool:
    return any(word.endswith(s) for s in _ADJECTIVE_SUFFIXES) and len(word) > 4


def _is_likely_adverb(word: str) -> bool:
    return word.endswith(_ADVERB_SUFFIX) and len(word) > 4 and word != "only"


def _is_likely_verb(word: str) -> bool:
    return word in _COMMON_VERBS or word.endswith("ed") or word.endswith("ing")


def _count_character_mentions(text: str) -> int:
    """Count capitalized words not at sentence start (proxy for character names)."""
    sentences = re.split(r'(?<=[.!?])\s+', text)
    count = 0
    for sent in sentences:
        words = sent.split()
        for w in words[1:]:
            clean = re.sub(r"[^A-Za-z']", "", w)
            if clean and clean[0].isupper() and len(clean) > 1:
                count += 1
    return count


def _count_dialog_words(text: str) -> int:
    """Count words inside quotation marks."""
    dialog_spans = re.findall(r'["\u201c](.*?)["\u201d]', text, re.DOTALL)
    return sum(len(span.split()) for span in dialog_spans)


def _shannon_entropy(counts: list[float]) -> float:
    """Compute Shannon entropy from a list of non-negative counts."""
    arr = np.array(counts, dtype=float)
    total = arr.sum()
    if total <= 0:
        return 0.0
    probs = arr / total
    probs = probs[probs > 0]
    return float(-np.sum(probs * np.log(probs)))


# ---------------------------------------------------------------------------
# Theme energy
# ---------------------------------------------------------------------------

def compute_theme_energy(chapters: list[dict], themes: list[dict]) -> dict:
    """Compute energy per theme across chapters.

    Args:
        chapters: [{"number": int, "text": str}, ...]
        themes: [{"name": str, "description": str}, ...]

    Returns:
        {
            theme_name: {
                "energy_per_chapter": [float, ...],
                "total_energy": float,
            },
            ...
            "participation_ratio": float,
            "focus_assessment": str,
        }

    Energy = keyword frequency in chapter * sqrt(chapter_word_count) weight.
    Participation ratio PR = (sum E_i)^2 / (N * sum E_i^2).
    """
    n_chapters = len(chapters)
    if not chapters or not themes:
        return {"participation_ratio": 0.0, "focus_assessment": "empty"}

    # Build keyword sets per theme from name + description
    theme_keywords: dict[str, set[str]] = {}
    for t in themes:
        words = set(_extract_keywords(t.get("name", "") + " " + t.get("description", "")))
        # Remove very short / stopword-like tokens
        words = {w for w in words if len(w) > 3}
        theme_keywords[t["name"]] = words

    result: dict = {}
    all_total_energies: list[float] = []

    for t in themes:
        name = t["name"]
        keywords = theme_keywords.get(name, set())
        energies: list[float] = []

        for ch in chapters:
            ch_words = _extract_keywords(ch.get("text", ""))
            ch_len = max(len(ch_words), 1)
            length_weight = math.sqrt(ch_len)

            if not keywords:
                energies.append(0.0)
                continue

            freq = sum(1 for w in ch_words if w in keywords)
            energy = (freq / ch_len) * length_weight
            energies.append(round(energy, 4))

        total_e = sum(energies)
        result[name] = {
            "energy_per_chapter": energies,
            "total_energy": round(total_e, 4),
        }
        all_total_energies.append(total_e)

    # Participation ratio across themes
    e_arr = np.array(all_total_energies, dtype=float)
    n_themes = len(e_arr)
    sum_e = float(np.sum(e_arr))
    sum_e2 = float(np.sum(e_arr ** 2))

    if sum_e2 > 0 and n_themes > 0:
        pr = (sum_e ** 2) / (n_themes * sum_e2)
    else:
        pr = 0.0

    # Focus assessment
    if pr < 0.3:
        focus = "concentrated"
    elif pr < 0.6:
        focus = "balanced"
    else:
        focus = "scattered"

    result["participation_ratio"] = round(pr, 4)
    result["focus_assessment"] = focus
    return result


# ---------------------------------------------------------------------------
# Chapter entropy
# ---------------------------------------------------------------------------

def compute_chapter_entropy(chapter_text: str) -> dict:
    """Compute spectral entropy of narrative elements in a single chapter.

    Measures five narrative element densities and computes their Shannon entropy.

    Returns:
        {
            "entropy": float,
            "max_entropy": float,
            "pacing": "slow" | "moderate" | "frenetic",
            "element_distribution": {
                "character_mentions": int,
                "plot_signals": int,
                "dialog_density": int,
                "description_density": int,
                "action_density": int,
            },
        }
    """
    words = _extract_keywords(chapter_text)
    total_words = max(len(words), 1)

    # 1. Character mentions
    char_mentions = _count_character_mentions(chapter_text)

    # 2. Plot signals (but/however/suddenly etc.)
    plot_signals = sum(1 for w in words if w in _PLOT_SIGNALS)

    # 3. Dialog density (word count inside quotes)
    dialog_words = _count_dialog_words(chapter_text)

    # 4. Description density (adjectives + adverbs)
    description = sum(1 for w in words if _is_likely_adjective(w) or _is_likely_adverb(w))

    # 5. Action density (verbs)
    action = sum(1 for w in words if _is_likely_verb(w))

    counts = [
        float(char_mentions),
        float(plot_signals),
        float(dialog_words),
        float(description),
        float(action),
    ]

    entropy = _shannon_entropy(counts)
    max_entropy = math.log(5) if 5 > 0 else 0.0  # ln(5) ~ 1.609
    normalized = entropy / max_entropy if max_entropy > 0 else 0.0

    # Pacing classification based on normalized entropy
    if normalized < 0.4:
        pacing = "slow"
    elif normalized < 0.75:
        pacing = "moderate"
    else:
        pacing = "frenetic"

    return {
        "entropy": round(entropy, 4),
        "max_entropy": round(max_entropy, 4),
        "normalized_entropy": round(normalized, 4),
        "pacing": pacing,
        "element_distribution": {
            "character_mentions": char_mentions,
            "plot_signals": plot_signals,
            "dialog_density": dialog_words,
            "description_density": description,
            "action_density": action,
        },
    }


# ---------------------------------------------------------------------------
# Full narrative energy analysis
# ---------------------------------------------------------------------------

def analyze_narrative_energy(chapters: list[dict], themes: list[dict]) -> dict:
    """Full analysis combining theme energy and chapter entropy.

    Args:
        chapters: [{"number": int, "text": str}, ...]
        themes: [{"name": str, "description": str}, ...]

    Returns:
        {
            "theme_energy": dict (from compute_theme_energy),
            "chapter_entropy": [per-chapter entropy dict],
            "participation_ratio": float,
            "entropy_spikes": [chapter numbers with abnormal entropy],
            "recommendations": [str],
        }
    """
    theme_energy = compute_theme_energy(chapters, themes)
    chapter_entropies: list[dict] = []
    entropy_values: list[float] = []

    for ch in chapters:
        ent = compute_chapter_entropy(ch.get("text", ""))
        ent["chapter_number"] = ch.get("number", 0)
        chapter_entropies.append(ent)
        entropy_values.append(ent["entropy"])

    # Detect entropy spikes (> 1.5 stddev above mean)
    spikes: list[int] = []
    if entropy_values:
        arr = np.array(entropy_values)
        mean_e = float(np.mean(arr))
        std_e = float(np.std(arr))
        threshold = mean_e + 1.5 * std_e if std_e > 0 else mean_e + 0.5
        for ce in chapter_entropies:
            if ce["entropy"] > threshold:
                spikes.append(ce["chapter_number"])

    # Generate recommendations
    recommendations: list[str] = []
    pr = theme_energy.get("participation_ratio", 0.0)
    focus = theme_energy.get("focus_assessment", "")

    if focus == "concentrated":
        recommendations.append(
            "Theme energy is highly concentrated in few themes. "
            "Consider developing secondary themes for richer texture."
        )
    elif focus == "scattered":
        recommendations.append(
            "Theme energy is scattered across many themes. "
            "Consider focusing on 2-3 core themes for stronger cohesion."
        )

    if spikes:
        ch_list = ", ".join(str(s) for s in spikes)
        recommendations.append(
            f"Entropy spikes detected in chapter(s) {ch_list}. "
            "These may feel chaotic or overstuffed — review pacing."
        )

    # Check for low-entropy chapters (potential pacing slumps)
    if entropy_values:
        arr = np.array(entropy_values)
        low_threshold = float(np.mean(arr)) - 1.5 * float(np.std(arr))
        low_chapters = [
            ce["chapter_number"] for ce in chapter_entropies
            if ce["entropy"] < low_threshold and low_threshold > 0
        ]
        if low_chapters:
            ch_list = ", ".join(str(c) for c in low_chapters)
            recommendations.append(
                f"Low entropy in chapter(s) {ch_list}. "
                "These may feel monotonous — consider varying narrative elements."
            )

    return {
        "theme_energy": theme_energy,
        "chapter_entropy": chapter_entropies,
        "participation_ratio": pr,
        "entropy_spikes": spikes,
        "recommendations": recommendations,
    }
