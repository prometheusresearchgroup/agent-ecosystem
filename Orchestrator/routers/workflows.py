"""
Orchestrator — Workflow Definitions Router

POST /workflow          — register (or update) a workflow definition
GET  /workflows         — list all workflow definitions
GET  /workflow/{name}   — get a single workflow definition
DELETE /workflow/{name} — remove a workflow definition
"""
import json
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy import select, delete

from db.session import get_db, VALID_ENTITIES
from db.schema import workflow_definitions

router = APIRouter()


class StepDef(BaseModel):
    step_name: str
    bot_name: str
    max_retries: int = 3
    description: Optional[str] = None


class WorkflowRequest(BaseModel):
    name: str
    entity: str
    description: Optional[str] = None
    steps: List[StepDef]

    @field_validator("steps")
    @classmethod
    def steps_not_empty(cls, v):
        if not v:
            raise ValueError("Workflow must have at least one step")
        return v


def _now():
    return datetime.now(timezone.utc)


@router.post("/workflow", status_code=201)
def register_workflow(req: WorkflowRequest):
    if req.entity not in VALID_ENTITIES:
        raise HTTPException(400, f"Unknown entity '{req.entity}'")

    steps_json = json.dumps([s.model_dump() for s in req.steps])
    now = _now()

    with get_db().begin() as conn:
        existing = conn.execute(
            select(workflow_definitions).where(workflow_definitions.c.name == req.name)
        ).mappings().first()

        if existing:
            from sqlalchemy import update
            conn.execute(
                update(workflow_definitions)
                .where(workflow_definitions.c.name == req.name)
                .values(entity=req.entity, description=req.description,
                        steps=steps_json, updated_at=now)
            )
            action = "updated"
        else:
            conn.execute(workflow_definitions.insert().values(
                name=req.name,
                entity=req.entity,
                description=req.description,
                steps=steps_json,
                created_at=now,
                updated_at=now,
            ))
            action = "created"

    return {"name": req.name, "action": action, "step_count": len(req.steps)}


@router.get("/workflows")
def list_workflows(entity: Optional[str] = None):
    stmt = select(workflow_definitions).order_by(workflow_definitions.c.name)
    if entity:
        if entity not in VALID_ENTITIES:
            raise HTTPException(400, f"Unknown entity '{entity}'")
        stmt = stmt.where(workflow_definitions.c.entity == entity)

    with get_db().connect() as conn:
        rows = conn.execute(stmt).mappings().all()

    return {
        "count": len(rows),
        "workflows": [_fmt(r) for r in rows],
    }


@router.get("/workflow/{name}")
def get_workflow(name: str):
    with get_db().connect() as conn:
        row = conn.execute(
            select(workflow_definitions).where(workflow_definitions.c.name == name)
        ).mappings().first()
    if not row:
        raise HTTPException(404, f"Workflow '{name}' not found")
    return _fmt(row)


@router.delete("/workflow/{name}")
def delete_workflow(name: str):
    with get_db().begin() as conn:
        result = conn.execute(
            delete(workflow_definitions).where(workflow_definitions.c.name == name)
        )
    if result.rowcount == 0:
        raise HTTPException(404, f"Workflow '{name}' not found")
    return {"name": name, "deleted": True}


def _fmt(row) -> dict:
    return {
        "name":        row["name"],
        "entity":      row["entity"],
        "description": row["description"],
        "steps":       json.loads(row["steps"]),
        "created_at":  row["created_at"].isoformat() if row["created_at"] else None,
        "updated_at":  row["updated_at"].isoformat() if row["updated_at"] else None,
    }
