# Orchestrator — Claude Notes

## Service Overview
- **Port:** 8097
- **Entry:** `uvicorn main:app --host 0.0.0.0 --port 8097`
- **Auth:** Bearer token via `ORCHESTRATOR_BEARER_TOKEN` env var (optional)
- **API docs:** http://localhost:8097/docs

## Purpose
Multi-step workflow engine. Bots submit work, claim tasks, complete/fail steps.
Engine auto-advances to next step. Failed steps retry N times → escalate to Approval Hub.

## Workflow Model

```
Workflow Definition (reusable blueprint)
  └── steps: [{step_name, bot_name, max_retries}, ...]

Workflow Run (one execution)
  └── tasks: one per step, created sequentially as each step completes
```

## API — Workflow Authors (registering pipelines)

```
POST /workflow
{
  "name": "content_pipeline",
  "entity": "dengjen",
  "steps": [
    {"step_name": "draft_content",    "bot_name": "content_bot",        "max_retries": 2},
    {"step_name": "check_neutrality", "bot_name": "neutrality_checker", "max_retries": 3},
    {"step_name": "format_output",    "bot_name": "formatting_bot",     "max_retries": 2}
  ]
}

GET  /workflows?entity=dengjen
GET  /workflow/{name}
DELETE /workflow/{name}
```

## API — Run Triggers (start a pipeline)

```
POST /run
{"workflow_name": "content_pipeline", "input_data": "{...}"}
→ {"run_id": "...", "first_task_id": "...", ...}

GET /runs?entity=dengjen&status=running
GET /run/{run_id}          ← full status + all tasks
GET /run/{run_id}/log      ← immutable event log
```

## API — Bots (claim work and report outcomes)

```
# Poll for available work:
GET /tasks/available?bot_name=content_bot&entity=dengjen

# Claim a task (idempotent by worker_id):
POST /task/{task_id}/claim
{"worker_id": "content_bot_instance_1"}

# Mark complete (output becomes next step's input):
POST /task/{task_id}/complete
{"output_data": "{...}", "worker_id": "content_bot_instance_1"}

# Report failure (auto-retry or escalate):
POST /task/{task_id}/fail
{"error": "API timeout", "worker_id": "content_bot_instance_1"}
```

## Retry + Escalation
- On fail: `retry_count++` → reset task to `pending` for next bot to pick up
- When `retry_count > max_retries`: escalate → task + run = `escalated`
- Escalation posts to Approval Hub (`POST /propose`) for Jonathan to review

## Status Values
| Entity | Values |
|--------|--------|
| workflow_runs | pending → running → complete \| failed \| escalated |
| tasks | pending → claimed → complete \| failed \| escalated |

## Bot Integration Pattern
```python
import urllib.request, json

def poll_and_work(bot_name, entity):
    # 1. Poll
    tasks = get(f"/tasks/available?bot_name={bot_name}&entity={entity}")["tasks"]
    if not tasks:
        return
    task = tasks[0]

    # 2. Claim
    post(f"/task/{task['id']}/claim", {"worker_id": MY_WORKER_ID})

    # 3. Do work
    input_data = json.loads(task["input_data"])
    try:
        output = do_work(input_data)
        post(f"/task/{task['id']}/complete", {"output_data": json.dumps(output), "worker_id": MY_WORKER_ID})
    except Exception as e:
        post(f"/task/{task['id']}/fail", {"error": str(e), "worker_id": MY_WORKER_ID})
```

## Database
Single SQLite: `data/orchestrator.db`
- `workflow_definitions` — named blueprints
- `workflow_runs` — each execution instance
- `tasks` — per-step execution records
- `run_logs` — immutable append-only event log
