"""
AI Audit Department — Audits Router

POST /audit                      — submit document for full AI audit chain
GET  /audits                     — list audit runs (with optional filters)
GET  /audit/{id}                 — full run detail: status + findings + report
GET  /audit/{id}/report          — just the synthesized report
POST /audit/{id}/approved        — Approval Hub callback on Jonathan approve
DELETE /audit/{id}               — archive/delete an audit run
GET  /usage                      — AI cost summary across all audit runs
"""
import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, update, delete, desc, func

from db.session import get_db
from db.schema import audit_runs, audit_findings, audit_reports
from services.pipeline import run_audit_pipeline

logger = logging.getLogger("ai_audit")

# Living Memory integration
try:
    import sys, os
    _pt = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if _pt not in sys.path:
        sys.path.insert(0, _pt)
    from memory.client import MemoryClient
    _mc = MemoryClient("ai_audit")
except Exception:
    _mc = None

VALID_ENTITIES = {"wiggleworm", "dengjen", "lizard_brain", "basement_productions"}
VALID_DOC_TYPES = {"contract", "content", "financial_report", "general"}

router = APIRouter()


def _now():
    return datetime.now(timezone.utc)


class AuditRequest(BaseModel):
    entity: str
    doc_type: str           # contract | content | financial_report | general
    subject: str            # title / description
    content: str            # full text to audit
    triggered_by: Optional[str] = "manual"


class ApprovalCallback(BaseModel):
    proposal_id: Optional[str] = None
    reviewer_comment: Optional[str] = None


@router.post("/audit", status_code=202)
def submit_audit(req: AuditRequest):
    """
    Submit content for a full AI audit (accuracy + bias + slant + synthesis).
    Returns immediately with run_id. Poll GET /audit/{id} for status.
    """
    if req.entity not in VALID_ENTITIES:
        raise HTTPException(400, f"Unknown entity '{req.entity}'")
    if req.doc_type not in VALID_DOC_TYPES:
        raise HTTPException(400, f"Unknown doc_type '{req.doc_type}'. Valid: {sorted(VALID_DOC_TYPES)}")
    if not req.content.strip():
        raise HTTPException(400, "content must not be empty")

    run_id = str(uuid.uuid4())
    now = _now()

    with get_db().begin() as conn:
        conn.execute(audit_runs.insert().values(
            id=run_id,
            entity=req.entity,
            doc_type=req.doc_type,
            subject=req.subject.strip(),
            content=req.content,
            status="pending",
            triggered_by=req.triggered_by,
            created_at=now,
        ))

    # Kick off pipeline in background thread
    t = threading.Thread(target=run_audit_pipeline, args=(run_id,), daemon=True)
    t.start()

    return {
        "run_id":    run_id,
        "status":    "pending",
        "entity":    req.entity,
        "doc_type":  req.doc_type,
        "subject":   req.subject,
        "message":   "Audit pipeline started. Poll GET /audit/{id} for status.",
    }


@router.get("/audits")
def list_audits(
    entity:    Optional[str] = Query(None),
    status:    Optional[str] = Query(None),
    doc_type:  Optional[str] = Query(None),
    risk_level:Optional[str] = Query(None),
    limit:     int = Query(50, ge=1, le=500),
    offset:    int = Query(0, ge=0),
):
    stmt = (
        select(audit_runs)
        .order_by(desc(audit_runs.c.created_at))
        .limit(limit).offset(offset)
    )
    if entity:    stmt = stmt.where(audit_runs.c.entity == entity)
    if status:    stmt = stmt.where(audit_runs.c.status == status)
    if doc_type:  stmt = stmt.where(audit_runs.c.doc_type == doc_type)
    if risk_level:stmt = stmt.where(audit_runs.c.risk_level == risk_level)

    with get_db().connect() as conn:
        rows = conn.execute(stmt).mappings().all()

    return {"count": len(rows), "audits": [_fmt_run(r) for r in rows]}


@router.get("/audit/{run_id}")
def get_audit(run_id: str):
    """Full audit detail: run info + all reviewer findings + synthesized report."""
    with get_db().connect() as conn:
        run = conn.execute(
            select(audit_runs).where(audit_runs.c.id == run_id)
        ).mappings().first()
        if not run:
            raise HTTPException(404, "Audit run not found")

        findings = conn.execute(
            select(audit_findings)
            .where(audit_findings.c.run_id == run_id)
            .order_by(audit_findings.c.created_at)
        ).mappings().all()

        report = conn.execute(
            select(audit_reports).where(audit_reports.c.run_id == run_id)
        ).mappings().first()

    result = _fmt_run(run)
    result["findings"] = [_fmt_finding(f) for f in findings]
    result["report"] = _fmt_report(report) if report else None
    return result


@router.get("/audit/{run_id}/report")
def get_audit_report(run_id: str):
    """Return just the synthesized report for a completed audit."""
    with get_db().connect() as conn:
        run = conn.execute(
            select(audit_runs).where(audit_runs.c.id == run_id)
        ).mappings().first()
        if not run:
            raise HTTPException(404, "Audit run not found")
        if run["status"] not in ("complete",):
            raise HTTPException(409, f"Audit is '{run['status']}' — report only available on complete audits")

        report = conn.execute(
            select(audit_reports).where(audit_reports.c.run_id == run_id)
        ).mappings().first()

    if not report:
        raise HTTPException(404, "Report not found")
    return _fmt_report(report)


