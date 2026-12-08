"""CIA Intel — Brief lifecycle endpoints."""
import json
import logging
import threading
from typing import Optional
from datetime import datetime, timezone

logger = logging.getLogger("cia.briefs")

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse
from sqlalchemy import select, update, func, desc

from db.session import get_db
from db.schema import intel_briefs

# Living Memory — outcome recording for briefs
_mc_briefs = None
try:
    import sys as _sys, os
    _pt = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if _pt not in _sys.path:
        _sys.path.insert(0, _pt)
    from memory.client import MemoryClient
    _mc_briefs = MemoryClient("cia_intel")
except Exception:
    pass

router = APIRouter(prefix="/briefs")

APPROVAL_HUB_URL = "http://localhost:8096"
CIA_INTEL_URL = "http://localhost:8102"


@router.get("")
def list_briefs(
    status: Optional[str] = None,
    limit: int = Query(20, le=100),
):
    engine = get_db()
    q = select(intel_briefs).order_by(desc(intel_briefs.c.created_at)).limit(limit)
    if status:
        q = q.where(intel_briefs.c.status == status)

    with engine.connect() as conn:
        rows = conn.execute(q).mappings().all()
    return {"briefs": [dict(r) for r in rows]}


@router.get("/{brief_id}")
def get_brief(brief_id: str):
    engine = get_db()
    with engine.connect() as conn:
        row = conn.execute(
            select(intel_briefs).where(intel_briefs.c.id == brief_id)
        ).mappings().first()
    if not row:
        raise HTTPException(404, "Brief not found")
    result = dict(row)
    if result.get("brief_json"):
        try:
            result["brief"] = json.loads(result["brief_json"])
        except (json.JSONDecodeError, TypeError):
            result["brief"] = None
            result["brief_parse_error"] = "Brief JSON is corrupted or truncated"
    return result


@router.get("/{brief_id}/report", response_class=HTMLResponse)
def get_report(brief_id: str):
    """Get the rendered HTML intel report."""
    engine = get_db()
    with engine.connect() as conn:
        row = conn.execute(
            select(intel_briefs).where(intel_briefs.c.id == brief_id)
        ).mappings().first()
    if not row:
        raise HTTPException(404, "Brief not found")

    if row.get("report_html"):
        return row["report_html"]

    # Generate on the fly
    from services.report_compiler import generate_report_html
    html = generate_report_html(brief_id)

    # Cache it
    with engine.begin() as conn:
        conn.execute(update(intel_briefs).where(intel_briefs.c.id == brief_id).values(
            report_html=html,
        ))

    return html


@router.get("/{brief_id}/map", response_class=HTMLResponse)
def get_map(brief_id: str):
    """Get the standalone Leaflet.js intelligence map."""
    engine = get_db()
    with engine.connect() as conn:
        row = conn.execute(
            select(intel_briefs).where(intel_briefs.c.id == brief_id)
        ).mappings().first()
    if not row:
        raise HTTPException(404, "Brief not found")

    if row.get("map_html"):
        return row["map_html"]

    from services.report_compiler import generate_map_html
    html = generate_map_html(brief_id)

    with engine.begin() as conn:
        conn.execute(update(intel_briefs).where(intel_briefs.c.id == brief_id).values(
            map_html=html,
        ))

    return html


@router.get("/{brief_id}/x-thread")
def get_x_thread(brief_id: str):
    """Get the X thread draft."""
    engine = get_db()
    with engine.connect() as conn:
        row = conn.execute(
            select(intel_briefs).where(intel_briefs.c.id == brief_id)
        ).mappings().first()
    if not row:
        raise HTTPException(404, "Brief not found")

    if row.get("x_thread_json"):
        return {"tweets": json.loads(row["x_thread_json"])}

    from services.report_compiler import generate_x_thread
    tweets = generate_x_thread(brief_id)

    with engine.begin() as conn:
        conn.execute(update(intel_briefs).where(intel_briefs.c.id == brief_id).values(
            x_thread_json=json.dumps(tweets),
        ))

    return {"tweets": tweets}


