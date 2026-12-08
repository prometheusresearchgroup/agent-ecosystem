"""
outline_audit.py — Two-Step Outline Completeness Audit

The builder AI generates a structurally sound outline but consistently
drops derivation chain links and elimination evidence. This module
implements the second step: an auditor AI that checks the outline
against the reference corpus and focal document, then returns
ADDITIONS ONLY — no restructuring.

Architecture:
  Step 1 (builder): generate_outline() — structural, creative, focal-oriented
  Step 2 (auditor): audit_outline_gaps() — skeptical, receipt-checking, surgical

The auditor:
  1. Reads ALL reference titles + summaries from the project DB
  2. Reads the focal-oriented concept graph (roots + bridges)
  3. Compares: for each reference/concept, is it covered in the outline?
  4. Returns a patch: additions that specify WHERE they go and WHY

The patch format is a list of additions, each with:
  - action: "add_section" | "add_key_point" | "add_subsection"
  - target: which existing section this belongs in/after
  - content: the section/key_point to add
  - reason: why this was missing and why it matters

Usage:
  from core.outline_audit import audit_outline_gaps, apply_audit_patch

  outline = generate_outline(...)  # Step 1
  patch = audit_outline_gaps(db_path, project_id, outline)  # Step 2
  patched_outline = apply_audit_patch(outline, patch)  # Merge
"""

import json
import logging
import sqlite3
from pathlib import Path
from typing import Optional

logger = logging.getLogger("we.outline_audit")


def audit_outline_gaps(db_path: Path, project_id: int, outline: dict,
                       focal_document: Optional[str] = None,
                       max_refs: int = 30) -> dict:
    """Audit an outline against the reference corpus for missing topics.

    This is the second AI call — the auditor. It does NOT restructure
    the outline. It identifies gaps and returns a patch of additions.

    Args:
        db_path: Path to the project's memory.db
        project_id: Project ID in the DB
        outline: The outline dict from Step 1 (with sections[])
        focal_document: Optional focal document name for oriented audit
        max_refs: Maximum references to include in the audit context

    Returns:
        Dict with:
        - gaps: list of identified gaps
        - patch: list of additions to apply
        - coverage_before: estimated coverage percentage
        - coverage_after: estimated coverage after patch
    """
    import sys
    _PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
    if _PT_ROOT not in sys.path:
        sys.path.insert(0, _PT_ROOT)
    from ai_router import route

    db_path = Path(db_path)

    # Build the audit context: what SHOULD be in the outline
    reference_inventory = _build_reference_inventory(db_path, project_id, max_refs)
    concept_inventory = _build_concept_inventory(db_path, project_id)

    # Build the outline summary: what IS in the outline
    outline_summary = _summarize_outline(outline)

    # Focal document context
    focal_context = ""
    if focal_document:
        focal_context = (
            f"\nFOCAL DOCUMENT: {focal_document}\n"
            f"The outline should trace every major claim in this document. "
            f"Check that each axiom and derivation step from the focal document "
            f"has a corresponding section or key_point in the outline.\n"
        )

    system_prompt = (
        "You are an outline auditor. Your job is to find what the outline MISSED, "
        "not to rewrite what it has. You are checking receipts, not building a house.\n\n"
        "You will receive:\n"
        "1. A REFERENCE INVENTORY — every document ingested for this project\n"
        "2. A CONCEPT INVENTORY — key concepts extracted from those documents\n"
        "3. The CURRENT OUTLINE — what the builder AI produced\n\n"
        "Your task:\n"
        "- Compare the outline against the references and concepts\n"
        "- Identify topics that are in the references but NOT in the outline\n"
        "- For each gap, specify exactly WHERE it should go in the existing outline\n"
        "- Do NOT suggest removing or reorganizing existing sections\n"
        "- Do NOT suggest rewording existing key_points\n"
        "- ONLY add what's missing\n\n"
        "Return a JSON object with:\n"
        "- gaps: array of objects, each with:\n"
        "  - topic: what's missing (short name)\n"
        "  - description: why it matters (one sentence)\n"
        "  - source: which reference(s) cover this topic\n"
        "  - action: one of 'add_section', 'add_subsection', 'add_key_point'\n"
        "  - target_section: the heading of the existing section this belongs in/after\n"
        "  - position: 'within' (add as key_point/subsection inside target) or "
        "'after' (add as new section following target)\n"
        "  - content: the heading (for sections) or key_point text (for key_points)\n"
        "  - key_points: array of 3-5 key_points (for add_section/add_subsection only)\n"
        "  - estimated_words: word count estimate (for sections only)\n\n"
        "Be thorough but precise. A gap is only a gap if the outline genuinely "
        "doesn't cover it — not if it covers it under a different heading.\n\n"
        "Return ONLY the JSON. No markdown, no explanation."
    )

    user_prompt = (
        f"PAPER TITLE: {outline.get('title', 'Untitled')}\n"
        f"THESIS: {outline.get('thesis', '')}\n"
        f"{focal_context}\n"
        f"=== REFERENCE INVENTORY ===\n{reference_inventory}\n\n"
        f"=== CONCEPT INVENTORY ===\n{concept_inventory}\n\n"
        f"=== CURRENT OUTLINE ===\n{outline_summary}\n\n"
        f"Find the gaps. Return additions only."
    )

    try:
        result = route(
            task_type="analyze",
            messages=[{"role": "user", "content": user_prompt}],
            entity="basement_productions",
            system=system_prompt,
            max_tokens=8000,
        )
        response_text = result.get("content", "")

        # Parse
        cleaned = response_text.strip()
        if cleaned.startswith("```"):
            lines = cleaned.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            cleaned = "\n".join(lines).strip()

        parsed = json.loads(cleaned)
        gaps = parsed.get("gaps", [])

    except Exception as e:
        logger.error("Outline audit failed: %s", e)
        return {"gaps": [], "patch": [], "error": str(e)}

    # Validate each gap's structure
    validated_gaps = []
    for gap in gaps:
        if not isinstance(gap, dict):
            continue
        gap.setdefault("action", "add_key_point")
        gap.setdefault("target_section", "")
        gap.setdefault("position", "within")
        gap.setdefault("content", gap.get("topic", ""))
        gap.setdefault("key_points", [])
        gap.setdefault("estimated_words", 0)
        validated_gaps.append(gap)

    logger.info(
        "Outline audit found %d gaps for project %d",
        len(validated_gaps), project_id
    )

    return {
        "gaps": validated_gaps,
        "gap_count": len(validated_gaps),
        "outline_sections": len(outline.get("sections", [])),
    }


