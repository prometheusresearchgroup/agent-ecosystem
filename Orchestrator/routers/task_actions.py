"""
Orchestrator — Task Actions Router (bot-facing API)

GET  /tasks/available            — bots poll this to find work
POST /task/{id}/claim            — bot claims a task (idempotent with worker_id)
POST /task/{id}/complete         — bot marks task done, provides output
POST /task/{id}/fail             — bot reports failure (triggers retry or escalation)
GET  /task/{id}                  — get task detail
"""
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, update

from db.session import get_db
from db.schema import tasks
from services.engine import advance_run, fail_task as engine_fail_task

logger = logging.getLogger("orchestrator")

# Living Memory integration
try:
    import sys, os
    _pt = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if _pt not in sys.path:
        sys.path.insert(0, _pt)
    from memory.client import MemoryClient
    _mc = MemoryClient("orchestrator")
except Exception:
    _mc = None

router = APIRouter()


class ClaimRequest(BaseModel):
    worker_id: str          # unique bot instance ID (for idempotency)


class CompleteRequest(BaseModel):
    output_data: str        # JSON string or plain text — this step's output
    worker_id: Optional[str] = None


class FailRequest(BaseModel):
    error: str              # human-readable error description
    worker_id: Optional[str] = None


def _now():
    return datetime.now(timezone.utc)


@router.get("/tasks/available")
def get_available_tasks(
    bot_name: Optional[str] = Query(None),
    entity:   Optional[str] = Query(None),
    limit:    int = Query(20, ge=1, le=100),
):
    """
    Bots poll this endpoint to find pending tasks assigned to them.
    Filters by bot_name and/or entity. Returns oldest tasks first.
    """
    stmt = (
        select(tasks)
        .where(tasks.c.status == "pending")
        .order_by(tasks.c.created_at)
        .limit(limit)
    )
    if bot_name:
        stmt = stmt.where(tasks.c.bot_name == bot_name)
    if entity:
        stmt = stmt.where(tasks.c.entity == entity)

    with get_db().connect() as conn:
        rows = conn.execute(stmt).mappings().all()

    return {
        "count": len(rows),
        "tasks": [_fmt(r) for r in rows],
    }


@router.get("/task/{task_id}")
def get_task(task_id: str):
    with get_db().connect() as conn:
        row = conn.execute(
            select(tasks).where(tasks.c.id == task_id)
        ).mappings().first()
    if not row:
        raise HTTPException(404, "Task not found")
    return _fmt(row)


@router.post("/task/{task_id}/claim")
def claim_task(task_id: str, req: ClaimRequest):
    now = _now()
    with get_db().begin() as conn:
        task = conn.execute(
            select(tasks).where(tasks.c.id == task_id)
        ).mappings().first()
        if not task:
            raise HTTPException(404, "Task not found")

        # Idempotent: if already claimed by this worker, return OK
        if task["status"] == "claimed" and task["worker_id"] == req.worker_id:
            return {"task_id": task_id, "status": "claimed", "already_claimed": True}

        if task["status"] != "pending":
            raise HTTPException(409, f"Task is '{task['status']}' — cannot claim")

        conn.execute(
            update(tasks).where(tasks.c.id == task_id).values(
                status="claimed",
                claimed_at=now,
                worker_id=req.worker_id,
            )
        )

    task = dict(task)
    return {
        "task_id":    task_id,
        "status":     "claimed",
        "step_name":  task["step_name"],
        "bot_name":   task["bot_name"],
        "input_data": task["input_data"],
    }


@router.post("/task/{task_id}/complete")
def complete_task(task_id: str, req: CompleteRequest):
    with get_db().connect() as conn:
        task = conn.execute(
            select(tasks).where(tasks.c.id == task_id)
        ).mappings().first()
        if not task:
            raise HTTPException(404, "Task not found")
        if task["status"] not in ("pending", "claimed"):
            raise HTTPException(409, f"Task is already '{task['status']}'")

    result = advance_run(task_id, req.output_data, req.worker_id)

    # Publish to Living Memory
    if _mc:
        try:
            _mc.publish_insight(
                f"Task COMPLETED: step={task['step_name']} bot={task['bot_name']} "
                f"entity={task['entity']} run_status={result['run_status']}",
                context={"step_name": task["step_name"], "bot_name": task["bot_name"],
                         "entity": task["entity"], "run_status": result["run_status"]},
                tier="PROJECT", tier_name="orchestrator", entity="wiggleworm",
                tags=["task_complete", task["bot_name"], task["entity"]],
            )
        except Exception:
            pass

    return {
        "task_id":    task_id,
        "status":     "complete",
        "run_status": result["run_status"],
        "next_task":  result.get("next_task"),
    }


@router.post("/task/{task_id}/fail")
def fail_task(task_id: str, req: FailRequest):
    with get_db().connect() as conn:
        task = conn.execute(
            select(tasks).where(tasks.c.id == task_id)
        ).mappings().first()
        if not task:
            raise HTTPException(404, "Task not found")
        if task["status"] not in ("pending", "claimed"):
            raise HTTPException(409, f"Task is already '{task['status']}'")

    result = engine_fail_task(task_id, req.error, req.worker_id)

    # Publish to Living Memory
    if _mc:
        try:
            _mc.publish_insight(
                f"Task FAILED: step={task['step_name']} bot={task['bot_name']} "
                f"entity={task['entity']} error={req.error[:100]} "
                f"retry={task['retry_count']}/{task['max_retries']}",
                context={"step_name": task["step_name"], "bot_name": task["bot_name"],
                         "entity": task["entity"], "error": req.error,
                         "retry_count": task["retry_count"], "max_retries": task["max_retries"]},
                tier="PROJECT", tier_name="orchestrator", entity="wiggleworm",
                tags=["task_failed", "error", task["bot_name"], task["entity"]],
            )
        except Exception:
            pass

    return {"task_id": task_id, **result}


def _fmt(row) -> dict:
    return {
        "id":           row["id"],
        "run_id":       row["run_id"],
        "step_index":   row["step_index"],
        "step_name":    row["step_name"],
        "bot_name":     row["bot_name"],
        "entity":       row["entity"],
        "status":       row["status"],
        "input_data":   row["input_data"],
        "output_data":  row["output_data"],
        "retry_count":  row["retry_count"],
        "max_retries":  row["max_retries"],
        "error":        row["error"],
        "worker_id":    row["worker_id"],
        "created_at":   row["created_at"].isoformat() if row["created_at"] else None,
        "claimed_at":   row["claimed_at"].isoformat() if row["claimed_at"] else None,
        "completed_at": row["completed_at"].isoformat() if row["completed_at"] else None,
    }
