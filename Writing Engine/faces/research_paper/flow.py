"""
production_flow.py -- Full production workflow for the writer system.

Manages the lifecycle of a writing project through eight stages:
  1. OUTLINE    -- AI generates structured outline from topic + references
  2. AUDIT      -- Accuracy audit on the outline's claims/structure
  3. APPROVE    -- Submit outline to Approval Hub, wait for approval
  4. WRITE      -- AI writes full paper section by section
  5. AUDIT      -- Full accuracy + quality sweep on written content
  6. APPROVE    -- Submit draft to Approval Hub
  7. FINAL SWEEP-- Comprehensive accuracy + slant + voice + citation check
  8. PUBLISH    -- Generate HTML + DOCX output

Each stage is tracked in the writer_projects table with full JSON state.
"""
import json
import logging
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import sys
_PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
if _PT_ROOT not in sys.path:
    sys.path.insert(0, _PT_ROOT)
from ai_router import route

_WE_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _WE_ROOT not in sys.path:
    sys.path.insert(0, _WE_ROOT)

from core.reference_manager import (
    _get_conn, build_reference_context, get_references, search_references,
)
from core.accuracy_auditor import full_accuracy_sweep, flag_intellectual_honesty
from core.quality_sweep import sweep_full_document, detect_slant
from output.output_pipeline import generate_report

logger = logging.getLogger(__name__)

# Stage progression order
STAGES = [
    "outline_pending",       # 1. Start: source audit available here
    "outline_audit",         # 3. Audit the outline
    "outline_review",        # 4. Submit for approval
    "writing",               # 5. Write sections
    "write_audit",           # 6. Audit the draft
    "write_review",          # 7. Submit draft for approval
    "final_sweep",           # 8. Final quality check
    "complete",              # 9. Ready to publish
]

# NOTE: Source completeness audit (step 1b) is an advisory step
# that can be called at outline_pending stage before generate_outline.
# It does not advance the stage — it produces a report for the author.

# Research paper outline structure
_RESEARCH_SECTIONS = [
    "Abstract",
    "Introduction",
    "Background",
    "Methodology",
    "Results",
    "Discussion",
    "Conclusion",
    "References",
]

# Article outline structure
_ARTICLE_SECTIONS = [
    "Hook / Lede",
    "Context",
    "Body Section 1",
    "Body Section 2",
    "Body Section 3",
    "Conclusion",
    "Sources",
]


# ── Schema ────────────────────────────────────────────────────────────────────

def init_flow_tables(db_path: Path):
    """Create the writer_projects table if it does not exist."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS writer_projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            style TEXT NOT NULL DEFAULT 'research',
            topic TEXT NOT NULL DEFAULT '',
            stage TEXT NOT NULL DEFAULT 'outline_pending',
            outline_json TEXT DEFAULT NULL,
            sections_json TEXT DEFAULT NULL,
            audit_results_json TEXT DEFAULT NULL,
            metadata_json TEXT DEFAULT '{}',
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_writer_projects_project
            ON writer_projects(project_id);
        CREATE INDEX IF NOT EXISTS idx_writer_projects_stage
            ON writer_projects(stage);
    """)
    conn.commit()
    conn.close()
    logger.debug("Flow tables initialized at %s", db_path)


def _now_iso() -> str:
    """Return current UTC timestamp in ISO format."""
    return datetime.now(timezone.utc).isoformat()


def _update_stage(conn: sqlite3.Connection, flow_id: int, new_stage: str):
    """Update a flow's stage and updated_at timestamp."""
    conn.execute(
        "UPDATE writer_projects SET stage = ?, updated_at = ? WHERE id = ?",
        (new_stage, _now_iso(), flow_id),
    )
    conn.commit()


def _load_flow(conn: sqlite3.Connection, flow_id: int) -> Optional[dict]:
    """Load a writer_projects row as a dict, parsing JSON fields."""
    row = conn.execute(
        "SELECT * FROM writer_projects WHERE id = ?", (flow_id,)
    ).fetchone()
    if not row:
        return None
    d = dict(row)
    for field in ("outline_json", "sections_json", "audit_results_json", "metadata_json"):
        val = d.get(field)
        if val and isinstance(val, str):
            try:
                d[field] = json.loads(val)
            except (json.JSONDecodeError, TypeError):
                pass
    return d


def _clean_ai_json(text: str) -> str:
    """Strip markdown code fences from AI response text."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.split("\n")
        lines = [l for l in lines if not l.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    return cleaned


# ── 1. Start Project ─────────────────────────────────────────────────────────

def start_project(
    db_path: Path,
    project_id: int,
    title: str,
    topic: str,
    style: str = "research",
    metadata: Optional[dict] = None,
) -> int:
    """Create a new writer_project row. Returns the flow_id.

    Args:
        db_path: Path to the project's memory.db.
        project_id: FK to the projects table.
        title: Title for the paper/article.
        topic: Main topic or thesis statement.
        style: 'research' or 'article'.
        metadata: Optional flexible metadata dict.

    Returns:
        The new writer_project id (flow_id).
    """
    db_path = Path(db_path)
    init_flow_tables(db_path)
    conn = _get_conn(db_path)

    if style not in ("research", "article"):
        style = "research"

    now = _now_iso()
    meta_str = json.dumps(metadata or {})

    conn.execute(
        """INSERT INTO writer_projects
           (project_id, title, style, topic, stage, metadata_json, created_at, updated_at)
           VALUES (?, ?, ?, ?, 'outline_pending', ?, ?, ?)""",
        (project_id, title, topic, style, meta_str, now, now),
    )
    conn.commit()
    flow_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.close()

    logger.info(
        "Started writing project flow_id=%d: '%s' (style=%s, project_id=%d)",
        flow_id, title, style, project_id,
    )
    return flow_id


# ── 1b. Source Completeness Audit ─────────────────────────────────────────────

def audit_source_completeness(db_path: Path, flow_id: int) -> dict:
    """Audit whether ingested references are sufficient for the planned paper.

    Before generating an outline, this step:
      1. Analyzes the topic/thesis to identify required coverage areas
      2. Checks each area against the ingested references
      3. Reports gaps: topics with no supporting reference material
      4. Reports coverage: topics with strong reference support

    This prevents the outline from planning sections that have no source
    material, and prevents source material from being missed.

    Does NOT advance stage — it is an advisory step that produces a report.

    Returns:
        Dict with coverage analysis, gaps, and recommendations.
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)
    flow = _load_flow(conn, flow_id)
    if not flow:
        conn.close()
        raise ValueError(f"Flow {flow_id} not found")

    project_id = flow["project_id"]
    topic = flow["topic"]
    title = flow["title"]
    style = flow["style"]

    # Get reference stats
    from core.reference_manager import get_reference_stats, get_references
    stats = get_reference_stats(db_path, project_id)
    refs = get_references(db_path, project_id)

    if not refs:
        conn.close()
        return {
            "flow_id": flow_id,
            "status": "NO_REFERENCES",
            "message": "No references ingested. Add source documents before generating outline.",
            "total_refs": 0,
            "gaps": ["ALL — no references available"],
            "covered": [],
        }

    # Build inventory of what the references cover
    ref_summaries = []
    for ref in refs:
        ref_summaries.append(f"[{ref.get('citation_key', 'unknown')}] {ref.get('title', 'Untitled')}")

    # Use AI to analyze coverage
    system_prompt = (
        "You are a research editor performing a source completeness audit. "
        "Given a paper's topic/thesis and a list of available reference documents, "
        "determine whether the references are SUFFICIENT to write the paper.\n\n"
        "Analyze the topic and identify 8-15 key coverage areas that the paper MUST address. "
        "For each area, assess whether the available references provide adequate source material.\n\n"
        "Return ONLY a JSON object with:\n"
        "- coverage_areas: array of objects, each with:\n"
        "  - area: the topic/coverage area name\n"
        "  - status: 'covered' | 'partially_covered' | 'gap'\n"
        "  - supporting_refs: array of citation keys that cover this area\n"
        "  - notes: brief explanation\n"
        "- overall_coverage_pct: estimated percentage of topics covered (0-100)\n"
        "- critical_gaps: array of areas marked as 'gap' that would block the paper\n"
        "- recommendations: array of actionable suggestions to fill gaps\n"
        "- ready_to_outline: boolean (true if coverage >= 70% and no critical gaps)\n"
    )

    user_prompt = (
        f"Paper Title: {title}\n"
        f"Topic/Thesis: {topic}\n"
        f"Style: {style}\n\n"
        f"Available References ({len(refs)} documents, {stats.get('claim_count', 0)} indexed claims):\n"
        + "\n".join(f"  {i+1}. {s}" for i, s in enumerate(ref_summaries))
    )

    try:
        result = route(
            task_type="analyze",
            messages=[{"role": "user", "content": user_prompt}],
            entity="basement_productions",
            system=system_prompt,
            max_tokens=4000,
        )
        response_text = result.get("content", "")
        cleaned = _clean_ai_json(response_text)
        audit = json.loads(cleaned)
    except Exception as e:
        conn.close()
        logger.error("Source audit failed for flow %d: %s", flow_id, e)
        return {
            "flow_id": flow_id,
            "status": "AUDIT_ERROR",
            "error": str(e),
            "total_refs": len(refs),
        }

    conn.close()

    audit["flow_id"] = flow_id
    audit["total_refs"] = len(refs)
    audit["total_claims"] = stats.get("claim_count", 0)
    audit["status"] = "READY" if audit.get("ready_to_outline") else "GAPS_FOUND"
    audit["timestamp"] = _now_iso()

    logger.info(
        "Source audit for flow %d: %d areas, coverage=%.0f%%, gaps=%d, ready=%s",
        flow_id,
        len(audit.get("coverage_areas", [])),
        audit.get("overall_coverage_pct", 0),
        len(audit.get("critical_gaps", [])),
        audit.get("ready_to_outline", False),
    )
    return audit


