"""
Orchestrator Engine — step advancement, retry logic, escalation.

Called by the decisions router whenever a task completes or fails.
Never called directly by bots — bots only interact via the HTTP API.
"""
import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, update

from db.session import get_db
from db.schema import workflow_definitions, workflow_runs, tasks, run_logs

APPROVAL_HUB_URL = "http://localhost:8096/propose"

# Living Memory — outcome recording + context injection
_mc_engine = None
try:
    import os, sys as _sys
    _pt = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if _pt not in _sys.path:
        _sys.path.insert(0, _pt)
    from memory.client import MemoryClient
    _mc_engine = MemoryClient("orchestrator")
except Exception:
    pass


def _now():
    return datetime.now(timezone.utc)


def _log(conn, run_id: str, event: str, actor: str = None,
         task_id: str = None, detail: dict = None):
    conn.execute(run_logs.insert().values(
        id=str(uuid.uuid4()),
        run_id=run_id,
        task_id=task_id,
        event=event,
        actor=actor,
        detail=json.dumps(detail or {}),
        timestamp=_now(),
    ))


def _get_workflow_steps(conn, workflow_name: str) -> list:
    row = conn.execute(
        select(workflow_definitions).where(workflow_definitions.c.name == workflow_name)
    ).mappings().first()
    if not row:
        raise ValueError(f"Workflow '{workflow_name}' not found")
    return json.loads(row["steps"])


def _enqueue_step(conn, run: dict, step_index: int, input_data: str) -> dict:
    """Create a task for step[step_index] of the run."""
    steps = _get_workflow_steps(conn, run["workflow_name"])
    step = steps[step_index]
    task_id = str(uuid.uuid4())
    now = _now()
    conn.execute(tasks.insert().values(
        id=task_id,
        run_id=run["id"],
        step_index=step_index,
        step_name=step["step_name"],
        bot_name=step["bot_name"],
        entity=run["entity"],
        status="pending",
        input_data=input_data,
        retry_count=0,
        max_retries=step.get("max_retries", 3),
        created_at=now,
    ))
    _log(conn, run["id"], "step_enqueued", "system",
         task_id=task_id,
         detail={"step_index": step_index, "step_name": step["step_name"],
                 "bot_name": step["bot_name"]})
    return {"task_id": task_id, "step": step}


def start_run(run_id: str, input_data: str):
    """Transition a run from pending → running and enqueue step 0."""
    with get_db().begin() as conn:
        run = conn.execute(
            select(workflow_runs).where(workflow_runs.c.id == run_id)
        ).mappings().first()
        if not run:
            raise ValueError(f"Run {run_id} not found")
        run = dict(run)

        conn.execute(
            update(workflow_runs)
            .where(workflow_runs.c.id == run_id)
            .values(status="running", current_step=0, updated_at=_now())
        )
        _log(conn, run_id, "run_started", "system",
             detail={"workflow": run["workflow_name"], "entity": run["entity"]})
        return _enqueue_step(conn, run, 0, input_data)


def advance_run(task_id: str, output_data: str, worker_id: str = None):
    """
    Called when a task completes successfully.
    Closes the task, advances run.current_step, enqueues next step (or marks run complete).
    """
    now = _now()
    with get_db().begin() as conn:
        task = conn.execute(
            select(tasks).where(tasks.c.id == task_id)
        ).mappings().first()
        if not task:
            raise ValueError(f"Task {task_id} not found")
        task = dict(task)

        if task["status"] not in ("pending", "claimed"):
            raise ValueError(f"Task {task_id} is already '{task['status']}'")

        # Mark task complete
        conn.execute(
            update(tasks).where(tasks.c.id == task_id).values(
                status="complete",
                output_data=output_data,
                completed_at=now,
            )
        )
        _log(conn, task["run_id"], "step_complete", worker_id or task.get("worker_id") or "bot",
             task_id=task_id,
             detail={"step_index": task["step_index"], "step_name": task["step_name"]})

        # Load run + workflow to decide next step
        run = conn.execute(
            select(workflow_runs).where(workflow_runs.c.id == task["run_id"])
        ).mappings().first()
        run = dict(run)
        steps = _get_workflow_steps(conn, run["workflow_name"])
        next_step_index = task["step_index"] + 1

        if next_step_index >= len(steps):
            # Workflow complete
            conn.execute(
                update(workflow_runs).where(workflow_runs.c.id == run["id"]).values(
                    status="complete",
                    current_step=task["step_index"],
                    completed_at=now,
                    updated_at=now,
                )
            )
            _log(conn, run["id"], "run_complete", "system",
                 detail={"total_steps": len(steps)})
            # Fire completion callback if registered
            _fire_completion_callback(run, output_data)
            # Record workflow completion in Living Memory
            if _mc_engine:
                try:
                    _mc_engine.publish_insight(
                        f"Workflow COMPLETED: {run['workflow_name']} "
                        f"entity={run['entity']} steps={len(steps)}",
                        context={"workflow": run["workflow_name"],
                                 "entity": run["entity"],
                                 "total_steps": len(steps),
                                 "run_id": run["id"]},
                        tier="PROJECT", tier_name="orchestrator",
                        entity=run["entity"],
                        tags=["workflow_complete", run["workflow_name"]],
                    )
                except Exception:
                    pass
            return {"run_status": "complete", "next_task": None}
        else:
            # Enqueue next step, using this step's output as next step's input
            conn.execute(
                update(workflow_runs).where(workflow_runs.c.id == run["id"]).values(
                    current_step=next_step_index,
                    updated_at=now,
                )
            )
            result = _enqueue_step(conn, run, next_step_index, output_data)
            return {"run_status": "running", "next_task": result}


