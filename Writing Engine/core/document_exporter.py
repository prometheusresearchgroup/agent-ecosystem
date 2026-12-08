"""
Document Exporter — Unified Export Pipeline with Scientific Formatting
======================================================================
Auto-exports documents to the correct folder based on stage:
  - Outlines → outlines/ (numbered .txt)
  - First drafts → first_drafts/ (DOCX + HTML + TXT)
  - Revisions → revisions/ (DOCX + HTML + TXT)
  - Final → finished_papers/ (DOCX + HTML)

Applies scientific pre-processing before rendering:
  - Greek letters (phi → φ)
  - Superscripts (R² → proper formatting)
  - Subscripts (c_4D → proper formatting)
  - Formulas (E=mc², T_melt = 412 K/eV)

Usage:
    from core.document_exporter import export_draft, export_outline

    # Auto-detects stage and routes to correct folder
    paths = export_draft(sections, title, author, output_dir, stage="revision")
"""

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


def _apply_scientific(text: str) -> str:
    """Apply scientific pre-processing to text."""
    try:
        from output.scientific_preprocessor import preprocess_scientific
        return preprocess_scientific(text)
    except Exception as e:
        logger.debug("Scientific preprocessor unavailable: %s", e)
        return text


def _build_docx(sections: list[dict], title: str, author: str,
                version_label: str) -> "Document":
    """Build a python-docx Document with scientific formatting."""
    from docx import Document
    from docx.shared import Pt, Inches
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    try:
        from output.scientific_format import format_for_docx, render_symbols
    except ImportError:
        format_for_docx = None
        render_symbols = None

    doc = Document()

    # Style setup
    style = doc.styles['Normal']
    style.font.name = 'Times New Roman'
    style.font.size = Pt(12)
    style.paragraph_format.space_after = Pt(6)
    style.paragraph_format.line_spacing = 1.5

    # Title page
    title_para = doc.add_paragraph()
    title_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title_para.add_run(title)
    run.bold = True
    run.font.size = Pt(18)

    author_para = doc.add_paragraph()
    author_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    author_para.add_run(author).font.size = Pt(14)

    date_para = doc.add_paragraph()
    date_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = date_para.add_run(f'{version_label} — {datetime.now(timezone.utc).strftime("%Y-%m-%d")}')
    run.font.size = Pt(11)
    run.italic = True

    doc.add_page_break()

    # Write sections
    for section in sections:
        heading = section.get("heading", "Untitled")
        content = section.get("content", "")

        # Pre-process heading for scientific notation
        heading_processed = _apply_scientific(heading)
        doc.add_heading(heading_processed, level=1)

        # Process content
        content = _apply_scientific(content)

        for line in content.split('\n'):
            line = line.strip()
            if not line:
                continue

            if line.startswith('## '):
                h_text = _apply_scientific(line[3:])
                doc.add_heading(h_text, level=2)
            elif line.startswith('# '):
                continue  # Skip — already have section heading
            else:
                p = doc.add_paragraph()

                if format_for_docx:
                    # Use scientific_format for proper super/subscript runs
                    runs_data = format_for_docx(line)
                    for run_data in runs_data:
                        run_text = run_data["text"]
                        # Handle markdown bold within runs
                        bold_parts = re.split(r'(\*\*[^*]+\*\*)', run_text)
                        for bp in bold_parts:
                            if bp.startswith('**') and bp.endswith('**'):
                                r = p.add_run(bp[2:-2])
                                r.bold = True
                                r.font.superscript = run_data.get("superscript", False)
                                r.font.subscript = run_data.get("subscript", False)
                            else:
                                # Handle italic
                                italic_parts = re.split(r'(\*[^*]+\*)', bp)
                                for ip in italic_parts:
                                    if ip.startswith('*') and ip.endswith('*') and not ip.startswith('**'):
                                        r = p.add_run(ip[1:-1])
                                        r.italic = True
                                        r.font.superscript = run_data.get("superscript", False)
                                        r.font.subscript = run_data.get("subscript", False)
                                    elif ip:
                                        r = p.add_run(ip)
                                        r.font.superscript = run_data.get("superscript", False)
                                        r.font.subscript = run_data.get("subscript", False)
                else:
                    # Fallback: simple markdown parsing
                    parts = re.split(r'(\*\*[^*]+\*\*)', line)
                    for part in parts:
                        if part.startswith('**') and part.endswith('**'):
                            p.add_run(part[2:-2]).bold = True
                        else:
                            italic_parts = re.split(r'(\*[^*]+\*)', part)
                            for ip in italic_parts:
                                if ip.startswith('*') and ip.endswith('*') and not ip.startswith('**'):
                                    p.add_run(ip[1:-1]).italic = True
                                elif ip:
                                    p.add_run(ip)

    return doc


