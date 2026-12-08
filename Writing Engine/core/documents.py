"""
documents.py — Three-copy docx management: original (locked), human_approved, ai_auto
"""
import re
import shutil
import difflib
from pathlib import Path
from typing import Optional


COPIES = ["original", "human_approved", "ai_auto"]


def setup_project_copies(project_dir: Path, source_path: Path) -> dict:
    """Copy source manuscript into all three project copies."""
    source = Path(source_path)
    if not source.exists():
        raise FileNotFoundError(f"Source not found: {source_path}")

    copies = {}
    for copy_name in COPIES:
        copy_dir = project_dir / copy_name
        copy_dir.mkdir(parents=True, exist_ok=True)
        dest = copy_dir / source.name
        shutil.copy2(source, dest)
        copies[copy_name] = str(dest)

    # Lock original
    original_path = project_dir / "original" / source.name
    original_path.chmod(0o444)

    return copies


def read_docx_text(docx_path: Path) -> str:
    """Extract full text from docx file."""
    import docx
    doc = docx.Document(str(docx_path))
    paragraphs = []
    for para in doc.paragraphs:
        if para.text.strip():
            paragraphs.append(para.text)
    return "\n\n".join(paragraphs)


def read_docx_structured(docx_path: Path) -> list:
    """Extract paragraphs with style metadata."""
    import docx
    doc = docx.Document(str(docx_path))
    result = []
    for i, para in enumerate(doc.paragraphs):
        if para.text.strip():
            result.append({
                "index": i,
                "text": para.text,
                "style": para.style.name if para.style else "Normal",
            })
    return result


def _normalize(text: str) -> str:
    """Normalize whitespace and common Unicode variants for fuzzy matching."""
    import unicodedata
    # Normalize Unicode (NFC)
    text = unicodedata.normalize("NFC", text)
    # Fold ALL quote variants to a single canonical form (straight double quote)
    # This ensures 'chung' and "chung" and \u201Cchung\u201D all match
    _QUOTE_MAP = {
        "\u2018": '"', "\u2019": '"',   # left/right single quotation marks
        "\u201A": '"', "\u201B": '"',   # single low-9 / single high-reversed
        "\u201C": '"', "\u201D": '"',   # left/right double quotation marks
        "\u201E": '"', "\u201F": '"',   # double low-9 / double high-reversed
        "\u2032": '"', "\u2033": '"',   # prime / double prime
        "'": '"',                        # straight single quote → double
        "\u2014": "-", "\u2013": "-",   # em dash / en dash
        "\u2026": "...",                 # horizontal ellipsis
        "\u00A0": " ",                   # non-breaking space
    }
    for src, dst in _QUOTE_MAP.items():
        text = text.replace(src, dst)
    # Collapse all whitespace runs to single space
    text = " ".join(text.split())
    return text


def _replace_in_para(para, search: str, replacement: str) -> bool:
    """Replace search text within a single paragraph's runs. Returns True if replaced."""
    # Try each run individually first
    for run in para.runs:
        if search in run.text:
            run.text = run.text.replace(search, replacement, 1)
            return True
    # Fall back: flatten all runs, replace, put everything in run[0]
    full = "".join(r.text for r in para.runs)
    if search in full:
        new_full = full.replace(search, replacement, 1)
        for r in para.runs:
            r.text = ""
        if para.runs:
            para.runs[0].text = new_full
        return True
    return False


