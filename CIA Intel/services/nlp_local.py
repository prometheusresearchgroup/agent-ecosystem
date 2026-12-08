"""
CIA Intel — Local NLP: entity extraction + keyword extraction + summarization.

Zero API cost replacement for Gemini CLI-based NLP. Uses:
1. Regex NER for named entities (capitalized phrases, known patterns)
2. TF-IDF-style keyword extraction from headlines
3. First-sentence extraction for summaries
4. Entity-based location detection from the geocoding table

Designed to match the exact interface of nlp.extract_entities_and_keywords().
"""

import re
from html import unescape
from typing import Optional


def _strip_html(text: str) -> str:
    """Remove HTML tags and decode entities."""
    text = re.sub(r'<[^>]+>', ' ', text)
    text = unescape(text)
    text = re.sub(r'\s+', ' ', text)
    return text.strip()


# ── Entity Extraction ────────────────────────────────────────────────────────

# Common titles/prefixes that precede person names in news
_TITLES = frozenset({
    "president", "prime minister", "minister", "secretary", "senator",
    "representative", "governor", "mayor", "general", "admiral",
    "chancellor", "king", "queen", "prince", "princess", "pope",
    "chairman", "chairwoman", "ceo", "cfo", "director", "chief",
    "ambassador", "envoy", "spokesman", "spokesperson", "leader",
    "commander", "colonel", "captain", "lieutenant", "sergeant",
    "dr", "prof", "mr", "mrs", "ms",
})

# Words that look like entities but aren't (common in news headlines)
_ENTITY_STOPWORDS = frozenset({
    "The", "This", "That", "These", "Those", "When", "Where",
    "What", "Which", "How", "Who", "Why", "But", "And", "For",
    "Not", "All", "Any", "Can", "Had", "Has", "Have", "May",
    "New", "Old", "See", "Way", "Its", "Let", "Say", "She",
    "Too", "Use", "Her", "His", "Our", "Now", "Top", "Big",
    "One", "Two", "First", "Last", "Most", "More", "Many",
    "Just", "Also", "Still", "Even", "Back", "Next", "Over",
    "Some", "Such", "Much", "Well", "Yet", "Set", "Get",
    "Take", "Make", "Give", "Come", "Keep", "Part", "Full",
    "High", "Low", "Long", "Good", "Bad", "Real", "True",
    "Here", "There", "Every", "Each", "Both", "Only", "Very",
    "After", "Before", "About", "Under", "Since", "Until",
    "While", "During", "Between", "Among", "Against", "Through",
    "Around", "Behind", "Below", "Above", "Along", "Across",
    "Amid", "Despite", "Beyond", "Near", "Within", "Without",
    "According", "Updated", "Breaking", "Exclusive", "Live",
    "Watch", "Read", "Click", "Subscribe", "Sign", "Join",
    "Photo", "Video", "Report", "Analysis", "Opinion", "Editorial",
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
    "Saturday", "Sunday", "January", "February", "March",
    "April", "June", "July", "August", "September", "October",
    "November", "December", "Today", "Yesterday", "Tomorrow",
    "Morning", "Evening", "Night", "Week", "Month", "Year",
})

# Known organizations / acronyms that regex might miss
_KNOWN_ORGS = frozenset({
    "UN", "EU", "NATO", "WHO", "IMF", "FBI", "CIA", "NSA", "DOJ",
    "SEC", "Fed", "ECB", "OPEC", "BRICS", "G7", "G20", "ASEAN",
    "IAEA", "ICC", "ICJ", "WTO", "SWIFT", "NASDAQ", "NYSE",
    "RAND", "CSIS", "CFR", "JWST", "CERN", "NASA", "ESA",
    "ISIS", "Hamas", "Hezbollah", "Taliban", "Wagner",
    "Reuters", "Bloomberg", "AP", "AFP",
})

