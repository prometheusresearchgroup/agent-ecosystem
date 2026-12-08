"""
Orchestrator — Database Schema

Tables:
  workflow_definitions  — named, reusable workflow blueprints
  workflow_runs         — each execution of a workflow
  tasks                 — individual step executions within a run
  run_logs              — append-only event log per run
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Column, String, Text, Integer, DateTime, MetaData, Table, create_engine
)

metadata = MetaData()

workflow_definitions = Table(
    "workflow_definitions",
    metadata,
    Column("name",        String(128), primary_key=True),
    Column("entity",      String(64),  nullable=False),
    Column("description", Text,        nullable=True),
    # JSON array of step defs:
    # [{"step_name": "...", "bot_name": "...", "max_retries": 3, "description": "..."}]
    Column("steps",       Text,        nullable=False),
    Column("created_at",  DateTime,    nullable=False, default=lambda: datetime.now(timezone.utc)),
    Column("updated_at",  DateTime,    nullable=False, default=lambda: datetime.now(timezone.utc)),
)

workflow_runs = Table(
    "workflow_runs",
    metadata,
    Column("id",           String(36),  primary_key=True, default=lambda: str(uuid.uuid4())),
    Column("workflow_name",String(128), nullable=False),
    Column("entity",       String(64),  nullable=False),
    # pending | running | complete | failed | escalated
    Column("status",       String(32),  nullable=False, default="pending"),
    Column("input_data",   Text,        nullable=True),   # JSON — initial payload
    Column("current_step", Integer,     nullable=False, default=0),
    Column("created_at",   DateTime,    nullable=False, default=lambda: datetime.now(timezone.utc)),
    Column("updated_at",   DateTime,    nullable=False, default=lambda: datetime.now(timezone.utc)),
    Column("completed_at",           DateTime,    nullable=True),
    Column("completion_callback_url", String(512), nullable=True),  # POSTed to when run completes
)

tasks = Table(
    "tasks",
    metadata,
    Column("id",          String(36),  primary_key=True, default=lambda: str(uuid.uuid4())),
    Column("run_id",      String(36),  nullable=False),
    Column("step_index",  Integer,     nullable=False),
    Column("step_name",   String(128), nullable=False),
    Column("bot_name",    String(128), nullable=False),
    Column("entity",      String(64),  nullable=False),
    # pending | claimed | complete | failed | escalated
    Column("status",      String(32),  nullable=False, default="pending"),
    Column("input_data",  Text,        nullable=True),    # JSON passed to this step
    Column("output_data", Text,        nullable=True),    # JSON produced by this step
    Column("retry_count", Integer,     nullable=False, default=0),
    Column("max_retries", Integer,     nullable=False, default=3),
    Column("error",       Text,        nullable=True),
    Column("created_at",  DateTime,    nullable=False, default=lambda: datetime.now(timezone.utc)),
    Column("claimed_at",  DateTime,    nullable=True),
    Column("completed_at",DateTime,    nullable=True),
    Column("worker_id",   String(128), nullable=True),   # bot instance ID for idempotency
)

run_logs = Table(
    "run_logs",
    metadata,
    Column("id",        String(36),  primary_key=True, default=lambda: str(uuid.uuid4())),
    Column("run_id",    String(36),  nullable=False),
    Column("task_id",   String(36),  nullable=True),
    Column("event",     String(64),  nullable=False),
    # run_started | step_enqueued | step_claimed | step_complete | step_failed
    # step_retrying | step_escalated | run_complete | run_failed
    Column("actor",     String(128), nullable=True),
    Column("detail",    Text,        nullable=True),   # JSON
    Column("timestamp", DateTime,    nullable=False, default=lambda: datetime.now(timezone.utc)),
)


def get_engine(db_path: str = "data/orchestrator.db"):
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    metadata.create_all(engine)
    return engine