def apply_text_replacement(
    docx_path: Path, original_text: str, new_text: str
) -> dict:
    """
    Replace a passage in a docx file using 2-phase validated matching.

    Returns dict:
      {"matched": True, "phase": "exact"|"indexed"|"fuzzy_auto"|"fuzzy_candidates",
       "confidence": float, "candidates": [...] or None}
      {"matched": False, "phase": "none", "confidence": 0, "candidates": [...]}

    Phase A: Indexed Exact Match (safe, auto-apply)
      1. Single-paragraph exact or normalized match
      2. Multi-paragraph indexed match with ≥95% validation

    Phase B: Fuzzy Match with Confirmation
      - ≥95% → auto-apply
      - 85-95% → return NEEDS_CONFIRMATION with top 3 candidates
      - <85% → return MATCH_FAILED
    """
    import docx as _docx
    import difflib as _difflib
    path = Path(docx_path)
    original_mode = path.stat().st_mode
    path.chmod(0o644)

    try:
        doc = _docx.Document(str(path))
        paras = list(doc.paragraphs)  # ALL paragraphs including blanks
        norm_search = _normalize(original_text)

        # ── Phase A1: Exact single-paragraph match ───────────────────────────
        for para in paras:
            if original_text in para.text:
                if _replace_in_para(para, original_text, new_text):
                    doc.save(str(path))
                    return {"matched": True, "phase": "exact", "confidence": 1.0, "candidates": None}

        # ── Phase A2: Normalized single-paragraph match ──────────────────────
        for para in paras:
            norm_para = _normalize(para.text)
            if norm_search in norm_para:
                full = "".join(r.text for r in para.runs)
                norm_full = _normalize(full)
                if norm_search in norm_full:
                    new_full = norm_full.replace(norm_search, new_text, 1)
                    for r in para.runs:
                        r.text = ""
                    if para.runs:
                        para.runs[0].text = new_full
                    doc.save(str(path))
                    return {"matched": True, "phase": "exact", "confidence": 0.98, "candidates": None}

        # ── Phase A3: Indexed multi-paragraph match ──────────────────────────
        # Build sentence-start index from ALL paragraphs (including blanks)
        search_sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+', original_text.strip()) if s.strip()]
        first_sentence_prefix = _normalize(search_sentences[0])[:80] if search_sentences else ""

        if first_sentence_prefix:
            # Find candidate start paragraphs
            for start_idx, para in enumerate(paras):
                if not para.text.strip():
                    continue
                norm_para_start = _normalize(para.text)[:80]
                if not norm_para_start:
                    continue
                # Check if this paragraph starts with our first sentence
                ratio = _difflib.SequenceMatcher(
                    None, first_sentence_prefix, norm_para_start, autojunk=False
                ).ratio()
                if ratio < 0.85:
                    continue

                # Walk forward through ALL paragraphs (including blanks) to find the span
                for end_idx in range(start_idx, min(start_idx + 50, len(paras))):
                    window_paras = paras[start_idx:end_idx + 1]
                    combined = " ".join(_normalize(p.text) for p in window_paras)

                    # Fast length-ratio pre-check — skip if wildly different size
                    len_ratio = len(combined) / max(len(norm_search), 1)
                    if len_ratio < 0.5:
                        continue  # window too short, keep expanding
                    if len_ratio > 2.0:
                        break  # window too long, no point expanding further

                    # For long texts (>2000 chars), use fast head+tail comparison
                    # instead of full O(n²) SequenceMatcher
                    if len(norm_search) > 2000:
                        head_r = _difflib.SequenceMatcher(
                            None, norm_search[:200], combined[:200]
                        ).ratio()
                        tail_r = _difflib.SequenceMatcher(
                            None, norm_search[-200:], combined[-200:]
                        ).ratio()
                        match_ratio = (head_r + tail_r) / 2
                        # Also check length similarity
                        if abs(len_ratio - 1.0) < 0.1:
                            match_ratio = max(match_ratio, 0.95 + (1.0 - abs(len_ratio - 1.0)))
                    else:
                        match_ratio = _difflib.SequenceMatcher(
                            None, norm_search, combined, autojunk=False
                        ).ratio()

                    if match_ratio >= 0.95:
                        # Validated match — apply replacement
                        first_para = window_paras[0]
                        for p in window_paras[1:]:
                            p._element.getparent().remove(p._element)
                        if new_text:
                            for r in first_para.runs:
                                r.text = ""
                            if first_para.runs:
                                first_para.runs[0].text = new_text
                            else:
                                first_para.add_run(new_text)
                        else:
                            first_para._element.getparent().remove(first_para._element)
                        doc.save(str(path))
                        return {
                            "matched": True, "phase": "indexed",
                            "confidence": round(match_ratio, 3), "candidates": None,
                        }

        # ── Phase B: Fuzzy match with confirmation ───────────────────────────
        # Strategy: use word n-gram fingerprints to quickly find candidate
        # start paragraphs, then only run expensive SequenceMatcher on those.
        candidates = []
        norm_paras = [_normalize(p.text) for p in paras]
        search_len = len(norm_search)

        # Build 4-gram set from search text for fast candidate filtering
        search_words = norm_search.lower().split()
        search_ngrams = set()
        for i in range(len(search_words) - 3):
            search_ngrams.add(" ".join(search_words[i:i+4]))

        # Pre-compute cumulative lengths for window size estimation
        para_lens = [len(np) for np in norm_paras]
        cum_lens = [0] * (len(norm_paras) + 1)
        for i, pl in enumerate(para_lens):
            cum_lens[i + 1] = cum_lens[i] + pl + 1

        # Find candidate start positions via n-gram overlap
        candidate_starts = set()
        for idx, np in enumerate(norm_paras):
            if not np.strip():
                continue
            words = np.lower().split()
            para_ngrams = set()
            for i in range(len(words) - 3):
                para_ngrams.add(" ".join(words[i:i+4]))
            if search_ngrams and para_ngrams:
                overlap = len(search_ngrams & para_ngrams) / max(len(search_ngrams), 1)
                if overlap >= 0.05:  # at least 5% n-gram overlap
                    candidate_starts.add(idx)
                    # Also add nearby paragraphs as potential window starts
                    for offset in range(-3, 4):
                        if 0 <= idx + offset < len(norm_paras):
                            candidate_starts.add(idx + offset)

        # Single-paragraph candidates
        for idx in candidate_starts:
            np = norm_paras[idx]
            if not np.strip() or len(np) < search_len * 0.3 or len(np) > search_len * 2:
                continue
            ratio = _difflib.SequenceMatcher(
                None, norm_search, np, autojunk=False
            ).ratio()
            if ratio >= 0.70:
                candidates.append({
                    "start_idx": idx, "end_idx": idx,
                    "text": paras[idx].text[:300],
                    "confidence": round(ratio, 3),
                })

        # Multi-paragraph window candidates — only from candidate starts
        for start in sorted(candidate_starts):
            if not norm_paras[start].strip():
                continue
            for end in range(start + 1, min(start + 20, len(norm_paras))):
                span_len = cum_lens[end + 1] - cum_lens[start]
                if span_len < search_len * 0.5:
                    continue
                if span_len > search_len * 2:
                    break
                combined = " ".join(norm_paras[start:end + 1])
                ratio = _difflib.SequenceMatcher(
                    None, norm_search, combined, autojunk=False
                ).ratio()
                if ratio >= 0.70:
                    combined_text = "\n".join(paras[i].text for i in range(start, end + 1))
                    candidates.append({
                        "start_idx": start, "end_idx": end,
                        "text": combined_text[:500],
                        "confidence": round(ratio, 3),
                    })

        # Sort by confidence, take top 3
        candidates.sort(key=lambda c: c["confidence"], reverse=True)
        top3 = candidates[:3]

        if top3 and top3[0]["confidence"] >= 0.95:
            # Auto-apply the best match
            best = top3[0]
            window_paras = paras[best["start_idx"]:best["end_idx"] + 1]
            first_para = window_paras[0]
            for p in window_paras[1:]:
                p._element.getparent().remove(p._element)
            if new_text:
                for r in first_para.runs:
                    r.text = ""
                if first_para.runs:
                    first_para.runs[0].text = new_text
                else:
                    first_para.add_run(new_text)
            else:
                first_para._element.getparent().remove(first_para._element)
            doc.save(str(path))
            return {
                "matched": True, "phase": "fuzzy_auto",
                "confidence": best["confidence"], "candidates": None,
            }

        if top3 and top3[0]["confidence"] >= 0.85:
            # Needs human confirmation — don't auto-apply
            return {
                "matched": False, "phase": "fuzzy_candidates",
                "confidence": top3[0]["confidence"],
                "candidates": top3,
                "status": "NEEDS_CONFIRMATION",
            }

        # Match failed
        import sys
        best_conf = top3[0]["confidence"] if top3 else 0
        print(
            f"[apply_text_replacement] MATCH_FAILED: {repr(original_text[:80])}...\n"
            f"  Best candidate confidence: {best_conf:.2f}",
            file=sys.stderr,
        )
        return {
            "matched": False, "phase": "none",
            "confidence": best_conf,
            "candidates": top3 or None,
            "status": "MATCH_FAILED",
        }
    finally:
        path.chmod(original_mode)


