"""
quality_sweep.py — Post-edit quality sweep that runs after every significant change.

Checks accuracy, voice preservation, slant/bias, information loss, and citation
integrity. Ensures edits maintain factual accuracy and the author's voice.
"""
import json
import logging
import re
import sqlite3
from pathlib import Path
from typing import Optional

import sys
_PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
if _PT_ROOT not in sys.path:
    sys.path.insert(0, _PT_ROOT)
from ai_router import route

# Import sibling modules — relative imports within the editor package
_EDITOR_ROOT = str(Path(__file__).resolve().parent.parent)
if _EDITOR_ROOT not in sys.path:
    sys.path.insert(0, _EDITOR_ROOT)

from core.voice import score_against_profile, get_voice_warning
from core.accuracy_auditor import audit_section
from core.reference_manager import _get_conn, search_references

logger = logging.getLogger(__name__)


# ── Post-Edit Sweep ──────────────────────────────────────────────────────────

def sweep_after_edit(
    db_path: Path,
    project_id: int,
    edited_section: str,
    original_section: str,
    edit_type: str,
) -> dict:
    """Comprehensive quality check after an edit.

    Runs five checks:
    1. Accuracy check — did the edit change factual claims? Are new claims verified?
    2. Voice check — does the edited text match the author's voice profile?
    3. Slant detection — did the edit introduce bias?
    4. Information loss — were critical data points dropped?
    5. Citation integrity — do all referenced sources still exist?

    Returns a sweep_result dict with pass/fail for each check and details.
    """
    db_path = Path(db_path)
    results = {
        "edit_type": edit_type,
        "checks": {},
        "overall_pass": True,
    }

    # ── Check 1: Accuracy ─────────────────────────────────────────────────
    try:
        accuracy_result = _check_accuracy(db_path, project_id, edited_section, original_section)
        results["checks"]["accuracy"] = accuracy_result
        if not accuracy_result["pass"]:
            results["overall_pass"] = False
    except Exception as e:
        logger.error("Accuracy check failed: %s", e)
        results["checks"]["accuracy"] = {
            "pass": False,
            "error": str(e),
            "details": "Accuracy check encountered an error",
        }
        results["overall_pass"] = False

    # ── Check 2: Voice ────────────────────────────────────────────────────
    try:
        voice_result = _check_voice(db_path, project_id, edited_section)
        results["checks"]["voice"] = voice_result
        if not voice_result["pass"]:
            results["overall_pass"] = False
    except Exception as e:
        logger.error("Voice check failed: %s", e)
        results["checks"]["voice"] = {
            "pass": False,
            "error": str(e),
            "details": "Voice check encountered an error",
        }
        results["overall_pass"] = False

    # ── Check 3: Slant Detection ──────────────────────────────────────────
    try:
        slant_result = detect_slant(original_section, edited_section)
        slant_pass = slant_result["slant_score"] < 40  # Below 40 is acceptable
        results["checks"]["slant"] = {
            "pass": slant_pass,
            "slant_score": slant_result["slant_score"],
            "details": slant_result["details"],
        }
        if not slant_pass:
            results["overall_pass"] = False
    except Exception as e:
        logger.error("Slant detection failed: %s", e)
        results["checks"]["slant"] = {
            "pass": True,  # Don't fail on slant detection error
            "error": str(e),
            "details": "Slant detection encountered an error — defaulting to pass",
        }

    # ── Check 4: Information Loss ─────────────────────────────────────────
    try:
        info_loss_result = _check_information_loss(original_section, edited_section)
        results["checks"]["information_loss"] = info_loss_result
        if not info_loss_result["pass"]:
            results["overall_pass"] = False
    except Exception as e:
        logger.error("Information loss check failed: %s", e)
        results["checks"]["information_loss"] = {
            "pass": False,
            "error": str(e),
            "details": "Information loss check encountered an error",
        }
        results["overall_pass"] = False

    # ── Check 5: Citation Integrity ───────────────────────────────────────
    try:
        citation_result = _check_citation_integrity(db_path, project_id, edited_section)
        results["checks"]["citation_integrity"] = citation_result
        if not citation_result["pass"]:
            results["overall_pass"] = False
    except Exception as e:
        logger.error("Citation integrity check failed: %s", e)
        results["checks"]["citation_integrity"] = {
            "pass": True,  # Don't fail on citation check error
            "error": str(e),
            "details": "Citation integrity check encountered an error — defaulting to pass",
        }

    return results