def fail_task(task_id: str, error: str, worker_id: str = None):
    """
    Called when a task step fails.
    If retries remain: re-enqueue (reset to pending, increment retry_count).
    If max_retries exceeded: escalate to Approval Hub + mark run escalated.
    """
    import urllib.request

    now = _now()
    with get_db().begin() as conn:
        task = conn.execute(
            select(tasks).where(tasks.c.id == task_id)
        ).mappings().first()
        if not task:
            raise ValueError(f"Task {task_id} not found")
        task = dict(task)

        if task["status"] not in ("pending", "claimed"):
            raise ValueError(f"Task {task_id} is already '{task['status']}'")

        new_retry_count = task["retry_count"] + 1
        _log(conn, task["run_id"], "step_failed", worker_id or "bot",
             task_id=task_id,
             detail={"step": task["step_name"], "retry": new_retry_count,
                     "max": task["max_retries"], "error": error})

        if new_retry_count <= task["max_retries"]:
            # Re-enqueue: reset to pending for another bot to pick up
            conn.execute(
                update(tasks).where(tasks.c.id == task_id).values(
                    status="pending",
                    retry_count=new_retry_count,
                    error=error,
                    claimed_at=None,
                    worker_id=None,
                )
            )
            _log(conn, task["run_id"], "step_retrying", "system",
                 task_id=task_id,
                 detail={"retry": new_retry_count, "remaining": task["max_retries"] - new_retry_count})
            # Record retry in Living Memory
            if _mc_engine:
                try:
                    _mc_engine.publish_insight(
                        f"Task RETRYING: step={task['step_name']} "
                        f"bot={task['bot_name']} retry={new_retry_count}/{task['max_retries']} "
                        f"error={error[:80]}",
                        context={"step_name": task["step_name"],
                                 "bot_name": task["bot_name"],
                                 "error": error,
                                 "retry_count": new_retry_count},
                        tier="PROJECT", tier_name="orchestrator",
                        tags=["task_retry", task["bot_name"]],
                    )
                except Exception:
                    pass
            return {"action": "retrying", "retry_count": new_retry_count,
                    "retries_remaining": task["max_retries"] - new_retry_count}
        else:
            # Escalate
            conn.execute(
                update(tasks).where(tasks.c.id == task_id).values(
                    status="escalated",
                    retry_count=new_retry_count,
                    error=error,
                    completed_at=now,
                )
            )
            conn.execute(
                update(workflow_runs).where(workflow_runs.c.id == task["run_id"]).values(
                    status="escalated",
                    updated_at=now,
                )
            )
            _log(conn, task["run_id"], "step_escalated", "system",
                 task_id=task_id,
                 detail={"step": task["step_name"], "error": error})
            # Record escalation in Living Memory
            if _mc_engine:
                try:
                    _mc_engine.publish_insight(
                        f"Task ESCALATED: step={task['step_name']} "
                        f"bot={task['bot_name']} exhausted {task['max_retries']} retries "
                        f"error={error[:80]}",
                        context={"step_name": task["step_name"],
                                 "bot_name": task["bot_name"],
                                 "error": error,
                                 "run_id": task["run_id"]},
                        tier="PROJECT", tier_name="orchestrator",
                        entity=run.get("entity", ""),
                        tags=["escalation", task["bot_name"]],
                    )
                except Exception:
                    pass

            # Post to Approval Hub
            run = conn.execute(
                select(workflow_runs).where(workflow_runs.c.id == task["run_id"])
            ).mappings().first()
            _escalate_to_approval_hub(dict(run), task, error)

            return {"action": "escalated", "approval_hub": "notified"}


def _fire_completion_callback(run: dict, output_data: str):
    """Fire-and-forget POST to completion_callback_url when run finishes successfully."""
    import urllib.request, json as _json
    url = run.get("completion_callback_url")
    if not url:
        return
    payload = _json.dumps({
        "run_id":        run["id"],
        "workflow_name": run["workflow_name"],
        "status":        "complete",
        "output_data":   output_data,
    }).encode()
    try:
        req = urllib.request.Request(
            url, data=payload,
            headers={"Content-Type": "application/json"}, method="POST"
        )
        urllib.request.urlopen(req, timeout=5)
    except Exception:
        pass  # Don't crash the engine on callback failure


def _escalate_to_approval_hub(run: dict, task: dict, error: str):
    """Fire-and-forget POST to Approval Hub with escalation proposal."""
    import urllib.request, json as _json

    # Enrich with brain context: past failures of this bot/step
    brain_context = ""
    if _mc_engine:
        try:
            hits = _mc_engine.query_context(
                f"failures errors {task['bot_name']} {task['step_name']}", k=3,
            )
            brain_context = _mc_engine.format_context_block(hits, "Past Failure Patterns")
        except Exception:
            pass

    draft = _json.dumps({
        "type": "workflow_escalation",
        "run_id": run["id"],
        "workflow": run["workflow_name"],
        "step": task["step_name"],
        "bot_name": task["bot_name"],
        "retry_count": task["retry_count"],
        "error": error,
        "input_data": task.get("input_data"),
        "brain_context": brain_context,
    })
    payload = _json.dumps({
        "entity": run["entity"],
        "bot_name": f"orchestrator/{task['bot_name']}",
        "output_type": "generic",
        "draft_content": draft,
    }).encode()
    try:
        req = urllib.request.Request(
            APPROVAL_HUB_URL, data=payload,
            headers={"Content-Type": "application/json"}, method="POST"
        )
        urllib.request.urlopen(req, timeout=5)
    except Exception:
        pass  # Logged in run_logs; don't crash the engine