@router.post("/compile")
def compile_new_brief():
    """Compile a new weekly intel brief. Runs in background."""
    from services.brief_compiler import compile_brief

    _result = {}

    def _run():
        try:
            _result.update(compile_brief())
            # Submit to Approval Hub
            _submit_for_approval(_result.get("brief_id"))
        except Exception as e:
            logger.error("Brief compilation error: %s", e)

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return {"status": "compiling", "message": "Brief compilation started. Check /briefs for result."}


def _submit_for_approval(brief_id: str):
    """Submit compiled brief to Approval Hub for Jonathan's review."""
    if not brief_id:
        return

    import urllib.request
    engine = get_db()
    with engine.connect() as conn:
        brief = conn.execute(
            select(intel_briefs).where(intel_briefs.c.id == brief_id)
        ).mappings().first()

    if not brief:
        return

    draft_content = json.dumps({
        "brief_id": brief_id,
        "week_start": str(brief["week_start"]),
        "week_end": str(brief["week_end"]),
        "total_events": brief.get("total_events"),
        "total_correlations": brief.get("total_correlations"),
        "cost_usd": brief.get("total_cost_usd"),
        "report_url": f"{CIA_INTEL_URL}/briefs/{brief_id}/report",
        "map_url": f"{CIA_INTEL_URL}/briefs/{brief_id}/map",
    })

    destination = json.dumps({
        "type": "http_post",
        "url": f"{CIA_INTEL_URL}/briefs/{brief_id}/approved",
    })

    try:
        payload = json.dumps({
            "entity": "basement_productions",
            "bot_name": "cia_intel",
            "output_type": "intel_brief",
            "draft_content": draft_content,
            "destination": destination,
        }).encode()
        req = urllib.request.Request(
            f"{APPROVAL_HUB_URL}/propose",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            result = json.loads(r.read())
            proposal_id = result.get("proposal_id")
            if proposal_id:
                with engine.begin() as conn:
                    conn.execute(update(intel_briefs).where(
                        intel_briefs.c.id == brief_id
                    ).values(
                        status="pending_approval",
                        approval_proposal_id=proposal_id,
                    ))
                logger.info("Brief submitted to Approval Hub: %s", proposal_id)
                # Record submission in Living Memory
                if _mc_briefs:
                    try:
                        _mc_briefs.publish_insight(
                            f"Intel brief submitted for approval: {brief_id}",
                            context={"brief_id": brief_id, "proposal_id": proposal_id},
                            tier="PROJECT", tier_name="cia_intel",
                            entity="basement_productions",
                            tags=["brief_submitted", "approval"],
                        )
                    except Exception:
                        pass
    except Exception as e:
        logger.error("Could not submit to Approval Hub: %s", e)


@router.post("/{brief_id}/approved")
def brief_approved(brief_id: str):
    """Callback from Approval Hub when Jonathan approves the brief."""
    engine = get_db()
    now = datetime.now(timezone.utc)

    with engine.begin() as conn:
        result = conn.execute(update(intel_briefs).where(
            intel_briefs.c.id == brief_id
        ).values(
            status="approved",
            approved_at=now,
        ))

    if result.rowcount == 0:
        raise HTTPException(404, "Brief not found")

    # TODO: Push to Content Pipeline for publishing
    logger.info("Brief %s approved by Jonathan", brief_id)

    # Record approval outcome in Living Memory
    if _mc_briefs:
        try:
            _mc_briefs.publish_insight(
                f"Intel brief APPROVED: {brief_id}",
                context={"brief_id": brief_id, "approved_at": now.isoformat()},
                tier="PROJECT", tier_name="cia_intel",
                entity="basement_productions",
                tags=["brief_approved", "outcome"],
                confidence=0.95,
            )
        except Exception:
            pass

    return {"status": "approved", "brief_id": brief_id}