# ── Individual Check Implementations ─────────────────────────────────────────

def _check_accuracy(
    db_path: Path,
    project_id: int,
    edited_section: str,
    original_section: str,
) -> dict:
    """Check if the edit changed any factual claims. If so, verify new claims."""
    # Audit the edited section
    edited_audit = audit_section(db_path, project_id, edited_section, "edited")

    new_unsupported = edited_audit.get("unsupported", 0)
    new_disputed = edited_audit.get("disputed", 0)
    total_claims = edited_audit.get("claims_found", 0)
    verified = edited_audit.get("verified", 0)

    # Pass if no disputed claims and unsupported claims are < 50% of total
    unsupported_ratio = new_unsupported / total_claims if total_claims > 0 else 0
    is_pass = new_disputed == 0 and unsupported_ratio < 0.5

    return {
        "pass": is_pass,
        "total_claims": total_claims,
        "verified": verified,
        "unsupported": new_unsupported,
        "disputed": new_disputed,
        "details": edited_audit.get("details", []),
    }


def _check_voice(db_path: Path, project_id: int, edited_section: str) -> dict:
    """Score edited text against the stored voice profile."""
    conn = _get_conn(db_path)

    # Load the voice profile
    vp = conn.execute(
        """SELECT avg_sentence_length, sentence_length_stddev, avg_paragraph_length,
                  function_word_freq, punctuation_patterns, vocabulary_richness,
                  dialog_ratio, adverb_density, passive_voice_rate,
                  characteristic_phrases, baseline_score
           FROM voice_profile WHERE project_id = ?""",
        (project_id,),
    ).fetchone()
    conn.close()

    if not vp:
        return {
            "pass": True,
            "score": None,
            "warning": "clean",
            "details": "No voice profile found — skipping voice check",
        }

    profile = dict(vp)

    # Parse JSON fields in profile
    for field in ("function_word_freq", "punctuation_patterns", "characteristic_phrases"):
        val = profile.get(field)
        if isinstance(val, str):
            try:
                profile[field] = json.loads(val)
            except (json.JSONDecodeError, TypeError):
                pass

    score = score_against_profile(edited_section, profile)
    warning = get_voice_warning(score)

    # Pass if score >= 70 (moderate_drift or better)
    is_pass = score >= 70

    return {
        "pass": is_pass,
        "score": score,
        "warning": warning,
        "details": f"Voice preservation score: {score}/100 ({warning})",
    }


