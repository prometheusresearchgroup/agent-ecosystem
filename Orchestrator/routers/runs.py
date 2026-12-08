"""
Orchestrator — Workflow Runs Router

POST /run                        — start a workflow run
GET  /run/{id}                   — get run status + tasks
GET  /runs?entity=&status=       — list runs
GET  /run/{id}/log               — immutable event log for a run
"""
import json
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, desc

from db.session import get_db, VALID_ENTITIES
from db.schema import workflow_definitions, workflow_runs, tasks, run_logs
from services.engine import start_run

# Living Memory — context injection at workflow start
try:
    import sys as _sys, os
    _pt = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if _pt not in _sys.path:
        _sys.path.insert(0, _pt)
    from memory.client import MemoryClient
    _mc_runs = MemoryClient("orchestrator")
except Exception:
    _mc_runs = None

router = APIRouter()


class StartRunRequest(BaseModel):
    workflow_name: str
    input_data: Optional[str] = None              # JSON string or plain text — initial payload
    completion_callback_url: Optional[str] = None # POSTed to when run completes successfully


def _now():
    return datetime.now(timezone.utc)


@router.post("/run", status_code=201)
def create_run(req: StartRunRequest):
    with get_db().connect() as conn:
        wf = conn.execute(
            select(workflow_definitions).where(workflow_definitions.c.name == req.workflow_name)
        ).mappings().first()
    if not wf:
        raise HTTPException(404, f"Workflow '{req.workflow_name}' not found")

    run_id = str(uuid.uuid4())
    now = _now()

    with get_db().begin() as conn:
        conn.execute(workflow_runs.insert().values(
            id=run_id,
            workflow_name=req.workflow_name,
            entity=wf["entity"],
            status="pending",
            input_data=req.input_data,
            current_step=0,
            completion_callback_url=req.completion_callback_url,
            created_at=now,
            updated_at=now,
        ))

    # Query brain for context about this workflow before starting
    enriched_input = req.input_data or "{}"
    if _mc_runs:
        try:
            hits = _mc_runs.query_context(
                f"workflow {req.workflow_name} patterns outcomes", k=3
            )
            if hits:
                brain_block = _mc_runs.format_context_block(
                    hits, f"Brain Context for {req.workflow_name}"
                )
                try:
                    input_dict = json.loads(enriched_input)
                    input_dict["_brain_context"] = brain_block
                    enriched_input = json.dumps(input_dict)
                except (json.JSONDecodeError, TypeError):
                    enriched_input = enriched_input + "\n\n" + brain_block
        except Exception:
            pass

    # Start immediately (enqueues step 0)
    result = start_run(run_id, enriched_input)

    return {
        "run_id": run_id,
        "workflow": req.workflow_name,
        "entity": wf["entity"],
        "status": "running",
        "first_task_id": result["task_id"],
        "first_step": result["step"],
    }


@router.get("/runs")
def list_runs(
    entity: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=500),
):
    stmt = (
        select(workflow_runs)
        .order_by(desc(workflow_runs.c.created_at))
        .limit(limit)
    )
    if entity:
        stmt = stmt.where(workflow_runs.c.entity == entity)
    if status:
        stmt = stmt.where(workflow_runs.c.status == status)

    with get_db().connect() as conn:
        rows = conn.execute(stmt).mappings().all()

    return {"count": len(rows), "runs": [_fmt_run(r) for r in rows]}


@router.get("/run/{run_id}")
def get_run(run_id: str):
    with get_db().connect() as conn:
        run = conn.execute(
            select(workflow_runs).where(workflow_runs.c.id == run_id)
        ).mappings().first()
        if not run:
            raise HTTPException(404, "Run not found")

        run_tasks = conn.execute(
            select(tasks)
            .where(tasks.c.run_id == run_id)
            .order_by(tasks.c.step_index)
        ).mappings().all()

    result = _fmt_run(run)
    result["tasks"] = [_fmt_task(t) for t in run_tasks]
    return result


@router.get("/run/{run_id}/log")
def get_run_log(run_id: str):
    with get_db().connect() as conn:
        events = conn.execute(
            select(run_logs)
            .where(run_logs.c.run_id == run_id)
            .order_by(run_logs.c.timestamp)
        ).mappings().all()

    return {
        "run_id": run_id,
        "count": len(events),
        "events": [
            {
                "id":        e["id"],
                "event":     e["event"],
                "actor":     e["actor"],
                "task_id":   e["task_id"],
                "detail":    e["detail"],
                "timestamp": e["timestamp"].isoformat() if e["timestamp"] else None,
            }
            for e in events
        ],
    }


def _fmt_run(row) -> dict:
    return {
        "id":            row["id"],
        "workflow_name": row["workflow_name"],
        "entity":        row["entity"],
        "status":        row["status"],
        "current_step":  row["current_step"],
        "created_at":    row["created_at"].isoformat() if row["created_at"] else None,
        "updated_at":    row["updated_at"].isoformat() if row["updated_at"] else None,
        "completed_at":  row["completed_at"].isoformat() if row["completed_at"] else None,
    }


def _fmt_task(row) -> dict:
    return {
        "id":           row["id"],
        "step_index":   row["step_index"],
        "step_name":    row["step_name"],
        "bot_name":     row["bot_name"],
        "status":       row["status"],
        "retry_count":  row["retry_count"],
        "max_retries":  row["max_retries"],
        "error":        row["error"],
        "created_at":   row["created_at"].isoformat() if row["created_at"] else None,
        "claimed_at":   row["claimed_at"].isoformat() if row["claimed_at"] else None,
        "completed_at": row["completed_at"].isoformat() if row["completed_at"] else None,
    }