@router.post("/audit/{run_id}/approved")
def approval_callback(run_id: str, body: ApprovalCallback = None):
    """Called by Approval Hub routing engine when Jonathan approves the audit report."""
    with get_db().connect() as conn:
        run = conn.execute(
            select(audit_runs).where(audit_runs.c.id == run_id)
        ).mappings().first()
    if not run:
        raise HTTPException(404, "Audit run not found")

    with get_db().begin() as conn:
        conn.execute(update(audit_runs).where(audit_runs.c.id == run_id).values(
            jonathan_approved=True,
        ))

    # Publish to Living Memory + record outcome
    if _mc:
        try:
            _mc.publish_insight(
                f"Audit APPROVED by Jonathan: {run['subject']} ({run['entity']}) "
                f"doc_type={run['doc_type']} risk_level={run['risk_level']}",
                context={"entity": run["entity"], "doc_type": run["doc_type"],
                         "subject": run["subject"], "risk_level": run["risk_level"],
                         "comment": body.reviewer_comment if body else None},
                tier="PROJECT", tier_name="ai_audit", entity="wiggleworm",
                tags=["audit_approved", run["entity"], run["doc_type"]],
            )
            # Record outcome so Cortex tracks audit confirmation rates
            _mc.publish_outcome(
                memory_uuid=run_id,
                outcome_type="confirmed",
                score=1.0,
                details=f"risk_level={run['risk_level']} comment={body.reviewer_comment if body else ''}",
                tier="PROJECT", tier_name="ai_audit",
            )
        except Exception:
            pass

    return {"run_id": run_id, "status": "jonathan_approved",
            "comment": body.reviewer_comment if body else None}


@router.delete("/audit/{run_id}", status_code=204)
def delete_audit(run_id: str):
    """Remove an audit run and all its findings/report."""
    with get_db().begin() as conn:
        conn.execute(delete(audit_findings).where(audit_findings.c.run_id == run_id))
        conn.execute(delete(audit_reports).where(audit_reports.c.run_id == run_id))
        conn.execute(delete(audit_runs).where(audit_runs.c.id == run_id))


@router.get("/usage")
def get_usage(
    entity: Optional[str] = Query(None),
):
    """AI cost summary across all audit findings."""
    stmt = select(
        audit_findings.c.entity if False else audit_runs.c.entity,
        func.sum(audit_findings.c.cost_usd).label("total_cost"),
        func.count(audit_findings.c.id).label("calls"),
        func.sum(
            (audit_findings.c.verdict == "fail").cast(
                audit_findings.c.cost_usd.type
            )
        ).label("fail_count"),
    )
    # Actually just query findings joined with runs
    with get_db().connect() as conn:
        # Simple: get all findings grouped by entity
        rows = conn.execute(
            select(
                audit_runs.c.entity,
                audit_findings.c.provider_used,
                func.count(audit_findings.c.id).label("calls"),
                func.sum(audit_findings.c.cost_usd).label("total_cost"),
            )
            .join(audit_runs, audit_findings.c.run_id == audit_runs.c.id)
            .group_by(audit_runs.c.entity, audit_findings.c.provider_used)
            .order_by(desc("total_cost"))
        ).mappings().all()

        total = conn.execute(
            select(func.sum(audit_findings.c.cost_usd))
        ).scalar() or 0.0

        run_counts = conn.execute(
            select(
                audit_runs.c.entity,
                audit_runs.c.risk_level,
                func.count(audit_runs.c.id).label("count"),
            )
            .where(audit_runs.c.status == "complete")
            .group_by(audit_runs.c.entity, audit_runs.c.risk_level)
        ).mappings().all()

    return {
        "total_cost_usd": round(total, 6),
        "by_entity_provider": [
            {"entity": r["entity"], "provider": r["provider_used"],
             "calls": r["calls"], "cost_usd": round(r["total_cost"] or 0.0, 6)}
            for r in rows
        ],
        "risk_distribution": [
            {"entity": r["entity"], "risk_level": r["risk_level"], "count": r["count"]}
            for r in run_counts
        ],
    }


# ── Formatters ────────────────────────────────────────────────────────────────

def _fmt_run(row) -> dict:
    return {
        "id":                   row["id"],
        "entity":               row["entity"],
        "doc_type":             row["doc_type"],
        "subject":              row["subject"],
        "status":               row["status"],
        "risk_level":           row["risk_level"],
        "approval_proposal_id": row["approval_proposal_id"],
        "jonathan_approved":    row["jonathan_approved"],
        "triggered_by":         row["triggered_by"],
        "created_at":           row["created_at"].isoformat() if row["created_at"] else None,
        "started_at":           row["started_at"].isoformat() if row["started_at"] else None,
        "completed_at":         row["completed_at"].isoformat() if row["completed_at"] else None,
        "error":                row["error"],
    }


def _fmt_finding(row) -> dict:
    return {
        "id":            row["id"],
        "reviewer":      row["reviewer"],
        "task_type":     row["task_type"],
        "verdict":       row["verdict"],
        "score":         row["score"],
        "summary":       row["summary"],
        "flagged_items": json.loads(row["flagged_items"] or "[]"),
        "model_used":    row["model_used"],
        "provider_used": row["provider_used"],
        "fallback_used": row["fallback_used"],
        "cost_usd":      row["cost_usd"],
        "created_at":    row["created_at"].isoformat() if row["created_at"] else None,
    }


def _fmt_report(row) -> dict:
    return {
        "id":                row["id"],
        "run_id":            row["run_id"],
        "risk_level":        row["risk_level"],
        "summary":           row["summary"],
        "key_concerns":      json.loads(row["key_concerns"] or "[]"),
        "recommendation":    row["recommendation"],
        "reviewer_verdicts": json.loads(row["reviewer_verdicts"] or "{}"),
        "total_cost_usd":    row["total_cost_usd"],
        "created_at":        row["created_at"].isoformat() if row["created_at"] else None,
    }
