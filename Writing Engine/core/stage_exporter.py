"""
stage_exporter.py — Auto-generate DOCX exports at every approval gate in the writing pipeline.

Each export gets a sequential number, stage label, and date in its filename.
The generated document includes a title page, optional table of contents,
the full content with paragraph formatting, and a footer with metadata.
"""
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from docx import Document
from docx.shared import Pt, RGBColor, Inches, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn


# ── Helpers ──────────────────────────────────────────────────────────────────

_STAGE_SEQUENCE_PAT = re.compile(r"^(\d{3})_")


def _parse_seq(filename: str) -> int:
    """Extract the leading 3-digit sequence number from an export filename."""
    m = _STAGE_SEQUENCE_PAT.match(filename)
    return int(m.group(1)) if m else 0


def _add_footer(section, text: str) -> None:
    """Set a centered footer on a document section."""
    footer = section.footer
    footer.is_linked_to_previous = False
    para = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
    para.text = text
    para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in para.runs:
        run.font.size = Pt(8)
        run.font.color.rgb = RGBColor(0x99, 0x99, 0x99)


def _extract_headers(content: str) -> list[dict]:
    """Find markdown-style headers (## and ###) in content.
    Returns list of {'level': int, 'text': str, 'line_idx': int}."""
    headers = []
    for idx, line in enumerate(content.splitlines()):
        stripped = line.strip()
        if stripped.startswith("### "):
            headers.append({"level": 3, "text": stripped[4:].strip(), "line_idx": idx})
        elif stripped.startswith("## "):
            headers.append({"level": 2, "text": stripped[3:].strip(), "line_idx": idx})
    return headers


# ── Public API ───────────────────────────────────────────────────────────────

def get_export_count(project_dir: Path) -> int:
    """Get number of existing exports in the project's exports/ directory."""
    exports_dir = Path(project_dir) / "exports"
    if not exports_dir.is_dir():
        return 0
    return len([f for f in exports_dir.iterdir()
                if f.is_file() and f.suffix == ".docx"])


def list_exports(project_dir: Path) -> list[dict]:
    """List all stage exports for a project, sorted by sequence number.

    Returns list of dicts with keys: path, filename, sequence, stage, date.
    """
    exports_dir = Path(project_dir) / "exports"
    if not exports_dir.is_dir():
        return []

    results = []
    for f in exports_dir.iterdir():
        if not f.is_file() or f.suffix != ".docx":
            continue
        seq = _parse_seq(f.name)
        # Parse stage and date from filename: {seq}_{stage}_{date}.docx
        parts = f.stem.split("_", 2)  # at most 3 parts
        stage = parts[1] if len(parts) > 1 else "unknown"
        date_str = parts[2] if len(parts) > 2 else ""
        results.append({
            "path": str(f),
            "filename": f.name,
            "sequence": seq,
            "stage": stage,
            "date": date_str,
        })

    results.sort(key=lambda r: r["sequence"])
    return results


