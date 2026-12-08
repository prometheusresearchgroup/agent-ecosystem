"""
output_pipeline.py — Dual-format output generator: website-ready HTML + DOCX.

Generates reports organized into reports/YYYY/MM/week-N/ folder structure.
Supports two styles:
  - "article": blog/news format (header, byline, body, footnotes)
  - "research": academic paper format (abstract, numbered sections, bibliography)

Both include proper semantic HTML5, Open Graph meta tags, scientific symbol support,
citation rendering, and evidence strength indicators.
"""
import html
import json
import logging
import re
import sqlite3
from datetime import datetime, date
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# Output base directory
OUTPUT_BASE = Path(
    "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools/Projects/reports"
)

# Evidence strength badge colors
_EVIDENCE_COLORS = {
    "well-documented": ("#2e7d32", "#e8f5e9", "WELL-DOCUMENTED"),
    "supported": ("#1565c0", "#e3f2fd", "SUPPORTED"),
    "needs-citation": ("#f57c00", "#fff3e0", "NEEDS CITATION"),
    "disputed": ("#c62828", "#ffebee", "DISPUTED"),
}


# ── Path Helpers ─────────────────────────────────────────────────────────────

def _compute_week_number(d: date) -> int:
    """Returns 1-4 based on day of month.

    Days 1-7 = week 1, 8-14 = week 2, 15-21 = week 3, 22+ = week 4.
    """
    day = d.day
    if day <= 7:
        return 1
    elif day <= 14:
        return 2
    elif day <= 21:
        return 3
    else:
        return 4


def _slugify(title: str) -> str:
    """Generate a URL-safe slug from a title string."""
    slug = title.lower().strip()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_]+", "-", slug)
    slug = re.sub(r"-+", "-", slug)
    slug = slug.strip("-")
    return slug[:80] if slug else "untitled"


def get_output_path(
    project_slug: str,
    title_slug: Optional[str] = None,
) -> Path:
    """Return the Path to the correct reports/YYYY/MM/week-N/ folder.

    Creates the directory tree if it does not exist.

    Args:
        project_slug: Project identifier slug.
        title_slug: If provided, returns path to a specific report subfolder
                    within the week directory.

    Returns:
        Path to the output directory.
    """
    today = date.today()
    week_n = _compute_week_number(today)

    folder = (
        OUTPUT_BASE
        / project_slug
        / str(today.year)
        / f"{today.month:02d}"
        / f"week-{week_n}"
    )

    if title_slug:
        folder = folder / _slugify(title_slug)

    folder.mkdir(parents=True, exist_ok=True)
    logger.debug("Output path: %s", folder)
    return folder


# ── Citation Helpers ─────────────────────────────────────────────────────────

def _render_citation(citation_key: str, references: list[dict]) -> str:
    """Format a single citation for inline use.

    Returns an HTML anchor linking to the bibliography entry.
    """
    # Strip page reference for matching: [Smith2025:p12] -> Smith2025
    base_key = citation_key.split(":")[0] if ":" in citation_key else citation_key

    for ref in references:
        if ref.get("citation_key") == base_key:
            authors = ref.get("authors", [])
            year = ref.get("year", "n.d.")
            if authors:
                # Last name of first author
                first_author = authors[0].split(",")[0].strip()
                display = f"{first_author} {year}"
            else:
                display = f"{base_key}"

            escaped_key = html.escape(base_key)
            return (
                f'<a href="#ref-{escaped_key}" class="citation" '
                f'style="color:#1565c0;text-decoration:none">'
                f'[{html.escape(display)}]</a>'
            )

    # Unknown citation key — render as-is with warning style
    return (
        f'<span class="citation-unknown" style="color:#c62828">'
        f'[{html.escape(citation_key)}?]</span>'
    )


