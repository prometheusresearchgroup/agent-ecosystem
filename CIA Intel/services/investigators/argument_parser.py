"""
CIA Intel — Argument Parser: pre-process transcripts and articles before AI
claim extraction.

Segments long text into typed windows (exposition / argument / claim /
conclusion), extracts dominant themes, and scores each segment's claim
density so the downstream AI extraction can focus on the richest parts
instead of ingesting 200k chars in one shot.

Algorithms adapted from the Book Editor's regime_detector, narrative_energy,
and thesis_momentum modules — re-implemented here with no cross-project
imports.  Uses stdlib + numpy only.  No AI / API calls.
"""

import math
import re
from collections import Counter
from typing import Optional

import numpy as np

# ---------------------------------------------------------------------------
# Stop words (shared across helpers)
# ---------------------------------------------------------------------------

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
    "yeah", "yes", "right", "okay", "actually", "really", "gonna",
    "wanna", "gotta", "kinda", "sorta", "um", "uh", "oh", "ah",
    "think", "thing", "things", "people", "time", "kind",
})

# ---------------------------------------------------------------------------
# Argument / rhetorical signal word sets
# ---------------------------------------------------------------------------

_ARGUMENT_SIGNALS = frozenset({
    "because", "therefore", "consequently", "hence", "thus", "since",
    "implies", "suggests", "indicates", "proves", "demonstrates",
    "evidence", "reason", "conclude", "argument", "claim", "assert",
    "contend", "maintain", "hypothesis", "thesis", "premise",
    "furthermore", "moreover", "additionally", "however", "nevertheless",
    "although", "despite", "whereas", "conversely", "contrary",
    "according", "specifically", "significantly", "importantly",
    "critically", "essentially", "fundamentally",
})

_CONCLUSION_SIGNALS = frozenset({
    "therefore", "thus", "hence", "consequently", "ultimately",
    "finally", "overall", "conclusion", "summary", "sum",
    "result", "outcome", "upshot", "takeaway", "bottom",
    "closing", "end", "wrap", "summarize", "conclude",
    "altogether", "lastly",
})

_EXPOSITION_SIGNALS = frozenset({
    "according", "reported", "stated", "announced", "described",
    "explained", "mentioned", "noted", "observed", "background",
    "context", "history", "overview", "introduction", "previously",
    "sources", "officials", "spokesperson", "minister", "report",
    "data", "statistics", "study", "research", "survey", "findings",
})

# Adjective/adverb suffixes for description density (from narrative_energy)
_ADJECTIVE_SUFFIXES = ("ous", "ful", "ive", "ble", "ish", "ical", "less", "ent", "ant")


# ---------------------------------------------------------------------------
# Low-level text helpers
# ---------------------------------------------------------------------------

def _extract_words(text: str) -> list[str]:
    """Lowercase alpha tokens."""
    return re.findall(r"[a-z]+", text.lower())


def _content_words(text: str) -> list[str]:
    """Meaningful content words (no stop words, len > 2)."""
    return [w for w in _extract_words(text) if w not in _STOP_WORDS and len(w) > 2]


def _split_sentences(text: str) -> list[str]:
    """Split on sentence-ending punctuation followed by whitespace + capital."""
    parts = re.split(r'(?<=[.!?])\s+(?=[A-Z"\u201c])', text.strip())
    return [s.strip() for s in parts if s.strip()]


def _estimate_proper_nouns(text: str) -> float:
    """Fraction of non-sentence-initial words that are capitalised.

    Adapted from regime_detector._estimate_proper_nouns.
    """
    sentences = _split_sentences(text)
    total_words = 0
    proper_count = 0
    for sent in sentences:
        words = sent.split()
        if len(words) < 2:
            continue
        for w in words[1:]:
            clean = re.sub(r"[^A-Za-z']", "", w)
            if not clean:
                continue
            total_words += 1
            if clean[0].isupper() and len(clean) > 1:
                proper_count += 1
    return proper_count / max(total_words, 1)


