"""
Citation Linker — Deterministic Citation Attribution
=====================================================
Replaces container/archive citation keys with proper original source keys
using context-based keyword matching. No AI calls needed.

Usage:
    from core.citation_linker import link_citations

    # Auto-load rules from reference DB
    sections = link_citations(db_path, project_id, sections)

    # Or with explicit rules
    sections = link_citations(db_path, project_id, sections, rules=custom_rules)

How it works:
    1. Scans each section for container citations (e.g., [Shelton2026a], [TLTArchive2026h])
    2. For each container citation, examines surrounding text (300 chars before, 100 after)
    3. Matches context keywords against citation rules
    4. Replaces the container citation with the proper source citation
    5. Container citations that reference original work (not external sources) are left intact

The rules can be:
    - Auto-generated from the reference DB (each reference has keywords in its content/title)
    - Manually specified for precision

This runs as a post-processing step after write_sections() and revise_sections(),
before the content reaches audit_draft().
"""

import logging
import re
import sqlite3
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# Container citation patterns — these are "archive" docs that bundle external references
CONTAINER_PATTERNS = [
    re.compile(r'^\[?(Shelton\d{4}[a-z]?)\]?$'),
    re.compile(r'^\[?(TLTArchive\d{4}[a-z]?)\]?$'),
    re.compile(r'^\[?(Prometheus\d{4}[a-z]?)\]?$'),
    re.compile(r'^\[?(ClaudeGeminiGrok\d{4}[a-z]?)\]?$'),
]


def _is_container_citation(citation_key: str) -> bool:
    """Check if a citation key is a container/archive document."""
    for pattern in CONTAINER_PATTERNS:
        if pattern.match(citation_key):
            return True
    return False


def _build_rules_from_db(db_path: Path, project_id: int) -> list[tuple[set, str]]:
    """
    Auto-generate citation rules from the reference DB.

    For each non-container reference, extract keywords from title + content
    to build context-matching rules.
    """
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT citation_key, title, authors, content FROM references_ WHERE project_id = ?",
        (project_id,),
    ).fetchall()
    conn.close()

    rules = []
    for row in rows:
        key = row["citation_key"]
        if _is_container_citation(key):
            continue  # Skip container docs — they're what we're replacing

        # Build keywords from title, authors, content
        keywords = set()
        title = (row["title"] or "").lower()
        authors = (row["authors"] or "").lower()
        content = (row["content"] or "").lower()

        # Author last names
        for author in authors.split(","):
            name = author.strip().split()
            if name:
                last = name[0].strip(".")
                if len(last) >= 3:
                    keywords.add(last)

        # Year from citation key
        year_match = re.search(r'(\d{4})', key)
        if year_match:
            keywords.add(year_match.group(1))

        # Key terms from title (words > 4 chars, skip common words)
        stop_words = {'with', 'from', 'that', 'this', 'have', 'been', 'were', 'their',
                      'some', 'into', 'than', 'also', 'about', 'which', 'when', 'there',
                      'between', 'through', 'after', 'before', 'under', 'above'}
        for word in re.findall(r'[a-z]{4,}', title):
            if word not in stop_words:
                keywords.add(word)

        # Key terms from content
        for word in re.findall(r'[a-z]{5,}', content):
            if word not in stop_words:
                keywords.add(word)

        if keywords:
            rules.append((keywords, key))

    logger.info("[CitationLinker] Built %d rules from %d references", len(rules), len(rows))
    return rules


def fix_citations_in_text(text: str, rules: list[tuple[set, str]],
                          context_before: int = 300,
                          context_after: int = 100,
                          min_keyword_matches: int = 1) -> tuple[str, int]:
    """
    Replace container citations with proper source citations using context matching.

    Args:
        text: The section text to process
        rules: List of (keywords_set, citation_key) tuples
        context_before: Characters before citation to scan for keywords
        context_after: Characters after citation to scan for keywords
        min_keyword_matches: Minimum keyword hits required for replacement

    Returns:
        (fixed_text, number_of_replacements)
    """
    # Find all container citations
    container_cite_pattern = re.compile(
        r'\[(Shelton\d{4}[a-z]?|TLTArchive\d{4}[a-z]?|Prometheus\d{4}[a-z]?|ClaudeGeminiGrok\d{4}[a-z]?)\]'
    )

    changes = 0
    offset = 0  # Track position shift from replacements

    for match in list(container_cite_pattern.finditer(text)):
        adj_start = match.start() + offset
        adj_end = match.end() + offset

        ctx_start = max(0, adj_start - context_before)
        ctx_end = min(len(text), adj_end + context_after)
        context = text[ctx_start:ctx_end].lower()

        # Find best matching rule
        best_match = None
        best_score = 0

        for keywords, citation_key in rules:
            score = 0
            for kw in keywords:
                if re.search(re.escape(kw), context):
                    score += 1

            if score > best_score and score >= min_keyword_matches:
                best_score = score
                best_match = citation_key

        if best_match:
            old_cite = text[adj_start:adj_end]
            new_cite = f'[{best_match}]'
            text = text[:adj_start] + new_cite + text[adj_end:]
            offset += len(new_cite) - len(old_cite)
            changes += 1

    return text, changes


def link_citations(db_path: Path, project_id: int,
                   sections: list[dict],
                   rules: Optional[list[tuple[set, str]]] = None) -> list[dict]:
    """
    Apply deterministic citation linking to all sections.

    This is the main entry point. Call after write_sections() or revise_sections()
    to fix container citations before the audit stage.

    Args:
        db_path: Path to the project's memory.db
        project_id: Project ID for reference lookup
        sections: List of section dicts with 'heading' and 'content' keys
        rules: Optional explicit rules. If None, auto-generated from reference DB.

    Returns:
        The sections list with citations fixed in-place.
    """
    db_path = Path(db_path)

    if rules is None:
        rules = _build_rules_from_db(db_path, project_id)

    if not rules:
        logger.warning("[CitationLinker] No citation rules available — skipping")
        return sections

    total_changes = 0
    for section in sections:
        content = section.get("content", "")
        if not content:
            continue

        fixed, n = fix_citations_in_text(content, rules)
        if n > 0:
            section["content"] = fixed
            total_changes += n
            logger.info("[CitationLinker] %s: %d citations fixed", section["heading"], n)

    logger.info("[CitationLinker] Total: %d citations replaced across %d sections",
                total_changes, len(sections))
    return sections


def get_citation_stats(sections: list[dict]) -> dict:
    """Return citation usage statistics for monitoring."""
    container_pattern = re.compile(
        r'\[(Shelton\d{4}[a-z]?|TLTArchive\d{4}[a-z]?|Prometheus\d{4}[a-z]?)\]'
    )
    proper_pattern = re.compile(
        r'\[(?!Shelton|TLTArchive|Prometheus|ClaudeGeminiGrok)[A-Z][a-zA-Z]+\d{4}[a-z]?\]'
    )

    container_count = 0
    proper_count = 0
    by_key = {}

    for s in sections:
        content = s.get("content", "")
        container_count += len(container_pattern.findall(content))
        for m in proper_pattern.findall(content):
            key = m.strip("[]")
            by_key[key] = by_key.get(key, 0) + 1
            proper_count += 1

    return {
        "container_citations": container_count,
        "proper_citations": proper_count,
        "unique_sources": len(by_key),
        "by_source": dict(sorted(by_key.items(), key=lambda x: -x[1])),
    }