# Regex: 1-4 consecutive capitalized words (proper nouns)
# Single cap word must be 3+ chars to avoid "A", "I", etc.
_CAP_PHRASE_MULTI = re.compile(
    r'\b([A-Z][a-zà-ÿ]+(?:\s+(?:of|the|and|for|de|del|van|von|al|bin|el)\s+)?'
    r'(?:[A-Z][a-zà-ÿ]+)(?:\s+[A-Z][a-zà-ÿ]+){0,2})\b'
)
_CAP_WORD_SINGLE = re.compile(r'\b([A-Z][a-zà-ÿ]{2,})\b')

# Regex: ALL-CAPS acronyms (2-6 letters), but not common words
_ACRONYM = re.compile(r'\b([A-Z]{2,6})\b')
_ACRONYM_SKIP = frozenset({
    "AM", "PM", "ET", "UTC", "GMT", "EST", "PST", "CST",
    "OK", "US", "UK", "TV", "ID", "IT", "OR", "AN", "AT",
    "IS", "IF", "IN", "ON", "TO", "UP", "BY", "SO", "NO",
    "OF", "AS", "DO", "HE", "WE", "MY", "ME",
})

# Regex: quoted entity names
_QUOTED = re.compile(r'"([^"]{3,50})"')


def extract_entities(headline: str, body: str) -> list[str]:
    """Extract named entities from news article text using regex patterns."""
    clean_body = _strip_html(body[:3000]) if body else ""
    text = f"{headline}. {clean_body}"
    seen = set()
    seen_lower = set()  # dedup case-insensitive
    entities = []

    def _add(entity: str):
        key = entity.strip()
        if not key:
            return
        if key in seen or key.lower() in seen_lower:
            return
        if key.split()[0] in _ENTITY_STOPWORDS:
            return
        # Skip things that look like HTML/code artifacts
        if re.search(r'[<>={}()\[\]/\\]', key):
            return
        seen.add(key)
        seen_lower.add(key.lower())
        entities.append(key)

    # 1. Multi-word capitalized phrases (highest quality — "Benjamin Netanyahu")
    for match in _CAP_PHRASE_MULTI.finditer(text):
        _add(match.group(1))

    # 2. Single capitalized words from headline (headline caps = intentional entities)
    for match in _CAP_WORD_SINGLE.finditer(headline):
        word = match.group(1)
        if len(word) >= 3:
            _add(word)

    # 3. Single capitalized words from body (only if they appear 2+ times = likely entity)
    word_counts = {}
    for match in _CAP_WORD_SINGLE.finditer(clean_body):
        w = match.group(1)
        if len(w) >= 3:
            word_counts[w] = word_counts.get(w, 0) + 1
    for word, count in sorted(word_counts.items(), key=lambda x: x[1], reverse=True):
        if count >= 2:
            _add(word)

    # 4. Known acronyms
    for match in _ACRONYM.finditer(text):
        word = match.group(1)
        if word in _KNOWN_ORGS:
            _add(word)
        elif word not in _ACRONYM_SKIP and len(word) >= 3:
            # Unknown 3+ letter acronyms that appear multiple times
            if text.count(word) >= 2:
                _add(word)

    # 5. Quoted names from headline
    for match in _QUOTED.finditer(headline):
        _add(match.group(1))

    return entities[:20]


# ── Keyword Extraction ───────────────────────────────────────────────────────

_KW_STOPWORDS = frozenset({
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
    "to", "of", "in", "for", "on", "at", "by", "with", "from", "as",
    "it", "its", "has", "had", "have", "will", "would", "could", "should",
    "may", "might", "can", "do", "does", "did", "not", "no", "but", "and",
    "or", "if", "than", "that", "this", "so", "up", "out", "about", "into",
    "over", "after", "also", "new", "say", "says", "said", "told", "added",
    "more", "most", "just", "still", "now", "even", "back", "get", "got",
    "set", "take", "make", "see", "come", "go", "been", "being", "here",
    "there", "when", "where", "how", "what", "who", "which", "why",
    "first", "last", "next", "one", "two", "three", "many", "much",
    "some", "any", "all", "each", "every", "both", "few", "other",
    "own", "same", "only", "very", "well", "too", "yet", "then",
    "per", "via", "his", "her", "their", "our", "your",
})