def _count_numbers(text: str) -> int:
    """Count numeric tokens (integers, decimals, percentages, currency)."""
    return len(re.findall(
        r'\b\d[\d,.]*%?'       # plain numbers / percentages
        r'|\$[\d,.]+[BMKbmk]?' # dollar amounts
        r'|\b\d{4}\b',         # four-digit years
        text,
    ))


def _count_dates(text: str) -> int:
    """Count date-like patterns."""
    return len(re.findall(
        r'\b(?:January|February|March|April|May|June|July|August|September|'
        r'October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec)'
        r'\s+\d{1,2}(?:,?\s+\d{4})?\b'
        r'|\b\d{1,2}/\d{1,2}/\d{2,4}\b'
        r'|\b\d{4}-\d{2}-\d{2}\b',
        text,
    ))


def _count_quotes(text: str) -> int:
    """Count quoted passages (direct speech / citation)."""
    return len(re.findall(r'["\u201c](.*?)["\u201d]', text, re.DOTALL))


def _signal_density(words: list[str], signal_set: frozenset) -> float:
    """Fraction of words matching a signal set."""
    if not words:
        return 0.0
    return sum(1 for w in words if w in signal_set) / len(words)


def _shannon_entropy(counts: list[float]) -> float:
    """Shannon entropy of a distribution (from narrative_energy)."""
    arr = np.array(counts, dtype=float)
    total = arr.sum()
    if total <= 0:
        return 0.0
    probs = arr / total
    probs = probs[probs > 0]
    return float(-np.sum(probs * np.log(probs)))


# ---------------------------------------------------------------------------
# Window-level metrics (adapted from regime_detector.compute_section_metrics)
# ---------------------------------------------------------------------------

def _compute_window_metrics(text: str) -> dict:
    """Compute rhetorical metrics for a text window.

    Returns metrics dict used by the segment classifier.
    """
    words = _extract_words(text)
    content = _content_words(text)
    sentences = _split_sentences(text)
    sent_lengths = [len(s.split()) for s in sentences] if sentences else [0]
    arr = np.array(sent_lengths, dtype=float)

    avg_sent_len = float(np.mean(arr)) if len(arr) else 0.0
    sent_variance = float(np.std(arr) / avg_sent_len) if avg_sent_len > 0 else 0.0

    word_count = len(words)
    proper_density = _estimate_proper_nouns(text)
    number_count = _count_numbers(text)
    date_count = _count_dates(text)
    quote_count = _count_quotes(text)

    argument_density = _signal_density(words, _ARGUMENT_SIGNALS)
    conclusion_density = _signal_density(words, _CONCLUSION_SIGNALS)
    exposition_density = _signal_density(words, _EXPOSITION_SIGNALS)

    # Description density (adjectives) — from narrative_energy
    adj_count = sum(
        1 for w in words
        if any(w.endswith(s) for s in _ADJECTIVE_SUFFIXES) and len(w) > 4
    )
    description_density = adj_count / max(word_count, 1)

    return {
        "word_count": word_count,
        "avg_sentence_length": round(avg_sent_len, 2),
        "sentence_variance": round(sent_variance, 3),
        "proper_noun_density": round(proper_density, 4),
        "number_density": round(number_count / max(word_count, 1), 4),
        "date_count": date_count,
        "quote_count": quote_count,
        "argument_signal_density": round(argument_density, 4),
        "conclusion_signal_density": round(conclusion_density, 4),
        "exposition_signal_density": round(exposition_density, 4),
        "description_density": round(description_density, 4),
    }


# ---------------------------------------------------------------------------
# Segment classifier (adapted from regime_detector.classify_regime)
# ---------------------------------------------------------------------------

