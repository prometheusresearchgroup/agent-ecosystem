"""
Approval Hub — Database Schema
SQLite via SQLAlchemy Core (no ORM overhead).

Tables:
  proposals  — pending/reviewed bot proposals
  audit_log  — immutable append-only event trail
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Column, String, Text, DateTime, MetaData, Table, create_engine
)

metadata = MetaData()

proposals = Table(
    "proposals",
    metadata,
    Column("id",              String(36), primary_key=True, default=lambda: str(uuid.uuid4())),
    Column("entity",          String(64),  nullable=False),
    Column("bot_name",        String(128), nullable=False),
    Column("output_type",     String(64),  nullable=False),   # post|file|http_post|log|generic
    Column("draft_content",   Text,        nullable=False),   # JSON string of the draft
    Column("destination",     Text,        nullable=True),    # JSON string — routing target on approval
    Column("status",          String(32),  nullable=False, default="pending"),
    # pending | approved | rejected | revision_requested
    Column("created_at",      DateTime,    nullable=False, default=lambda: datetime.now(timezone.utc)),
    Column("reviewed_at",     DateTime,    nullable=True),
    Column("reviewed_by",     String(128), nullable=True),
    Column("reviewer_comment",Text,        nullable=True),
)

audit_log = Table(
    "audit_log",
    metadata,
    Column("id",          String(36), primary_key=True, default=lambda: str(uuid.uuid4())),
    Column("proposal_id", String(36), nullable=False),
    Column("event_type",  String(64), nullable=False),
    # proposed | approved | rejected | revision_requested | action_taken | action_failed
    Column("actor",       String(128), nullable=False),
    Column("detail",      Text,        nullable=True),   # JSON string
    Column("timestamp",   DateTime,    nullable=False, default=lambda: datetime.now(timezone.utc)),
)


def get_engine(db_path: str = "data/approval_hub.db"):
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    metadata.create_all(engine)
    return engine