def extract_keywords(headline: str, body: str) -> list[str]:
    """Extract topic keywords from headline and opening body text."""
    # Headline words carry the most signal
    text = f"{headline} {headline} {body[:500]}"  # headline double-weighted
    words = re.findall(r'[a-zA-Z]{3,}', text.lower())

    # Count frequencies (crude TF)
    freq = {}
    for w in words:
        if w not in _KW_STOPWORDS:
            freq[w] = freq.get(w, 0) + 1

    # Sort by frequency, take top keywords
    sorted_kw = sorted(freq.items(), key=lambda x: x[1], reverse=True)
    return [w for w, _ in sorted_kw[:10]]


# ── Summary Extraction ───────────────────────────────────────────────────────

_SENT_SPLIT = re.compile(r'(?<=[.!?])\s+')


def extract_summary(headline: str, body: str) -> str:
    """Extract a one-sentence summary (first real sentence of body, or headline)."""
    if not body or len(body.strip()) < 30:
        return headline

    # Strip HTML first
    cleaned = _strip_html(body.strip())

    if len(cleaned) < 30:
        return headline

    # Skip dateline patterns like "WASHINGTON (AP) —" or "LONDON, March 30 (Reuters) —"
    cleaned = re.sub(
        r'^[A-Z][A-Z\s,]+\s*\([^)]+\)\s*[—–-]\s*', '', cleaned
    )
    cleaned = re.sub(
        r'^[A-Z][A-Z\s,]+[—–-]\s*', '', cleaned
    )
    # Skip "[VIDEO DESCRIPTION]" or "[IMAGE]" prefixes
    cleaned = re.sub(r'^\[.*?\]\s*', '', cleaned)

    if not cleaned:
        return headline

    sentences = _SENT_SPLIT.split(cleaned.strip())
    if sentences:
        first = sentences[0].strip()
        # If first sentence is too short, combine with second
        if len(first) < 40 and len(sentences) > 1:
            first = f"{first} {sentences[1].strip()}"
        return first[:300]

    return headline


# ── Location Extraction ──────────────────────────────────────────────────────

def extract_location(headline: str, body: str, entities: list[str]) -> Optional[str]:
    """Extract the primary geographic location from entities and text.

    Uses the geocoding known-locations table for validation.
    Priority: dateline > headline entities > headline scan > body entities.
    Avoids matching countries that just happen to appear in body text.
    """
    from services.geo_local import _LOCATIONS, _SORTED_KEYS

    clean_body = _strip_html(body[:500]) if body else ""

    # Strategy 1: Dateline extraction — most reliable (e.g., "WASHINGTON (AP) —")
    if clean_body:
        dateline = re.match(r'^([A-Z][A-Z\s,]+?)(?:\s*[,(]|\s*[—–-])', clean_body)
        if dateline:
            loc = dateline.group(1).strip().title()
            if loc.lower() in _LOCATIONS:
                return loc

    # Strategy 2: Check headline for known location names (headline = intentional focus)
    headline_lower = headline.lower()
    for loc_name in _SORTED_KEYS:
        if len(loc_name) >= 3 and f" {loc_name}" in f" {headline_lower}":
            return loc_name.title()

    # Strategy 3: Check entities against known locations
    for entity in entities[:10]:
        key = entity.lower().strip()
        if key in _LOCATIONS:
            return entity

    return None


# ── Public API (drop-in replacement) ─────────────────────────────────────────

def extract_entities_and_keywords(headline: str, body: str) -> dict:
    """
    Drop-in replacement for nlp.extract_entities_and_keywords().
    Returns {"entities": [...], "keywords": [...], "summary": "...", "location": "..."}.

    Zero API cost — fully local regex + keyword analysis.
    """
    entities = extract_entities(headline, body or "")
    keywords = extract_keywords(headline, body or "")
    summary = extract_summary(headline, body or "")
    location = extract_location(headline, body or "", entities)

    return {
        "entities": entities,
        "keywords": keywords,
        "summary": summary,
        "location": location,
    }