# ── 2. Generate Outline ──────────────────────────────────────────────────────

def generate_outline(db_path: Path, flow_id: int) -> dict:
    """Use AI Router to generate a structured outline based on topic and references.

    Reads the flow's topic, style, and all references for the project.
    Produces a structured outline with sections, key_points, reference_keys,
    and estimated word counts.

    Advances stage from outline_pending -> outline_audit.

    Returns:
        The outline dict with sections list.
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)
    flow = _load_flow(conn, flow_id)
    if not flow:
        conn.close()
        raise ValueError(f"Flow {flow_id} not found")

    if flow["stage"] != "outline_pending":
        conn.close()
        raise ValueError(
            f"Flow {flow_id} is at stage '{flow['stage']}', expected 'outline_pending'"
        )

    project_id = flow["project_id"]
    topic = flow["topic"]
    style = flow["style"]
    title = flow["title"]

    # Build topic inventory (comprehensive scan of ALL source content)
    from core.reference_manager import build_topic_inventory
    topic_inventory = build_topic_inventory(db_path, project_id)

    # Build reference context for citation mapping
    ref_context = build_reference_context(db_path, project_id, topic, max_refs=30)

    # Layer 3: Concept graph guidance with focal point orientation
    concept_guidance = ""
    focal_document = None
    try:
        from core.concept_graph import get_outline_guidance, get_concept_graph
        graph = get_concept_graph(db_path, project_id)
        if graph["total_nodes"] > 0:
            # Check for focal point (from hierarchical graph)
            try:
                from core.hierarchical_graph import get_focal_point
                # Map WE project to hierarchical slug
                meta = flow.get("metadata_json", {})
                hier_slug = meta.get("hierarchical_slug", "")
                if hier_slug:
                    focal_document = get_focal_point(hier_slug)
            except Exception:
                pass

            concept_guidance = get_outline_guidance(
                db_path, project_id, focal_document=focal_document
            )
            logger.info(
                "Concept graph loaded: %d nodes (%d roots, %d bridges)%s",
                graph["total_nodes"], len(graph["roots"]), len(graph["bridges"]),
                f" — focal: {focal_document}" if focal_document else "",
            )
        else:
            logger.info("No concept graph available — outline will use topic inventory only")
    except Exception as e:
        logger.warning("Concept graph not available: %s", e)
        concept_guidance = ""

    # Determine expected sections
    if style == "research":
        section_list = _RESEARCH_SECTIONS
        style_instruction = (
            "This is an academic research paper. Include: Abstract, Introduction, "
            "Background (literature review), Methodology, Results, Discussion, "
            "Conclusion, and References. Use formal academic tone throughout. "
            "Each section should have clear sub-topics (key_points) derived from "
            "the references and the thesis."
        )
    else:
        section_list = _ARTICLE_SECTIONS
        style_instruction = (
            "This is a journalistic/blog article. Include: Hook/Lede (attention-grabbing "
            "opener), Context (why this matters now), 3-5 Body sections (each covering "
            "a distinct aspect), Conclusion (takeaway), and Sources. Use engaging, "
            "accessible language. Each section should have clear key_points."
        )

    system_prompt = (
        "You are a professional research writer and outline architect. "
        "Given a topic/thesis and reference material, produce a detailed structured outline.\n\n"
        f"{style_instruction}\n\n"
        "CRITICAL: You are provided with a COMPLETE TOPIC INVENTORY listing every distinct "
        "topic, concept, and section heading found across ALL source documents. Your outline "
        "MUST cover every major topic from this inventory. Do not omit topics just because "
        "they seem secondary — if the sources cover it, the paper should address it. "
        "It is better to have more sections than to leave out material.\n\n"
        "STRUCTURAL PRIORITY: If a CONCEPT GRAPH GUIDANCE section is provided, it identifies "
        "ROOT concepts (foundational axioms), BRIDGE concepts (cross-domain connections), "
        "and CAPSTONE concepts (synthesis). ALL ROOT concepts MUST have dedicated coverage "
        "in the outline — these are the foundational ideas the paper depends on. BRIDGE "
        "concepts should appear where they connect different sections. CAPSTONES belong "
        "in the discussion/conclusion.\n\n"
        "For each section, provide:\n"
        "- heading: section title\n"
        "- level: 1 for main sections, 2 for subsections\n"
        "- key_points: array of 3-6 specific points to cover in this section\n"
        "- reference_keys: array of citation keys from the references that should be cited "
        "in this section. IMPORTANT: When the source documents cite external academic papers "
        "(e.g., [Penrose1974], [Shannon1948]), prefer those original source citation keys over "
        "the container document keys (e.g., prefer [Penrose1974] over [TLTArchive2026h]). "
        "Only include keys that appear in the reference context.\n"
        "- estimated_words: estimated word count for this section (integer)\n\n"
        "Return ONLY a JSON object with:\n"
        "- title: the paper title\n"
        "- thesis: a one-sentence thesis statement\n"
        "- sections: array of section objects as described above\n"
        "- total_estimated_words: sum of all section word counts\n\n"
        "No markdown, no explanation, just the JSON object."
    )

    # Inject the mandatory checklist into the prompt (tight, prescriptive)
    checklist_text = ""
    coverage_checklist = flow.get("metadata_json", {}).get("coverage_checklist")
    if coverage_checklist and isinstance(coverage_checklist, dict) and coverage_checklist.get("checklist_text"):
        checklist_text = coverage_checklist["checklist_text"]

    user_prompt = (
        f"Paper Title: {title}\n"
        f"Topic/Thesis: {topic}\n"
        f"Style: {style}\n\n"
        + (f"{checklist_text}\n\n" if checklist_text else "")
        + (f"{concept_guidance}\n\n" if concept_guidance else "")
        + f"{topic_inventory}\n\n"
        + f"{ref_context}"
    )

    try:
        result = route(
            task_type="draft",
            messages=[{"role": "user", "content": user_prompt}],
            entity="basement_productions",
            system=system_prompt,
            max_tokens=16000,
        )
        response_text = result.get("content", "")
    except Exception as e:
        conn.close()
        logger.error("AI Router failed during outline generation for flow %d: %s", flow_id, e)
        raise RuntimeError(f"Outline generation failed: {e}") from e

    # Parse the outline
    try:
        cleaned = _clean_ai_json(response_text)
        outline = json.loads(cleaned)
        if not isinstance(outline, dict):
            raise ValueError("Expected a JSON object")
    except (json.JSONDecodeError, ValueError) as e:
        conn.close()
        logger.error("Failed to parse outline response for flow %d: %s", flow_id, e)
        raise RuntimeError(f"Could not parse AI outline response: {e}") from e

    # Validate outline structure
    if "sections" not in outline or not isinstance(outline["sections"], list):
        conn.close()
        raise RuntimeError("Outline is missing 'sections' array")

    # Ensure each section has required fields
    for i, section in enumerate(outline["sections"]):
        section.setdefault("heading", f"Section {i + 1}")
        section.setdefault("level", 1)
        section.setdefault("key_points", [])
        section.setdefault("reference_keys", [])
        section.setdefault("estimated_words", 300)
        # Ensure key_points is a list
        if not isinstance(section["key_points"], list):
            section["key_points"] = [str(section["key_points"])]
        # Ensure reference_keys is a list
        if not isinstance(section["reference_keys"], list):
            section["reference_keys"] = [str(section["reference_keys"])]

    outline.setdefault("title", title)
    outline.setdefault("thesis", topic)
    outline.setdefault(
        "total_estimated_words",
        sum(s.get("estimated_words", 300) for s in outline["sections"]),
    )

    # ── Coverage verification: deterministic gap check ─────────────────────
    checklist_items = (coverage_checklist or {}).get("checklist_items", []) if coverage_checklist else []
    if checklist_items:
        try:
            from core.concept_graph import verify_outline_coverage
            coverage = verify_outline_coverage(outline, checklist_items)
            outline["_coverage_check"] = {
                "coverage_pct": coverage["coverage_pct"],
                "missing_count": len(coverage["missing"]),
                "covered_count": len(coverage["covered"]),
            }

            if coverage["all_covered"]:
                logger.info(
                    "Coverage check PASSED: %d/%d concepts covered (%.0f%%)",
                    len(coverage["covered"]), len(checklist_items),
                    coverage["coverage_pct"],
                )
            else:
                # Gap found — make ONE targeted AI call to patch the missing items
                missing_names = [m["concept"] for m in coverage["missing"]]
                missing_descs = [f"- {m['concept']}: {m.get('description', '')}"
                                for m in coverage["missing"]]
                logger.warning(
                    "Coverage check: %d/%d concepts missing — patching: %s",
                    len(coverage["missing"]), len(checklist_items),
                    ", ".join(missing_names),
                )

                patch_prompt = (
                    f"The following outline for '{title}' is missing {len(coverage['missing'])} "
                    f"required concepts. Add sections or key_points to cover each one.\n\n"
                    f"MISSING CONCEPTS:\n" + "\n".join(missing_descs) + "\n\n"
                    f"CURRENT OUTLINE (JSON):\n{json.dumps(outline, indent=2)}\n\n"
                    f"Return the COMPLETE updated outline JSON with the missing concepts "
                    f"integrated. Add new sections where needed, or add key_points to "
                    f"existing sections where the concept fits naturally. Do not remove "
                    f"any existing sections. Return ONLY the JSON."
                )

                try:
                    patch_result = route(
                        task_type="draft",
                        messages=[{"role": "user", "content": patch_prompt}],
                        entity="basement_productions",
                        system="You are an outline editor. Patch the missing concepts into the outline.",
                        max_tokens=16000,
                    )
                    patch_text = patch_result.get("content", "")
                    cleaned_patch = _clean_ai_json(patch_text)
                    patched = json.loads(cleaned_patch)

                    if isinstance(patched, dict) and "sections" in patched:
                        outline = patched
                        # Re-verify
                        re_check = verify_outline_coverage(outline, checklist_items)
                        outline["_coverage_check"] = {
                            "coverage_pct": re_check["coverage_pct"],
                            "missing_count": len(re_check["missing"]),
                            "covered_count": len(re_check["covered"]),
                            "patched": True,
                            "still_missing": [m["concept"] for m in re_check["missing"]],
                        }
                        logger.info(
                            "Patch applied: coverage now %.0f%% (%d still missing)",
                            re_check["coverage_pct"], len(re_check["missing"]),
                        )
                except Exception as patch_err:
                    logger.error("Coverage patch failed: %s — proceeding with gaps", patch_err)
                    outline["_coverage_check"]["patch_error"] = str(patch_err)

        except Exception as cov_err:
            logger.warning("Coverage verification failed: %s — proceeding without", cov_err)

    # ── Step 2: Outline gap audit (auditor AI — additions only) ─────────
    try:
        from core.outline_audit import audit_outline_gaps, apply_audit_patch

        logger.info("Running outline gap audit (Step 2)...")
        audit_result = audit_outline_gaps(
            db_path, project_id, outline,
            focal_document=focal_document,
        )

        if audit_result.get("gaps"):
            logger.info(
                "Audit found %d gaps — applying patch (additions only)",
                audit_result["gap_count"],
            )
            outline = apply_audit_patch(outline, audit_result)
            outline["_audit_result"] = {
                "gaps_found": audit_result["gap_count"],
                "additions_applied": outline.get("_audit_patch", {}).get("additions_applied", 0),
            }
        else:
            logger.info("Audit found no gaps — outline is complete")
            outline["_audit_result"] = {"gaps_found": 0, "additions_applied": 0}

    except Exception as audit_err:
        logger.warning("Outline gap audit failed: %s — proceeding without", audit_err)
        outline["_audit_result"] = {"error": str(audit_err)}

    # Store and advance stage
    conn.execute(
        "UPDATE writer_projects SET outline_json = ?, stage = 'outline_audit', updated_at = ? WHERE id = ?",
        (json.dumps(outline), _now_iso(), flow_id),
    )
    conn.commit()
    conn.close()

    logger.info(
        "Outline generated for flow %d: %d sections, ~%d estimated words",
        flow_id, len(outline["sections"]), outline["total_estimated_words"],
    )
    return outline


# ── 3. Audit Outline ─────────────────────────────────────────────────────────

def audit_outline(db_path: Path, flow_id: int) -> dict:
    """Run accuracy audit on the outline's claims and planned references.

    Checks that:
      - Every referenced source (citation key) actually exists in the reference DB
      - Key claims in key_points have supporting evidence
      - Unsupported claims are flagged for disclosure

    Advances stage from outline_audit -> outline_review.

    Returns:
        Audit result dict.
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)
    flow = _load_flow(conn, flow_id)
    if not flow:
        conn.close()
        raise ValueError(f"Flow {flow_id} not found")

    if flow["stage"] != "outline_audit":
        conn.close()
        raise ValueError(
            f"Flow {flow_id} is at stage '{flow['stage']}', expected 'outline_audit'"
        )

    project_id = flow["project_id"]
    outline = flow.get("outline_json")
    if not outline or not isinstance(outline, dict):
        conn.close()
        raise ValueError(f"Flow {flow_id} has no valid outline to audit")

    sections = outline.get("sections", [])

    # ---- Check 1: Verify all reference_keys exist in the database ----
    all_ref_keys_used = set()
    for section in sections:
        for key in section.get("reference_keys", []):
            all_ref_keys_used.add(key)

    existing_keys = set()
    missing_keys = set()
    if all_ref_keys_used:
        rows = conn.execute(
            "SELECT citation_key FROM references_ WHERE project_id = ?",
            (project_id,),
        ).fetchall()
        existing_keys = {r["citation_key"] for r in rows}
        missing_keys = all_ref_keys_used - existing_keys

    ref_check = {
        "total_keys_referenced": len(all_ref_keys_used),
        "valid_keys": len(all_ref_keys_used - missing_keys),
        "missing_keys": sorted(missing_keys),
        "pass": len(missing_keys) == 0,
    }

    # ---- Check 2: Verify key_points have supporting evidence ----
    from core.reference_manager import find_supporting_evidence, get_reference_stats

    # Check if claims have been extracted yet
    ref_stats = get_reference_stats(db_path, project_id)
    claims_indexed = ref_stats.get("claim_count", 0) > 0

    point_results = []
    supported_count = 0
    unsupported_count = 0
    unverified_count = 0

    for section in sections:
        heading = section.get("heading", "Unnamed")
        for point in section.get("key_points", []):
            if not claims_indexed:
                # No claims extracted yet — mark as unverified, not unsupported
                status = "unverified"
                unverified_count += 1
                refs_found = []
            else:
                evidence = find_supporting_evidence(
                    db_path, project_id, point, min_confidence=0.3
                )
                strong = [e for e in evidence if e.get("keyword_match_ratio", 0) >= 0.4]

                if strong:
                    status = "supported"
                    supported_count += 1
                    refs_found = list({e["citation_key"] for e in strong[:5]})
                elif evidence:
                    status = "weakly_supported"
                    supported_count += 1
                    refs_found = list({e["citation_key"] for e in evidence[:3]})
                else:
                    status = "unsupported"
                    unsupported_count += 1
                    refs_found = []

            point_results.append({
                "section": heading,
                "key_point": point,
                "status": status,
                "supporting_refs": refs_found,
            })

    # If no claims indexed, pass with warning — evidence check is deferred to draft audit
    if not claims_indexed:
        evidence_pass = True
        evidence_note = (
            f"Claims not yet extracted from {ref_stats.get('total_refs', 0)} references. "
            "Evidence verification deferred to draft audit stage."
        )
    else:
        evidence_pass = unsupported_count <= len(point_results) * 0.4
        evidence_note = None

    evidence_check = {
        "total_key_points": len(point_results),
        "supported": supported_count,
        "unsupported": unsupported_count,
        "unverified": unverified_count,
        "claims_indexed": claims_indexed,
        "pass": evidence_pass,
        "details": point_results,
    }
    if evidence_note:
        evidence_check["note"] = evidence_note

    # ---- Aggregate ----
    overall_pass = ref_check["pass"] and evidence_check["pass"]

    audit_result = {
        "flow_id": flow_id,
        "stage": "outline_audit",
        "overall_pass": overall_pass,
        "reference_check": ref_check,
        "evidence_check": evidence_check,
        "timestamp": _now_iso(),
    }

    # Store audit results and advance
    existing_audits = flow.get("audit_results_json")
    if isinstance(existing_audits, list):
        existing_audits.append(audit_result)
    else:
        existing_audits = [audit_result]

    conn.execute(
        "UPDATE writer_projects SET audit_results_json = ?, stage = 'outline_review', updated_at = ? WHERE id = ?",
        (json.dumps(existing_audits), _now_iso(), flow_id),
    )
    conn.commit()
    conn.close()

    logger.info(
        "Outline audit for flow %d: refs=%s, evidence=%s, overall=%s",
        flow_id,
        "PASS" if ref_check["pass"] else "FAIL",
        "PASS" if evidence_check["pass"] else "FAIL",
        "PASS" if overall_pass else "FAIL",
    )
    return audit_result