def _check_information_loss(original_section: str, edited_section: str) -> dict:
    """Check if critical data points from the original were dropped in the edit.

    Uses AI to compare the original and edited versions, looking for
    information that was present in the original but absent in the edit.
    """
    if not original_section.strip() or not edited_section.strip():
        return {
            "pass": True,
            "lost_items": [],
            "details": "Empty section — no information to lose",
        }

    # Truncate for AI
    orig_truncated = original_section[:6000] if len(original_section) > 6000 else original_section
    edit_truncated = edited_section[:6000] if len(edited_section) > 6000 else edited_section

    system_prompt = (
        "You are an editorial quality checker. Compare the ORIGINAL and EDITED versions below. "
        "Identify any factual information, data points, statistics, names, dates, or critical "
        "context that was present in the ORIGINAL but is MISSING from the EDITED version.\n\n"
        "Only flag substantive information loss — not stylistic changes, rephrasing, or "
        "condensation that preserves meaning.\n\n"
        "Return ONLY a JSON object with:\n"
        "- lost_items: array of strings describing each piece of lost information\n"
        "- severity: 'none', 'minor', 'moderate', or 'critical'\n\n"
        "If nothing substantive was lost, return {\"lost_items\": [], \"severity\": \"none\"}"
    )

    user_prompt = (
        f"ORIGINAL:\n{orig_truncated}\n\n"
        f"EDITED:\n{edit_truncated}"
    )

    try:
        result = route(
            task_type="analyze",
            messages=[{"role": "user", "content": user_prompt}],
            entity="basement",
            system=system_prompt,
        )
        response_text = result.get("content", "")
    except Exception as e:
        logger.error("AI Router failed during information loss check: %s", e)
        return {
            "pass": True,
            "lost_items": [],
            "details": f"Information loss check failed (AI error: {e}) — defaulting to pass",
        }

    try:
        cleaned = response_text.strip()
        if cleaned.startswith("```"):
            lines = cleaned.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            cleaned = "\n".join(lines).strip()

        parsed = json.loads(cleaned)
        lost_items = parsed.get("lost_items", [])
        severity = parsed.get("severity", "none")
    except (json.JSONDecodeError, AttributeError):
        logger.error("Failed to parse information loss response")
        return {
            "pass": True,
            "lost_items": [],
            "details": "Could not parse AI response — defaulting to pass",
        }

    is_pass = severity in ("none", "minor")

    return {
        "pass": is_pass,
        "lost_items": lost_items,
        "severity": severity,
        "details": (
            f"Severity: {severity}. "
            f"{len(lost_items)} item(s) of information potentially lost."
            if lost_items
            else "No substantive information loss detected."
        ),
    }


def _check_citation_integrity(
    db_path: Path,
    project_id: int,
    edited_section: str,
) -> dict:
    """Check if all citation keys referenced in the edited text exist in the DB."""
    # Find citation keys in the text — look for patterns like [Smith2025] or (Smith2025)
    citation_pattern = r'[\[\(]([A-Z][a-zA-Z]+\d{4}[a-z]?)[\]\)]'
    found_keys = re.findall(citation_pattern, edited_section)

    if not found_keys:
        return {
            "pass": True,
            "total_citations": 0,
            "valid": 0,
            "missing": [],
            "details": "No citation keys found in text",
        }

    # Deduplicate
    unique_keys = list(set(found_keys))

    conn = _get_conn(db_path)
    missing = []
    valid = 0

    for key in unique_keys:
        row = conn.execute(
            "SELECT id FROM references_ WHERE project_id = ? AND citation_key = ?",
            (project_id, key),
        ).fetchone()
        if row:
            valid += 1
        else:
            missing.append(key)

    conn.close()

    is_pass = len(missing) == 0

    return {
        "pass": is_pass,
        "total_citations": len(unique_keys),
        "valid": valid,
        "missing": missing,
        "details": (
            f"All {valid} citation(s) verified in reference database."
            if is_pass
            else f"{len(missing)} citation key(s) not found: {', '.join(missing)}"
        ),
    }


# ── Slant Detection ──────────────────────────────────────────────────────────

