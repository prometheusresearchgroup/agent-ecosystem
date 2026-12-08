"""
Content Pipeline — Workflow Service

Manages the content item lifecycle:
  draft → bot_review → pending_approval → approved → published

Integration points:
  - Orchestrator (8097): registers content_review workflow; starts run on submit
  - Approval Hub (8096): posts proposal when review is done; receives approval callback
"""
import json
import os
import urllib.request
import uuid
from datetime import datetime, timezone

from sqlalchemy import update, select

from db.session import get_db
from db.schema import content_items

ORCHESTRATOR_URL = "http://localhost:8097"
APPROVAL_HUB_URL = "http://localhost:8096"
CONTENT_PIPELINE_URL = os.getenv("CONTENT_PIPELINE_URL", "http://localhost:8098")

CONTENT_REVIEW_WORKFLOW = "content_review"


def _now():
    return datetime.now(timezone.utc)


def _post(url: str, data: dict, timeout: int = 5) -> dict:
    payload = json.dumps(data).encode()
    req = urllib.request.Request(
        url, data=payload,
        headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def _get(url: str, timeout: int = 5) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read())


def ensure_workflow_registered(entity: str = "wiggleworm"):
    """
    Register the content_review workflow in Orchestrator if it doesn't exist.
    Called at service startup. Uses wiggleworm entity (cross-entity workflow).
    """
    try:
        _get(f"{ORCHESTRATOR_URL}/workflow/{CONTENT_REVIEW_WORKFLOW}")
        return  # Already exists
    except Exception:
        pass

    try:
        _post(f"{ORCHESTRATOR_URL}/workflow", {
            "name": CONTENT_REVIEW_WORKFLOW,
            "entity": "wiggleworm",
            "description": "Content review chain: neutrality check → format check → Approval Hub",
            "steps": [
                {
                    "step_name": "neutrality_check",
                    "bot_name": "neutrality_checker",
                    "max_retries": 3,
                    "description": "Check content for bias, neutrality, and mission alignment",
                },
                {
                    "step_name": "format_check",
                    "bot_name": "formatting_bot",
                    "max_retries": 2,
                    "description": "Ensure content meets formatting standards for target platforms",
                },
            ],
        })
    except Exception:
        pass  # Orchestrator may be temporarily down; retry on next submit


def submit_for_review(item_id: str) -> dict:
    """
    Move content item draft → bot_review.
    Creates an Orchestrator run for content_review workflow.
    Falls back to direct Approval Hub submission if Orchestrator unavailable.
    """
    with get_db().connect() as conn:
        item = conn.execute(
            select(content_items).where(content_items.c.id == item_id)
        ).mappings().first()

    if not item:
        raise ValueError(f"Content item {item_id} not found")
    if item["status"] != "draft":
        raise ValueError(f"Item is '{item['status']}' — only drafts can be submitted")

    input_data = json.dumps({
        "content_item_id": item_id,
        "entity":          item["entity"],
        "content_type":    item["content_type"],
        "title":           item["title"],
        "body":            item["body"] or "",
        "summary":         item["summary"] or "",
        "platforms":       item["platforms"] or "[]",
    })

    # Try Orchestrator first
    try:
        ensure_workflow_registered()
        callback_url = f"{CONTENT_PIPELINE_URL}/content/{item_id}/review-complete"
        run = _post(f"{ORCHESTRATOR_URL}/run", {
            "workflow_name": CONTENT_REVIEW_WORKFLOW,
            "input_data": input_data,
            "completion_callback_url": callback_url,
        })
        run_id = run["run_id"]

        with get_db().begin() as conn:
            conn.execute(
                update(content_items).where(content_items.c.id == item_id).values(
                    status="bot_review",
                    orchestrator_run_id=run_id,
                    updated_at=_now(),
                )
            )
        return {"status": "bot_review", "orchestrator_run_id": run_id,
                "first_task_id": run.get("first_task_id")}

    except Exception as orch_err:
        # Orchestrator unavailable — skip to Approval Hub directly
        result = _submit_to_approval_hub(dict(item), bypass_reason=str(orch_err))
        return {"status": "pending_approval", "bypass_orchestrator": True, **result}


def on_orchestrator_complete(item_id: str, run_output: str) -> dict:
    """
    Called when Orchestrator completes the content_review run.
    Posts the reviewed content to Approval Hub for Jonathan.
    """
    with get_db().connect() as conn:
        item = conn.execute(
            select(content_items).where(content_items.c.id == item_id)
        ).mappings().first()
    if not item:
        raise ValueError(f"Content item {item_id} not found")

    return _submit_to_approval_hub(dict(item))


def _submit_to_approval_hub(item: dict, bypass_reason: str = None) -> dict:
    """Post content item to Approval Hub for Jonathan's review."""
    item_id = item["id"]
    callback_url = f"{CONTENT_PIPELINE_URL}/content/{item_id}/approved"

    draft_content = json.dumps({
        "content_item_id": item_id,
        "entity":          item["entity"],
        "type":            item["content_type"],
        "title":           item["title"],
        "summary":         item.get("summary") or "",
        "body":            (item.get("body") or "")[:2000],  # truncate for hub display
        "platforms":       item.get("platforms") or "[]",
        "bypass_reason":   bypass_reason,
    })

    # destination: Approval Hub will POST here on approve
    destination = json.dumps({
        "type": "http_post",
        "url": callback_url,
    })

    try:
        result = _post(f"{APPROVAL_HUB_URL}/propose", {
            "entity":        item["entity"],
            "bot_name":      "content_pipeline",
            "output_type":   "http_post",
            "draft_content": draft_content,
            "destination":   destination,
        })
        proposal_id = result["proposal_id"]

        with get_db().begin() as conn:
            conn.execute(
                update(content_items).where(content_items.c.id == item_id).values(
                    status="pending_approval",
                    approval_proposal_id=proposal_id,
                    updated_at=_now(),
                )
            )
        return {"approval_proposal_id": proposal_id}
    except Exception as e:
        raise RuntimeError(f"Failed to submit to Approval Hub: {e}")


def mark_approved(item_id: str, reviewer_comment: str = None) -> dict:
    """Called by Approval Hub callback when Jonathan approves."""
    with get_db().begin() as conn:
        conn.execute(
            update(content_items).where(content_items.c.id == item_id).values(
                status="approved",
                reviewer_comment=reviewer_comment,
                updated_at=_now(),
            )
        )
    return {"item_id": item_id, "status": "approved"}


def mark_rejected(item_id: str, reason: str = None) -> dict:
    """Called by Approval Hub callback when Jonathan rejects."""
    with get_db().begin() as conn:
        conn.execute(
            update(content_items).where(content_items.c.id == item_id).values(
                status="rejected",
                rejection_reason=reason,
                updated_at=_now(),
            )
        )
    return {"item_id": item_id, "status": "rejected"}
