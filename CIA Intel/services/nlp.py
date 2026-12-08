"""
CIA Intel — NLP: entity extraction + keyword extraction + summarization.

Uses Gemini CLI ($0 cost) for all heavy NLP work.
Falls back to simple regex extraction if Gemini unavailable.
"""
import json
import os
import re
import subprocess
from typing import Optional


GEMINI_CLI = "/usr/bin/gemini"


def _call_gemini(prompt: str, timeout: int = 30) -> Optional[str]:
    """Call Gemini CLI with a prompt, return response text or None."""
    if not os.path.exists(GEMINI_CLI):
        return None
    try:
        result = subprocess.run(
            [GEMINI_CLI, "-p", prompt],
            capture_output=True, text=True, timeout=timeout,
            env={**os.environ, "TERM": "dumb"},
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    except (subprocess.TimeoutExpired, Exception):
        pass
    return None


def _extract_json(text: str) -> Optional[dict]:
    """Extract JSON object from LLM response text."""
    # Try to find JSON block
    match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            pass
    # Try raw JSON
    match = re.search(r'\{[^{}]*\}', text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            pass
    return None


def _fallback_entities(headline: str, body: str) -> list[str]:
    """Simple regex-based entity extraction (capitalized multi-word phrases)."""
    text = f"{headline}. {body[:500]}"
    # Match 2-3 consecutive capitalized words (likely proper nouns)
    matches = re.findall(r'\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\b', text)
    # Deduplicate, filter common non-entities
    stopwords = {"The", "This", "That", "These", "Those", "When", "Where",
                 "What", "Which", "How", "Who", "Why", "But", "And", "For",
                 "Not", "All", "Any", "Can", "Had", "Has", "Have", "May",
                 "New", "Old", "See", "Way", "Its", "Let", "Say", "She",
                 "Too", "Use", "Her", "His", "Our"}
    seen = set()
    entities = []
    for m in matches:
        if m not in seen and m.split()[0] not in stopwords:
            seen.add(m)
            entities.append(m)
    return entities[:15]


def _fallback_keywords(headline: str, body: str) -> list[str]:
    """Simple keyword extraction from headline words."""
    stopwords = {"the", "a", "an", "is", "are", "was", "were", "be", "been",
                 "to", "of", "in", "for", "on", "at", "by", "with", "from",
                 "as", "it", "its", "has", "had", "have", "will", "would",
                 "could", "should", "may", "might", "can", "do", "does",
                 "did", "not", "no", "but", "and", "or", "if", "than",
                 "that", "this", "so", "up", "out", "about", "into",
                 "over", "after", "also", "new", "say", "says", "said"}
    words = re.findall(r'[a-zA-Z]{3,}', headline.lower())
    return [w for w in words if w not in stopwords][:10]


def extract_entities_and_keywords(headline: str, body: str) -> dict:
    """
    Extract named entities and keywords from article text.
    Returns {"entities": [...], "keywords": [...], "summary": "..."}.
    """
    text_snippet = body[:1500] if body else headline

    prompt = (
        "Extract named entities and keywords from this news article. "
        "Return ONLY a JSON object with these keys:\n"
        '- "entities": list of named entities (people, organizations, countries, places)\n'
        '- "keywords": list of 5-10 topic keywords\n'
        '- "summary": one-sentence summary\n'
        '- "location": primary geographic location mentioned (or null)\n\n'
        f"Headline: {headline}\n\nText: {text_snippet}"
    )

    result = _call_gemini(prompt)
    if result:
        parsed = _extract_json(result)
        if parsed:
            return {
                "entities": parsed.get("entities", [])[:20],
                "keywords": parsed.get("keywords", [])[:10],
                "summary": parsed.get("summary", ""),
                "location": parsed.get("location"),
            }

    # Fallback to regex
    return {
        "entities": _fallback_entities(headline, body or ""),
        "keywords": _fallback_keywords(headline, body or ""),
        "summary": headline,
        "location": None,
    }