def export_stage(
    project_dir: Path,
    project_name: str,
    stage_name: str,
    content: str,
    metadata: dict = None,
) -> Path:
    """Auto-generate a DOCX export for a pipeline stage.

    Args:
        project_dir: Path to project directory (has exports/ subdirectory).
        project_name: Display name for the document title.
        stage_name: e.g., "outline", "first_draft", "edit_pass_1", "final".
        content: The text content to export.
        metadata: Optional dict with author, date, project_type, etc.

    Returns:
        Path to the generated DOCX file.

    Filename format: {sequence}_{stage}_{date}.docx
        e.g., 001_outline_2026-03-15.docx, 002_first_draft_2026-03-16.docx
    """
    project_dir = Path(project_dir)
    exports_dir = project_dir / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)

    metadata = metadata or {}
    now = datetime.utcnow()
    date_str = metadata.get("date", now.strftime("%Y-%m-%d"))
    author = metadata.get("author", "")
    project_type = metadata.get("project_type", "")

    # Determine sequence number
    existing = get_export_count(project_dir)
    seq = existing + 1
    seq_str = f"{seq:03d}"

    # Sanitize stage name for filename
    safe_stage = re.sub(r"[^a-zA-Z0-9_-]", "_", stage_name).lower()
    filename = f"{seq_str}_{safe_stage}_{date_str}.docx"
    out_path = exports_dir / filename

    # ── Build DOCX ───────────────────────────────────────────────────────────
    doc = Document()

    # Page setup
    style = doc.styles["Normal"]
    style.font.name = "Georgia"
    style.font.size = Pt(11)
    section = doc.sections[0]
    section.left_margin = Inches(1.25)
    section.right_margin = Inches(1.25)
    section.top_margin = Inches(1.0)
    section.bottom_margin = Inches(1.0)

    # ── Title page ───────────────────────────────────────────────────────────
    # Spacer
    for _ in range(6):
        doc.add_paragraph()

    title_para = doc.add_heading(project_name, level=0)
    title_para.alignment = WD_ALIGN_PARAGRAPH.CENTER

    stage_label = stage_name.replace("_", " ").title()
    stage_para = doc.add_paragraph(stage_label)
    stage_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    stage_run = stage_para.runs[0]
    stage_run.font.size = Pt(16)
    stage_run.font.color.rgb = RGBColor(0x55, 0x55, 0x55)
    stage_run.italic = True

    doc.add_paragraph()  # spacer

    date_para = doc.add_paragraph(now.strftime("%B %d, %Y"))
    date_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    date_para.runs[0].font.size = Pt(12)
    date_para.runs[0].font.color.rgb = RGBColor(0x88, 0x88, 0x88)

    if author:
        author_para = doc.add_paragraph(f"Author: {author}")
        author_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        author_para.runs[0].font.size = Pt(11)
        author_para.runs[0].font.color.rgb = RGBColor(0x88, 0x88, 0x88)

    if project_type:
        type_para = doc.add_paragraph(f"Type: {project_type}")
        type_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        type_para.runs[0].font.size = Pt(10)
        type_para.runs[0].font.color.rgb = RGBColor(0xAA, 0xAA, 0xAA)

    # Page break after title page
    doc.add_page_break()

    # ── Table of Contents (if content has markdown headers) ──────────────────
    headers = _extract_headers(content)
    if headers:
        toc_heading = doc.add_heading("Table of Contents", level=1)
        toc_heading.alignment = WD_ALIGN_PARAGRAPH.LEFT

        for hdr in headers:
            indent = Inches(0.0) if hdr["level"] == 2 else Inches(0.4)
            toc_entry = doc.add_paragraph(hdr["text"])
            toc_entry.paragraph_format.left_indent = indent
            toc_entry.paragraph_format.space_after = Pt(2)
            toc_run = toc_entry.runs[0]
            toc_run.font.size = Pt(10)
            if hdr["level"] == 2:
                toc_run.bold = True

        doc.add_page_break()

    # ── Content ──────────────────────────────────────────────────────────────
    lines = content.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        # Markdown headers -> Word headings
        if stripped.startswith("### "):
            heading = doc.add_heading(stripped[4:].strip(), level=3)
            i += 1
            continue
        elif stripped.startswith("## "):
            heading = doc.add_heading(stripped[3:].strip(), level=2)
            i += 1
            continue
        elif stripped.startswith("# "):
            heading = doc.add_heading(stripped[2:].strip(), level=1)
            i += 1
            continue

        # Empty line -> skip (paragraph breaks)
        if not stripped:
            i += 1
            continue

        # Accumulate contiguous non-header, non-empty lines into one paragraph
        para_lines = [stripped]
        i += 1
        while i < len(lines):
            next_line = lines[i].strip()
            if not next_line or next_line.startswith("#"):
                break
            para_lines.append(next_line)
            i += 1

        para_text = " ".join(para_lines)
        para = doc.add_paragraph(para_text)
        para.paragraph_format.space_after = Pt(6)
        para.paragraph_format.first_line_indent = Inches(0.3)

    # ── Footer ───────────────────────────────────────────────────────────────
    footer_text = f"Stage: {stage_label}  |  Exported: {date_str}  |  Seq: {seq_str}"
    _add_footer(section, footer_text)

    # ── Save ─────────────────────────────────────────────────────────────────
    doc.save(str(out_path))
    return out_path
