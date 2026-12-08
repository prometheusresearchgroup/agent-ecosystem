"""
AI Audit Department — Pipeline Orchestrator

run_audit_pipeline(run_id) runs in a background thread:
  1. accuracy_reviewer  (Claude/analyze)
  2. bias_reviewer      (Gemini/bias_check)
  3. slant_reviewer     (Grok/research)
  4. lead_synthesizer   (Claude/coordinate)
  5. Save report to DB
  6. Post report to Approval Hub for Jonathan's sign-off
"""
import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, update

from db.session import get_db
from db.schema import audit_runs, audit_findings, audit_reports
from services.reviewers import (
    accuracy_reviewer, bias_reviewer, slant_reviewer, lead_synthesizer
)

APPROVAL_HUB_URL = "http://localhost:8096"
AI_AUDIT_URL     = "http://localhost:8099"


def _now():
    return datetime.now(timezone.utc)


def _post_to_hub(url: str, data: dict, timeout: int = 5) -> dict:
    import urllib.request
    payload = json.dumps(data).encode()
    req = urllib.request.Request(
        url, data=payload,
        headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def _save_finding(run_id: str, finding: dict):
    with get_db().begin() as conn:
        conn.execute(audit_findings.insert().values(
            id=str(uuid.uuid4()),
            run_id=run_id,
            reviewer=finding["reviewer"],
            task_type=finding["task_type"],
            verdict=finding["verdict"],
            score=finding.get("score"),
            summary=finding.get("summary"),
            flagged_items=json.dumps(finding.get("flagged_items", [])),
            raw_response=finding.get("raw_response"),
            model_used=finding.get("model_used"),
            provider_used=finding.get("provider_used"),
            fallback_used=bool(finding.get("fallback_used", False)),
            cost_usd=finding.get("cost_usd"),
            created_at=_now(),
        ))


def run_audit_pipeline(run_id: str):
    """
    Runs the full audit chain for run_id.
    Called from a background thread — does NOT raise exceptions to caller.
    """
    try:
        # Load the run
        with get_db().connect() as conn:
            run = conn.execute(
                select(audit_runs).where(audit_runs.c.id == run_id)
            ).mappings().first()
        if not run:
            return
        run = dict(run)

        # Mark running
        with get_db().begin() as conn:
            conn.execute(update(audit_runs).where(audit_runs.c.id == run_id).values(
                status="running", started_at=_now()
            ))

        entity   = run["entity"]
        doc_type = run["doc_type"]
        subject  = run["subject"]
        content  = run["content"]

        # ── Step 1: Three Reviewers (run sequentially) ──────────────────────────
        accuracy = accuracy_reviewer(entity, doc_type, subject, content)
        _save_finding(run_id, accuracy)

        bias = bias_reviewer(entity, doc_type, subject, content)
        _save_finding(run_id, bias)

        slant = slant_reviewer(entity, doc_type, subject, content)
        _save_finding(run_id, slant)

        # ── Step 2: Lead Synthesis ──────────────────────────────────────────────
        synthesis = lead_synthesizer(entity, subject, accuracy, bias, slant)

        total_cost = sum(
            f.get("cost_usd") or 0.0
            for f in [accuracy, bias, slant]
        ) + (synthesis.get("cost_usd") or 0.0)

        reviewer_verdicts = json.dumps({
            "accuracy": {"verdict": accuracy["verdict"], "score": accuracy.get("score")},
            "bias":     {"verdict": bias["verdict"],     "score": bias.get("score")},
            "slant":    {"verdict": slant["verdict"],    "score": slant.get("score")},
        })

        # ── Step 3: Save report ─────────────────────────────────────────────────
        report_id = str(uuid.uuid4())
        with get_db().begin() as conn:
            conn.execute(audit_reports.insert().values(
                id=report_id,
                run_id=run_id,
                risk_level=synthesis["risk_level"],
                summary=synthesis["summary"],
                key_concerns=json.dumps(synthesis.get("key_concerns", [])),
                recommendation=synthesis.get("recommendation"),
                reviewer_verdicts=reviewer_verdicts,
                total_cost_usd=round(total_cost, 8),
                full_synthesis=synthesis.get("raw_response"),
                created_at=_now(),
            ))

        # ── Step 4: Update run ──────────────────────────────────────────────────
        with get_db().begin() as conn:
            conn.execute(update(audit_runs).where(audit_runs.c.id == run_id).values(
                status="complete",
                risk_level=synthesis["risk_level"],
                completed_at=_now(),
            ))

        # ── Step 4b: Publish to Living Memory ─────────────────────────────────
        try:
            import sys, os
            _pt = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
            if _pt not in sys.path:
                sys.path.insert(0, _pt)
            from memory.client import MemoryClient
            _mc = MemoryClient("ai_audit")
            _mc.publish_insight(
                f"Audit completed: {subject} ({entity}/{doc_type}) risk={synthesis['risk_level']} — "
                f"{synthesis.get('summary', '')[:200]}",
                context={"entity": entity, "doc_type": doc_type, "subject": subject,
                         "risk_level": synthesis["risk_level"],
                         "accuracy_verdict": accuracy["verdict"],
                         "bias_verdict": bias["verdict"], "slant_verdict": slant["verdict"],
                         "cost_usd": round(total_cost, 4)},
                tier="PROJECT", tier_name="ai_audit", entity="wiggleworm",
                tags=["audit_complete", entity, doc_type, synthesis["risk_level"]],
            )
        except Exception:
            pass

        # ── Step 5: Post to Approval Hub ────────────────────────────────────────
        risk_emoji = {"low": "🟢", "medium": "🟡", "high": "🔴", "critical": "🚨"}.get(
            synthesis["risk_level"], "⚪"
        )
        draft_content = json.dumps({
            "audit_run_id":  run_id,
            "entity":        entity,
            "doc_type":      doc_type,
            "subject":       subject,
            "risk_level":    synthesis["risk_level"],
            "summary":       synthesis["summary"],
            "key_concerns":  synthesis.get("key_concerns", []),
            "recommendation":synthesis.get("recommendation"),
            "reviewer_verdicts": json.loads(reviewer_verdicts),
            "total_cost_usd":    round(total_cost, 8),
            "detail_url":    f"{AI_AUDIT_URL}/audit/{run_id}",
        })

        destination = json.dumps({
            "type": "http_post",
            "url":  f"{AI_AUDIT_URL}/audit/{run_id}/approved",
        })

        try:
            result = _post_to_hub(f"{APPROVAL_HUB_URL}/propose", {
                "entity":        entity,
                "bot_name":      "ai_audit",
                "output_type":   "audit_report",
                "draft_content": draft_content,
                "destination":   destination,
            })
            proposal_id = result.get("proposal_id")
            if proposal_id:
                with get_db().begin() as conn:
                    conn.execute(update(audit_runs).where(audit_runs.c.id == run_id).values(
                        approval_proposal_id=proposal_id
                    ))
        except Exception as hub_err:
            print(f"[AI Audit] Warning: could not post to Approval Hub: {hub_err}")

    except Exception as e:
        print(f"[AI Audit] Pipeline error for run {run_id}: {e}")
        try:
            with get_db().begin() as conn:
                conn.execute(update(audit_runs).where(audit_runs.c.id == run_id).values(
                    status="failed", error=str(e), completed_at=_now()
                ))
        except Exception:
            pass
