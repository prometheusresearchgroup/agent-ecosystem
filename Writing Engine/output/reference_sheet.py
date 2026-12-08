"""
reference_sheet.py — Bibliography and reference sheet generation.

Generates formatted reference sheets, inline citations, and bibliography sections
from project reference data. Supports APA, Chicago, IEEE, and plain citation styles.

References are stored as JSON in the project's analysis_sections table
under section_name='references', or passed directly as structured dicts.
"""
import html
import json
import logging
import re
import sqlite3
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


# ── Reference Schema ─────────────────────────────────────────────────────────
# Each reference is a dict:
# {
#     "citation_key": "Smith2025",
#     "authors": ["Smith, J.", "Doe, A. B."],
#     "year": "2025",
#     "title": "Article Title",
#     "source": "Journal Name or Publisher",
#     "url": "https://...",
#     "volume": "12",           # optional
#     "issue": "3",             # optional
#     "pages": "45-67",         # optional
#     "doi": "10.1234/...",     # optional
#     "accessed_at": "2026-03-07",  # optional
#     "reliability_score": 85,  # optional (0-100)
#     "summary": "Brief summary of the source",  # optional
#     "type": "journal" | "book" | "web" | "report" | "news",  # optional
# }


def _get_conn(db_path: Path) -> sqlite3.Connection:
    """Get a connection with row factory."""
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _load_references(db_path: Path, project_id: int) -> list[dict]:
    """Load references from the analysis_sections table.

    References are stored as a JSON array under section_name='references'.
    Falls back to empty list if not found.
    """
    try:
        conn = _get_conn(db_path)
        row = conn.execute(
            "SELECT content FROM analysis_sections "
            "WHERE project_id=? AND section_name='references' "
            "ORDER BY generated_at DESC LIMIT 1",
            (project_id,),
        ).fetchone()
        conn.close()

        if row:
            refs = json.loads(row["content"])
            if isinstance(refs, list):
                return refs
            elif isinstance(refs, dict) and "references" in refs:
                return refs["references"]
        return []
    except Exception as e:
        logger.error("Failed to load references from DB: %s", e)
        return []


def format_citation(reference: dict, style: str = "apa") -> str:
    """Format a single reference in the given citation style.

    Args:
        reference: Reference dict (see schema above).
        style: "apa", "chicago", "ieee", or "plain".

    Returns:
        Formatted citation string.
    """
    authors = reference.get("authors", [])
    year = reference.get("year", "n.d.")
    title = reference.get("title", "Untitled")
    source = reference.get("source", "")
    url = reference.get("url", "")
    volume = reference.get("volume", "")
    issue = reference.get("issue", "")
    pages = reference.get("pages", "")
    doi = reference.get("doi", "")

    author_str = _format_authors(authors, style)

    if style == "apa":
        # Author, A. B. (Year). Title. Source, Volume(Issue), Pages. DOI/URL
        parts = [f"{author_str} ({year}). {title}."]
        if source:
            source_part = f" *{source}*"
            if volume:
                source_part += f", *{volume}*"
                if issue:
                    source_part += f"({issue})"
            if pages:
                source_part += f", {pages}"
            source_part += "."
            parts.append(source_part)
        if doi:
            parts.append(f" https://doi.org/{doi}")
        elif url:
            parts.append(f" {url}")
        return "".join(parts)

    elif style == "chicago":
        # Author. "Title." Source, Year. URL
        parts = [f'{author_str}. "{title}."']
        if source:
            parts.append(f" {source}")
            if volume:
                parts[-1] += f" {volume}"
                if issue:
                    parts[-1] += f", no. {issue}"
            if pages:
                parts[-1] += f": {pages}"
        parts.append(f", {year}.")
        if doi:
            parts.append(f" https://doi.org/{doi}.")
        elif url:
            parts.append(f" {url}.")
        return "".join(parts)

    elif style == "ieee":
        # [N] Author, "Title," Source, vol. V, no. I, pp. P, Year.
        parts = [f'{author_str}, "{title},"']
        if source:
            parts.append(f" *{source}*")
            if volume:
                parts[-1] += f", vol. {volume}"
            if issue:
                parts[-1] += f", no. {issue}"
            if pages:
                parts[-1] += f", pp. {pages}"
        parts.append(f", {year}.")
        if doi:
            parts.append(f" doi: {doi}.")
        elif url:
            parts.append(f" [Online]. Available: {url}")
        return "".join(parts)

    else:  # plain
        # Author -- Title (Year). URL
        parts = [f"{author_str} \u2014 {title} ({year})."]
        if source:
            parts.append(f" {source}.")
        if url:
            parts.append(f" {url}")
        return "".join(parts)