def _render_bibliography(references: list[dict], style: str = "apa") -> str:
    """Format full bibliography section as HTML.

    Delegates to reference_sheet.build_bibliography_section for consistent formatting.
    """
    from output.reference_sheet import format_citation

    if not references:
        return ""

    sorted_refs = sorted(references, key=lambda r: r.get("citation_key", "").lower())

    parts = [
        '<section class="bibliography" id="bibliography" '
        'style="margin-top:3em;border-top:2px solid #333;padding-top:1.5em">',
        '<h2 style="font-size:1.4em;margin-bottom:1em">References</h2>',
        '<ol style="list-style-type:none;padding:0">',
    ]

    for i, ref in enumerate(sorted_refs, 1):
        key = ref.get("citation_key", f"ref{i}")
        formatted = format_citation(ref, style)
        url = ref.get("url", "")

        url_html = ""
        if url:
            escaped_url = html.escape(url, quote=True)
            url_html = (
                f' <a href="{escaped_url}" target="_blank" rel="noopener" '
                f'style="color:#1565c0;font-size:0.85em">[link]</a>'
            )

        parts.append(
            f'<li id="ref-{html.escape(key)}" style="margin-bottom:0.8em;'
            f'padding-left:2em;text-indent:-2em;line-height:1.6">'
            f'{html.escape(formatted)}{url_html}</li>'
        )

    parts.append("</ol></section>")
    return "\n".join(parts)


# ── Evidence Badges ──────────────────────────────────────────────────────────

def _render_evidence_badge_html(level: str) -> str:
    """Render an evidence strength badge as HTML."""
    color, bg, label = _EVIDENCE_COLORS.get(
        level.lower(),
        ("#666", "#f5f5f5", level.upper()),
    )
    return (
        f'<span class="evidence-badge" style="display:inline-block;'
        f'padding:2px 8px;border-radius:3px;font-size:0.75em;font-weight:bold;'
        f'color:{color};background:{bg};border:1px solid {color};margin-left:6px">'
        f'{label}</span>'
    )


def _render_evidence_badge_docx(level: str) -> str:
    """Render an evidence strength marker for DOCX."""
    label_map = {
        "well-documented": "[WELL-DOCUMENTED]",
        "supported": "[SUPPORTED]",
        "needs-citation": "[NEEDS CITATION]",
        "disputed": "[DISPUTED]",
    }
    return label_map.get(level.lower(), f"[{level.upper()}]")


# ── HTML Generator ───────────────────────────────────────────────────────────

