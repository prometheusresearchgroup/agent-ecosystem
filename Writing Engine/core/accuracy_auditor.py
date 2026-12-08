"""
accuracy_auditor.py — Cross-reference accuracy checking system.

Audits factual claims in written sections against the reference database,
flags unsupported claims, and enforces intellectual honesty standards.
"""
import json
import logging
from pathlib import Path
from typing import Optional

import sys
_PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
if _PT_ROOT not in sys.path:
    sys.path.insert(0, _PT_ROOT)
from ai_router import route

from core.reference_manager import find_supporting_evidence

logger = logging.getLogger(__name__)


# ── Section Auditing ─────────────────────────────────────────────────────────

def audit_section(
    db_path: Path,
    project_id: int,
    section_text: str,
    section_name: str = "",
) -> dict:
    """Check every factual claim in section_text against the reference database.

    Uses AI to extract claims from the section, then cross-references each
    claim against the reference_claims table.

    Returns a structured audit report.
    """
    db_path = Path(db_path)

    if not section_text or not section_text.strip():
        return {
            "section": section_name,
            "claims_found": 0,
            "verified": 0,
            "unverified": 0,
            "disputed": 0,
            "unsupported": 0,
            "details": [],
        }

    # Step 1: Extract factual claims from the section text using AI
    claims = _extract_claims_from_text(section_text)

    if not claims:
        return {
            "section": section_name,
            "claims_found": 0,
            "verified": 0,
            "unverified": 0,
            "disputed": 0,
            "unsupported": 0,
            "details": [],
        }

    # Step 2: Check each claim against the reference database
    details = []
    verified_count = 0
    unverified_count = 0
    disputed_count = 0
    unsupported_count = 0

    for claim in claims:
        claim_text = claim.get("claim", "")
        if not claim_text:
            continue

        # Search for supporting evidence
        evidence = find_supporting_evidence(
            db_path, project_id, claim_text, min_confidence=0.3
        )

        if not evidence:
            status = "unsupported"
            unsupported_count += 1
            supporting_refs = []
            confidence = 0.0
            note = "No matching references found in the database"
        else:
            # Evaluate the quality of matches
            strong_matches = [e for e in evidence if e["keyword_match_ratio"] >= 0.5]
            weak_matches = [e for e in evidence if 0.2 <= e["keyword_match_ratio"] < 0.5]

            supporting_refs = list({
                e["citation_key"] for e in (strong_matches or weak_matches)[:5]
            })

            # Check for disputes (any verified=False claims in matching refs)
            has_dispute = any(
                e.get("verified") == 0
                for e in evidence
                if e["keyword_match_ratio"] >= 0.3
            )

            if has_dispute:
                status = "disputed"
                disputed_count += 1
                confidence = max(e["confidence"] for e in evidence)
                note = "Conflicting evidence found across references"
            elif strong_matches:
                # Check how many independent sources confirm
                unique_refs = {e["ref_id"] for e in strong_matches}
                if len(unique_refs) >= 2:
                    status = "verified"
                    verified_count += 1
                    confidence = max(e["confidence"] for e in strong_matches)
                    note = f"Confirmed by {len(unique_refs)} independent source(s)"
                else:
                    status = "verified"
                    verified_count += 1
                    confidence = max(e["confidence"] for e in strong_matches)
                    note = "Supported by reference evidence"
            elif weak_matches:
                status = "unverified"
                unverified_count += 1
                confidence = max(e["confidence"] for e in weak_matches)
                note = "Weak keyword matches only — manual verification recommended"
            else:
                status = "unsupported"
                unsupported_count += 1
                supporting_refs = []
                confidence = 0.0
                note = "References found but no meaningful overlap with claim"

        details.append({
            "claim": claim_text,
            "status": status,
            "supporting_refs": supporting_refs,
            "confidence": round(confidence, 2),
            "note": note,
        })

    return {
        "section": section_name,
        "claims_found": len(details),
        "verified": verified_count,
        "unverified": unverified_count,
        "disputed": disputed_count,
        "unsupported": unsupported_count,
        "details": details,
    }