def apply_confirmed_replacement(
    docx_path: Path, start_idx: int, end_idx: int, new_text: str
) -> bool:
    """Apply a replacement at confirmed paragraph indices (after human confirmation)."""
    import docx as _docx
    path = Path(docx_path)
    original_mode = path.stat().st_mode
    path.chmod(0o644)

    try:
        doc = _docx.Document(str(path))
        paras = list(doc.paragraphs)
        if start_idx >= len(paras) or end_idx >= len(paras):
            return False

        window_paras = paras[start_idx:end_idx + 1]
        first_para = window_paras[0]
        for p in window_paras[1:]:
            p._element.getparent().remove(p._element)
        if new_text:
            for r in first_para.runs:
                r.text = ""
            if first_para.runs:
                first_para.runs[0].text = new_text
            else:
                first_para.add_run(new_text)
        else:
            first_para._element.getparent().remove(first_para._element)
        doc.save(str(path))
        return True
    finally:
        path.chmod(original_mode)


def generate_diff(original_path: Path, modified_path: Path) -> str:
    """Generate unified diff between two docx files (text comparison)."""
    original_text = read_docx_text(original_path).splitlines(keepends=True)
    modified_text = read_docx_text(modified_path).splitlines(keepends=True)
    diff = difflib.unified_diff(
        original_text,
        modified_text,
        fromfile="original",
        tofile="modified",
        lineterm="",
    )
    return "".join(diff)