def _format_authors(authors: list[str], style: str) -> str:
    """Format author list according to citation style."""
    if not authors:
        return "Unknown Author"

    if len(authors) == 1:
        return authors[0]

    if style == "apa":
        if len(authors) <= 7:
            return ", ".join(authors[:-1]) + ", & " + authors[-1]
        else:
            return ", ".join(authors[:6]) + ", ... " + authors[-1]
    elif style == "chicago":
        if len(authors) <= 3:
            return ", ".join(authors[:-1]) + ", and " + authors[-1]
        else:
            return authors[0] + " et al."
    elif style == "ieee":
        if len(authors) <= 3:
            return ", ".join(authors[:-1]) + " and " + authors[-1]
        else:
            return authors[0] + " et al."
    else:
        return ", ".join(authors)


def generate_reference_sheet(
    db_path: Path,
    project_id: int,
    style: str = "apa",
) -> dict:
    """Generate a full reference sheet from all project references.

    Args:
        db_path: Path to the project's memory.db.
        project_id: Project ID.
        style: Citation style ("apa", "chicago", "ieee", "plain").

    Returns:
        dict with:
            "text": formatted text (one reference per line)
            "references": list of structured reference dicts
            "count": total reference count
    """
    references = _load_references(db_path, project_id)
    if not references:
        logger.info("No references found for project %d", project_id)
        return {"text": "(No references found.)", "references": [], "count": 0}

    # Sort by citation_key alphabetically
    references.sort(key=lambda r: r.get("citation_key", "").lower())

    lines = []
    for i, ref in enumerate(references, 1):
        citation = format_citation(ref, style)
        if style == "ieee":
            lines.append(f"[{i}] {citation}")
        else:
            lines.append(citation)

    logger.info(
        "Generated reference sheet: %d references in %s style",
        len(references), style,
    )

    return {
        "text": "\n\n".join(lines),
        "references": references,
        "count": len(references),
    }


def generate_inline_citations(
    text: str,
    db_path: Path,
    project_id: int,
) -> dict:
    """Scan text for [CitationKey] markers and verify each exists.

    Citation keys are expected in the format [AuthorYear] or [AuthorYear:page],
    e.g., [Smith2025], [DoeCorp2024], [WHO2025:p12].

    Args:
        text: Text containing [CitationKey] markers.
        db_path: Path to the project's memory.db.
        project_id: Project ID.

    Returns:
        dict with:
            "valid": list of verified citation keys
            "invalid": list of unmatched citation keys
            "all_found": list of all [Key] patterns found
            "coverage": float (valid / total found)
    """
    references = _load_references(db_path, project_id)
    known_keys = {r.get("citation_key", "") for r in references}

    # Find all [CitationKey] patterns — alphanumeric + colon + page refs
    pattern = re.compile(r"\[([A-Za-z][A-Za-z0-9_]*(?::\w+)?)\]")
    found = pattern.findall(text)

    # Deduplicate while preserving order
    seen = set()
    unique_found = []
    for key in found:
        base_key = key.split(":")[0]  # Strip page reference for matching
        if base_key not in seen:
            seen.add(base_key)
            unique_found.append(key)

    valid = []
    invalid = []
    for key in unique_found:
        base_key = key.split(":")[0]
        if base_key in known_keys:
            valid.append(key)
        else:
            invalid.append(key)

    total = len(unique_found)
    coverage = len(valid) / total if total > 0 else 1.0

    if invalid:
        logger.warning(
            "Unverified citation keys: %s",
            ", ".join(invalid),
        )

    return {
        "valid": valid,
        "invalid": invalid,
        "all_found": unique_found,
        "coverage": coverage,
    }