def _extract_claims_from_text(text: str) -> list[dict]:
    """Use AI Router to extract factual claims from a piece of text.

    Returns a list of dicts with 'claim' key.
    """
    # Truncate for AI if very long
    ai_text = text[:8000] if len(text) > 8000 else text

    system_prompt = (
        "You are a fact-checking analyst. Extract every factual claim, statistic, "
        "data point, and verifiable assertion from the following text. "
        "Include claims about quantities, dates, names, events, percentages, "
        "rankings, and causal relationships.\n\n"
        "Return ONLY a JSON array of objects, each with a 'claim' field containing "
        "the specific claim text. No markdown, no explanation, just the JSON array.\n\n"
        "Example: [{\"claim\": \"GDP grew 2.1% in Q4\"}, {\"claim\": \"The program launched in 2019\"}]"
    )

    try:
        result = route(
            task_type="analyze",
            messages=[{"role": "user", "content": ai_text}],
            entity="basement",
            system=system_prompt,
            max_tokens=4096,
        )
        response_text = result.get("content", "")
    except Exception as e:
        logger.error("AI Router failed during claim extraction: %s", e)
        return []

    try:
        cleaned = response_text.strip()
        if cleaned.startswith("```"):
            lines = cleaned.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            cleaned = "\n".join(lines).strip()

        claims = json.loads(cleaned)
        if not isinstance(claims, list):
            claims = [claims]
        return [c for c in claims if isinstance(c, dict) and "claim" in c]
    except json.JSONDecodeError:
        logger.error("Failed to parse claim extraction response")
        return []


# ── Full Document Sweep ──────────────────────────────────────────────────────

def full_accuracy_sweep(
    db_path: Path,
    project_id: int,
    document_sections: dict[str, str],
) -> dict:
    """Run audit_section on every section in the document.

    Args:
        db_path: Path to the SQLite database.
        project_id: Project identifier.
        document_sections: Dict mapping section_name -> section_text.

    Returns aggregate report with per-section and overall totals.
    """
    section_reports = []
    total_claims = 0
    total_verified = 0
    total_unverified = 0
    total_disputed = 0
    total_unsupported = 0

    for section_name, section_text in document_sections.items():
        logger.info("Auditing section: %s", section_name)

        try:
            report = audit_section(db_path, project_id, section_text, section_name)
        except Exception as e:
            logger.error("Failed to audit section '%s': %s", section_name, e)
            report = {
                "section": section_name,
                "claims_found": 0,
                "verified": 0,
                "unverified": 0,
                "disputed": 0,
                "unsupported": 0,
                "details": [],
                "error": str(e),
            }

        section_reports.append(report)
        total_claims += report["claims_found"]
        total_verified += report["verified"]
        total_unverified += report["unverified"]
        total_disputed += report["disputed"]
        total_unsupported += report["unsupported"]

    accuracy_rate = (total_verified / total_claims * 100) if total_claims > 0 else 0.0

    return {
        "total_sections": len(document_sections),
        "total_claims": total_claims,
        "total_verified": total_verified,
        "total_unverified": total_unverified,
        "total_disputed": total_disputed,
        "total_unsupported": total_unsupported,
        "accuracy_rate": round(accuracy_rate, 1),
        "sections": section_reports,
    }


# ── Intellectual Honesty Flagging ────────────────────────────────────────────

def flag_intellectual_honesty(claim_details: list[dict]) -> list[dict]:
    """Annotate each claim with an intellectual honesty level.

    Levels:
        - well-documented: verified by 3+ independent references
        - supported: verified by 1-2 references
        - assumed: no refs but claim is common knowledge
        - NEEDS_CITATION: no refs and not obviously common knowledge
        - DISPUTED: references conflict on this claim

    Returns the annotated list with honesty_level added to each claim.
    """
    # Common knowledge indicators (simplified heuristic)
    common_knowledge_indicators = [
        "earth", "sun", "water", "human", "century", "world war",
        "united states", "billion people", "million people",
        "internet", "computer", "electricity",
    ]

    annotated = []
    for detail in claim_details:
        detail = dict(detail)  # Make a copy
        status = detail.get("status", "unsupported")
        supporting_refs = detail.get("supporting_refs", [])
        claim_lower = detail.get("claim", "").lower()

        if status == "disputed":
            detail["honesty_level"] = "DISPUTED -- requires disclosure"
        elif status == "verified":
            if len(supporting_refs) >= 3:
                detail["honesty_level"] = "well-documented"
            else:
                detail["honesty_level"] = "supported"
        elif status == "unverified":
            # Check if it might be common knowledge
            is_common = any(
                indicator in claim_lower
                for indicator in common_knowledge_indicators
            )
            if is_common:
                detail["honesty_level"] = "assumed"
            else:
                detail["honesty_level"] = "NEEDS_CITATION"
        elif status == "unsupported":
            # Check if it might be common knowledge
            is_common = any(
                indicator in claim_lower
                for indicator in common_knowledge_indicators
            )
            if is_common:
                detail["honesty_level"] = "assumed"
            else:
                detail["honesty_level"] = "NEEDS_CITATION"
        else:
            detail["honesty_level"] = "NEEDS_CITATION"

        annotated.append(detail)

    return annotated


