"""
Thesis Momentum Tracker for Book Editor V2.

Tracks how well each chapter advances the manuscript's central thesis,
detects inflection points where thesis alignment shifts, and identifies
weak chapters that need reinforcement.

Adapted from Prometheus simulation's mode_growth_rates() — applies
linear regression and trend analysis to thesis development.

Dependencies: stdlib + numpy only. No external API calls.
"""

import re
import math
from typing import Optional

import numpy as np

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

# Common English stop words to exclude from keyword extraction
_STOP_WORDS = frozenset({
    "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for",
    "of", "with", "by", "from", "is", "are", "was", "were", "be", "been",
    "being", "have", "has", "had", "do", "does", "did", "will", "would",
    "could", "should", "might", "may", "shall", "can", "must", "not", "no",
    "so", "if", "then", "than", "that", "this", "these", "those", "it",
    "its", "he", "she", "they", "we", "you", "i", "me", "my", "your",
    "his", "her", "our", "their", "them", "us", "him", "who", "what",
    "which", "when", "where", "how", "why", "all", "each", "every",
    "both", "few", "more", "most", "other", "some", "any", "such",
    "only", "own", "same", "very", "just", "about", "also", "into",
    "over", "after", "before", "between", "through", "during", "without",
    "again", "further", "once", "here", "there", "up", "down", "out",
    "off", "above", "below", "now", "as", "while", "because", "until",
    "like", "even", "still", "too", "much", "many", "well", "back",
    "long", "way", "get", "got", "make", "made", "go", "went", "come",
    "came", "take", "took", "know", "knew", "say", "said", "one", "two",
})


def _extract_content_words(text: str) -> list[str]:
    """Extract meaningful content words (nouns, verbs) from text."""
    words = re.findall(r"[a-z]+", text.lower())
    return [w for w in words if w not in _STOP_WORDS and len(w) > 2]


def _extract_thesis_keywords(thesis: str) -> list[str]:
    """Extract weighted keyword list from thesis statement.

    Longer and less common words receive higher implicit weight through
    their specificity.
    """
    return _extract_content_words(thesis)


def _gaussian_smooth(values: list[float], sigma: float = 1.0) -> np.ndarray:
    """Apply Gaussian smoothing to a 1D signal for trend analysis."""
    if len(values) < 3:
        return np.array(values, dtype=float)
    arr = np.array(values, dtype=float)
    n = len(arr)
    # Build Gaussian kernel
    kernel_size = min(max(3, int(sigma * 4) | 1), n)
    if kernel_size % 2 == 0:
        kernel_size += 1
    half = kernel_size // 2
    x = np.arange(-half, half + 1, dtype=float)
    kernel = np.exp(-0.5 * (x / max(sigma, 0.5)) ** 2)
    kernel /= kernel.sum()
    # Pad and convolve
    padded = np.pad(arr, half, mode="edge")
    smoothed = np.convolve(padded, kernel, mode="valid")
    return smoothed[:n]


# ---------------------------------------------------------------------------
# Core public functions
# ---------------------------------------------------------------------------

def compute_chapter_alignment(chapter_text: str, thesis: str) -> float:
    """Compute semantic alignment of chapter text to thesis statement.

    Uses keyword overlap with frequency weighting as a proxy for semantic
    similarity (no AI call required).

    Args:
        chapter_text: Full text of the chapter.
        thesis: The manuscript's central thesis statement.

    Returns:
        Alignment score in range [0.0, 1.0].
    """
    thesis_keywords = _extract_thesis_keywords(thesis)
    if not thesis_keywords:
        return 0.0

    chapter_words = _extract_content_words(chapter_text)
    if not chapter_words:
        return 0.0

    chapter_len = len(chapter_words)
    thesis_set = set(thesis_keywords)

    # Weighted keyword matching: exact match + stem-prefix match
    exact_hits = 0
    prefix_hits = 0
    for cw in chapter_words:
        if cw in thesis_set:
            exact_hits += 1
        else:
            # Prefix matching (crude stemming): if first 5+ chars match
            for tk in thesis_set:
                if len(cw) >= 5 and len(tk) >= 5 and cw[:5] == tk[:5]:
                    prefix_hits += 1
                    break

    # Compute raw score
    weighted_hits = exact_hits + 0.5 * prefix_hits
    # Normalize: expected hits if thesis keywords were uniformly distributed
    expected_rate = len(thesis_set) / 5000  # assume ~5000 unique common words
    raw_score = (weighted_hits / chapter_len) / max(expected_rate, 0.001)

    # Structural bonus: thesis keywords appearing in first/last paragraphs
    paragraphs = [p.strip() for p in chapter_text.split("\n\n") if p.strip()]
    structural_bonus = 0.0
    if paragraphs:
        bookend_text = paragraphs[0] + " " + (paragraphs[-1] if len(paragraphs) > 1 else "")
        bookend_words = set(_extract_content_words(bookend_text))
        overlap = len(bookend_words & thesis_set)
        structural_bonus = 0.1 * min(overlap / max(len(thesis_set), 1), 1.0)

    alignment = min(raw_score + structural_bonus, 1.0)
    return round(max(alignment, 0.0), 4)