def apply_audit_patch(outline: dict, audit_result: dict) -> dict:
    """Apply audit gaps to the outline as additions only.

    Rules:
    - add_key_point: inserts into the target section's key_points
    - add_subsection: inserts a level-2 section after the target section
    - add_section: inserts a level-1 section after the target section

    The outline's existing structure is preserved. Only additions are made.
    Sections are inserted in logical progression order, not appended to the end.

    Returns the patched outline.
    """
    gaps = audit_result.get("gaps", [])
    if not gaps:
        return outline

    sections = outline.get("sections", [])
    additions_applied = 0

    # Build a heading → index map for targeting
    heading_map = {}
    for i, section in enumerate(sections):
        heading_map[section.get("heading", "").lower()] = i

    # Sort gaps by target position to avoid index shifting issues
    # Process add_key_point first (no index changes), then add_section/subsection
    key_point_gaps = [g for g in gaps if g["action"] == "add_key_point"]
    section_gaps = [g for g in gaps if g["action"] in ("add_section", "add_subsection")]

    # Apply key_point additions (no index changes)
    for gap in key_point_gaps:
        target = gap.get("target_section", "").lower()
        idx = _find_best_section(heading_map, target)
        if idx is not None and idx < len(sections):
            content = gap.get("content", gap.get("topic", ""))
            sections[idx]["key_points"].append(content)
            additions_applied += 1
            logger.debug("Added key_point to '%s': %s",
                        sections[idx]["heading"], content[:60])

    # Apply section additions (insert in reverse order to preserve indices)
    # Sort by target index descending so insertions don't shift earlier targets
    section_inserts = []
    for gap in section_gaps:
        target = gap.get("target_section", "").lower()
        idx = _find_best_section(heading_map, target)
        if idx is None:
            # No match — append before conclusion
            idx = len(sections) - 1  # before last section
        section_inserts.append((idx, gap))

    # Sort descending by index so we insert from bottom up
    section_inserts.sort(key=lambda x: x[0], reverse=True)

    for idx, gap in section_inserts:
        new_section = {
            "heading": gap.get("content", gap.get("topic", "New Section")),
            "level": 2 if gap["action"] == "add_subsection" else 1,
            "key_points": gap.get("key_points", []),
            "reference_keys": [],
            "estimated_words": gap.get("estimated_words", 800),
        }

        insert_at = idx + 1 if gap.get("position") == "after" else idx + 1
        sections.insert(insert_at, new_section)
        additions_applied += 1
        logger.debug("Inserted section '%s' at position %d",
                    new_section["heading"], insert_at)

    outline["sections"] = sections
    outline["total_estimated_words"] = sum(
        s.get("estimated_words", 300) for s in sections
    )
    outline["_audit_patch"] = {
        "gaps_found": len(gaps),
        "additions_applied": additions_applied,
        "patched": True,
    }

    logger.info(
        "Audit patch applied: %d additions (%d key_points, %d sections)",
        additions_applied, len(key_point_gaps), len(section_inserts)
    )

    return outline


