"""
CIA Intel — Pipeline Orchestrator (v2 — Three Musketeers Optimized)

Optimized step order (source analysis first, correlations last):
  1. Source Validator (Claude analyze) — verify source credibility FIRST
  2. Propaganda Detector (rule-based) — flag state media echoes early
  3. Provenance Analyzer (AI Router) — trace real source events
  4. Narrative Scanner (Gemini bias_check) — detect coordinated messaging
  5. Correlation Engine (rule-based + Three Musketeers) — multi-signal w/ salience
  6. Correlation Decay — age out stale unreinforced links
  7. Omission Hunter (Grok research) — find what's missing
  8. Publish granular findings to Memory Cortex
"""
import json
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, update

from db.session import get_db
from db.schema import events, analyses

logger = logging.getLogger("cia.pipeline")


def _now():
    return datetime.now(timezone.utc)


def _save_analysis(event_id, analysis_type, result, analyst, model=None, provider=None, cost=None):
    """Save an analysis result to the DB."""
    engine = get_db()
    with engine.begin() as conn:
        conn.execute(analyses.insert().values(
            id=str(uuid.uuid4()),
            event_id=event_id,
            analysis_type=analysis_type,
            result_json=json.dumps(result),
            analyst=analyst,
            model_used=model,
            provider_used=provider,
            cost_usd=cost,
            created_at=_now(),
        ))


def _publish_to_memory(mc, category: str, text: str, context: dict, tags: list):
    """Publish a granular insight to Memory Cortex."""
    try:
        mc.publish_insight(
            text, context=context,
            tier="PROJECT", tier_name="cia_intel", entity="basement_productions",
            tags=["cia_intel", category] + tags,
        )
    except Exception:
        pass