def compute_thesis_momentum(chapters: list[dict], thesis: str) -> dict:
    """Track thesis development across chapters using linear regression.

    Args:
        chapters: [{"chapter_number": int, "text": str}, ...]
        thesis: The manuscript's central thesis statement.

    Returns:
        {
            "momentum": float (slope of linear regression),
            "direction": "strengthening" | "neutral" | "weakening",
            "chapter_alignments": [float per chapter],
            "inflection_points": [chapter_numbers where direction changes],
            "r_squared": float,
            "recommendations": [str],
        }
    """
    if not chapters or not thesis:
        return {
            "momentum": 0.0,
            "direction": "neutral",
            "chapter_alignments": [],
            "inflection_points": [],
            "r_squared": 0.0,
            "recommendations": ["No chapters or thesis provided."],
        }

    # Compute per-chapter alignment
    alignments: list[float] = []
    chapter_numbers: list[int] = []
    for ch in chapters:
        a = compute_chapter_alignment(ch.get("text", ""), thesis)
        alignments.append(a)
        chapter_numbers.append(ch.get("chapter_number", len(alignments)))

    n = len(alignments)
    x = np.arange(n, dtype=float)
    y = np.array(alignments, dtype=float)

    # Linear regression: y = mx + b
    if n >= 2:
        x_mean = np.mean(x)
        y_mean = np.mean(y)
        ss_xy = np.sum((x - x_mean) * (y - y_mean))
        ss_xx = np.sum((x - x_mean) ** 2)
        slope = float(ss_xy / ss_xx) if ss_xx > 0 else 0.0
        intercept = float(y_mean - slope * x_mean)

        # R-squared
        y_pred = slope * x + intercept
        ss_res = float(np.sum((y - y_pred) ** 2))
        ss_tot = float(np.sum((y - y_mean) ** 2))
        r_squared = 1.0 - (ss_res / ss_tot) if ss_tot > 0 else 0.0
    else:
        slope = 0.0
        r_squared = 0.0

    # Direction classification
    if slope > 0.005:
        direction = "strengthening"
    elif slope < -0.005:
        direction = "weakening"
    else:
        direction = "neutral"

    # Detect inflection points via sign changes in first derivative of smoothed curve
    inflection_points: list[int] = []
    if n >= 4:
        smoothed = _gaussian_smooth(alignments, sigma=1.5)
        derivatives = np.diff(smoothed)
        for i in range(1, len(derivatives)):
            if derivatives[i - 1] * derivatives[i] < 0:
                # Sign change — inflection point is at the chapter between
                inflection_points.append(chapter_numbers[i])

    # Generate recommendations
    recommendations: list[str] = []

    if direction == "weakening":
        recommendations.append(
            "Thesis momentum is weakening across the manuscript. "
            "Later chapters may drift from the core argument — "
            "consider reinforcing thesis threads in the final act."
        )
    elif direction == "neutral" and r_squared < 0.2:
        recommendations.append(
            "Thesis alignment shows no clear trend and high variance. "
            "The thesis may not be consistently threaded through the narrative."
        )

    if n >= 2:
        # Flag chapters significantly below the trend line
        y_pred = slope * x + (y_mean - slope * x_mean) if n >= 2 else y
        residuals = y - y_pred
        std_res = float(np.std(residuals)) if n > 2 else 0.1
        for i, res in enumerate(residuals):
            if res < -1.5 * std_res and alignments[i] < 0.3:
                recommendations.append(
                    f"Chapter {chapter_numbers[i]} falls significantly below the thesis trend "
                    f"(alignment: {alignments[i]:.2f}). Consider adding thesis-reinforcing content."
                )

    if len(inflection_points) > n * 0.4:
        recommendations.append(
            "Frequent inflection points suggest inconsistent thesis development. "
            "Consider smoothing the thesis arc across chapters."
        )

    return {
        "momentum": round(slope, 6),
        "direction": direction,
        "chapter_alignments": [round(a, 4) for a in alignments],
        "inflection_points": inflection_points,
        "r_squared": round(max(r_squared, 0.0), 4),
        "recommendations": recommendations,
    }


def identify_weak_chapters(
    chapters: list[dict],
    thesis: str,
    threshold: float = 0.3,
) -> list[dict]:
    """Return chapters with thesis alignment below threshold, sorted by weakness.

    Args:
        chapters: [{"chapter_number": int, "text": str}, ...]
        thesis: The manuscript's central thesis statement.
        threshold: Minimum acceptable alignment score (default 0.3).

    Returns:
        [{
            "chapter_number": int,
            "alignment": float,
            "gap_from_trend": float,
            "recommendation": str,
        }]
        Sorted weakest-first.
    """
    momentum = compute_thesis_momentum(chapters, thesis)
    alignments = momentum["chapter_alignments"]
    slope = momentum["momentum"]

    if not alignments:
        return []

    n = len(alignments)
    x = np.arange(n, dtype=float)
    y = np.array(alignments, dtype=float)
    y_mean = float(np.mean(y))
    x_mean = float(np.mean(x))
    trend = slope * (x - x_mean) + y_mean

    weak: list[dict] = []
    for i, ch in enumerate(chapters):
        alignment = alignments[i] if i < len(alignments) else 0.0
        if alignment < threshold:
            gap = float(trend[i]) - alignment if i < len(trend) else 0.0
            ch_num = ch.get("chapter_number", i + 1)

            if alignment < 0.1:
                rec = (
                    f"Chapter {ch_num} has very low thesis alignment ({alignment:.2f}). "
                    "This chapter may need significant reworking to connect to the central thesis."
                )
            elif gap > 0.15:
                rec = (
                    f"Chapter {ch_num} falls below the overall trend by {gap:.2f}. "
                    "Consider weaving in thesis-relevant details or restructuring."
                )
            else:
                rec = (
                    f"Chapter {ch_num} has marginal thesis alignment ({alignment:.2f}). "
                    "Minor additions of thesis keywords or thematic echoes may suffice."
                )

            weak.append({
                "chapter_number": ch_num,
                "alignment": round(alignment, 4),
                "gap_from_trend": round(max(gap, 0.0), 4),
                "recommendation": rec,
            })

    # Sort weakest first
    weak.sort(key=lambda w: w["alignment"])
    return weak