def build_bibliography_section(
    db_path: Path,
    project_id: int,
    used_citation_keys: list[str],
    style: str = "apa",
) -> dict:
    """Build bibliography containing only the references actually cited.

    Args:
        db_path: Path to the project's memory.db.
        project_id: Project ID.
        used_citation_keys: List of citation keys that appear in the document.
        style: Citation style.

    Returns:
        dict with:
            "html": HTML-formatted bibliography section
            "docx_entries": list of dicts for DOCX rendering
            "text": plain text bibliography
            "count": number of references included
    """
    references = _load_references(db_path, project_id)

    # Filter to only cited references (match on base key without page refs)
    base_keys = {k.split(":")[0] for k in used_citation_keys}
    cited_refs = [r for r in references if r.get("citation_key", "") in base_keys]

    # Sort alphabetically by citation key
    cited_refs.sort(key=lambda r: r.get("citation_key", "").lower())

    if not cited_refs:
        return {
            "html": "<p><em>No references cited.</em></p>",
            "docx_entries": [],
            "text": "(No references cited.)",
            "count": 0,
        }

    # ── HTML ──────────────────────────────────────────────────────────────────
    html_parts = [
        '<section class="bibliography" style="margin-top:2em;border-top:2px solid #333;padding-top:1em">',
        '<h2 style="font-size:1.3em;margin-bottom:1em">References</h2>',
        '<ol class="ref-list" style="list-style-type:none;padding:0">',
    ]
    for i, ref in enumerate(cited_refs, 1):
        key = ref.get("citation_key", f"ref{i}")
        formatted = format_citation(ref, style)
        reliability = ref.get("reliability_score")
        rel_badge = ""
        if reliability is not None:
            if reliability >= 80:
                rel_badge = ' <span style="color:#2e7d32;font-size:0.8em">[HIGH RELIABILITY]</span>'
            elif reliability >= 50:
                rel_badge = ' <span style="color:#f57c00;font-size:0.8em">[MODERATE RELIABILITY]</span>'
            else:
                rel_badge = ' <span style="color:#c62828;font-size:0.8em">[LOW RELIABILITY]</span>'

        url = ref.get("url", "")
        url_link = ""
        if url:
            escaped_url = html.escape(url, quote=True)
            url_link = f' <a href="{escaped_url}" target="_blank" style="color:#1565c0;font-size:0.85em">[link]</a>'

        ieee_prefix = f"[{i}] " if style == "ieee" else ""
        html_parts.append(
            f'<li id="ref-{html.escape(key)}" style="margin-bottom:0.8em;'
            f'padding-left:2em;text-indent:-2em;line-height:1.5">'
            f'{ieee_prefix}{html.escape(formatted)}{rel_badge}{url_link}</li>'
        )
    html_parts.append("</ol></section>")

    # ── DOCX entries ──────────────────────────────────────────────────────────
    docx_entries = []
    for i, ref in enumerate(cited_refs, 1):
        formatted = format_citation(ref, style)
        prefix = f"[{i}] " if style == "ieee" else ""
        reliability = ref.get("reliability_score")
        rel_note = ""
        if reliability is not None:
            if reliability >= 80:
                rel_note = " [HIGH RELIABILITY]"
            elif reliability >= 50:
                rel_note = " [MODERATE RELIABILITY]"
            else:
                rel_note = " [LOW RELIABILITY]"

        docx_entries.append({
            "citation_key": ref.get("citation_key", ""),
            "formatted": f"{prefix}{formatted}{rel_note}",
            "number": i,
            "reliability_score": reliability,
        })

    # ── Plain text ────────────────────────────────────────────────────────────
    text_lines = []
    for i, ref in enumerate(cited_refs, 1):
        formatted = format_citation(ref, style)
        prefix = f"[{i}] " if style == "ieee" else ""
        text_lines.append(f"{prefix}{formatted}")

    logger.info(
        "Built bibliography: %d/%d references cited, %s style",
        len(cited_refs), len(references), style,
    )

    return {
        "html": "\n".join(html_parts),
        "docx_entries": docx_entries,
        "text": "\n\n".join(text_lines),
        "count": len(cited_refs),
    }