def _build_html(sections: list[dict], title: str, author: str,
                version_label: str) -> str:
    """Build HTML with scientific formatting."""
    import html as html_mod

    try:
        from output.scientific_format import format_for_html
    except ImportError:
        format_for_html = None

    parts = [f'''<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{html_mod.escape(title)}</title>
<style>
body{{font-family:Georgia,'Times New Roman',serif;max-width:800px;margin:0 auto;padding:40px 20px;line-height:1.8;color:#1a1a1a;background:#fafafa}}
h1{{font-size:2em;text-align:center;margin-top:60px;color:#111}}
.author{{text-align:center;font-size:1.2em;color:#444}}
.date{{text-align:center;font-style:italic;color:#666;margin-bottom:40px}}
h2{{font-size:1.5em;margin-top:50px;padding-top:20px;border-top:1px solid #ddd;color:#222}}
h3{{font-size:1.2em;margin-top:30px;color:#333}}
p{{margin-bottom:1em;text-align:justify}}
.citation{{color:#2563eb;font-size:0.9em}}
.equation{{text-align:center;margin:1.2em 0;font-family:serif;font-size:1.1em}}
.eq-number{{float:right;color:#666}}
sup{{font-size:0.75em;vertical-align:super}}
sub{{font-size:0.75em;vertical-align:sub}}
hr{{border:none;border-top:1px solid #ddd;margin:40px 0}}
</style></head><body>
<h1>{html_mod.escape(title)}</h1>
<p class="author">{html_mod.escape(author)}</p>
<p class="date">{html_mod.escape(version_label)} — {datetime.now(timezone.utc).strftime("%B %d, %Y")}</p>
<hr>''']

    for section in sections:
        heading = section.get("heading", "Untitled")
        content = section.get("content", "")

        parts.append(f'<h2>{html_mod.escape(heading)}</h2>')

        # Pre-process for scientific notation
        content = _apply_scientific(content)

        for line in content.split('\n'):
            line = line.strip()
            if not line:
                continue
            if line.startswith('## '):
                parts.append(f'<h3>{html_mod.escape(line[3:])}</h3>')
            elif line.startswith('# '):
                continue
            else:
                if format_for_html:
                    formatted = format_for_html(line)
                else:
                    formatted = html_mod.escape(line)
                    formatted = re.sub(r'\*\*([^*]+)\*\*', r'<strong>\1</strong>', formatted)
                    formatted = re.sub(r'\*([^*]+)\*', r'<em>\1</em>', formatted)

                # Citation styling
                formatted = re.sub(
                    r'\[([A-Za-z][A-Za-z0-9_]+\d{4}[a-z]?)\]',
                    r'<span class="citation">[\1]</span>',
                    formatted,
                )
                parts.append(f'<p>{formatted}</p>')

    parts.append('</body></html>')
    return '\n'.join(parts)


def export_draft(sections: list[dict], title: str, author: str,
                 output_dir: Path, stage: str = "draft",
                 version: int = 1) -> dict:
    """Export sections as DOCX, HTML, and TXT with scientific formatting.

    Args:
        sections: List of section dicts with 'heading' and 'content'
        title: Paper title
        author: Author name
        output_dir: Root research_papers directory (contains subfolders)
        stage: "draft" | "revision" | "final"
        version: Version number for filename

    Returns:
        Dict with paths to exported files
    """
    output_dir = Path(output_dir)

    # Route to correct subfolder
    if stage == "final":
        folder = output_dir / "finished_papers"
        filename_base = f"PAPER1_TLT_THEORY_FINAL_v{version}"
        version_label = f"Final v{version}"
    elif stage == "revision":
        folder = output_dir / "revisions"
        filename_base = f"PAPER1_TLT_THEORY_REVISION_v{version}"
        version_label = f"Revised Draft v{version}"
    else:
        folder = output_dir / "first_drafts"
        filename_base = f"PAPER1_TLT_THEORY_DRAFT_v{version}"
        version_label = f"Draft v{version}"

    folder.mkdir(parents=True, exist_ok=True)

    total_words = sum(len(s.get("content", "").split()) for s in sections)
    paths = {}

    # DOCX
    doc = _build_docx(sections, title, author, version_label)
    docx_path = folder / f"{filename_base}.docx"
    doc.save(str(docx_path))
    paths["docx"] = str(docx_path)
    logger.info("DOCX exported: %s (%d bytes)", docx_path, docx_path.stat().st_size)

    # HTML
    html_content = _build_html(sections, title, author, version_label)
    html_path = folder / f"{filename_base}.html"
    with open(html_path, "w") as f:
        f.write(html_content)
    paths["html"] = str(html_path)
    logger.info("HTML exported: %s (%d bytes)", html_path, html_path.stat().st_size)

    # TXT (for quick reading)
    txt_path = folder / f"{filename_base}.txt"
    with open(txt_path, "w") as f:
        f.write("=" * 80 + "\n")
        f.write(f"{title}\n")
        f.write(f"Author: {author}\n")
        f.write(f"Status: {version_label}\n")
        f.write(f"Date: {datetime.now(timezone.utc).strftime('%Y-%m-%d')}\n")
        f.write(f"Words: {total_words:,}\n")
        f.write("=" * 80 + "\n\n")
        for s in sections:
            heading = s.get("heading", "")
            content = s.get("content", "")
            wc = len(content.split())
            f.write(f"\n{'═' * 70}\n  {heading}  (~{wc} words)\n{'═' * 70}\n\n")
            f.write(content + "\n\n")
    paths["txt"] = str(txt_path)

    logger.info(
        "Export complete: %s | %d sections, %d words | %s",
        stage, len(sections), total_words, ", ".join(paths.keys()),
    )
    return paths


def export_outline_to_folder(outline: dict, output_dir: Path,
                             title: str = "", author: str = "",
                             version: int = 1, paper_num: int = 1) -> Path:
    """Export outline as clean numbered .txt to outlines/ folder.

    Args:
        outline: Outline JSON dict
        output_dir: Root research_papers directory
        title: Paper title
        author: Author name
        version: Outline version number
        paper_num: Paper number (1 or 2)

    Returns:
        Path to exported file
    """
    from core.outline_formatter import export_outline

    folder = Path(output_dir) / "outlines"
    folder.mkdir(parents=True, exist_ok=True)

    filename = f"PAPER{paper_num}_TLT_THEORY_OUTLINE_v{version}.txt"
    output_path = folder / filename

    return export_outline(
        outline, output_path,
        title=title, author=author,
        status=f"OUTLINE v{version}",
    )
