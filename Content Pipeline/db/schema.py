"""
Content Pipeline — Database Schema

Tables:
  content_items   — the core content unit (episode, post, tweet, video, etc.)
  content_assets  — files attached to a content item
  publish_log     — immutable record of every publish attempt per platform
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, String, Text, Integer, DateTime, MetaData, Table, create_engine

metadata = MetaData()

content_items = Table(
    "content_items",
    metadata,
    Column("id",             String(36),  primary_key=True, default=lambda: str(uuid.uuid4())),
    Column("entity",         String(64),  nullable=False),
    Column("content_type",   String(64),  nullable=False),
    # episode | post | article | tweet | video | short | announcement | news_segment | press_release
    Column("title",          String(256), nullable=False),
    Column("body",           Text,        nullable=True),    # main content / script
    Column("summary",        Text,        nullable=True),    # short teaser / caption
    Column("status",         String(32),  nullable=False, default="draft"),
    # draft | bot_review | pending_approval | approved | published | rejected | archived
    Column("platforms",      Text,        nullable=True),    # JSON list: ["x","peertube","odysee"]
    Column("tags",           Text,        nullable=True),    # JSON list
    Column("scheduled_for",  DateTime,    nullable=True),    # publish date/time
    Column("created_by",     String(128), nullable=True),
    Column("created_at",     DateTime,    nullable=False, default=lambda: datetime.now(timezone.utc)),
    Column("updated_at",     DateTime,    nullable=False, default=lambda: datetime.now(timezone.utc)),
    Column("published_at",   DateTime,    nullable=True),
    # Workflow tracking
    Column("orchestrator_run_id",  String(36), nullable=True),
    Column("approval_proposal_id", String(36), nullable=True),
    Column("rejection_reason",     Text,       nullable=True),
    Column("reviewer_comment",     Text,       nullable=True),
)

content_assets = Table(
    "content_assets",
    metadata,
    Column("id",          String(36),  primary_key=True, default=lambda: str(uuid.uuid4())),
    Column("item_id",     String(36),  nullable=False),
    Column("asset_type",  String(64),  nullable=False),  # script|image|video|audio|thumbnail|document
    Column("filename",    String(256), nullable=False),
    Column("file_path",   Text,        nullable=True),
    Column("size_bytes",  Integer,     nullable=True),
    Column("mime_type",   String(128), nullable=True),
    Column("created_at",  DateTime,    nullable=False, default=lambda: datetime.now(timezone.utc)),
)

publish_log = Table(
    "publish_log",
    metadata,
    Column("id",         String(36),  primary_key=True, default=lambda: str(uuid.uuid4())),
    Column("item_id",    String(36),  nullable=False),
    Column("platform",   String(64),  nullable=False),  # x|peertube|odysee|rumble|file|vimeo
    Column("status",     String(32),  nullable=False),  # success|failed|pending|skipped
    Column("detail",     Text,        nullable=True),   # JSON — platform response or error
    Column("timestamp",  DateTime,    nullable=False, default=lambda: datetime.now(timezone.utc)),
)


def get_engine(db_path: str = "data/content_pipeline.db"):
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    metadata.create_all(engine)
    return engine
