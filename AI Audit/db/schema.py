"""
AI Audit Department — Database Schema

Tables:
  audit_runs      — one row per audit request (entity, subject, status)
  audit_findings  — one row per reviewer per run (accuracy, bias, slant)
  audit_reports   — synthesized report (one per completed run)
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Column, String, Text, Float, Boolean, DateTime, MetaData, Table, create_engine
)

metadata = MetaData()

audit_runs = Table(
    "audit_runs",
    metadata,
    Column("id",                    String(36),  primary_key=True, default=lambda: str(uuid.uuid4())),
    Column("entity",                String(64),  nullable=False),
    Column("doc_type",              String(64),  nullable=False),
    # contract | content | financial_report | general
    Column("subject",               String(256), nullable=False),
    Column("content",               Text,        nullable=False),
    # pending | running | complete | failed
    Column("status",                String(32),  nullable=False, default="pending"),
    Column("risk_level",            String(16),  nullable=True),
    # low | medium | high | critical
    Column("approval_proposal_id",  String(36),  nullable=True),
    Column("jonathan_approved",     Boolean,     nullable=False, default=False),
    Column("triggered_by",          String(128), nullable=True),
    Column("created_at",            DateTime,    nullable=False, default=lambda: datetime.now(timezone.utc)),
    Column("started_at",            DateTime,    nullable=True),
    Column("completed_at",          DateTime,    nullable=True),
    Column("error",                 Text,        nullable=True),
)

audit_findings = Table(
    "audit_findings",
    metadata,
    Column("id",            String(36),  primary_key=True, default=lambda: str(uuid.uuid4())),
    Column("run_id",        String(36),  nullable=False),
    Column("reviewer",      String(32),  nullable=False),
    # accuracy | bias | slant | lead
    Column("task_type",     String(64),  nullable=False),
    Column("verdict",       String(16),  nullable=True),
    # pass | warn | fail | skipped | error
    Column("score",         Float,       nullable=True),
    # 0.0 (critical issues) → 1.0 (all clear)
    Column("summary",       Text,        nullable=True),
    Column("flagged_items", Text,        nullable=True),   # JSON list of strings
    Column("raw_response",  Text,        nullable=True),
    Column("model_used",    String(64),  nullable=True),
    Column("provider_used", String(32),  nullable=True),
    Column("fallback_used", Boolean,     nullable=False, default=False),
    Column("cost_usd",      Float,       nullable=True),
    Column("created_at",    DateTime,    nullable=False, default=lambda: datetime.now(timezone.utc)),
)

audit_reports = Table(
    "audit_reports",
    metadata,
    Column("id",                 String(36),  primary_key=True, default=lambda: str(uuid.uuid4())),
    Column("run_id",             String(36),  nullable=False, unique=True),
    Column("risk_level",         String(16),  nullable=False),
    # low | medium | high | critical
    Column("summary",            Text,        nullable=False),
    Column("key_concerns",       Text,        nullable=True),  # JSON list
    Column("recommendation",     Text,        nullable=True),
    Column("reviewer_verdicts",  Text,        nullable=True),  # JSON: {accuracy, bias, slant}
    Column("total_cost_usd",     Float,       nullable=True),
    Column("full_synthesis",     Text,        nullable=True),  # raw lead AI response
    Column("created_at",         DateTime,    nullable=False, default=lambda: datetime.now(timezone.utc)),
)


def get_engine(db_path: str = "data/ai_audit.db"):
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    metadata.create_all(engine)
    return engine