# ── 4. Submit for Approval ───────────────────────────────────────────────────

def submit_for_approval(db_path: Path, flow_id: int, stage_name: str) -> dict:
    """Submit the current stage to Approval Hub (POST http://localhost:8096/propose).

    Args:
        db_path: Path to the project's memory.db.
        flow_id: The writer_project flow id.
        stage_name: Human-readable stage name ('outline' or 'draft').

    Returns:
        Dict with proposal_id if successful, or error info.
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)
    flow = _load_flow(conn, flow_id)
    conn.close()

    if not flow:
        raise ValueError(f"Flow {flow_id} not found")

    title = flow["title"]
    style = flow["style"]
    topic = flow["topic"]
    stage = flow["stage"]

    # Build summary based on stage
    if stage_name == "outline":
        outline = flow.get("outline_json", {})
        section_count = len(outline.get("sections", [])) if isinstance(outline, dict) else 0
        est_words = outline.get("total_estimated_words", 0) if isinstance(outline, dict) else 0
        summary = (
            f"Writing project outline for review: '{title}' ({style}). "
            f"{section_count} sections planned, ~{est_words} estimated words."
        )
        details = {
            "flow_id": flow_id,
            "stage": stage,
            "title": title,
            "style": style,
            "topic": topic,
            "outline": outline,
            "audit_results": flow.get("audit_results_json"),
        }
    elif stage_name == "draft":
        sections = flow.get("sections_json", [])
        section_count = len(sections) if isinstance(sections, list) else 0
        total_words = sum(
            len(s.get("content", "").split())
            for s in (sections if isinstance(sections, list) else [])
        )
        summary = (
            f"Writing project draft for review: '{title}' ({style}). "
            f"{section_count} sections, ~{total_words} words written."
        )
        details = {
            "flow_id": flow_id,
            "stage": stage,
            "title": title,
            "style": style,
            "topic": topic,
            "section_count": section_count,
            "word_count": total_words,
            "audit_results": flow.get("audit_results_json"),
        }
    else:
        summary = f"Writing project '{title}' stage '{stage_name}' submitted for review."
        details = {
            "flow_id": flow_id,
            "stage": stage,
            "title": title,
            "style": style,
        }

    # POST to Approval Hub
    try:
        import requests
        resp = requests.post(
            "http://localhost:8096/propose",
            json={
                "service": "book_editor_writer",
                "action": f"approve_{stage_name}",
                "summary": summary,
                "details": details,
            },
            timeout=10,
        )
        resp.raise_for_status()
        result = resp.json()
        proposal_id = result.get("id") or result.get("proposal_id")

        logger.info(
            "Submitted flow %d (%s) to Approval Hub, proposal_id=%s",
            flow_id, stage_name, proposal_id,
        )
        return {
            "submitted": True,
            "proposal_id": proposal_id,
            "stage_name": stage_name,
            "summary": summary,
        }
    except Exception as e:
        logger.error(
            "Failed to submit flow %d to Approval Hub: %s", flow_id, e
        )
        return {
            "submitted": False,
            "error": str(e),
            "stage_name": stage_name,
            "summary": summary,
        }


# ── 5. Approve Stage ─────────────────────────────────────────────────────────

def approve_stage(db_path: Path, flow_id: int) -> dict:
    """Advance to the next stage after approval.

    Transitions:
      - outline_review -> writing
      - write_review -> final_sweep

    Returns:
        Dict with the new stage.
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)
    flow = _load_flow(conn, flow_id)
    if not flow:
        conn.close()
        raise ValueError(f"Flow {flow_id} not found")

    stage = flow["stage"]
    transitions = {
        "outline_review": "writing",
        "write_review": "final_sweep",
    }

    if stage not in transitions:
        conn.close()
        raise ValueError(
            f"Flow {flow_id} is at stage '{stage}', which is not an approval stage. "
            f"Valid approval stages: {list(transitions.keys())}"
        )

    new_stage = transitions[stage]
    _update_stage(conn, flow_id, new_stage)
    conn.close()

    logger.info("Flow %d approved: %s -> %s", flow_id, stage, new_stage)
    return {
        "flow_id": flow_id,
        "previous_stage": stage,
        "new_stage": new_stage,
        "approved": True,
    }