def _classify_segment(metrics: dict) -> tuple[str, float]:
    """Classify a window into a segment type.

    Returns (segment_type, confidence).
    Segment types: exposition, argument, claim, conclusion.
    """
    scores: dict[str, float] = {
        "exposition": 0.0,
        "argument": 0.0,
        "claim": 0.0,
        "conclusion": 0.0,
    }

    exp_d = metrics.get("exposition_signal_density", 0.0)
    arg_d = metrics.get("argument_signal_density", 0.0)
    con_d = metrics.get("conclusion_signal_density", 0.0)
    pn_d = metrics.get("proper_noun_density", 0.0)
    num_d = metrics.get("number_density", 0.0)
    qt = metrics.get("quote_count", 0)
    desc_d = metrics.get("description_density", 0.0)
    avg_sl = metrics.get("avg_sentence_length", 15)

    # --- Exposition: reporting tone, source attribution, descriptive ---
    if exp_d > 0.015:
        scores["exposition"] += 0.35
    elif exp_d > 0.008:
        scores["exposition"] += 0.20
    if desc_d > 0.04:
        scores["exposition"] += 0.20
    elif desc_d > 0.02:
        scores["exposition"] += 0.10
    if avg_sl > 22:
        scores["exposition"] += 0.15
    if qt >= 2:
        scores["exposition"] += 0.15
    elif qt >= 1:
        scores["exposition"] += 0.08

    # --- Argument: causal/logical connectives, moderate length ---
    if arg_d > 0.015:
        scores["argument"] += 0.40
    elif arg_d > 0.008:
        scores["argument"] += 0.25
    if 15 < avg_sl < 30:
        scores["argument"] += 0.10
    # Arguments often have lower description density
    if desc_d < 0.03:
        scores["argument"] += 0.10
    # Hedged claims inside argumentation
    if pn_d > 0.02 and arg_d > 0.005:
        scores["argument"] += 0.15

    # --- Claim: high proper-noun density, numbers, dates, specifics ---
    if pn_d > 0.04:
        scores["claim"] += 0.35
    elif pn_d > 0.025:
        scores["claim"] += 0.20
    elif pn_d > 0.015:
        scores["claim"] += 0.10
    if num_d > 0.02:
        scores["claim"] += 0.25
    elif num_d > 0.01:
        scores["claim"] += 0.15
    date_count = metrics.get("date_count", 0)
    if date_count >= 2:
        scores["claim"] += 0.15
    elif date_count >= 1:
        scores["claim"] += 0.08
    if qt >= 1:
        scores["claim"] += 0.10

    # --- Conclusion: wrap-up signals, summary tone ---
    if con_d > 0.012:
        scores["conclusion"] += 0.40
    elif con_d > 0.006:
        scores["conclusion"] += 0.25
    if avg_sl > 18:
        scores["conclusion"] += 0.10
    # Conclusions tend to re-state, lower novelty
    if pn_d < 0.02 and arg_d < 0.005 and con_d > 0.003:
        scores["conclusion"] += 0.15

    # Pick winner
    best = max(scores, key=scores.get)  # type: ignore[arg-type]
    best_score = scores[best]
    total = sum(scores.values())
    confidence = best_score / total if total > 0 else 0.25

    return best, round(min(confidence, 1.0), 3)


# ---------------------------------------------------------------------------
# Hysteresis smoothing (from regime_detector.detect_regimes)
# ---------------------------------------------------------------------------

def _smooth_segment_types(raw_types: list[str]) -> list[str]:
    """Apply 2-of-3 hysteresis to prevent segment-type flicker."""
    if not raw_types:
        return []

    smoothed: list[str] = []
    current = raw_types[0]

    for i, candidate in enumerate(raw_types):
        if i == 0:
            smoothed.append(current)
            continue

        if candidate != current:
            window_start = max(0, i - 2)
            window = raw_types[window_start:i + 1]
            counts = Counter(window)
            if counts.get(candidate, 0) >= 2:
                current = candidate
        smoothed.append(current)

    return smoothed


# ---------------------------------------------------------------------------
# 1. segment_transcript
# ---------------------------------------------------------------------------

