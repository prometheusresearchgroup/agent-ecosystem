"""
Outline Formatter — JSON Outline → Clean Numbered Human-Readable Text
=====================================================================
Converts the Writing Engine's JSON outline into a structured,
numbered document following academic paper conventions:

    I. SECTION TITLE (~500 words)
      A. Subsection (~250 words)
        - Key point 1
        - Key point 2
      B. Subsection (~250 words)
        - Key point 3

    II. NEXT SECTION (~800 words)
      ...

Also exports the outline to the project's output folder as a .txt file
for easy human review alongside the raw JSON version.

Usage:
    from core.outline_formatter import format_outline, export_outline

    text = format_outline(outline_dict, title, author)
    export_outline(outline_dict, output_path, title, author)
"""

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# Roman numerals for main sections
_ROMAN = [
    "", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X",
    "XI", "XII", "XIII", "XIV", "XV", "XVI", "XVII", "XVIII", "XIX", "XX",
    "XXI", "XXII", "XXIII", "XXIV", "XXV",
]

# Letters for subsections
_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def format_outline(outline: dict, title: str = "",
                   author: str = "", status: str = "OUTLINE",
                   include_refs: bool = False) -> str:
    """Convert a JSON outline to clean numbered text.

    Args:
        outline: Outline dict with 'sections' list
        title: Paper title
        author: Author name
        status: Status label (e.g., "OUTLINE v3", "PENDING APPROVAL")
        include_refs: Whether to include reference keys per section

    Returns:
        Formatted string ready for .txt export
    """
    title = title or outline.get("title", "Untitled")
    thesis = outline.get("thesis", "")
    sections = outline.get("sections", [])
    total_words = outline.get("total_estimated_words", 0)
    if not total_words:
        total_words = sum(s.get("estimated_words", 0) for s in sections)

    lines = []

    # Header
    lines.append("=" * 80)
    lines.append(title.upper())
    if author:
        lines.append(f"Author: {author}")
    lines.append(f"Status: {status}")
    lines.append(f"Date: {datetime.now(timezone.utc).strftime('%Y-%m-%d')}")
    lines.append(f"Sections: {len(sections)} | Estimated words: ~{total_words:,}")
    lines.append("=" * 80)

    if thesis:
        lines.append(f"\nTHESIS: {thesis}")

    lines.append("")

    # Sections
    main_num = 0  # Track main section numbering (level 1)
    sub_idx = 0   # Track subsection lettering within each main section

    i = 0
    while i < len(sections):
        section = sections[i]
        heading = section.get("heading", f"Section {i + 1}")
        level = section.get("level", 1)
        key_points = section.get("key_points", [])
        est_words = section.get("estimated_words", 0)
        ref_keys = section.get("reference_keys", [])

        if level == 1:
            main_num += 1
            sub_idx = 0
            roman = _ROMAN[main_num] if main_num < len(_ROMAN) else str(main_num)

            # Check if next sections are subsections (level 2)
            subsections = []
            j = i + 1
            while j < len(sections) and sections[j].get("level", 1) == 2:
                subsections.append(sections[j])
                j += 1

            if subsections:
                # Main section with subsections
                lines.append(f"\n{roman}. {heading.upper()} (~{est_words} words)")
                lines.append("")

                # Main section key points (if any)
                for kp in key_points:
                    kp_clean = _clean_key_point(kp)
                    lines.append(f"  - {kp_clean}")

                if key_points:
                    lines.append("")

                # Subsections
                for sub in subsections:
                    sub_idx += 1
                    letter = _LETTERS[sub_idx - 1] if sub_idx <= 26 else str(sub_idx)
                    sub_heading = sub.get("heading", f"Subsection {sub_idx}")
                    sub_words = sub.get("estimated_words", 0)
                    sub_points = sub.get("key_points", [])
                    sub_refs = sub.get("reference_keys", [])

                    lines.append(f"  {letter}. {sub_heading} (~{sub_words} words)")
                    for kp in sub_points:
                        kp_clean = _clean_key_point(kp)
                        lines.append(f"    - {kp_clean}")

                    if include_refs and sub_refs:
                        lines.append(f"    References: {', '.join(sub_refs)}")
                    lines.append("")

                if include_refs and ref_keys:
                    lines.append(f"  References: {', '.join(ref_keys)}")

                # Skip the subsections we already processed
                i = j
                continue

            else:
                # Standalone main section (no subsections)
                lines.append(f"\n{roman}. {heading.upper()} (~{est_words} words)")
                for kp in key_points:
                    kp_clean = _clean_key_point(kp)
                    lines.append(f"  - {kp_clean}")

                if include_refs and ref_keys:
                    lines.append(f"  References: {', '.join(ref_keys)}")
                lines.append("")

        else:
            # Orphan subsection (level 2 without parent) — treat as main
            main_num += 1
            roman = _ROMAN[main_num] if main_num < len(_ROMAN) else str(main_num)
            lines.append(f"\n{roman}. {heading.upper()} (~{est_words} words)")
            for kp in key_points:
                kp_clean = _clean_key_point(kp)
                lines.append(f"  - {kp_clean}")
            lines.append("")

        i += 1

    # Footer
    lines.append("")
    lines.append("=" * 80)
    lines.append(f"TOTAL ESTIMATED WORDS: ~{total_words:,}")
    lines.append(f"SECTIONS: {len(sections)}")
    lines.append("=" * 80)

    return "\n".join(lines)


def _clean_key_point(kp: str) -> str:
    """Truncate verbose key points to concise bullets.

    The AI tends to write paragraph-length key points. This trims them
    to the first sentence or ~120 characters, whichever comes first.
    """
    if not kp:
        return ""

    # Strip leading dash/bullet if present
    kp = kp.strip()
    if kp.startswith("- "):
        kp = kp[2:]

    # If it's already concise, keep it
    if len(kp) <= 120:
        return kp

    # Find first sentence boundary
    for sep in [". ", "; ", " — ", " -- "]:
        idx = kp.find(sep)
        if 30 < idx < 150:
            return kp[:idx + 1].strip()

    # Fallback: truncate at word boundary near 120 chars
    if len(kp) > 120:
        truncated = kp[:120].rsplit(" ", 1)[0]
        return truncated + "..."

    return kp


def export_outline(outline: dict, output_path: Path,
                   title: str = "", author: str = "",
                   status: str = "OUTLINE",
                   include_refs: bool = False) -> Path:
    """Format and write outline to a .txt file.

    Args:
        outline: Outline dict
        output_path: Path to write the file (e.g., outlines/PAPER1_OUTLINE_v3.txt)
        title: Paper title
        author: Author name
        status: Status label
        include_refs: Include reference keys

    Returns:
        Path to the written file
    """
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    text = format_outline(outline, title, author, status, include_refs)

    with open(output_path, "w") as f:
        f.write(text)

    logger.info("Outline exported to %s (%d bytes)", output_path, output_path.stat().st_size)
    return output_path