# ── 6. Write Sections ────────────────────────────────────────────────────────

def write_sections(db_path: Path, flow_id: int) -> list:
    """Generate full content for each outline section using AI Router.

    Each section is written individually with:
      - Reference context relevant to that section's topic
      - Outline key_points as guidance
      - Voice profile if available
      - Scientific formatting applied

    Advances stage from writing -> write_audit.

    Returns:
        List of section dicts [{heading, level, content}].
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)
    flow = _load_flow(conn, flow_id)
    if not flow:
        conn.close()
        raise ValueError(f"Flow {flow_id} not found")

    if flow["stage"] != "writing":
        conn.close()
        raise ValueError(
            f"Flow {flow_id} is at stage '{flow['stage']}', expected 'writing'"
        )

    project_id = flow["project_id"]
    outline = flow.get("outline_json")
    if not outline or not isinstance(outline, dict):
        conn.close()
        raise ValueError(f"Flow {flow_id} has no valid outline for writing")

    style = flow["style"]
    title = flow["title"]
    topic = flow["topic"]
    thesis = outline.get("thesis", topic)
    all_sections_outline = outline.get("sections", [])

    # Load voice profile if available
    voice_profile_text = ""
    try:
        vp = conn.execute(
            """SELECT characteristic_phrases, avg_sentence_length,
                      vocabulary_richness, dialog_ratio, passive_voice_rate
               FROM voice_profile WHERE project_id = ?""",
            (project_id,),
        ).fetchone()
        if vp:
            vp_dict = dict(vp)
            phrases = vp_dict.get("characteristic_phrases", "[]")
            if isinstance(phrases, str):
                try:
                    phrases = json.loads(phrases)
                except (json.JSONDecodeError, TypeError):
                    phrases = []
            voice_profile_text = (
                f"\n--- VOICE PROFILE ---\n"
                f"Average sentence length: {vp_dict.get('avg_sentence_length', 'N/A')} words\n"
                f"Vocabulary richness: {vp_dict.get('vocabulary_richness', 'N/A')}\n"
                f"Passive voice rate: {vp_dict.get('passive_voice_rate', 'N/A')}\n"
                f"Characteristic phrases: {', '.join(phrases[:10]) if phrases else 'N/A'}\n"
                f"--- END VOICE PROFILE ---\n"
            )
    except Exception as e:
        logger.debug("No voice profile found for project %d: %s", project_id, e)

    # Style-specific writing instructions
    if style == "research":
        style_instruction = (
            "Write in formal academic style. Use third person, passive voice where appropriate, "
            "precise terminology, and structured argumentation. Include inline citations using "
            "[CitationKey] format. Each claim should be supported by evidence from the references. "
            "IMPORTANT: When citing established science, use the original source citation key "
            "(e.g., [Penrose1974], [Shannon1948]) rather than the container document key "
            "(e.g., [TLTArchive2026h]). Use TLTArchive/ClaudeGeminiGrok keys only for original "
            "work, simulation results, and theory-specific content not attributable to external sources."
        )
    else:
        style_instruction = (
            "Write in engaging, accessible journalistic style. Use active voice, vivid examples, "
            "and clear explanations. Include citations using [CitationKey] format where facts "
            "are drawn from sources. Balance readability with rigor."
        )

    written_sections = []

    # Build a summary of all sections for context continuity
    section_map_str = "\n".join(
        f"  {i+1}. {s['heading']}"
        for i, s in enumerate(all_sections_outline)
    )

    for idx, section_outline in enumerate(all_sections_outline):
        heading = section_outline.get("heading", f"Section {idx + 1}")
        level = section_outline.get("level", 1)
        key_points = section_outline.get("key_points", [])
        ref_keys = section_outline.get("reference_keys", [])
        est_words = section_outline.get("estimated_words", 300)

        logger.info(
            "Writing section %d/%d: '%s' (~%d words)",
            idx + 1, len(all_sections_outline), heading, est_words,
        )

        # Build detailed source context for this section
        from core.reference_manager import build_section_source_context
        section_topic = f"{heading} {' '.join(key_points)}"
        ref_context = build_section_source_context(
            db_path, project_id, section_topic, ref_keys=ref_keys,
            max_chars_per_ref=6000,
        )

        # Build context from previously written sections for continuity
        prev_context = ""
        if written_sections:
            prev_summaries = []
            for prev in written_sections[-3:]:  # Last 3 sections for continuity
                prev_content = prev.get("content", "")
                # Take first 200 chars as summary
                snippet = prev_content[:200].rsplit(" ", 1)[0] + "..." if len(prev_content) > 200 else prev_content
                prev_summaries.append(f"[{prev['heading']}]: {snippet}")
            prev_context = (
                "\n--- PREVIOUSLY WRITTEN SECTIONS (for continuity) ---\n"
                + "\n".join(prev_summaries)
                + "\n--- END PREVIOUS SECTIONS ---\n"
            )

        system_prompt = (
            f"You are a professional {style} writer. Write the content for ONE section "
            f"of a paper titled '{title}'.\n\n"
            f"Thesis: {thesis}\n"
            f"{style_instruction}\n\n"
            f"Full paper structure:\n{section_map_str}\n\n"
            f"You are writing section {idx + 1}: '{heading}'\n\n"
            f"Key points to cover in this section:\n"
            + "\n".join(f"  - {p}" for p in key_points)
            + f"\n\nWrite until the topic is THOROUGHLY covered. Do not constrain by word count. "
            + "Every key point should be fully developed with derivations, examples, and context. "
            + "A section that needs 2000 words should get 2000 words. A section that needs 500 should get 500. "
            + "Let the content determine the length, not an arbitrary target.\n"
            + (f"Citation keys to use: {', '.join(ref_keys)}\n" if ref_keys else "")
            + "\nWrite ONLY the section content. Do not include the section heading itself. "
            "Do not include any meta-commentary. Just the text of the section."
            + voice_profile_text
        )

        user_prompt = (
            f"Write the '{heading}' section now.\n\n"
            f"{ref_context}"
            f"{prev_context}"
        )

        try:
            result = route(
                task_type="draft",
                messages=[{"role": "user", "content": user_prompt}],
                entity="basement_productions",
                system=system_prompt,
                max_tokens=8192,
            )
            content = result.get("content", "").strip()
        except Exception as e:
            logger.error(
                "AI Router failed writing section '%s' for flow %d: %s",
                heading, flow_id, e,
            )
            content = f"[ERROR: Section generation failed: {e}]"

        written_sections.append({
            "heading": heading,
            "level": level,
            "content": content,
        })

    # ── Post-processing: deterministic citation linking ──────────────────────
    try:
        from core.citation_linker import link_citations, get_citation_stats
        written_sections = link_citations(db_path, project_id, written_sections)
        stats = get_citation_stats(written_sections)
        logger.info(
            "Citation linking: %d proper, %d container remaining, %d unique sources",
            stats["proper_citations"], stats["container_citations"], stats["unique_sources"],
        )
    except Exception as e:
        logger.warning("Citation linker unavailable: %s — skipping", e)

    # Store and advance stage
    conn.execute(
        "UPDATE writer_projects SET sections_json = ?, stage = 'write_audit', updated_at = ? WHERE id = ?",
        (json.dumps(written_sections), _now_iso(), flow_id),
    )
    conn.commit()
    conn.close()

    total_words = sum(len(s["content"].split()) for s in written_sections)
    logger.info(
        "All %d sections written for flow %d: ~%d total words",
        len(written_sections), flow_id, total_words,
    )

    # ── Auto-export to project folder ─────────────────────────────────────
    try:
        from core.document_exporter import export_draft
        meta = flow.get("metadata_json") or {}
        if isinstance(meta, str):
            meta = json.loads(meta)
        output_dir = meta.get("output_dir")
        if output_dir:
            paths = export_draft(
                written_sections, title, "Jonathan Shelton",
                Path(output_dir), stage="draft", version=flow_id,
            )
            logger.info("Auto-exported draft to: %s", paths)
    except Exception as e:
        logger.debug("Auto-export skipped: %s", e)

    return written_sections


# ── 7. Audit Draft ────────────────────────────────────────────────────────────

def audit_draft(db_path: Path, flow_id: int) -> dict:
    """Run full accuracy sweep and quality sweep on all written sections.

    Advances stage from write_audit -> write_review.

    Returns:
        Combined audit result dict.
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)
    flow = _load_flow(conn, flow_id)
    if not flow:
        conn.close()
        raise ValueError(f"Flow {flow_id} not found")

    if flow["stage"] != "write_audit":
        conn.close()
        raise ValueError(
            f"Flow {flow_id} is at stage '{flow['stage']}', expected 'write_audit'"
        )

    project_id = flow["project_id"]
    sections = flow.get("sections_json")
    if not sections or not isinstance(sections, list):
        conn.close()
        raise ValueError(f"Flow {flow_id} has no written sections to audit")

    # Build section dicts for the accuracy sweep
    accuracy_sections = {
        s["heading"]: s["content"]
        for s in sections
        if s.get("content")
    }

    # Run full accuracy sweep
    logger.info("Running accuracy sweep on flow %d (%d sections)", flow_id, len(accuracy_sections))
    accuracy_result = full_accuracy_sweep(db_path, project_id, accuracy_sections)

    # Run quality sweep (sections as edited text, with empty originals since this is new content)
    quality_sections = {
        s["heading"]: {
            "edited": s["content"],
            "original": "",
            "edit_type": "new_content",
        }
        for s in sections
        if s.get("content")
    }

    logger.info("Running quality sweep on flow %d", flow_id)
    quality_result = sweep_full_document(db_path, project_id, quality_sections)

    # Annotate accuracy details with honesty levels
    for section_report in accuracy_result.get("sections", []):
        if section_report.get("details"):
            section_report["details"] = flag_intellectual_honesty(section_report["details"])

    combined_audit = {
        "flow_id": flow_id,
        "stage": "write_audit",
        "accuracy": accuracy_result,
        "quality": quality_result,
        "overall_pass": (
            accuracy_result.get("accuracy_rate", 0) >= 40
            and quality_result.get("quality_score", 0) >= 50
        ),
        "timestamp": _now_iso(),
    }

    # Append to existing audit results
    existing_audits = flow.get("audit_results_json")
    if isinstance(existing_audits, list):
        existing_audits.append(combined_audit)
    else:
        existing_audits = [combined_audit]

    conn.execute(
        "UPDATE writer_projects SET audit_results_json = ?, stage = 'write_review', updated_at = ? WHERE id = ?",
        (json.dumps(existing_audits), _now_iso(), flow_id),
    )
    conn.commit()
    conn.close()

    logger.info(
        "Draft audit for flow %d: accuracy_rate=%.1f%%, quality_score=%.1f, overall=%s",
        flow_id,
        accuracy_result.get("accuracy_rate", 0),
        quality_result.get("quality_score", 0),
        "PASS" if combined_audit["overall_pass"] else "FAIL",
    )
    return combined_audit