_DEFAULT_WINDOW = 500  # words per window (approximate)
_WINDOW_OVERLAP = 50   # word overlap to avoid splitting mid-thought


def segment_transcript(
    text: str,
    window_size: int = _DEFAULT_WINDOW,
) -> list[dict]:
    """Split a long transcript/article into logical, typed segments.

    Uses a sliding window (~500 words) with metrics computed per window,
    regime-detection-style classification, and hysteresis smoothing.

    Args:
        text: Raw article or transcript body.
        window_size: Approximate word count per segment window.

    Returns:
        List of segment dicts:
        {
            "text": str,
            "start_idx": int,   # char offset in original text
            "end_idx": int,
            "segment_type": "exposition" | "argument" | "claim" | "conclusion",
            "confidence": float,
            "metrics": dict,
        }
    """
    if not text or not text.strip():
        return []

    # Tokenise into words preserving char offsets
    tokens = list(re.finditer(r'\S+', text))
    if not tokens:
        return []

    n_tokens = len(tokens)
    if n_tokens <= window_size:
        # Short text — single segment
        metrics = _compute_window_metrics(text)
        seg_type, confidence = _classify_segment(metrics)
        return [{
            "text": text,
            "start_idx": 0,
            "end_idx": len(text),
            "segment_type": seg_type,
            "confidence": confidence,
            "metrics": metrics,
        }]

    # Build windows
    raw_segments: list[dict] = []
    step = max(window_size - _WINDOW_OVERLAP, 100)
    pos = 0

    while pos < n_tokens:
        end = min(pos + window_size, n_tokens)

        # Try to snap window end to a sentence boundary
        snapped_end = end
        if end < n_tokens:
            # Look ahead up to 30 tokens for sentence-ending punctuation
            for j in range(end, min(end + 30, n_tokens)):
                tok_text = tokens[j].group()
                if tok_text and tok_text[-1] in ".!?":
                    snapped_end = j + 1
                    break
            else:
                snapped_end = end

        start_char = tokens[pos].start()
        end_char = tokens[min(snapped_end, n_tokens) - 1].end()
        window_text = text[start_char:end_char]

        metrics = _compute_window_metrics(window_text)
        seg_type, confidence = _classify_segment(metrics)

        raw_segments.append({
            "text": window_text,
            "start_idx": start_char,
            "end_idx": end_char,
            "segment_type": seg_type,
            "confidence": confidence,
            "metrics": metrics,
        })

        pos += step
        if snapped_end > pos:
            pos = snapped_end  # advance past the snapped boundary

    # Apply hysteresis smoothing
    raw_types = [s["segment_type"] for s in raw_segments]
    smoothed_types = _smooth_segment_types(raw_types)
    for seg, stype in zip(raw_segments, smoothed_types):
        seg["segment_type"] = stype

    # Merge consecutive segments of the same type
    merged: list[dict] = []
    for seg in raw_segments:
        if merged and merged[-1]["segment_type"] == seg["segment_type"]:
            prev = merged[-1]
            prev["text"] = text[prev["start_idx"]:seg["end_idx"]]
            prev["end_idx"] = seg["end_idx"]
            # Re-compute merged metrics for accuracy
            prev["metrics"] = _compute_window_metrics(prev["text"])
            _, prev["confidence"] = _classify_segment(prev["metrics"])
        else:
            merged.append(dict(seg))

    return merged


# ---------------------------------------------------------------------------
# 2. extract_themes
# ---------------------------------------------------------------------------