def generate_html(
    content_sections: list[dict],
    metadata: dict,
    references: list[dict],
    style: str = "article",
) -> str:
    """Generate website-ready HTML from structured content.

    Args:
        content_sections: List of section dicts (heading, level, content, evidence_flags).
        metadata: Document metadata (title, subtitle, author, date, abstract, keywords, classification).
        references: List of reference dicts for citation resolution and bibliography.
        style: "article" (blog/news) or "research" (academic paper).

    Returns:
        Complete HTML document string.
    """
    from output.scientific_format import format_for_html

    title = metadata.get("title", "Untitled Report")
    subtitle = metadata.get("subtitle", "")
    author = metadata.get("author", "Basement Productions Intelligence Division")
    doc_date = metadata.get("date", date.today().isoformat())
    abstract = metadata.get("abstract", "")
    keywords = metadata.get("keywords", [])

    escaped_title = html.escape(title)
    escaped_author = html.escape(author)

    # ── Open Graph and meta tags ─────────────────────────────────────────────
    og_tags = (
        f'<meta property="og:title" content="{escaped_title}">\n'
        f'<meta property="og:type" content="article">\n'
        f'<meta property="og:description" content="{html.escape(abstract[:200])}">\n'
        f'<meta name="author" content="{escaped_author}">\n'
        f'<meta name="date" content="{html.escape(doc_date)}">\n'
    )
    if keywords:
        og_tags += f'<meta name="keywords" content="{html.escape(", ".join(keywords))}">\n'

    # ── Style-specific CSS ───────────────────────────────────────────────────
    if style == "research":
        css = _RESEARCH_CSS
    else:
        css = _ARTICLE_CSS

    # ── Body content ─────────────────────────────────────────────────────────
    body_parts = []

    if style == "research":
        # Title page block
        body_parts.append(f'<header class="title-block">')
        body_parts.append(f'<h1>{escaped_title}</h1>')
        if subtitle:
            body_parts.append(f'<p class="subtitle">{html.escape(subtitle)}</p>')
        body_parts.append(f'<p class="author">{escaped_author}</p>')
        body_parts.append(f'<p class="date">{html.escape(doc_date)}</p>')
        body_parts.append('</header>')

        if abstract:
            body_parts.append(
                f'<section class="abstract">'
                f'<h2>Abstract</h2>'
                f'<p>{format_for_html(abstract)}</p>'
                f'</section>'
            )

        if keywords:
            body_parts.append(
                f'<p class="keywords"><strong>Keywords:</strong> '
                f'{html.escape(", ".join(keywords))}</p>'
            )

        # Numbered sections
        section_counters = [0, 0, 0, 0]  # h1, h2, h3, h4
        for section in content_sections:
            heading = section.get("heading", "")
            level = section.get("level", 2)
            content = section.get("content", "")
            evidence_flags = section.get("evidence_flags", [])

            # Build section number
            idx = min(level - 1, 3)
            section_counters[idx] += 1
            # Reset lower-level counters
            for j in range(idx + 1, 4):
                section_counters[j] = 0

            number_parts = [str(section_counters[k]) for k in range(idx + 1) if section_counters[k] > 0]
            section_number = ".".join(number_parts)

            h_tag = f"h{min(level + 1, 6)}"  # Shift down since h1 is title
            body_parts.append(
                f'<{h_tag} id="sec-{section_number}">'
                f'{section_number}. {format_for_html(heading)}</{h_tag}>'
            )

            # Process content with citations and scientific formatting
            rendered_content = _process_content_html(content, references)
            body_parts.append(f'<div class="section-body">{rendered_content}</div>')

            # Evidence flags
            if evidence_flags:
                for flag in evidence_flags:
                    claim = flag.get("claim", "")
                    level_str = flag.get("level", "supported")
                    badge = _render_evidence_badge_html(level_str)
                    body_parts.append(
                        f'<div class="evidence-note" style="margin:0.5em 0 0.5em 1em;'
                        f'font-size:0.9em;color:#555">'
                        f'{badge} {html.escape(claim)}</div>'
                    )

    else:
        # Article style
        body_parts.append(f'<header class="article-header">')
        body_parts.append(f'<h1>{escaped_title}</h1>')
        if subtitle:
            body_parts.append(f'<p class="subtitle">{html.escape(subtitle)}</p>')
        body_parts.append(
            f'<div class="byline">'
            f'<span class="author">{escaped_author}</span>'
            f'<span class="date">{html.escape(doc_date)}</span>'
            f'</div>'
        )
        body_parts.append('</header>')

        for section in content_sections:
            heading = section.get("heading", "")
            level = section.get("level", 2)
            content = section.get("content", "")
            evidence_flags = section.get("evidence_flags", [])

            h_tag = f"h{min(level + 1, 6)}"
            if heading:
                body_parts.append(f'<{h_tag}>{format_for_html(heading)}</{h_tag}>')

            rendered_content = _process_content_html(content, references)
            body_parts.append(rendered_content)

            if evidence_flags:
                for flag in evidence_flags:
                    claim = flag.get("claim", "")
                    level_str = flag.get("level", "supported")
                    badge = _render_evidence_badge_html(level_str)
                    body_parts.append(
                        f'<div class="evidence-note">'
                        f'{badge} {html.escape(claim)}</div>'
                    )

    # Bibliography
    if references:
        body_parts.append(_render_bibliography(references))

    # Footer
    body_parts.append(
        f'<footer class="doc-footer">'
        f'<p>Generated: {datetime.now().strftime("%Y-%m-%d %H:%M UTC")}</p>'
        f'<p>{escaped_author} &mdash; Wiggle Worm Media LLC</p>'
        f'</footer>'
    )

    body_html = "\n".join(body_parts)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{escaped_title}</title>
{og_tags}
<style>
{css}
</style>
</head>
<body>
<article class="container">
{body_html}
</article>
</body>
</html>"""


def _process_content_html(content: str, references: list[dict]) -> str:
    """Process a content block: apply scientific formatting, resolve citations, wrap paragraphs."""
    from output.scientific_format import format_for_html

    # Apply scientific rendering
    rendered = format_for_html(content)

    # Resolve inline citations: [AuthorYear] or [AuthorYear:page]
    citation_pattern = re.compile(r"\[([A-Za-z][A-Za-z0-9_]*(?::\w+)?)\]")

    def _replace_citation(m):
        key = m.group(1)
        return _render_citation(key, references)

    rendered = citation_pattern.sub(_replace_citation, rendered)

    # Wrap bare text lines in <p> tags (skip lines that are already HTML)
    lines = rendered.split("\n")
    wrapped = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("<"):
            wrapped.append(stripped)
        else:
            wrapped.append(f"<p>{stripped}</p>")

    return "\n".join(wrapped)


# ── DOCX Generator ───────────────────────────────────────────────────────────

def generate_docx(
    content_sections: list[dict],
    metadata: dict,
    references: list[dict],
    style: str = "article",
) -> Path:
    """Generate a Word document from structured content.

    Args:
        content_sections: List of section dicts.
        metadata: Document metadata.
        references: List of reference dicts.
        style: "article" or "research".

    Returns:
        Path to the saved .docx file.
    """
    from docx import Document
    from docx.shared import Pt, Inches, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.style import WD_STYLE_TYPE

    from output.scientific_format import format_for_docx, render_symbols
    from output.reference_sheet import format_citation

    doc = Document()

    title = metadata.get("title", "Untitled Report")
    subtitle = metadata.get("subtitle", "")
    author = metadata.get("author", "Basement Productions Intelligence Division")
    doc_date = metadata.get("date", date.today().isoformat())
    abstract = metadata.get("abstract", "")
    keywords = metadata.get("keywords", [])

    # ── Document properties ──────────────────────────────────────────────────
    doc.core_properties.title = title
    doc.core_properties.author = author
    doc.core_properties.subject = subtitle or title
    if keywords:
        doc.core_properties.keywords = ", ".join(keywords)

    # ── Style configuration ──────────────────────────────────────────────────
    style_obj = doc.styles["Normal"]
    font = style_obj.font
    font.name = "Calibri"
    font.size = Pt(11)

    if style == "research":
        _build_research_docx(doc, content_sections, metadata, references)
    else:
        _build_article_docx(doc, content_sections, metadata, references)

    # ── Save ─────────────────────────────────────────────────────────────────
    slug = _slugify(title)
    output_dir = get_output_path(
        metadata.get("project_slug", "general"),
        slug,
    )
    filename = f"{slug}.docx"
    output_path = output_dir / filename
    doc.save(str(output_path))

    logger.info("Saved DOCX: %s", output_path)
    return output_path


def _build_article_docx(
    doc,
    content_sections: list[dict],
    metadata: dict,
    references: list[dict],
):
    """Build article-style DOCX content."""
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    from output.scientific_format import format_for_docx, render_symbols
    from output.reference_sheet import format_citation

    title = metadata.get("title", "Untitled Report")
    subtitle = metadata.get("subtitle", "")
    author = metadata.get("author", "Basement Productions Intelligence Division")
    doc_date = metadata.get("date", date.today().isoformat())

    # Title
    p = doc.add_heading(title, level=0)
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    # Subtitle
    if subtitle:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(subtitle)
        run.font.size = Pt(14)
        run.font.color.rgb = RGBColor(0x55, 0x55, 0x55)
        run.font.italic = True

    # Byline
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(f"{author}  |  {doc_date}")
    run.font.size = Pt(10)
    run.font.color.rgb = RGBColor(0x77, 0x77, 0x77)

    doc.add_paragraph()  # spacer

    # Sections
    for section in content_sections:
        heading = section.get("heading", "")
        level = section.get("level", 2)
        content = section.get("content", "")
        evidence_flags = section.get("evidence_flags", [])

        if heading:
            doc.add_heading(heading, level=min(level, 4))

        # Add content with scientific formatting
        _add_formatted_content(doc, content, references)

        # Evidence flags
        for flag in evidence_flags:
            claim = flag.get("claim", "")
            level_str = flag.get("level", "supported")
            marker = _render_evidence_badge_docx(level_str)
            p = doc.add_paragraph()
            run = p.add_run(f"  {marker} ")
            run.font.bold = True
            run.font.size = Pt(9)
            run = p.add_run(claim)
            run.font.size = Pt(9)
            run.font.italic = True

    # Bibliography
    if references:
        _add_bibliography_docx(doc, references, "apa")

    # Footer
    doc.add_paragraph()
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(
        f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M UTC')}\n"
        f"{author} -- Wiggle Worm Media LLC"
    )
    run.font.size = Pt(8)
    run.font.color.rgb = RGBColor(0x99, 0x99, 0x99)


def _build_research_docx(
    doc,
    content_sections: list[dict],
    metadata: dict,
    references: list[dict],
):
    """Build research-paper-style DOCX content."""
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    from output.scientific_format import format_for_docx, render_symbols
    from output.reference_sheet import format_citation

    title = metadata.get("title", "Untitled Report")
    subtitle = metadata.get("subtitle", "")
    author = metadata.get("author", "Basement Productions Intelligence Division")
    doc_date = metadata.get("date", date.today().isoformat())
    abstract = metadata.get("abstract", "")
    keywords = metadata.get("keywords", [])

    # Title page
    doc.add_paragraph()  # top spacer
    doc.add_paragraph()

    p = doc.add_heading(title, level=0)
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    if subtitle:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(subtitle)
        run.font.size = Pt(14)
        run.font.italic = True

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(author)
    run.font.size = Pt(12)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(doc_date)
    run.font.size = Pt(11)
    run.font.color.rgb = RGBColor(0x66, 0x66, 0x66)

    doc.add_page_break()

    # Abstract
    if abstract:
        doc.add_heading("Abstract", level=1)
        rendered_abstract = render_symbols(abstract)
        p = doc.add_paragraph(rendered_abstract)
        p.paragraph_format.first_line_indent = Pt(0)
        p_format = p.paragraph_format
        p_format.space_after = Pt(12)

    # Keywords
    if keywords:
        p = doc.add_paragraph()
        run = p.add_run("Keywords: ")
        run.font.bold = True
        run.font.size = Pt(10)
        run = p.add_run(", ".join(keywords))
        run.font.size = Pt(10)
        run.font.italic = True

    doc.add_paragraph()  # spacer

    # Numbered sections
    section_counters = [0, 0, 0, 0]

    for section in content_sections:
        heading = section.get("heading", "")
        level = section.get("level", 2)
        content = section.get("content", "")
        evidence_flags = section.get("evidence_flags", [])

        # Build section number
        idx = min(level - 1, 3)
        section_counters[idx] += 1
        for j in range(idx + 1, 4):
            section_counters[j] = 0

        number_parts = [str(section_counters[k]) for k in range(idx + 1) if section_counters[k] > 0]
        section_number = ".".join(number_parts)

        numbered_heading = f"{section_number}. {heading}" if heading else ""
        if numbered_heading:
            doc.add_heading(numbered_heading, level=min(level, 4))

        _add_formatted_content(doc, content, references)

        # Evidence flags
        for flag in evidence_flags:
            claim = flag.get("claim", "")
            level_str = flag.get("level", "supported")
            marker = _render_evidence_badge_docx(level_str)
            p = doc.add_paragraph()
            run = p.add_run(f"  {marker} ")
            run.font.bold = True
            run.font.size = Pt(9)
            run = p.add_run(claim)
            run.font.size = Pt(9)
            run.font.italic = True

    # Bibliography
    if references:
        doc.add_page_break()
        _add_bibliography_docx(doc, references, "apa")

    # Footer
    doc.add_paragraph()
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(
        f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M UTC')}\n"
        f"{author} -- Wiggle Worm Media LLC"
    )
    run.font.size = Pt(8)
    run.font.color.rgb = RGBColor(0x99, 0x99, 0x99)


def _add_formatted_content(doc, content: str, references: list[dict]):
    """Add content paragraphs to a DOCX document with scientific formatting and citations."""
    from docx.shared import Pt, RGBColor
    from output.scientific_format import format_for_docx, render_symbols

    if not content.strip():
        return

    # Split into paragraphs
    paragraphs = content.split("\n\n") if "\n\n" in content else content.split("\n")

    # Citation pattern
    citation_pattern = re.compile(r"\[([A-Za-z][A-Za-z0-9_]*(?::\w+)?)\]")

    for para_text in paragraphs:
        para_text = para_text.strip()
        if not para_text:
            continue

        p = doc.add_paragraph()

        # Process the paragraph: split on citation markers, apply scientific formatting
        parts = citation_pattern.split(para_text)

        for idx, part in enumerate(parts):
            if idx % 2 == 1:
                # This is a citation key — format as bold reference
                base_key = part.split(":")[0] if ":" in part else part
                display_key = part

                # Look up the reference for display
                found = False
                for ref in references:
                    if ref.get("citation_key") == base_key:
                        authors = ref.get("authors", [])
                        year = ref.get("year", "n.d.")
                        if authors:
                            first_author = authors[0].split(",")[0].strip()
                            display_key = f"{first_author} {year}"
                        found = True
                        break

                run = p.add_run(f"[{display_key}]")
                run.font.bold = True
                run.font.size = Pt(10)
                run.font.color.rgb = RGBColor(0x15, 0x65, 0xC0)
            else:
                # Normal text — apply scientific formatting
                runs = format_for_docx(part)
                for run_spec in runs:
                    run = p.add_run(run_spec["text"])
                    if run_spec.get("superscript"):
                        run.font.superscript = True
                    if run_spec.get("subscript"):
                        run.font.subscript = True
                    if run_spec.get("bold"):
                        run.font.bold = True
                    if run_spec.get("italic"):
                        run.font.italic = True


def _add_bibliography_docx(doc, references: list[dict], style: str = "apa"):
    """Add a bibliography section to the DOCX document."""
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from output.reference_sheet import format_citation

    doc.add_heading("References", level=1)

    sorted_refs = sorted(references, key=lambda r: r.get("citation_key", "").lower())

    for i, ref in enumerate(sorted_refs, 1):
        formatted = format_citation(ref, style)
        prefix = f"[{i}] " if style == "ieee" else ""

        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Pt(36)
        p.paragraph_format.first_line_indent = Pt(-36)

        run = p.add_run(f"{prefix}{formatted}")
        run.font.size = Pt(10)


# ── Full Pipeline ────────────────────────────────────────────────────────────

def generate_report(
    db_path: Path,
    project_id: int,
    title: str,
    content_sections: list[dict],
    style: str = "article",
    metadata: Optional[dict] = None,
) -> dict:
    """Full output pipeline: generate HTML + DOCX and save to output folder.

    Args:
        db_path: Path to the project's memory.db (for loading references).
        project_id: Project ID.
        title: Report title.
        content_sections: List of section dicts.
        style: "article" or "research".
        metadata: Optional metadata dict. If not provided, defaults are built.

    Returns:
        dict with:
            "html_path": path to saved HTML file
            "docx_path": path to saved DOCX file
            "output_dir": path to output directory
            "title": report title
            "style": style used
            "section_count": number of content sections
            "reference_count": number of references
            "word_count": approximate word count
    """
    from output.reference_sheet import _load_references

    # ── Build metadata ───────────────────────────────────────────────────────
    if metadata is None:
        metadata = {}

    metadata.setdefault("title", title)
    metadata.setdefault("date", date.today().isoformat())
    metadata.setdefault("author", "Basement Productions Intelligence Division")
    metadata.setdefault("classification", style)

    # Derive project_slug from db_path
    project_slug = db_path.parent.name if db_path else "general"
    metadata.setdefault("project_slug", project_slug)

    # ── Load references ──────────────────────────────────────────────────────
    references = _load_references(db_path, project_id) if db_path else []
    logger.info(
        "Loaded %d references for project %d",
        len(references), project_id,
    )

    # ── Generate HTML ────────────────────────────────────────────────────────
    html_content = generate_html(content_sections, metadata, references, style)

    slug = _slugify(title)
    output_dir = get_output_path(project_slug, slug)

    html_path = output_dir / f"{slug}.html"
    html_path.write_text(html_content, encoding="utf-8")
    logger.info("Saved HTML: %s", html_path)

    # ── Generate DOCX ────────────────────────────────────────────────────────
    docx_path = generate_docx(content_sections, metadata, references, style)

    # ── Compute stats ────────────────────────────────────────────────────────
    total_words = 0
    for section in content_sections:
        content = section.get("content", "")
        total_words += len(content.split())

    result = {
        "html_path": str(html_path),
        "docx_path": str(docx_path),
        "output_dir": str(output_dir),
        "title": title,
        "style": style,
        "section_count": len(content_sections),
        "reference_count": len(references),
        "word_count": total_words,
    }

    logger.info(
        "Report generated: '%s' (%s style, %d sections, %d refs, ~%d words) -> %s",
        title, style, len(content_sections), len(references), total_words, output_dir,
    )

    # ── Submit to Approval Hub for Jonathan's review ──────────────────────
    try:
        import requests as _req
        _req.post(
            "http://localhost:8096/propose",
            json={
                "service": "book_editor_writer",
                "action": "publish_report",
                "summary": f"Report: {title} ({style}, {total_words} words, {len(references)} refs)",
                "details": {
                    "html_path": str(html_path),
                    "docx_path": str(docx_path),
                    "style": style,
                    "sections": len(content_sections),
                    "references": len(references),
                    "word_count": total_words,
                },
            },
            timeout=5,
        )
        result["approval_submitted"] = True
        logger.info("Report submitted to Approval Hub for review")
    except Exception as e:
        result["approval_submitted"] = False
        logger.warning("Could not submit to Approval Hub: %s", e)

    return result


# ── CSS Constants ────────────────────────────────────────────────────────────

_ARTICLE_CSS = """
* { margin: 0; padding: 0; box-sizing: border-box; }
body {
    font-family: 'Georgia', 'Times New Roman', serif;
    line-height: 1.7;
    color: #2c3e50;
    background: #fafafa;
}
.container {
    max-width: 760px;
    margin: 0 auto;
    padding: 40px 30px;
    background: #fff;
    min-height: 100vh;
}
.article-header {
    margin-bottom: 2.5em;
    border-bottom: 3px solid #2c3e50;
    padding-bottom: 1.5em;
}
.article-header h1 {
    font-size: 2.2em;
    line-height: 1.2;
    color: #1a1a2e;
    margin-bottom: 0.3em;
}
.subtitle {
    font-size: 1.2em;
    color: #555;
    font-style: italic;
    margin-bottom: 0.8em;
}
.byline {
    display: flex;
    justify-content: space-between;
    font-size: 0.9em;
    color: #777;
}
.byline .author { font-weight: bold; color: #444; }
h2 { font-size: 1.5em; color: #1a1a2e; margin: 1.8em 0 0.8em; border-left: 4px solid #e94560; padding-left: 12px; }
h3 { font-size: 1.2em; color: #333; margin: 1.4em 0 0.6em; }
h4 { font-size: 1.05em; color: #444; margin: 1.2em 0 0.5em; }
p { margin-bottom: 1em; text-align: justify; }
a { color: #1565c0; text-decoration: none; }
a:hover { text-decoration: underline; }
.evidence-note { margin: 0.5em 0 0.5em 1em; font-size: 0.9em; color: #555; }
.bibliography { margin-top: 3em; border-top: 2px solid #333; padding-top: 1.5em; }
.bibliography h2 { border-left: none; padding-left: 0; }
.bibliography ol { list-style: none; padding: 0; }
.bibliography li { margin-bottom: 0.8em; padding-left: 2em; text-indent: -2em; line-height: 1.6; font-size: 0.95em; }
.doc-footer { margin-top: 3em; padding-top: 1em; border-top: 1px solid #ddd; text-align: center; font-size: 0.8em; color: #999; }
.equation { text-align: center; margin: 1.2em 0; font-family: serif; font-size: 1.1em; }
sup { font-size: 0.75em; vertical-align: super; }
sub { font-size: 0.75em; vertical-align: sub; }
table { border-collapse: collapse; width: 100%; margin: 1em 0; font-size: 0.9em; }
th, td { border: 1px solid #ddd; padding: 8px 12px; text-align: left; }
th { background: #f5f5f5; font-weight: bold; }
@media (max-width: 600px) {
    .container { padding: 20px 15px; }
    .article-header h1 { font-size: 1.6em; }
    .byline { flex-direction: column; gap: 4px; }
}
"""

_RESEARCH_CSS = """
* { margin: 0; padding: 0; box-sizing: border-box; }
body {
    font-family: 'Palatino Linotype', 'Book Antiqua', Palatino, serif;
    line-height: 1.8;
    color: #222;
    background: #fff;
}
.container {
    max-width: 720px;
    margin: 0 auto;
    padding: 50px 40px;
}
.title-block {
    text-align: center;
    margin-bottom: 3em;
    padding-bottom: 2em;
    border-bottom: 1px solid #ccc;
}
.title-block h1 {
    font-size: 1.8em;
    line-height: 1.3;
    margin-bottom: 0.5em;
}
.title-block .subtitle {
    font-size: 1.1em;
    color: #555;
    font-style: italic;
    margin-bottom: 0.8em;
}
.title-block .author { font-size: 1em; color: #333; margin-bottom: 0.3em; }
.title-block .date { font-size: 0.9em; color: #666; }
.abstract {
    margin: 2em 3em;
    padding: 1em;
    background: #f9f9f9;
    border-left: 3px solid #999;
}
.abstract h2 { font-size: 1em; text-transform: uppercase; letter-spacing: 2px; margin-bottom: 0.5em; color: #555; }
.abstract p { font-size: 0.95em; text-align: justify; }
.keywords { font-size: 0.9em; color: #555; margin: 1em 3em; }
h2 { font-size: 1.3em; margin: 2em 0 0.8em; color: #111; counter-increment: none; }
h3 { font-size: 1.1em; margin: 1.5em 0 0.6em; color: #222; }
h4 { font-size: 1em; margin: 1.2em 0 0.5em; color: #333; font-style: italic; }
p { margin-bottom: 1em; text-align: justify; }
a { color: #1565c0; text-decoration: none; }
a:hover { text-decoration: underline; }
.evidence-note { margin: 0.5em 0 0.5em 2em; font-size: 0.85em; color: #555; font-style: italic; }
.bibliography { margin-top: 3em; border-top: 1px solid #999; padding-top: 1.5em; }
.bibliography h2 { font-size: 1.2em; }
.bibliography ol { list-style: none; padding: 0; }
.bibliography li { margin-bottom: 0.8em; padding-left: 2em; text-indent: -2em; line-height: 1.6; font-size: 0.9em; }
.doc-footer { margin-top: 4em; padding-top: 1em; border-top: 1px solid #ddd; text-align: center; font-size: 0.8em; color: #aaa; }
.equation { text-align: center; margin: 1.5em 0; font-family: 'Cambria Math', serif; font-size: 1.1em; }
.eq-number { float: right; color: #666; font-size: 0.9em; }
sup { font-size: 0.75em; vertical-align: super; }
sub { font-size: 0.75em; vertical-align: sub; }
.table-figure { margin: 1.5em 0; }
.table-figure figcaption { font-weight: bold; font-size: 0.9em; margin-bottom: 0.5em; }
table { border-collapse: collapse; width: 100%; margin: 0.5em 0; font-size: 0.9em; }
th, td { border: 1px solid #ddd; padding: 6px 12px; text-align: left; }
th { background: #f5f5f5; font-weight: bold; }
tr:nth-child(even) td { background: #fafafa; }
.figure-ref { text-align: center; margin: 1em 0; font-size: 0.9em; color: #555; }
@media (max-width: 600px) {
    .container { padding: 20px 15px; }
    .title-block h1 { font-size: 1.4em; }
    .abstract { margin: 1em; }
}
"""