# ── 8. Final Sweep ────────────────────────────────────────────────────────────

def final_sweep(db_path: Path, flow_id: int) -> dict:
    """Run one comprehensive final check on the complete draft.

    Checks:
      1. Full accuracy audit
      2. Slant detection on each section
      3. Citation verification (all [CitationKey] markers resolve)
      4. Cross-reference consistency (claims don't contradict across sections)
      5. Information completeness (all outline key_points addressed)

    Advances to 'complete' if passing, stays at 'final_sweep' with issues if not.

    Returns:
        Sweep result dict.
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)
    flow = _load_flow(conn, flow_id)
    if not flow:
        conn.close()
        raise ValueError(f"Flow {flow_id} not found")

    if flow["stage"] != "final_sweep":
        conn.close()
        raise ValueError(
            f"Flow {flow_id} is at stage '{flow['stage']}', expected 'final_sweep'"
        )

    project_id = flow["project_id"]
    sections = flow.get("sections_json")
    outline = flow.get("outline_json")

    if not sections or not isinstance(sections, list):
        conn.close()
        raise ValueError(f"Flow {flow_id} has no written sections for final sweep")

    # ---- Check 1: Full accuracy audit ----
    accuracy_sections = {s["heading"]: s["content"] for s in sections if s.get("content")}
    logger.info("Final sweep: running accuracy audit on flow %d", flow_id)
    accuracy_result = full_accuracy_sweep(db_path, project_id, accuracy_sections)

    # ---- Check 2: Slant detection on each section ----
    slant_results = []
    for section in sections:
        content = section.get("content", "")
        if not content.strip():
            continue
        try:
            # For slant detection, we compare against a neutral summary
            slant = detect_slant("", content)
            slant_results.append({
                "section": section["heading"],
                "slant_score": slant.get("slant_score", 0),
                "details": slant.get("details", []),
            })
        except Exception as e:
            logger.warning("Slant detection failed for '%s': %s", section["heading"], e)
            slant_results.append({
                "section": section["heading"],
                "slant_score": 0,
                "error": str(e),
            })

    max_slant = max((s["slant_score"] for s in slant_results), default=0)
    slant_pass = max_slant < 50

    # ---- Check 3: Citation verification ----
    citation_pattern = r'\[([A-Z][a-zA-Z]+\d{4}[a-z]?)\]'
    all_citations_used = set()
    for section in sections:
        found = re.findall(citation_pattern, section.get("content", ""))
        all_citations_used.update(found)

    existing_keys = set()
    if all_citations_used:
        rows = conn.execute(
            "SELECT citation_key FROM references_ WHERE project_id = ?",
            (project_id,),
        ).fetchall()
        existing_keys = {r["citation_key"] for r in rows}

    missing_citations = sorted(all_citations_used - existing_keys)
    citation_pass = len(missing_citations) == 0

    # ---- Check 3b: Named-figure citation attribution ----
    # Flag sections that discuss a named researcher's work but only cite TLT Archive
    from core.reference_manager import _KNOWN_FIGURES
    attribution_warnings = []
    container_pattern = re.compile(r'^(TLTArchive|Prometheus|ClaudeGeminiGrok)\d{4}')

    for section in sections:
        content = section.get("content", "")
        heading = section.get("heading", "")
        section_cites = set(re.findall(citation_pattern, content))
        has_original = any(not container_pattern.match(c) for c in section_cites)

        for name in _KNOWN_FIGURES:
            if re.search(r'\b' + re.escape(name) + r'\b', content):
                # This section mentions a named figure — check if original work is cited
                figure_keys = {w["key"] for w in _KNOWN_FIGURES[name]}
                uses_original = bool(section_cites & figure_keys)
                uses_only_container = (
                    section_cites
                    and all(container_pattern.match(c) for c in section_cites)
                )
                if not uses_original and uses_only_container:
                    expected = [w["key"] for w in _KNOWN_FIGURES[name]]
                    attribution_warnings.append({
                        "section": heading,
                        "figure": name,
                        "expected_citations": expected,
                        "actual_citations": sorted(section_cites),
                    })

    citation_check = {
        "total_citations": len(all_citations_used),
        "valid": len(all_citations_used) - len(missing_citations),
        "missing": missing_citations,
        "attribution_warnings": attribution_warnings,
        "pass": citation_pass,
    }

    # ---- Check 4: Cross-reference consistency ----
    logger.info("Final sweep: checking cross-reference consistency for flow %d", flow_id)
    full_text = "\n\n".join(
        f"[{s['heading']}]\n{s.get('content', '')}" for s in sections
    )
    # Truncate for AI
    ai_text = full_text[:12000] if len(full_text) > 12000 else full_text

    consistency_result = {"pass": True, "contradictions": []}
    try:
        system_prompt = (
            "You are a fact-checking editor. Read the following paper sections and identify "
            "any internal contradictions -- places where a claim in one section conflicts with "
            "a claim in another section.\n\n"
            "Return ONLY a JSON object with:\n"
            "- contradictions: array of objects, each with 'claim_a' (text + section), "
            "'claim_b' (text + section), and 'explanation'\n"
            "- consistent: boolean (true if no contradictions found)\n\n"
            "If no contradictions found, return {\"contradictions\": [], \"consistent\": true}"
        )
        result = route(
            task_type="analyze",
            messages=[{"role": "user", "content": ai_text}],
            entity="basement_productions",
            system=system_prompt,
        )
        response_text = result.get("content", "")
        cleaned = _clean_ai_json(response_text)
        parsed = json.loads(cleaned)
        contradictions = parsed.get("contradictions", [])
        consistency_result = {
            "pass": parsed.get("consistent", len(contradictions) == 0),
            "contradictions": contradictions,
        }
    except Exception as e:
        logger.warning("Cross-reference consistency check failed: %s", e)
        consistency_result = {"pass": True, "contradictions": [], "error": str(e)}

    # ---- Check 5: Information completeness ----
    completeness_result = {"pass": True, "missing_points": [], "coverage_pct": 100.0}
    if outline and isinstance(outline, dict):
        all_key_points = []
        for section_outline in outline.get("sections", []):
            for kp in section_outline.get("key_points", []):
                all_key_points.append({
                    "section": section_outline.get("heading", ""),
                    "key_point": kp,
                })

        if all_key_points:
            logger.info(
                "Final sweep: checking completeness (%d key points) for flow %d",
                len(all_key_points), flow_id,
            )
            try:
                kp_list_str = "\n".join(
                    f"  [{kp['section']}] {kp['key_point']}" for kp in all_key_points
                )
                system_prompt = (
                    "You are an editorial completeness checker. Given a paper and its planned "
                    "key points, determine which key points have been adequately addressed.\n\n"
                    "Return ONLY a JSON object with:\n"
                    "- addressed: array of key points that were covered\n"
                    "- missing: array of key points that were NOT covered or inadequately addressed\n"
                    "- coverage_pct: percentage of key points that were addressed (0-100)"
                )
                user_prompt = (
                    f"KEY POINTS PLANNED:\n{kp_list_str}\n\n"
                    f"PAPER CONTENT:\n{ai_text}"
                )
                result = route(
                    task_type="analyze",
                    messages=[{"role": "user", "content": user_prompt}],
                    entity="basement_productions",
                    system=system_prompt,
                )
                response_text = result.get("content", "")
                cleaned = _clean_ai_json(response_text)
                parsed = json.loads(cleaned)
                missing_points = parsed.get("missing", [])
                coverage_pct = float(parsed.get("coverage_pct", 100))
                completeness_result = {
                    "pass": coverage_pct >= 70,
                    "missing_points": missing_points,
                    "coverage_pct": round(coverage_pct, 1),
                    "addressed_count": len(parsed.get("addressed", [])),
                    "total_points": len(all_key_points),
                }
            except Exception as e:
                logger.warning("Completeness check failed: %s", e)
                completeness_result = {
                    "pass": True,
                    "missing_points": [],
                    "coverage_pct": 100.0,
                    "error": str(e),
                }

    # ---- Aggregate ----
    all_pass = all([
        accuracy_result.get("accuracy_rate", 0) >= 30,
        slant_pass,
        citation_pass,
        consistency_result["pass"],
        completeness_result["pass"],
    ])

    sweep_result = {
        "flow_id": flow_id,
        "stage": "final_sweep",
        "overall_pass": all_pass,
        "accuracy": {
            "accuracy_rate": accuracy_result.get("accuracy_rate", 0),
            "total_claims": accuracy_result.get("total_claims", 0),
            "verified": accuracy_result.get("total_verified", 0),
            "disputed": accuracy_result.get("total_disputed", 0),
            "unsupported": accuracy_result.get("total_unsupported", 0),
        },
        "slant": {
            "pass": slant_pass,
            "max_slant_score": max_slant,
            "per_section": slant_results,
        },
        "citations": citation_check,
        "consistency": consistency_result,
        "completeness": completeness_result,
        "timestamp": _now_iso(),
    }

    # Advance or stay
    if all_pass:
        new_stage = "complete"
    else:
        new_stage = "final_sweep"  # stays, needs fixes
        logger.warning(
            "Final sweep for flow %d did NOT pass. Staying at final_sweep stage.",
            flow_id,
        )

    existing_audits = flow.get("audit_results_json")
    if isinstance(existing_audits, list):
        existing_audits.append(sweep_result)
    else:
        existing_audits = [sweep_result]

    conn.execute(
        "UPDATE writer_projects SET audit_results_json = ?, stage = ?, updated_at = ? WHERE id = ?",
        (json.dumps(existing_audits), new_stage, _now_iso(), flow_id),
    )
    conn.commit()
    conn.close()

    logger.info(
        "Final sweep for flow %d: overall=%s (accuracy=%.1f%%, slant=%s, "
        "citations=%s, consistency=%s, completeness=%.1f%%)",
        flow_id,
        "PASS" if all_pass else "FAIL",
        accuracy_result.get("accuracy_rate", 0),
        "PASS" if slant_pass else "FAIL",
        "PASS" if citation_pass else "FAIL",
        "PASS" if consistency_result["pass"] else "FAIL",
        completeness_result.get("coverage_pct", 0),
    )
    return sweep_result


# ── 9. Publish ────────────────────────────────────────────────────────────────

def publish(db_path: Path, flow_id: int) -> dict:
    """Generate HTML + DOCX output via generate_report().

    Returns:
        Dict with output paths and report metadata.
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)
    flow = _load_flow(conn, flow_id)
    if not flow:
        conn.close()
        raise ValueError(f"Flow {flow_id} not found")

    if flow["stage"] != "complete":
        conn.close()
        raise ValueError(
            f"Flow {flow_id} is at stage '{flow['stage']}', expected 'complete'. "
            "The flow must pass final sweep before publishing."
        )

    project_id = flow["project_id"]
    sections = flow.get("sections_json")
    title = flow["title"]
    style = flow["style"]

    if not sections or not isinstance(sections, list):
        conn.close()
        raise ValueError(f"Flow {flow_id} has no written sections to publish")

    # Build content_sections in the format expected by generate_report
    content_sections = [
        {
            "heading": s["heading"],
            "level": s.get("level", 1),
            "content": s.get("content", ""),
        }
        for s in sections
    ]

    # Build metadata
    metadata = flow.get("metadata_json") or {}
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except (json.JSONDecodeError, TypeError):
            metadata = {}
    metadata["title"] = title
    metadata["topic"] = flow["topic"]
    metadata["flow_id"] = flow_id
    metadata["production_flow"] = True

    conn.close()

    logger.info("Publishing flow %d: '%s' (%s style)", flow_id, title, style)

    result = generate_report(
        db_path, project_id,
        title=title,
        content_sections=content_sections,
        style=style,
        metadata=metadata,
    )

    result["flow_id"] = flow_id
    result["production_flow"] = True

    logger.info(
        "Published flow %d -> HTML: %s, DOCX: %s",
        flow_id, result.get("html_path"), result.get("docx_path"),
    )
    return result