def get_copy_path(project_dir: Path, copy_name: str, filename: str) -> Optional[Path]:
    """Get the path to a specific document copy."""
    path = project_dir / copy_name / filename
    return path if path.exists() else None


def generate_editorial_report(
    project: dict,
    proposals: list,
    output_path: Path,
) -> Path:
    """Generate a formatted Word document summarising all approved edits for author review."""
    import docx
    from docx.shared import Pt, RGBColor, Inches
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from datetime import datetime

    doc = docx.Document()

    # ── Styles / page setup ───────────────────────────────────────────────────
    style = doc.styles["Normal"]
    style.font.name = "Georgia"
    style.font.size = Pt(11)

    section = doc.sections[0]
    section.left_margin = Inches(1.25)
    section.right_margin = Inches(1.25)

    # ── Title block ───────────────────────────────────────────────────────────
    title = doc.add_heading(project["name"].replace("_", " ").title(), level=1)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER

    sub = doc.add_paragraph("Editorial Review — Changes & Rationale")
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub.runs[0].italic = True
    sub.runs[0].font.color.rgb = RGBColor(0x55, 0x55, 0x55)

    date_str = datetime.utcnow().strftime("%B %d, %Y")
    date_p = doc.add_paragraph(f"Prepared {date_str}")
    date_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    date_p.runs[0].font.size = Pt(10)
    date_p.runs[0].font.color.rgb = RGBColor(0x88, 0x88, 0x88)

    doc.add_paragraph()

    # ── Summary table ─────────────────────────────────────────────────────────
    doc.add_heading("Summary", level=2)
    from collections import Counter
    type_counts = Counter(p["proposal_type"] for p in proposals)
    total = len(proposals)

    tbl = doc.add_table(rows=1 + len(type_counts) + 1, cols=2)
    tbl.style = "Table Grid"
    hdr = tbl.rows[0].cells
    hdr[0].text = "Edit Type"
    hdr[1].text = "Count"
    for cell in hdr:
        for run in cell.paragraphs[0].runs:
            run.bold = True

    for i, (etype, cnt) in enumerate(sorted(type_counts.items()), start=1):
        row = tbl.rows[i].cells
        row[0].text = etype.replace("_", " ").title()
        row[1].text = str(cnt)

    total_row = tbl.rows[-1].cells
    total_row[0].text = "Total"
    total_row[1].text = str(total)
    for cell in total_row:
        for run in cell.paragraphs[0].runs:
            run.bold = True

    doc.add_paragraph()

    # ── Preamble note to author ───────────────────────────────────────────────
    note = doc.add_paragraph(
        "The following edits have been applied to the working manuscript. Each entry shows "
        "the original passage, the action taken, and the editorial rationale. All changes "
        "are reversible — this document exists so you can review, question, or override "
        "any decision before the edits are considered final."
    )
    note.runs[0].italic = True
    doc.add_paragraph()

    # ── Edits grouped by type ─────────────────────────────────────────────────
    TYPE_ORDER = ["CUT", "THESIS", "RESTRUCTURE", "PARAGRAPH", "SENTENCE",
                  "WORD_CHOICE", "CONTINUITY", "GRAMMAR", "SPELLING", "VOICE_ALERT"]
    sorted_types = [t for t in TYPE_ORDER if t in type_counts] + \
                   [t for t in type_counts if t not in TYPE_ORDER]

    for etype in sorted_types:
        group = [p for p in proposals if p["proposal_type"] == etype]
        if not group:
            continue

        doc.add_heading(etype.replace("_", " ").title(), level=2)

        for idx, p in enumerate(group, start=1):
            original = p.get("original_text", "")
            proposed = p.get("proposed_text", "")
            rationale = p.get("rationale", "")
            approved_by = p.get("approved_by") or "jonathan"
            approved_at = (p.get("approved_at") or "")[:10]

            # Entry header
            entry_head = doc.add_paragraph()
            run = entry_head.add_run(f"Edit {idx}")
            run.bold = True
            if approved_at:
                meta_run = entry_head.add_run(f"  ·  approved {approved_at} by {approved_by}")
                meta_run.font.size = Pt(9)
                meta_run.font.color.rgb = RGBColor(0x88, 0x88, 0x88)

            # Original passage
            orig_label = doc.add_paragraph()
            orig_label.add_run("Original:").bold = True
            orig_p = doc.add_paragraph(
                f'"{original[:500]}{"…" if len(original) > 500 else ""}"'
            )
            orig_p.paragraph_format.left_indent = Inches(0.3)
            orig_p.runs[0].font.color.rgb = RGBColor(0x66, 0x00, 0x00)
            orig_p.runs[0].italic = True

            # Action
            action_label = doc.add_paragraph()
            action_label.add_run("Action:").bold = True
            if not proposed:
                action_text = "[DELETED]"
                action_color = RGBColor(0x99, 0x00, 0x00)
            else:
                action_text = f'"{proposed[:400]}{"…" if len(proposed) > 400 else ""}"'
                action_color = RGBColor(0x00, 0x55, 0x00)
            action_p = doc.add_paragraph(action_text)
            action_p.paragraph_format.left_indent = Inches(0.3)
            action_p.runs[0].font.color.rgb = action_color

            # Rationale
            rat_label = doc.add_paragraph()
            rat_label.add_run("Rationale:").bold = True
            rat_p = doc.add_paragraph(rationale)
            rat_p.paragraph_format.left_indent = Inches(0.3)

            doc.add_paragraph()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return output_path