# ── Report Generation ────────────────────────────────────────────────────────

def generate_accuracy_report(audit_results: dict) -> str:
    """Format audit results into a readable markdown report.

    Accepts either a single section audit dict or a full_accuracy_sweep dict.
    """
    lines = ["# Accuracy Audit Report", ""]

    # Determine if this is a full sweep or a single section
    if "sections" in audit_results:
        # Full sweep report
        lines.append(f"**Total Sections Audited:** {audit_results['total_sections']}")
        lines.append(f"**Total Claims Found:** {audit_results['total_claims']}")
        lines.append(f"**Accuracy Rate:** {audit_results['accuracy_rate']}%")
        lines.append("")
        lines.append("| Metric | Count |")
        lines.append("|--------|-------|")
        lines.append(f"| Verified | {audit_results['total_verified']} |")
        lines.append(f"| Unverified | {audit_results['total_unverified']} |")
        lines.append(f"| Disputed | {audit_results['total_disputed']} |")
        lines.append(f"| Unsupported | {audit_results['total_unsupported']} |")
        lines.append("")

        for section in audit_results.get("sections", []):
            lines.append(f"## Section: {section.get('section', 'Unnamed')}")
            lines.append("")
            _format_section_details(section, lines)
            lines.append("")
    else:
        # Single section report
        section_name = audit_results.get("section", "Unnamed")
        lines.append(f"## Section: {section_name}")
        lines.append("")
        lines.append(f"**Claims Found:** {audit_results.get('claims_found', 0)}")
        lines.append("")
        _format_section_details(audit_results, lines)

    return "\n".join(lines)


def _format_section_details(section: dict, lines: list):
    """Format the details of a single section's audit into the lines list."""
    claims_found = section.get("claims_found", 0)
    if claims_found == 0:
        lines.append("No factual claims detected in this section.")
        return

    lines.append(f"Claims: {claims_found} total | "
                 f"{section.get('verified', 0)} verified | "
                 f"{section.get('unverified', 0)} unverified | "
                 f"{section.get('disputed', 0)} disputed | "
                 f"{section.get('unsupported', 0)} unsupported")
    lines.append("")

    # Group by status for readability
    details = section.get("details", [])
    if not details:
        return

    # Show disputed first (highest priority)
    disputed = [d for d in details if d["status"] == "disputed"]
    unsupported = [d for d in details if d["status"] == "unsupported"]
    unverified = [d for d in details if d["status"] == "unverified"]
    verified = [d for d in details if d["status"] == "verified"]

    if disputed:
        lines.append("### DISPUTED Claims (require disclosure)")
        for d in disputed:
            lines.append(f"- **{d['claim']}**")
            lines.append(f"  - Refs: {', '.join(d.get('supporting_refs', []))}")
            lines.append(f"  - Note: {d.get('note', '')}")
        lines.append("")

    if unsupported:
        lines.append("### UNSUPPORTED Claims (need citation)")
        for d in unsupported:
            lines.append(f"- {d['claim']}")
            lines.append(f"  - Note: {d.get('note', '')}")
        lines.append("")

    if unverified:
        lines.append("### Unverified Claims (manual check recommended)")
        for d in unverified:
            refs_str = ", ".join(d.get("supporting_refs", [])) or "none"
            lines.append(f"- {d['claim']}")
            lines.append(f"  - Refs: {refs_str} | Confidence: {d.get('confidence', 0):.2f}")
        lines.append("")

    if verified:
        lines.append("### Verified Claims")
        for d in verified:
            refs_str = ", ".join(d.get("supporting_refs", []))
            honesty = d.get("honesty_level", "")
            honesty_tag = f" [{honesty}]" if honesty else ""
            lines.append(f"- {d['claim']}{honesty_tag}")
            lines.append(f"  - Refs: {refs_str} | Confidence: {d.get('confidence', 0):.2f}")
        lines.append("")