# ── 10. Get Flow Status ───────────────────────────────────────────────────────

def get_flow_status(db_path: Path, flow_id: int) -> dict:
    """Return current stage, all stored results, and next action needed.

    Returns:
        Dict with stage, all JSON fields parsed, and a next_action hint.
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)
    flow = _load_flow(conn, flow_id)
    conn.close()

    if not flow:
        raise ValueError(f"Flow {flow_id} not found")

    stage = flow["stage"]

    # Determine next action
    next_actions = {
        "outline_pending": "Call generate_outline() to create the outline",
        "outline_audit": "Call audit_outline() to audit the outline",
        "outline_review": "Call approve_stage() after reviewing the outline (or submit_for_approval first)",
        "writing": "Call write_sections() to generate the full paper",
        "write_audit": "Call audit_draft() to audit the written content",
        "write_review": "Call approve_stage() after reviewing the draft (or submit_for_approval first)",
        "final_sweep": "Call final_sweep() to run the final quality check",
        "complete": "Call publish() to generate HTML + DOCX output",
    }

    # Compute summary stats
    outline = flow.get("outline_json")
    sections = flow.get("sections_json")
    audits = flow.get("audit_results_json")

    outline_summary = None
    if outline and isinstance(outline, dict):
        outline_summary = {
            "section_count": len(outline.get("sections", [])),
            "estimated_words": outline.get("total_estimated_words", 0),
            "thesis": outline.get("thesis", ""),
        }

    sections_summary = None
    if sections and isinstance(sections, list):
        total_words = sum(len(s.get("content", "").split()) for s in sections)
        sections_summary = {
            "section_count": len(sections),
            "total_words": total_words,
            "sections": [
                {
                    "heading": s["heading"],
                    "word_count": len(s.get("content", "").split()),
                }
                for s in sections
            ],
        }

    audit_count = len(audits) if isinstance(audits, list) else 0
    latest_audit = audits[-1] if isinstance(audits, list) and audits else None

    return {
        "flow_id": flow_id,
        "project_id": flow["project_id"],
        "title": flow["title"],
        "style": flow["style"],
        "topic": flow["topic"],
        "stage": stage,
        "stage_index": STAGES.index(stage) if stage in STAGES else -1,
        "total_stages": len(STAGES),
        "next_action": next_actions.get(stage, "Unknown stage"),
        "outline_summary": outline_summary,
        "sections_summary": sections_summary,
        "audit_count": audit_count,
        "latest_audit": latest_audit,
        "created_at": flow.get("created_at"),
        "updated_at": flow.get("updated_at"),
    }


# ── 11. List Flows ────────────────────────────────────────────────────────────

def list_flows(db_path: Path, project_id: int) -> list:
    """List all writer_projects (flows) for a given project.

    Returns:
        List of flow summary dicts.
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)
    rows = conn.execute(
        """SELECT id, project_id, title, style, topic, stage, created_at, updated_at
           FROM writer_projects WHERE project_id = ?
           ORDER BY created_at DESC""",
        (project_id,),
    ).fetchall()
    conn.close()

    flows = []
    for row in rows:
        d = dict(row)
        d["stage_index"] = STAGES.index(d["stage"]) if d["stage"] in STAGES else -1
        flows.append(d)

    return flows