def extract_themes(text: str, max_themes: int = 10) -> list[dict]:
    """Identify dominant themes/topics in the text.

    Uses keyword frequency and co-occurrence clustering adapted from
    narrative_energy's keyword extraction.

    Args:
        text: Raw article or transcript body.
        max_themes: Maximum number of themes to return.

    Returns:
        List of theme dicts:
        {
            "theme": str,         # representative keyword
            "keywords": [str],    # cluster of related keywords
            "energy": float,      # theme prominence (0-1)
            "concentrated": bool, # True if theme is locally concentrated
        }
    """
    if not text or not text.strip():
        return []

    words = _content_words(text)
    if not words:
        return []

    total = len(words)

    # Frequency-weighted keyword extraction
    freq = Counter(words)

    # Keep only words appearing 3+ times or in top 5% by frequency
    min_count = max(3, total // 200)
    candidates = {w: c for w, c in freq.items() if c >= min_count and len(w) > 3}
    if not candidates:
        # Relax threshold for short texts
        candidates = {w: c for w, c in freq.most_common(30) if len(w) > 3}
    if not candidates:
        return []

    # Co-occurrence clustering: words that appear within 15-word windows
    # are clustered together (inspired by theme energy computation)
    co_occur: dict[str, Counter] = {w: Counter() for w in candidates}
    window_radius = 15
    word_positions: dict[str, list[int]] = {}
    for i, w in enumerate(words):
        if w in candidates:
            word_positions.setdefault(w, []).append(i)

    for w, positions in word_positions.items():
        for pos in positions:
            lo = max(0, pos - window_radius)
            hi = min(total, pos + window_radius + 1)
            for j in range(lo, hi):
                neighbour = words[j]
                if neighbour != w and neighbour in candidates:
                    co_occur[w][neighbour] += 1

    # Greedy clustering: assign each keyword to the cluster whose seed it
    # co-occurs with most strongly
    sorted_keywords = sorted(candidates.keys(), key=lambda w: candidates[w], reverse=True)
    assigned: set[str] = set()
    clusters: list[tuple[str, list[str]]] = []

    for seed in sorted_keywords:
        if seed in assigned:
            continue
        cluster = [seed]
        assigned.add(seed)

        # Pull in co-occurring words not yet assigned
        for partner, strength in co_occur[seed].most_common(8):
            if partner not in assigned and strength >= 2:
                cluster.append(partner)
                assigned.add(partner)

        clusters.append((seed, cluster))
        if len(clusters) >= max_themes:
            break

    # Compute energy per cluster (adapted from narrative_energy.compute_theme_energy)
    # Energy = (keyword_freq / total_words) * sqrt(total_words)
    length_weight = math.sqrt(total)
    max_energy = 0.0
    themes: list[dict] = []

    for seed, kw_list in clusters:
        kw_freq = sum(freq.get(w, 0) for w in kw_list)
        energy = (kw_freq / total) * length_weight
        if energy > max_energy:
            max_energy = energy

        # Concentration: is the keyword usage clustered in a small part of
        # the text, or spread evenly?
        positions = []
        for w in kw_list:
            positions.extend(word_positions.get(w, []))
        positions.sort()

        concentrated = False
        if len(positions) >= 3:
            pos_arr = np.array(positions, dtype=float) / max(total, 1)
            spread = float(np.std(pos_arr))
            # If stddev of normalised positions < 0.25 the theme is localised
            concentrated = spread < 0.25

        themes.append({
            "theme": seed,
            "keywords": kw_list,
            "energy": round(energy, 4),
            "concentrated": concentrated,
        })

    # Normalise energy to [0, 1]
    if max_energy > 0:
        for t in themes:
            t["energy"] = round(t["energy"] / max_energy, 4)

    # Sort by energy descending
    themes.sort(key=lambda t: t["energy"], reverse=True)
    return themes[:max_themes]


# ---------------------------------------------------------------------------
# 3. score_claim_density
# ---------------------------------------------------------------------------

def score_claim_density(segment: str) -> float:
    """Score how claim-dense a text segment is on a 0-1 scale.

    High claim density = lots of specific, verifiable assertions:
      - Proper nouns (people, places, organisations)
      - Numbers and statistics
      - Dates and time references
      - Direct quotes / attributed speech
      - Low filler / hedging

    Args:
        segment: A text segment (typically one window from segment_transcript).

    Returns:
        Float in [0.0, 1.0] where 1.0 = maximally claim-dense.
    """
    if not segment or not segment.strip():
        return 0.0

    words = _extract_words(segment)
    word_count = len(words)
    if word_count < 5:
        return 0.0

    # Component scores (each 0-1, then weighted)
    # 1. Proper noun density (weight: 0.30)
    pn_density = _estimate_proper_nouns(segment)
    # Scale: 0.05+ is very high for news/transcripts
    pn_score = min(pn_density / 0.06, 1.0)

    # 2. Numeric density (weight: 0.25)
    num_count = _count_numbers(segment)
    num_density = num_count / max(word_count, 1)
    num_score = min(num_density / 0.03, 1.0)

    # 3. Date specificity (weight: 0.15)
    date_count = _count_dates(segment)
    date_score = min(date_count / 3.0, 1.0)

    # 4. Quote / attribution presence (weight: 0.15)
    quote_count = _count_quotes(segment)
    quote_score = min(quote_count / 3.0, 1.0)

    # 5. Assertion density: low hedging, active voice indicators (weight: 0.15)
    # Hedge words reduce score
    hedge_words = frozenset({
        "maybe", "perhaps", "possibly", "might", "could", "may",
        "seems", "appears", "likely", "unlikely", "reportedly",
        "allegedly", "supposedly", "rumored", "rumoured",
    })
    hedge_count = sum(1 for w in words if w in hedge_words)
    hedge_ratio = hedge_count / max(word_count, 1)
    assertion_score = max(1.0 - (hedge_ratio * 20.0), 0.0)

    # Weighted combination
    density = (
        0.30 * pn_score
        + 0.25 * num_score
        + 0.15 * date_score
        + 0.15 * quote_score
        + 0.15 * assertion_score
    )

    return round(min(max(density, 0.0), 1.0), 4)


# ---------------------------------------------------------------------------
# 4. prepare_for_extraction — main entry point
# ---------------------------------------------------------------------------

_HIGH_DENSITY_THRESHOLD = 0.35


def prepare_for_extraction(article_body: str) -> dict:
    """Pre-process an article or transcript for downstream AI claim extraction.

    Segments the text, extracts themes, scores claim density per segment,
    and returns a structured dict ready for focused AI parsing.

    Args:
        article_body: Raw article/transcript body text.

    Returns:
        {
            "segments": [
                {
                    "text": str,
                    "start_idx": int,
                    "end_idx": int,
                    "segment_type": str,
                    "confidence": float,
                    "metrics": dict,
                    "claim_density": float,
                },
                ...
            ],
            "themes": [
                {
                    "theme": str,
                    "keywords": [str],
                    "energy": float,
                    "concentrated": bool,
                },
                ...
            ],
            "total_segments": int,
            "high_density_segments": int,
            "estimated_claims": int,
        }
    """
    if not article_body or not article_body.strip():
        return {
            "segments": [],
            "themes": [],
            "total_segments": 0,
            "high_density_segments": 0,
            "estimated_claims": 0,
        }

    # Step 1: segment
    segments = segment_transcript(article_body)

    # Step 2: score claim density per segment
    high_density_count = 0
    for seg in segments:
        cd = score_claim_density(seg["text"])
        seg["claim_density"] = cd
        if cd >= _HIGH_DENSITY_THRESHOLD:
            high_density_count += 1

    # Step 3: extract themes from full text
    themes = extract_themes(article_body)

    # Step 4: estimate total extractable claims
    # Heuristic: ~1 claim per 120 words in high-density segments,
    #            ~1 claim per 300 words in low-density segments.
    estimated_claims = 0
    for seg in segments:
        wc = seg["metrics"].get("word_count", 0)
        if seg["claim_density"] >= _HIGH_DENSITY_THRESHOLD:
            estimated_claims += max(1, wc // 120)
        else:
            estimated_claims += max(0, wc // 300)

    return {
        "segments": segments,
        "themes": themes,
        "total_segments": len(segments),
        "high_density_segments": high_density_count,
        "estimated_claims": estimated_claims,
    }