def _find_best_section(heading_map: dict, target: str) -> Optional[int]:
    """Find the best matching section index for a target heading.

    Uses keyword overlap to handle fuzzy matching (the auditor AI
    may not use exact heading text).
    """
    if not target:
        return None

    # Exact match first
    if target in heading_map:
        return heading_map[target]

    # Keyword overlap
    target_words = set(target.lower().split())
    best_idx = None
    best_score = 0

    for heading, idx in heading_map.items():
        heading_words = set(heading.split())
        overlap = len(target_words & heading_words)
        if overlap > best_score:
            best_score = overlap
            best_idx = idx

    return best_idx if best_score >= 2 else None


def _build_reference_inventory(db_path: Path, project_id: int,
                                max_refs: int = 30) -> str:
    """Build a compact inventory of all references for the auditor."""
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row

    refs = conn.execute(
        """SELECT id, title, summary, source_type
           FROM references_ WHERE project_id = ?
           ORDER BY id LIMIT ?""",
        (project_id, max_refs)
    ).fetchall()
    conn.close()

    if not refs:
        return "No references found."

    lines = [f"Total references: {len(refs)}\n"]
    for r in refs:
        summary = (r["summary"] or "")[:200]
        lines.append(f"[ref_id={r['id']}] {r['title']}")
        if summary:
            lines.append(f"  Summary: {summary}")
        lines.append("")

    return "\n".join(lines)


def _build_concept_inventory(db_path: Path, project_id: int) -> str:
    """Build a compact inventory of concept graph nodes for the auditor."""
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row

    try:
        nodes = conn.execute(
            """SELECT concept, role, importance, description
               FROM concept_nodes WHERE project_id = ?
               ORDER BY
                 CASE role WHEN 'root' THEN 0 WHEN 'bridge' THEN 1
                           WHEN 'capstone' THEN 2 ELSE 3 END,
                 importance DESC""",
            (project_id,)
        ).fetchall()
    except sqlite3.OperationalError:
        conn.close()
        return "No concept graph available."

    conn.close()

    if not nodes:
        return "No concepts extracted."

    lines = [f"Total concepts: {len(nodes)}\n"]

    for role in ("root", "bridge", "capstone", "leaf"):
        role_nodes = [n for n in nodes if n["role"] == role]
        if not role_nodes:
            continue
        lines.append(f"{role.upper()} concepts ({len(role_nodes)}):")
        # Show all roots/bridges/capstones, only top 10 leaves
        show = role_nodes if role != "leaf" else role_nodes[:10]
        for n in show:
            desc = (n["description"] or "")[:100]
            lines.append(f"  [{n['importance']:.1f}] {n['concept']}: {desc}")
        if role == "leaf" and len(role_nodes) > 10:
            lines.append(f"  ... and {len(role_nodes) - 10} more")
        lines.append("")

    return "\n".join(lines)


def _summarize_outline(outline: dict) -> str:
    """Summarize an outline into compact text for the auditor."""
    lines = [f"Title: {outline.get('title', 'Untitled')}"]
    lines.append(f"Thesis: {outline.get('thesis', '')}")
    lines.append(f"Total sections: {len(outline.get('sections', []))}")
    lines.append(f"Total estimated words: {outline.get('total_estimated_words', 0)}")
    lines.append("")

    for i, section in enumerate(outline.get("sections", [])):
        heading = section.get("heading", f"Section {i+1}")
        level = section.get("level", 1)
        words = section.get("estimated_words", 0)
        indent = "  " if level > 1 else ""
        lines.append(f"{indent}{i+1}. {heading} (~{words} words)")
        for kp in section.get("key_points", []):
            if isinstance(kp, str):
                lines.append(f"{indent}   - {kp[:150]}")
        lines.append("")

    return "\n".join(lines)