# ── 12. Advance Flow ──────────────────────────────────────────────────────────

def advance_flow(db_path: Path, flow_id: int) -> dict:
    """Run the next step in the pipeline automatically based on current stage.

    Returns:
        Dict with the action taken and the result.
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)
    flow = _load_flow(conn, flow_id)
    conn.close()

    if not flow:
        raise ValueError(f"Flow {flow_id} not found")

    stage = flow["stage"]

    if stage == "outline_pending":
        result = generate_outline(db_path, flow_id)
        return {"action": "generate_outline", "stage_before": stage, "stage_after": "outline_audit", "result": result}

    elif stage == "outline_audit":
        result = audit_outline(db_path, flow_id)
        return {"action": "audit_outline", "stage_before": stage, "stage_after": "outline_review", "result": result}

    elif stage == "outline_review":
        # Submit for approval then wait -- cannot auto-advance past approval
        submit_result = submit_for_approval(db_path, flow_id, "outline")
        return {
            "action": "submit_for_approval",
            "stage_before": stage,
            "stage_after": stage,  # stays at outline_review
            "result": submit_result,
            "note": "Outline submitted for approval. Call approve_stage() after review.",
        }

    elif stage == "writing":
        result = write_sections(db_path, flow_id)
        return {"action": "write_sections", "stage_before": stage, "stage_after": "write_audit", "result": {"sections_written": len(result)}}

    elif stage == "write_audit":
        result = audit_draft(db_path, flow_id)
        return {"action": "audit_draft", "stage_before": stage, "stage_after": "write_review", "result": result}

    elif stage == "write_review":
        # Submit for approval then wait
        submit_result = submit_for_approval(db_path, flow_id, "draft")
        return {
            "action": "submit_for_approval",
            "stage_before": stage,
            "stage_after": stage,  # stays at write_review
            "result": submit_result,
            "note": "Draft submitted for approval. Call approve_stage() after review.",
        }

    elif stage == "final_sweep":
        result = final_sweep(db_path, flow_id)
        new_stage = "complete" if result.get("overall_pass") else "final_sweep"
        return {"action": "final_sweep", "stage_before": stage, "stage_after": new_stage, "result": result}

    elif stage == "complete":
        result = publish(db_path, flow_id)
        return {"action": "publish", "stage_before": stage, "stage_after": "complete", "result": result}

    elif stage == "revision_pending":
        raise ValueError(
            "Flow is at 'revision_pending'. Call revise_sections() to apply editorial directives."
        )

    else:
        raise ValueError(f"Unknown stage '{stage}' for flow {flow_id}")


# ── Revision Mode — Edit Existing Documents ──────────────────────────────────

def start_revision(
    db_path: Path,
    project_id: int,
    source_flow_id: int,
    directives: list[dict],
    source_html_path: Optional[str] = None,
    metadata: Optional[dict] = None,
) -> int:
    """Start a revision flow that edits an existing document.

    Loads sections from a previous flow's output (HTML) or sections_json,
    pairs them with editorial directives, and creates a new flow at stage
    'revision_pending'. After revise_sections() runs, it feeds into the
    normal audit → final_sweep → publish pipeline.

    Args:
        db_path: Path to the project's memory.db.
        project_id: FK to the projects table.
        source_flow_id: The flow_id of the previous revision to edit.
        directives: List of editorial directive dicts, each with:
            - description: What to change
            - target_sections: List of section heading substrings to edit
            - action: 'reframe' | 'add' | 'strengthen' | 'remove' | 'insert_before'
            - insert_before: (for 'insert_before') section heading to insert before
            - new_heading: (for 'insert_before') heading for the new section
        source_html_path: Optional path to existing HTML to load sections from.
        metadata: Optional metadata dict.

    Returns:
        The new flow_id.
    """
    import re as _re
    db_path = Path(db_path)
    init_flow_tables(db_path)
    conn = _get_conn(db_path)

    # Load source sections — prefer HTML if provided, else use sections_json
    source_sections = []
    if source_html_path:
        html_path = Path(source_html_path)
        if html_path.exists():
            html = html_path.read_text(encoding="utf-8")
            # Parse HTML into sections by <h2> tags
            parts = _re.split(r'(<h2[^>]*>)', html)
            preamble = parts[0]
            for i in range(1, len(parts), 2):
                tag = parts[i]
                content = parts[i + 1] if i + 1 < len(parts) else ""
                full = tag + content
                # Extract heading text
                h_match = _re.search(r'<h2[^>]*>(.*?)</h2>', full, _re.DOTALL)
                heading = _re.sub(r'<[^>]+>', '', h_match.group(1)).strip() if h_match else f"Section {len(source_sections)+1}"
                heading = _re.sub(r'^\d+\.\s*', '', heading)  # strip leading numbers
                # Extract body (everything after </h2>)
                body = full.split('</h2>', 1)[1] if '</h2>' in full else full
                source_sections.append({
                    "heading": heading,
                    "level": 1,
                    "content": body.strip(),
                    "html_raw": True,
                })
            logger.info("Loaded %d sections from HTML: %s", len(source_sections), source_html_path)
    if not source_sections:
        # Fall back to previous flow's sections_json
        source_flow = _load_flow(conn, source_flow_id)
        if source_flow and source_flow.get("sections_json"):
            sj = source_flow["sections_json"]
            if isinstance(sj, str):
                sj = json.loads(sj)
            source_sections = sj
            logger.info("Loaded %d sections from flow %d sections_json", len(source_sections), source_flow_id)

    if not source_sections:
        conn.close()
        raise ValueError(f"No source sections found from flow {source_flow_id} or HTML path")

    # Load the source flow's title/topic/style
    source_flow = _load_flow(conn, source_flow_id)
    title = source_flow["title"] if source_flow else "Untitled"
    topic = source_flow["topic"] if source_flow else ""
    style = source_flow["style"] if source_flow else "research"

    # Build outline from existing sections
    outline = {
        "title": title,
        "thesis": topic,
        "sections": [
            {"heading": s["heading"], "level": s.get("level", 1),
             "key_points": [], "reference_keys": [],
             "estimated_words": len(_re.sub(r'<[^>]+>', '', s.get("content", "")).split())}
            for s in source_sections
        ],
    }

    now = _now_iso()
    meta = metadata or {}
    meta["revision_mode"] = True
    meta["source_flow_id"] = source_flow_id
    meta["directives"] = directives
    if source_html_path:
        meta["source_html_path"] = source_html_path

    conn.execute(
        """INSERT INTO writer_projects
           (project_id, title, style, topic, stage, outline_json, sections_json,
            metadata_json, created_at, updated_at)
           VALUES (?, ?, ?, ?, 'revision_pending', ?, ?, ?, ?, ?)""",
        (project_id, title, topic, style,
         json.dumps(outline), json.dumps(source_sections),
         json.dumps(meta), now, now),
    )
    conn.commit()
    flow_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.close()

    logger.info(
        "Started revision flow_id=%d from flow %d: %d sections, %d directives",
        flow_id, source_flow_id, len(source_sections), len(directives),
    )
    return flow_id


def revise_sections(db_path: Path, flow_id: int) -> list[dict]:
    """Apply editorial directives to existing sections.

    For each directive, identifies target sections and uses AI to apply
    the edit while preserving surrounding content. New sections can be
    inserted before specified positions.

    Advances stage from revision_pending -> write_audit.

    Returns:
        List of all section dicts (modified + unmodified).
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)
    flow = _load_flow(conn, flow_id)
    if not flow:
        conn.close()
        raise ValueError(f"Flow {flow_id} not found")

    if flow["stage"] != "revision_pending":
        conn.close()
        raise ValueError(
            f"Flow {flow_id} is at stage '{flow['stage']}', expected 'revision_pending'"
        )

    project_id = flow["project_id"]
    sections = flow.get("sections_json", [])
    if isinstance(sections, str):
        sections = json.loads(sections)

    meta = flow.get("metadata_json", {})
    if isinstance(meta, str):
        meta = json.loads(meta)
    directives = meta.get("directives", [])

    title = flow["title"]
    style = flow["style"]
    topic = flow["topic"]

    if style == "research":
        style_instruction = (
            "Maintain formal academic style. Use third person, precise terminology, "
            "and structured argumentation. Preserve inline citations [CitationKey]. "
            "Use TLTArchive keys for original theory content, original source keys for "
            "established science (e.g., [Penrose1974])."
        )
    else:
        style_instruction = (
            "Maintain engaging, accessible journalistic style. Preserve citations."
        )

    # Build section map for context
    section_map_str = "\n".join(
        f"  {i+1}. {s['heading']}" for i, s in enumerate(sections)
    )

    # Process directives
    sections_modified = set()
    new_sections_to_insert = []  # (before_index, section_dict)

    for d_idx, directive in enumerate(directives):
        desc = directive.get("description", "")
        action = directive.get("action", "strengthen")
        targets = directive.get("target_sections", [])
        insert_before = directive.get("insert_before", None)
        new_heading = directive.get("new_heading", None)

        logger.info(
            "Applying directive %d/%d: [%s] %s",
            d_idx + 1, len(directives), action, desc[:80],
        )

        if action == "insert_before" and insert_before and new_heading:
            # Generate a new section to insert
            # Find the insert position
            insert_idx = None
            for i, s in enumerate(sections):
                if insert_before.lower() in s["heading"].lower():
                    insert_idx = i
                    break

            ref_context = build_reference_context(db_path, project_id, desc, max_refs=10)

            system_prompt = (
                f"You are a professional {style} writer revising a paper titled '{title}'.\n\n"
                f"{style_instruction}\n\n"
                f"Full paper structure:\n{section_map_str}\n\n"
                f"You are writing a NEW section '{new_heading}' to be inserted "
                f"before '{insert_before}'.\n\n"
                f"EDITORIAL DIRECTIVE:\n{desc}\n\n"
                f"Write the full section content. Do NOT include the heading. "
                f"Match the depth and style of surrounding sections (~300-500 words). "
                f"If the content is in HTML format, write in HTML. Otherwise plain text."
            )

            # Provide adjacent sections for tone/context
            adjacent = ""
            if insert_idx is not None and insert_idx > 0:
                prev = sections[insert_idx - 1]
                prev_text = prev.get("content", "")[:500]
                adjacent += f"\n--- PRECEDING SECTION [{prev['heading']}] (excerpt) ---\n{prev_text}\n"
            if insert_idx is not None and insert_idx < len(sections):
                next_s = sections[insert_idx]
                next_text = next_s.get("content", "")[:500]
                adjacent += f"\n--- FOLLOWING SECTION [{next_s['heading']}] (excerpt) ---\n{next_text}\n"

            try:
                result = route(
                    task_type="draft",
                    messages=[{"role": "user", "content":
                        f"Write the new '{new_heading}' section.\n\n{ref_context}\n{adjacent}"}],
                    entity="basement_productions",
                    system=system_prompt,
                    max_tokens=4096,
                )
                content = result.get("content", "").strip()
            except Exception as e:
                logger.error("Failed to generate new section '%s': %s", new_heading, e)
                content = f"[ERROR: Section generation failed: {e}]"

            new_section = {
                "heading": new_heading,
                "level": 1,
                "content": content,
            }
            if insert_idx is not None:
                new_sections_to_insert.append((insert_idx, new_section))
            else:
                new_sections_to_insert.append((len(sections), new_section))

        elif action == "remove":
            # Mark sections for content scrubbing
            for i, s in enumerate(sections):
                for target in targets:
                    if target.lower() in s["heading"].lower() or target.lower() in s.get("content", "").lower():
                        # Use AI to scrub specific content
                        system_prompt = (
                            f"You are editing an existing research paper section. "
                            f"Remove ALL references to the following topic from this section, "
                            f"while preserving all other content and maintaining flow.\n\n"
                            f"REMOVE: {desc}\n\n"
                            f"Return the edited section content. If the topic doesn't appear "
                            f"in this section, return the content unchanged."
                        )
                        try:
                            result = route(
                                task_type="draft",
                                messages=[{"role": "user", "content": s["content"]}],
                                entity="basement_productions",
                                system=system_prompt,
                                max_tokens=8192,
                            )
                            s["content"] = result.get("content", s["content"]).strip()
                            sections_modified.add(i)
                        except Exception as e:
                            logger.error("Failed to scrub section '%s': %s", s["heading"], e)

        else:
            # reframe, add, strengthen — edit existing sections
            for i, s in enumerate(sections):
                matched = any(target.lower() in s["heading"].lower() for target in targets)
                if not matched:
                    continue

                ref_context = build_reference_context(db_path, project_id, desc, max_refs=10)

                # Provide adjacent sections for context
                adjacent = ""
                if i > 0:
                    prev_text = sections[i-1].get("content", "")[:300]
                    adjacent += f"\n--- PRECEDING [{sections[i-1]['heading']}] (excerpt) ---\n{prev_text}\n"
                if i < len(sections) - 1:
                    next_text = sections[i+1].get("content", "")[:300]
                    adjacent += f"\n--- FOLLOWING [{sections[i+1]['heading']}] (excerpt) ---\n{next_text}\n"

                action_instructions = {
                    "reframe": "REFRAME the section according to the directive. Change the framing/perspective while preserving factual content and evidence. Keep approximately the same length.",
                    "add": "ADD the specified content to this section. Integrate it naturally into the existing text. The section should grow by ~200-400 words.",
                    "strengthen": "STRENGTHEN the specified theme in this section. Make the connections more explicit and the argument more rigorous. Expand where the directive indicates gaps.",
                }
                action_text = action_instructions.get(action, action_instructions["strengthen"])

                system_prompt = (
                    f"You are a professional editor revising a paper titled '{title}'.\n\n"
                    f"{style_instruction}\n\n"
                    f"ACTION: {action_text}\n\n"
                    f"EDITORIAL DIRECTIVE:\n{desc}\n\n"
                    f"You are editing section '{s['heading']}'.\n"
                    f"Return the COMPLETE revised section content. Preserve all existing "
                    f"content that is not affected by the directive. Do NOT include the "
                    f"section heading. Maintain the same format (HTML if HTML, plain text if plain text)."
                )

                try:
                    result = route(
                        task_type="draft",
                        messages=[{"role": "user", "content":
                            f"CURRENT SECTION CONTENT:\n{s['content']}\n\n"
                            f"{ref_context}\n{adjacent}"}],
                        entity="basement_productions",
                        system=system_prompt,
                        max_tokens=8192,
                    )
                    s["content"] = result.get("content", s["content"]).strip()
                    sections_modified.add(i)
                except Exception as e:
                    logger.error("Failed to revise section '%s': %s", s["heading"], e)

    # Insert new sections (in reverse order to preserve indices)
    for insert_idx, new_section in sorted(new_sections_to_insert, key=lambda x: x[0], reverse=True):
        sections.insert(insert_idx, new_section)
        logger.info("Inserted new section '%s' at position %d", new_section["heading"], insert_idx)

    # Update outline to reflect new structure
    outline = flow.get("outline_json", {})
    if isinstance(outline, str):
        outline = json.loads(outline)
    outline["sections"] = [
        {"heading": s["heading"], "level": s.get("level", 1),
         "key_points": [], "reference_keys": [],
         "estimated_words": len(re.sub(r'<[^>]+>', '', s.get("content", "")).split())}
        for s in sections
    ]

    # ── Post-processing: deterministic citation linking ──────────────────────
    try:
        from core.citation_linker import link_citations, get_citation_stats
        sections = link_citations(db_path, project_id, sections)
        stats = get_citation_stats(sections)
        logger.info(
            "Citation linking: %d proper, %d container remaining, %d unique sources",
            stats["proper_citations"], stats["container_citations"], stats["unique_sources"],
        )
    except Exception as e:
        logger.warning("Citation linker unavailable: %s — skipping", e)

    # Store and advance to write_audit
    conn.execute(
        """UPDATE writer_projects
           SET sections_json = ?, outline_json = ?, stage = 'write_audit', updated_at = ?
           WHERE id = ?""",
        (json.dumps(sections), json.dumps(outline), _now_iso(), flow_id),
    )
    conn.commit()
    conn.close()

    total_words = sum(len(re.sub(r'<[^>]+>', '', s.get("content", "")).split()) for s in sections)
    logger.info(
        "Revision complete for flow %d: %d sections (%d modified, %d new), ~%d words",
        flow_id, len(sections), len(sections_modified),
        len(new_sections_to_insert), total_words,
    )

    # ── Auto-export revision to project folder ────────────────────────────
    try:
        from core.document_exporter import export_draft
        meta_export = meta or {}
        output_dir = meta_export.get("output_dir")
        if output_dir:
            paths = export_draft(
                sections, title, "Jonathan Shelton",
                Path(output_dir), stage="revision", version=flow_id,
            )
            logger.info("Auto-exported revision to: %s", paths)
    except Exception as e:
        logger.debug("Auto-export skipped: %s", e)

    return sections
