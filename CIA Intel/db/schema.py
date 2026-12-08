"""
CIA Intelligence Aggregator — Database Schema

Tables:
  sources                — news source registry with reliability scoring
  articles               — individual articles ingested from sources
  events                 — clustered events (groups of related articles)
  correlations           — links between events (causal, temporal, geographic, etc.)
  analyses               — AI analysis results (narrative scan, omission hunt, etc.)
  intel_briefs           — weekly intelligence briefs and reports
  provenance             — source event tracing, spin detection
  investigations         — claim verification tracking (factual + commentary)
  investigation_evidence — evidence gathered for investigations
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Column, String, Text, Float, Integer, Boolean, DateTime,
    ForeignKey, Index, MetaData, Table, create_engine,
)

metadata = MetaData()


def _uuid():
    return str(uuid.uuid4())


def _now():
    return datetime.now(timezone.utc)


sources = Table(
    "sources", metadata,
    Column("id",                String(36),  primary_key=True, default=_uuid),
    Column("name",              String(256), nullable=False),
    Column("url",               Text,        nullable=False),
    Column("connector_type",    String(32),  nullable=False),
    # rss | web_scraper | x_search | youtube | manual
    Column("category",          String(64),  nullable=False),
    # wire_service | international | alternative | social | video | academic | financial | government
    Column("reliability_score", Float,       nullable=False, default=50.0),
    Column("political_flag",    String(32),  nullable=True),
    # null | left_gov | right_gov | state_media | party_aligned | press_secretary
    Column("country",           String(64),  nullable=True),
    Column("language",          String(16),  nullable=False, default="en"),
    Column("poll_interval_min", Integer,     nullable=False, default=60),
    Column("last_polled_at",    DateTime,    nullable=True),
    Column("last_error",        Text,        nullable=True),
    Column("article_count",     Integer,     nullable=False, default=0),
    Column("active",            Boolean,     nullable=False, default=True),
    Column("created_at",        DateTime,    nullable=False, default=_now),
    Column("updated_at",        DateTime,    nullable=False, default=_now),
    Column("config_json",       Text,        nullable=True),
)

articles = Table(
    "articles", metadata,
    Column("id",                String(36),  primary_key=True, default=_uuid),
    Column("source_id",         String(36),  nullable=False),
    Column("headline",          String(512), nullable=False),
    Column("body",              Text,        nullable=True),
    Column("summary",           Text,        nullable=True),
    Column("url",               Text,        nullable=True),
    Column("author",            String(256), nullable=True),
    Column("published_at",      DateTime,    nullable=True),
    Column("ingested_at",       DateTime,    nullable=False, default=_now),
    Column("location_text",     String(256), nullable=True),
    Column("lat",               Float,       nullable=True),
    Column("lon",               Float,       nullable=True),
    Column("entities_json",     Text,        nullable=True),
    Column("keywords_json",     Text,        nullable=True),
    Column("content_hash",      String(64),  nullable=True),
    Column("event_id",          String(36),  nullable=True),
    Column("dismissed",         Boolean,     nullable=False, default=False),
    Column("dismiss_reason",    String(128), nullable=True),
    Column("content_type",      String(32),  nullable=False, default="unclassified"),
    # unclassified | commentary | claim | verified
)

events = Table(
    "events", metadata,
    Column("id",                String(36),  primary_key=True, default=_uuid),
    Column("summary",           Text,        nullable=False),
    Column("category",          String(64),  nullable=False),
    # financial | political | military | social | technological | environmental | health
    Column("location_text",     String(256), nullable=True),
    Column("lat",               Float,       nullable=True),
    Column("lon",               Float,       nullable=True),
    Column("confidence",        Float,       nullable=False, default=0.5),
    Column("article_count",     Integer,     nullable=False, default=1),
    Column("source_count",      Integer,     nullable=False, default=1),
    Column("first_seen",        DateTime,    nullable=False, default=_now),
    Column("last_updated",      DateTime,    nullable=False, default=_now),
    Column("coordinated_flag",  Boolean,     nullable=False, default=False),
    Column("propaganda_flag",   Boolean,     nullable=False, default=False),
    Column("dismissed",         Boolean,     nullable=False, default=False),
    Column("dismiss_reason",    String(128), nullable=True),
    Column("metadata_json",     Text,        nullable=True),
)

correlations = Table(
    "correlations", metadata,
    Column("id",                String(36),  primary_key=True, default=_uuid),
    Column("event_a_id",        String(36),  nullable=False),
    Column("event_b_id",        String(36),  nullable=False),
    Column("correlation_type",  String(64),  nullable=False),
    # causal | temporal | geographic | thematic | financial | actor_overlap
    Column("confidence",        Float,       nullable=False, default=0.5),
    Column("initial_confidence", Float,      nullable=True),
    Column("signal_types_json", Text,        nullable=True),
    # ["entity_overlap", "temporal", "geographic", "keyword"] — which signals contributed
    Column("signal_count",      Integer,     nullable=True, default=1),
    Column("corroborating_sources", Integer, nullable=True, default=1),
    Column("status",            String(16),  nullable=False, default="confirmed"),
    # confirmed | provisional | archived
    Column("evidence_json",     Text,        nullable=True),
    Column("discovered_at",     DateTime,    nullable=False, default=_now),
    Column("last_reinforced_at", DateTime,   nullable=True),
    Column("analyst",           String(32),  nullable=True),
    Column("brief_id",          String(36),  nullable=True),
)

analyses = Table(
    "analyses", metadata,
    Column("id",                String(36),  primary_key=True, default=_uuid),
    Column("event_id",          String(36),  nullable=True),
    Column("analysis_type",     String(64),  nullable=False),
    # narrative_scan | omission_hunt | source_validation | propaganda_check | correlation_discovery
    Column("result_json",       Text,        nullable=True),
    Column("analyst",           String(32),  nullable=True),
    Column("model_used",        String(64),  nullable=True),
    Column("provider_used",     String(32),  nullable=True),
    Column("cost_usd",          Float,       nullable=True),
    Column("created_at",        DateTime,    nullable=False, default=_now),
)

intel_briefs = Table(
    "intel_briefs", metadata,
    Column("id",                    String(36),  primary_key=True, default=_uuid),
    Column("week_start",            DateTime,    nullable=False),
    Column("week_end",              DateTime,    nullable=False),
    Column("brief_json",            Text,        nullable=True),
    Column("report_html",           Text,        nullable=True),
    Column("x_thread_json",         Text,        nullable=True),
    Column("map_html",              Text,        nullable=True),
    Column("status",                String(32),  nullable=False, default="compiling"),
    # compiling | compiled | pending_approval | approved | published | rejected
    Column("approval_proposal_id",  String(36),  nullable=True),
    Column("total_events",          Integer,     nullable=True),
    Column("total_correlations",    Integer,     nullable=True),
    Column("total_cost_usd",        Float,       nullable=True),
    Column("created_at",            DateTime,    nullable=False, default=_now),
    Column("compiled_at",           DateTime,    nullable=True),
    Column("approved_at",           DateTime,    nullable=True),
    Column("published_at",          DateTime,    nullable=True),
)


provenance = Table(
    "provenance", metadata,
    Column("id",                    String(36),  primary_key=True, default=_uuid),
    Column("event_id",              String(36),  nullable=False),
    # ── Source Event (what actually happened) ─────────────────────────────
    Column("source_event",          Text,        nullable=True),
    # Plain-language description of the raw real-world event
    Column("source_event_confidence", Float,     nullable=True),
    # ── Primary Source (who reported it first / where did the info originate) ─
    Column("primary_source_type",   String(64),  nullable=True),
    # wire_dispatch | gov_press_release | leaked_document | eyewitness |
    # social_media_post | academic_study | ngo_report | unknown
    Column("primary_source_name",   String(256), nullable=True),
    Column("primary_source_url",    Text,        nullable=True),
    Column("primary_source_date",   DateTime,    nullable=True),
    # ── Source Study / Document ───────────────────────────────────────────
    Column("source_document",       Text,        nullable=True),
    # The actual study, report, or data being referenced (if any)
    Column("source_document_url",   Text,        nullable=True),
    Column("cited_accurately",      Boolean,     nullable=True),
    Column("citation_issues",       Text,        nullable=True),
    # ── Narrative Mutations ──────────────────────────────────────────────
    Column("narrative_mutations_json", Text,     nullable=True),
    # [{source, headline, framing, spin_direction, omissions, additions}]
    Column("mutation_count",        Integer,     nullable=True),
    # ── Political Spin ───────────────────────────────────────────────────
    Column("spin_analysis_json",    Text,        nullable=True),
    # {left_framing, right_framing, neutral_framing, spin_techniques}
    Column("spin_detected",         Boolean,     nullable=False, default=False),
    # ── Meta ─────────────────────────────────────────────────────────────
    Column("analyst",               String(32),  nullable=True),
    Column("model_used",            String(64),  nullable=True),
    Column("provider_used",         String(32),  nullable=True),
    Column("cost_usd",              Float,       nullable=True),
    Column("created_at",            DateTime,    nullable=False, default=_now),
)


investigations = Table(
    "investigations", metadata,
    Column("id",                    String(36),  primary_key=True, default=_uuid),
    Column("source_article_id",     String(36),  ForeignKey("articles.id"), nullable=False),
    Column("claim_text",            Text,        nullable=False),
    Column("claim_type",            String(32),  nullable=False),
    # commentary | factual
    Column("status",                String(32),  nullable=False, default="open"),
    # open | seeking_evidence | verified | refuted | inconclusive | expired
    Column("verification_count",    Integer,     nullable=False, default=0),
    Column("independent_sources_json", Text,     nullable=True),
    Column("assumptions_json",      Text,        nullable=True),
    Column("context_gathered_json", Text,        nullable=True),
    Column("resolution_summary",    Text,        nullable=True),
    Column("created_at",            DateTime,    nullable=False, default=_now),
    Column("updated_at",            DateTime,    nullable=False, default=_now),
    Column("resolved_at",           DateTime,    nullable=True),
    Column("expires_at",            DateTime,    nullable=False),
)

Index("ix_investigations_status", investigations.c.status)
Index("ix_investigations_source_article_id", investigations.c.source_article_id)

investigation_evidence = Table(
    "investigation_evidence", metadata,
    Column("id",                    String(36),  primary_key=True, default=_uuid),
    Column("investigation_id",     String(36),  ForeignKey("investigations.id"), nullable=False),
    Column("evidence_type",         String(32),  nullable=False),
    # internal_memory | internal_article | external_fetch | primary_source
    Column("source_description",    Text,        nullable=False),
    Column("content",               Text,        nullable=False),
    Column("is_independent",        Boolean,     nullable=False, default=False),
    Column("supports_claim",        Boolean,     nullable=True),
    # True=confirms | False=refutes | None=neutral
    Column("confidence",            Float,       nullable=False, default=0.5),
    Column("fetched_at",            DateTime,    nullable=False, default=_now),
)

Index("ix_investigation_evidence_investigation_id", investigation_evidence.c.investigation_id)


def get_engine(db_path: str = "data/cia_intel.db"):
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    metadata.create_all(engine)
    return engine