def run_full_analysis() -> dict:
    """
    Run the complete analysis pipeline on current events.
    Called daily or on-demand.

    Optimized order: source validation → propaganda → provenance →
    narrative → correlation → decay → omission → memory → brief
    """
    engine = get_db()
    results = {
        "started_at": _now().isoformat(),
        "steps": {},
        "total_cost_usd": 0.0,
        "errors": [],
    }

    # Load current events
    with engine.connect() as conn:
        event_rows = conn.execute(
            select(events)
            .where(events.c.dismissed == False)
            .order_by(events.c.last_updated.desc())
            .limit(100)
        ).mappings().all()
    events_data = [dict(e) for e in event_rows]

    if not events_data:
        results["steps"]["note"] = "No events to analyze"
        return results

    # Use persistent MemoryClient from app.state if available, else create one
    mc = None
    try:
        from main import app
        mc = getattr(app.state, "memory_client", None)
    except Exception:
        pass
    if mc is None:
        try:
            import sys, os
            _pt = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
            if _pt not in sys.path:
                sys.path.insert(0, _pt)
            from memory.client import MemoryClient
            mc = MemoryClient("cia_intel")
        except Exception:
            pass

    # ── Pre-analysis: inject cross-domain context from entire ecosystem ─────
    # Uses the unified ecosystem query (cortex + project brain + CIA history).
    # Zero API cost — pure local SQLite reads + FAISS search.
    try:
        import requests
        eco_resp = requests.get(
            "http://localhost:8101/query/ecosystem",
            params={
                "q": "market volatility geopolitical patterns propaganda "
                     "coordinated messaging editorial trends conflict",
                "k": 10,
                "sources": "cortex,brain",  # skip CIA (we ARE the CIA)
            },
            timeout=15,
        )
        if eco_resp.status_code == 200:
            eco_data = eco_resp.json()
            eco_results = eco_data.get("results", [])
            if eco_results:
                context_lines = []
                for r in eco_results:
                    src = r.get("source", "?")
                    context_lines.append(f"[{src}] {r['text'][:200]}")
                results["cross_domain_context"] = (
                    "── Cross-Domain Intelligence (Ecosystem Query) ──\n"
                    + "\n".join(context_lines)
                )
                logger.info("Injected %d ecosystem context items into pipeline", len(eco_results))
    except Exception as e:
        logger.debug("Ecosystem context injection failed (non-fatal): %s", e)

    # ── Step 1: Source Validator (FIRST — enriches all downstream) ──────────
    try:
        from services.analysts.source_validator import validate_sources
        validation_result = validate_sources(events_data)
        results["steps"]["source_validator"] = {
            "events_validated": len(validation_result.get("validations", [])),
            "assessment": validation_result.get("assessment", "")[:300],
            "cost_usd": validation_result.get("cost_usd", 0),
        }
        results["total_cost_usd"] += validation_result.get("cost_usd", 0)

        _save_analysis(
            None, "source_validation", validation_result,
            "source_validator",
            validation_result.get("model_used"),
            validation_result.get("provider_used"),
            validation_result.get("cost_usd"),
        )
        logger.info("Step 1 Source Validator: %d validated",
                    len(validation_result.get('validations', [])))

        if mc:
            _publish_to_memory(mc, "source_validation",
                f"Source validation: {len(validation_result.get('validations', []))} events checked",
                {"validations": len(validation_result.get("validations", []))},
                ["source_validation"])
    except Exception as e:
        results["errors"].append(f"source_validator: {e}")
        logger.error("Pipeline step error", exc_info=True)

    # ── Step 2: Propaganda Detector (early — flags before correlation) ──────
    try:
        from services.analysts.propaganda_detector import detect_propaganda
        propaganda_result = detect_propaganda()
        results["steps"]["propaganda_detector"] = {
            "total_flagged": propaganda_result.get("total_flagged", 0),
            "state_media_echoes": len(propaganda_result.get("state_media_echoes", [])),
            "gov_press_as_news": len(propaganda_result.get("gov_press_as_news", [])),
        }

        _save_analysis(
            None, "propaganda_check", propaganda_result,
            "propaganda_detector",
        )
        logger.info("Step 2 Propaganda Detector: %d flagged",
                    propaganda_result.get('total_flagged', 0))

        if mc and propaganda_result.get("total_flagged", 0) > 0:
            _publish_to_memory(mc, "propaganda",
                f"Propaganda detected: {propaganda_result.get('total_flagged', 0)} flagged — "
                f"{len(propaganda_result.get('state_media_echoes', []))} state media echoes, "
                f"{len(propaganda_result.get('gov_press_as_news', []))} gov press as news",
                {"state_media_echoes": len(propaganda_result.get("state_media_echoes", [])),
                 "gov_press_as_news": len(propaganda_result.get("gov_press_as_news", []))},
                ["propaganda", "state_media"])
    except Exception as e:
        results["errors"].append(f"propaganda_detector: {e}")
        logger.error("Pipeline step error", exc_info=True)

    # ── Step 3: Provenance Analyzer (before correlations — enriches data) ──
    try:
        from services.analysts.provenance_analyzer import analyze_top_events
        prov_result = analyze_top_events(max_events=10, min_articles=2)
        results["steps"]["provenance_analyzer"] = {
            "events_analyzed": prov_result.get("analyzed", 0),
            "cost_usd": prov_result.get("total_cost_usd", 0),
        }
        results["total_cost_usd"] += prov_result.get("total_cost_usd", 0)
        logger.info("Step 3 Provenance Analyzer: %d events traced",
                    prov_result.get('analyzed', 0))

        if mc:
            for ev in prov_result.get("events", []):
                if ev.get("spin_detected"):
                    _publish_to_memory(mc, "provenance",
                        f"Spin detected in '{ev.get('summary', '')[:80]}' — "
                        f"primary source: {ev.get('primary_source_type', '?')}",
                        {"event_id": ev.get("event_id"), "primary_source_type": ev.get("primary_source_type")},
                        ["provenance", "spin_detected"])
    except Exception as e:
        results["errors"].append(f"provenance_analyzer: {e}")
        logger.error("Pipeline step error", exc_info=True)

    # ── Step 4: Narrative Scanner (with source + propaganda context) ────────
    try:
        from services.analysts.narrative_scanner import scan_narratives
        narrative_result = scan_narratives(events_data)
        results["steps"]["narrative_scanner"] = {
            "patterns_found": len(narrative_result.get("patterns", [])),
            "assessment": narrative_result.get("assessment", "")[:300],
            "cost_usd": narrative_result.get("cost_usd", 0),
        }
        results["total_cost_usd"] += narrative_result.get("cost_usd", 0)

        _save_analysis(
            None, "narrative_scan", narrative_result,
            "narrative_scanner",
            narrative_result.get("model_used"),
            narrative_result.get("provider_used"),
            narrative_result.get("cost_usd"),
        )
        logger.info("Step 4 Narrative Scanner: %d patterns",
                    len(narrative_result.get('patterns', [])))

        if mc and narrative_result.get("patterns"):
            _publish_to_memory(mc, "narrative",
                f"Coordinated messaging: {len(narrative_result['patterns'])} patterns detected",
                {"patterns": len(narrative_result["patterns"])},
                ["narrative", "coordinated_messaging"])
    except Exception as e:
        results["errors"].append(f"narrative_scanner: {e}")
        logger.error("Pipeline step error", exc_info=True)

    # ── Step 5: Correlation Engine (rule-based, multi-signal) ──────────────
    try:
        from services.analysts.correlation_engine import find_correlations_rule_based
        corr_result = find_correlations_rule_based()
        results["steps"]["correlation_engine_rules"] = corr_result
        logger.info("Step 5a Correlation Engine (rules): %d confirmed, %d provisional",
                    corr_result.get('confirmed', 0),
                    corr_result.get('provisional', 0))

        if mc and corr_result.get("correlations_found", 0) > 0:
            _publish_to_memory(mc, "correlations",
                f"Correlations: {corr_result.get('confirmed', 0)} confirmed, "
                f"{corr_result.get('provisional', 0)} provisional "
                f"(entity salience filtered {len(corr_result.get('high_frequency_entities', []))} common entities)",
                {"confirmed": corr_result.get("confirmed", 0),
                 "provisional": corr_result.get("provisional", 0),
                 "by_type": corr_result.get("by_type", {})},
                ["correlations", "rule_based"])
    except Exception as e:
        results["errors"].append(f"correlation_engine_rules: {e}")
        logger.error("Pipeline step error", exc_info=True)

    # ── Step 5b: Correlation Engine (AI — Three Musketeers) ────────────────
    try:
        from services.analysts.correlation_engine import find_correlations_ai
        ai_corr_result = find_correlations_ai(max_events=30)
        results["steps"]["correlation_engine_ai"] = ai_corr_result
        results["total_cost_usd"] += ai_corr_result.get("cost_usd", 0)
        logger.info("Step 5b Correlation Engine (AI): %d found",
                    ai_corr_result.get('correlations_found', 0))
    except Exception as e:
        results["errors"].append(f"correlation_engine_ai: {e}")
        logger.error("Pipeline step error", exc_info=True)

    # ── Step 5.5: Generate hypotheses from confirmed correlations ──────────
    try:
        import os
        _pt_root = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
        from memory.hypothesis import formulate_from_correlation, store_hypothesis, Hypothesis
        from db.schema import correlations as corr_table, events as ev_table

        # Get recently confirmed correlations
        with engine.connect() as conn:
            recent_corrs = conn.execute(
                select(corr_table)
                .where(corr_table.c.status == "confirmed")
                .order_by(corr_table.c.discovered_at.desc())
                .limit(10)
            ).mappings().all()

        hyps_generated = 0
        # Use MASTER store for hypothesis storage
        master_db = os.path.join(_pt_root, "data", "memory", "master.db")

        for corr in recent_corrs:
            corr = dict(corr)
            # Get event summaries
            with engine.connect() as conn:
                ev_a = conn.execute(
                    select(ev_table.c.summary).where(ev_table.c.id == corr["event_a_id"])
                ).scalar()
                ev_b = conn.execute(
                    select(ev_table.c.summary).where(ev_table.c.id == corr["event_b_id"])
                ).scalar()

            if not ev_a or not ev_b:
                continue

            hyps = formulate_from_correlation(
                event_a_summary=ev_a[:200],
                event_b_summary=ev_b[:200],
                correlation_type=corr.get("correlation_type", "thematic"),
                confidence=corr.get("confidence", 0.5),
                domain="geopolitical",
            )

            for hyp in hyps:
                hyp.source_service = "cia_intel"
                try:
                    store_hypothesis(master_db, hyp)
                    hyps_generated += 1
                except Exception:
                    pass

        results["steps"]["hypothesis_generation"] = {
            "correlations_checked": len(recent_corrs),
            "hypotheses_generated": hyps_generated,
        }
        logger.info("Step 5.5 Hypothesis Generation: %d from %d correlations",
                    hyps_generated, len(recent_corrs))

        if mc and hyps_generated > 0:
            _publish_to_memory(mc, "hypothesis",
                f"Generated {hyps_generated} hypotheses from {len(recent_corrs)} confirmed correlations",
                {"hypotheses_generated": hyps_generated},
                ["hypothesis", "correlation"])
    except Exception as e:
        results["errors"].append(f"hypothesis_generation: {e}")
        logger.error("Pipeline step error", exc_info=True)

    # ── Step 5.6: Generate assumptions from high-significance events ────────
    try:
        import os as _os
        _pt_root2 = _os.path.normpath(_os.path.join(_os.path.dirname(__file__), "..", ".."))
        from memory.assumption import Assumption, store_assumption

        master_db = _os.path.join(_pt_root2, "data", "memory", "master.db")

        # Find high-significance events to create assumptions from
        # Focus on events with multi-source corroboration or high-impact categories
        high_sig_events = [
            e for e in events_data
            if e.get("source_count", 1) >= 2
            and e.get("category") in ("military", "financial", "political")
        ][:10]

        asms_created = 0
        for ev in high_sig_events:
            summary = ev.get("summary", "")
            if len(summary) < 30:
                continue

            asm = Assumption(
                statement=summary[:300],
                provenance="event",
                provenance_id=ev.get("id", ""),
                provenance_detail=f"CIA Intel event ({ev.get('category', '?')}, "
                                  f"{ev.get('source_count', 1)} sources)",
                domain="geopolitical" if ev.get("category") != "financial" else "market",
                source_service="cia_intel",
                max_age_hours=168.0,  # 7 days
                tags=json.dumps([ev.get("category", ""), "cia_intel"]),
            )
            try:
                store_assumption(master_db, asm)
                asms_created += 1
            except Exception:
                pass

        results["steps"]["assumption_generation"] = {
            "high_significance_events": len(high_sig_events),
            "assumptions_created": asms_created,
        }
        logger.info("Step 5.6 Assumption Matrix: %d from %d events",
                    asms_created, len(high_sig_events))

        if mc and asms_created > 0:
            _publish_to_memory(mc, "assumption",
                f"Created {asms_created} assumptions from {len(high_sig_events)} high-significance events",
                {"assumptions_created": asms_created},
                ["assumption", "wave_state"])
    except Exception as e:
        results["errors"].append(f"assumption_generation: {e}")
        logger.error("Pipeline step error", exc_info=True)

    # ── Step 6: Correlation Decay ──────────────────────────────────────────
    try:
        from services.analysts.correlation_engine import decay_correlations
        decay_result = decay_correlations()
        results["steps"]["correlation_decay"] = decay_result
        logger.info("Step 6 Correlation Decay: %d decayed, %d archived",
                    decay_result.get('decayed', 0),
                    decay_result.get('archived', 0))
    except Exception as e:
        results["errors"].append(f"correlation_decay: {e}")
        logger.error("Pipeline step error", exc_info=True)

    # ── Step 7: Omission Hunter (last — benefits from all prior context) ───
    try:
        from services.analysts.omission_hunter import hunt_omissions
        omission_result = hunt_omissions(events_data)
        results["steps"]["omission_hunter"] = {
            "omissions_found": len(omission_result.get("omissions", [])),
            "assessment": omission_result.get("assessment", "")[:300],
            "cost_usd": omission_result.get("cost_usd", 0),
        }
        results["total_cost_usd"] += omission_result.get("cost_usd", 0)

        _save_analysis(
            None, "omission_hunt", omission_result,
            "omission_hunter",
            omission_result.get("model_used"),
            omission_result.get("provider_used"),
            omission_result.get("cost_usd"),
        )
        logger.info("Step 7 Omission Hunter: %d omissions",
                    len(omission_result.get('omissions', [])))

        if mc and omission_result.get("omissions"):
            _publish_to_memory(mc, "omissions",
                f"Coverage gaps: {len(omission_result['omissions'])} omissions found",
                {"omissions": len(omission_result["omissions"])},
                ["omissions", "coverage_gaps"])
    except Exception as e:
        results["errors"].append(f"omission_hunter: {e}")
        logger.error("Pipeline step error", exc_info=True)

    # ── Finalize ───────────────────────────────────────────────────────────
    results["completed_at"] = _now().isoformat()
    logger.info("Full analysis complete. Cost: $%.4f", results['total_cost_usd'])

    # Publish cycle summary to Memory Cortex
    if mc:
        _publish_to_memory(mc, "analysis_cycle",
            f"CIA Intel daily cycle: {len(events_data)} events, "
            f"cost=${results['total_cost_usd']:.4f}, "
            f"{len(results['errors'])} errors",
            {"steps": list(results["steps"].keys()), "errors": results["errors"],
             "events_analyzed": len(events_data), "cost": results["total_cost_usd"]},
            ["analysis_cycle", "daily"])

    # Record pipeline completion outcome
    if mc:
        try:
            mc.publish_insight(
                f"CIA Intel pipeline COMPLETED: {len(events_data)} events analyzed, "
                f"{len(results['errors'])} errors, cost=${results['total_cost_usd']:.4f}",
                context={"events_analyzed": len(events_data),
                         "errors": len(results["errors"]),
                         "cost": results["total_cost_usd"],
                         "steps_completed": list(results["steps"].keys())},
                tier="PROJECT", tier_name="cia_intel",
                entity="basement_productions",
                tags=["pipeline_complete", "outcome"],
                confidence=0.9,
            )
        except Exception:
            pass

    return results