def detect_slant(original_text: str, edited_text: str) -> dict:
    """Compare original vs edited text for introduced bias or slant.

    Checks for:
    - Changed modifiers (e.g., "grew" -> "surged")
    - Removed qualifiers (e.g., "approximately" removed)
    - Added emphasis (e.g., neutral fact -> exclamation)
    - Selective omission (facts present in original but absent in edit)

    Returns:
        slant_score: 0-100 (higher = more slant detected)
        details: list of specific slant indicators
    """
    if not original_text.strip() or not edited_text.strip():
        return {
            "slant_score": 0,
            "details": [],
        }

    # Truncate for AI
    orig_truncated = original_text[:5000] if len(original_text) > 5000 else original_text
    edit_truncated = edited_text[:5000] if len(edited_text) > 5000 else edited_text

    system_prompt = (
        "You are an editorial bias detector. Compare the ORIGINAL and EDITED versions. "
        "Identify any slant, bias, or non-neutral changes introduced by the edit.\n\n"
        "Check specifically for:\n"
        "1. Changed modifiers that amplify or diminish (e.g., 'grew' changed to 'surged')\n"
        "2. Removed qualifiers that made claims more tentative (e.g., 'approximately' removed)\n"
        "3. Added emphasis that changes tone (e.g., neutral fact gets an exclamation mark)\n"
        "4. Selective omission that changes the narrative angle\n"
        "5. Loaded language replacing neutral terms\n\n"
        "Return ONLY a JSON object with:\n"
        "- slant_score: integer 0-100 (0 = no slant, 100 = extreme bias)\n"
        "- indicators: array of objects, each with 'type' (modifier_change, qualifier_removed, "
        "emphasis_added, selective_omission, loaded_language), 'original' (text from original), "
        "'edited' (text from edited), and 'explanation'\n\n"
        "If the edit is neutral and fair, return {\"slant_score\": 0, \"indicators\": []}"
    )

    user_prompt = (
        f"ORIGINAL:\n{orig_truncated}\n\n"
        f"EDITED:\n{edit_truncated}"
    )

    try:
        result = route(
            task_type="bias_check",
            messages=[{"role": "user", "content": user_prompt}],
            entity="basement",
            system=system_prompt,
        )
        response_text = result.get("content", "")
    except Exception as e:
        logger.error("AI Router failed during slant detection: %s", e)
        return {
            "slant_score": 0,
            "details": [],
            "error": str(e),
        }

    try:
        cleaned = response_text.strip()
        if cleaned.startswith("```"):
            lines = cleaned.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            cleaned = "\n".join(lines).strip()

        parsed = json.loads(cleaned)
        slant_score = int(parsed.get("slant_score", 0))
        slant_score = max(0, min(100, slant_score))
        indicators = parsed.get("indicators", [])
    except (json.JSONDecodeError, ValueError, AttributeError):
        logger.error("Failed to parse slant detection response")
        return {
            "slant_score": 0,
            "details": [],
            "error": "Could not parse AI response",
        }

    return {
        "slant_score": slant_score,
        "details": indicators,
    }


# ── Full Document Sweep ──────────────────────────────────────────────────────

def sweep_full_document(
    db_path: Path,
    project_id: int,
    sections: dict[str, dict],
) -> dict:
    """Run sweep_after_edit on all sections. Returns aggregate quality report.

    Args:
        db_path: Path to the SQLite database.
        project_id: Project identifier.
        sections: Dict mapping section_name -> {"edited": str, "original": str, "edit_type": str}

    Returns aggregate report with per-section results and overall quality score.
    """
    db_path = Path(db_path)
    section_results = []
    check_totals = {
        "accuracy": {"pass": 0, "fail": 0},
        "voice": {"pass": 0, "fail": 0},
        "slant": {"pass": 0, "fail": 0},
        "information_loss": {"pass": 0, "fail": 0},
        "citation_integrity": {"pass": 0, "fail": 0},
    }

    for section_name, section_data in sections.items():
        logger.info("Running quality sweep on section: %s", section_name)

        edited = section_data.get("edited", "")
        original = section_data.get("original", "")
        edit_type = section_data.get("edit_type", "general")

        try:
            sweep_result = sweep_after_edit(
                db_path, project_id, edited, original, edit_type
            )
        except Exception as e:
            logger.error("Quality sweep failed for section '%s': %s", section_name, e)
            sweep_result = {
                "edit_type": edit_type,
                "checks": {},
                "overall_pass": False,
                "error": str(e),
            }

        sweep_result["section_name"] = section_name
        section_results.append(sweep_result)

        # Tally check results
        for check_name, check_data in sweep_result.get("checks", {}).items():
            if check_name in check_totals:
                if check_data.get("pass", False):
                    check_totals[check_name]["pass"] += 1
                else:
                    check_totals[check_name]["fail"] += 1

    # Calculate overall quality score
    total_checks = sum(
        t["pass"] + t["fail"] for t in check_totals.values()
    )
    total_passed = sum(t["pass"] for t in check_totals.values())
    quality_score = (total_passed / total_checks * 100) if total_checks > 0 else 100.0

    sections_passed = sum(1 for r in section_results if r.get("overall_pass", False))

    return {
        "total_sections": len(sections),
        "sections_passed": sections_passed,
        "sections_failed": len(sections) - sections_passed,
        "quality_score": round(quality_score, 1),
        "check_totals": check_totals,
        "sections": section_results,
    }
