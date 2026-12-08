"""
Wiggle Worm Writing Engine — Unified Database Schema

Per-project SQLite database (projects/{slug}/memory.db).
Superset schema supporting all project types (faces).
Tables unused by a given face are simply empty.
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
    return datetime.now(timezone.utc).isoformat()


# ═══ UNIVERSAL TABLES ═══

projects = Table(
    "projects", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("slug", String(128), unique=True, nullable=False),
    Column("name", String(256), nullable=False),
    Column("entity", String(64), nullable=False),
    Column("project_type", String(32), nullable=False),
    Column("source_path", Text, nullable=True),
    Column("source_paths_json", Text, nullable=True),
    Column("output_entity", String(64), nullable=True),
    Column("output_path", Text, nullable=True),
    Column("word_count", Integer, nullable=True),
    Column("token_count", Integer, nullable=True),
    Column("ingested_at", String(32), nullable=True),
    Column("ingestion_strategy", String(64), nullable=True),
    Column("status", String(32), nullable=False, default="created"),
    Column("pipeline_stage", String(64), nullable=False, default="created"),
    Column("created_at", String(32), nullable=False),
    Column("updated_at", String(32), nullable=True),
)

instruction_sets = Table(
    "instruction_sets", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("project_id", Integer, ForeignKey("projects.id"), unique=True, nullable=False),
    Column("narration_type", String(64), nullable=True),
    Column("tone", String(128), nullable=True),
    Column("audience", String(128), nullable=True),
    Column("style_references_json", Text, nullable=True),
    Column("progression_arc", Text, nullable=True),
    Column("additional_guidance", Text, nullable=True),
    Column("created_at", String(32), nullable=False),
    Column("updated_at", String(32), nullable=True),
)

outlines = Table(
    "outlines", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("project_id", Integer, ForeignKey("projects.id"), nullable=False),
    Column("outline_json", Text, nullable=True),
    Column("outline_text", Text, nullable=True),
    Column("stage", String(32), nullable=False, default="draft"),
    Column("export_path", Text, nullable=True),
    Column("approved_at", String(32), nullable=True),
    Column("approved_by", String(64), nullable=True),
    Column("created_at", String(32), nullable=False),
)

stage_exports = Table(
    "stage_exports", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("project_id", Integer, ForeignKey("projects.id"), nullable=False),
    Column("stage_name", String(64), nullable=False),
    Column("sequence_number", Integer, nullable=False),
    Column("export_path", Text, nullable=False),
    Column("word_count", Integer, nullable=True),
    Column("created_at", String(32), nullable=False),
)

# ═══ VOICE TABLES ═══

voice_profiles = Table(
    "voice_profiles", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("project_id", Integer, ForeignKey("projects.id"), unique=True, nullable=False),
    Column("profile_mode", String(16), nullable=False, default="full"),
    Column("computed_at", String(32), nullable=False),
    Column("avg_sentence_length", Float, nullable=True),
    Column("sentence_length_stddev", Float, nullable=True),
    Column("avg_paragraph_length", Float, nullable=True),
    Column("function_word_freq", Text, nullable=True),
    Column("punctuation_patterns", Text, nullable=True),
    Column("vocabulary_richness", Float, nullable=True),
    Column("dialog_ratio", Float, nullable=True),
    Column("adverb_density", Float, nullable=True),
    Column("passive_voice_rate", Float, nullable=True),
    Column("characteristic_phrases", Text, nullable=True),
    Column("tone_descriptor", String(128), nullable=True),
    Column("humor_style", String(128), nullable=True),
    Column("pacing_feel", String(128), nullable=True),
    Column("genre_markers", Text, nullable=True),
    Column("baseline_score", Float, nullable=True, default=100.0),
)

# ═══ SOURCE MATERIAL / REFERENCES ═══

source_materials = Table(
    "source_materials", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("project_id", Integer, ForeignKey("projects.id"), nullable=False),
    Column("material_type", String(32), nullable=False),
    Column("name", String(256), nullable=False),
    Column("file_path", Text, nullable=False),
    Column("entity", String(64), nullable=True),
    Column("content_hash", String(64), nullable=True),
    Column("word_count", Integer, nullable=True),
    Column("extracted_claims_json", Text, nullable=True),
    Column("added_at", String(32), nullable=False),
)

references = Table(
    "references_", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("project_id", Integer, ForeignKey("projects.id"), nullable=False),
    Column("title", String(512), nullable=False),
    Column("authors", String(512), nullable=True),
    Column("source_url", Text, nullable=True),
    Column("source_type", String(32), nullable=True),
    Column("content", Text, nullable=True),
    Column("content_hash", String(64), nullable=True),
    Column("summary", Text, nullable=True),
    Column("key_claims_json", Text, nullable=True),
    Column("reliability_score", Float, nullable=True, default=50.0),
    Column("citation_key", String(64), nullable=True),
    Column("metadata_json", Text, nullable=True),
    Column("ingested_at", String(32), nullable=True),
    Column("indexed", Integer, nullable=False, default=0),
)

reference_claims = Table(
    "reference_claims", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("reference_id", Integer, ForeignKey("references_.id"), nullable=False),
    Column("claim_text", Text, nullable=False),
    Column("claim_type", String(32), nullable=True),
    Column("page_or_section", String(64), nullable=True),
    Column("confidence", Float, nullable=True, default=0.5),
    Column("verified", Integer, nullable=True),
)

# ═══ ANALYSIS TABLES ═══

analysis_sections = Table(
    "analysis_sections", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("project_id", Integer, ForeignKey("projects.id"), nullable=False),
    Column("section_name", String(128), nullable=False),
    Column("content", Text, nullable=False),
    Column("score", Integer, nullable=True),
    Column("generated_at", String(32), nullable=False),
    Column("model_used", String(64), nullable=True),
)

# ═══ CHAPTERS (book_editing + book_writing) ═══

chapters = Table(
    "chapters", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("project_id", Integer, ForeignKey("projects.id"), nullable=False),
    Column("number", Integer, nullable=False),
    Column("title", String(256), nullable=True),
    Column("start_page", Integer, nullable=True),
    Column("end_page", Integer, nullable=True),
    Column("word_count", Integer, nullable=True),
    Column("summary", Text, nullable=True),
    Column("pov_character", String(128), nullable=True),
    Column("timeline_position", String(128), nullable=True),
    Column("tension_level", Integer, nullable=True),
    Column("pacing_notes", Text, nullable=True),
    Column("raw_text_excerpt", Text, nullable=True),
    Column("regime", String(32), nullable=True),
    Column("draft_text", Text, nullable=True),
    Column("draft_version", Integer, nullable=False, default=0),
    Column("edit_status", String(32), nullable=False, default="pending"),
)

scenes_editorial = Table(
    "scenes_editorial", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("chapter_id", Integer, ForeignKey("chapters.id"), nullable=False),
    Column("scene_number", Integer, nullable=False),
    Column("summary", Text, nullable=True),
    Column("location", String(256), nullable=True),
    Column("characters_present", Text, nullable=True),
    Column("conflict_type", String(64), nullable=True),
    Column("purpose", Text, nullable=True),
    Column("notes", Text, nullable=True),
)

characters = Table(
    "characters", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("project_id", Integer, ForeignKey("projects.id"), nullable=False),
    Column("name", String(256), nullable=False),
    Column("aliases", Text, nullable=True),
    Column("role", String(64), nullable=True),
    Column("first_appearance_chapter", Integer, nullable=True),
    Column("arc_summary", Text, nullable=True),
    Column("voice_notes", Text, nullable=True),
    Column("motivations", Text, nullable=True),
    Column("relationships", Text, nullable=True),
    Column("consistency_flags", Text, nullable=True),
)

themes = Table(
    "themes", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("project_id", Integer, ForeignKey("projects.id"), nullable=False),
    Column("name", String(256), nullable=False),
    Column("description", Text, nullable=True),
    Column("supporting_chapters", Text, nullable=True),
    Column("detracting_chapters", Text, nullable=True),
    Column("strength_score", Integer, nullable=True),
)

continuity = Table(
    "continuity", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("project_id", Integer, ForeignKey("projects.id"), nullable=False),
    Column("type", String(64), nullable=False),
    Column("chapter_id", Integer, nullable=True),
    Column("description", Text, nullable=False),
    Column("severity", String(16), nullable=False, default="NOTE"),
    Column("resolved", Integer, nullable=False, default=0),
)

# ═══ EDITING TABLES ═══

edit_proposals = Table(
    "edit_proposals", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("project_id", Integer, ForeignKey("projects.id"), nullable=False),
    Column("chapter_id", Integer, nullable=True),
    Column("proposal_type", String(32), nullable=False),
    Column("original_text", Text, nullable=False),
    Column("proposed_text", Text, nullable=False),
    Column("rationale", Text, nullable=True),
    Column("voice_preservation_score", Integer, nullable=True),
    Column("composite_score", Float, nullable=True),
    Column("tier", Integer, nullable=True),
    Column("match_candidates", Text, nullable=True),
    Column("status", String(16), nullable=False, default="PENDING"),
    Column("approved_by", String(64), nullable=True),
    Column("approved_at", String(32), nullable=True),
    Column("auto_applied_at", String(32), nullable=True),
)

edit_history = Table(
    "edit_history", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("proposal_id", Integer, ForeignKey("edit_proposals.id"), nullable=False),
    Column("document_copy", String(32), nullable=False),
    Column("applied_at", String(32), nullable=False),
    Column("applied_by", String(64), nullable=True),
    Column("diff_patch", Text, nullable=True),
)

# ═══ WRITER / ARTICLE / RESEARCH TABLES ═══

writer_projects = Table(
    "writer_projects", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("project_id", Integer, ForeignKey("projects.id"), nullable=False),
    Column("title", String(512), nullable=False),
    Column("style", String(32), nullable=False, default="research"),
    Column("topic", Text, nullable=False, default=""),
    Column("stage", String(32), nullable=False, default="outline_pending"),
    Column("outline_json", Text, nullable=True),
    Column("sections_json", Text, nullable=True),
    Column("audit_results_json", Text, nullable=True),
    Column("metadata_json", Text, nullable=True, default="{}"),
    Column("created_at", String(32), nullable=False),
    Column("updated_at", String(32), nullable=True),
    Column("approval_id", String(36), nullable=True),
)

# ═══ SCREENPLAY / PRODUCTION TABLES ═══

episodes = Table(
    "episodes", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("project_id", Integer, ForeignKey("projects.id"), nullable=False),
    Column("episode_number", Integer, nullable=False),
    Column("title", String(256), nullable=True),
    Column("logline", Text, nullable=True),
    Column("act_structure", Text, nullable=True),
    Column("target_runtime", Integer, nullable=True),
    Column("word_count", Integer, nullable=True),
    Column("source_file", Text, nullable=True),
    Column("status", String(32), nullable=False, default="draft"),
    Column("approved_at", String(32), nullable=True),
    Column("approved_by", String(64), nullable=True),
)

episode_text = Table(
    "episode_text", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("episode_id", Integer, ForeignKey("episodes.id"), unique=True, nullable=False),
    Column("raw_text", Text, nullable=False),
    Column("voice_score", Integer, nullable=True),
    Column("version", Integer, nullable=False, default=1),
    Column("generated_at", String(32), nullable=True),
)

screenplays = Table(
    "screenplays", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("episode_id", Integer, ForeignKey("episodes.id"), unique=True, nullable=False),
    Column("formatted_text", Text, nullable=False),
    Column("scene_count", Integer, nullable=True),
    Column("voice_score", Integer, nullable=True),
    Column("status", String(32), nullable=False, default="draft"),
    Column("approval_id", String(36), nullable=True),
    Column("approved_at", String(32), nullable=True),
    Column("approved_by", String(64), nullable=True),
)

scenes = Table(
    "scenes", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("screenplay_id", Integer, ForeignKey("screenplays.id"), nullable=False),
    Column("scene_number", Integer, nullable=False),
    Column("slugline", Text, nullable=False),
    Column("int_ext", String(8), nullable=True),
    Column("location", String(256), nullable=True),
    Column("time_of_day", String(32), nullable=True),
    Column("action_lines", Text, nullable=True),
    Column("characters", Text, nullable=True),
    Column("purpose", Text, nullable=True),
    Column("estimated_runtime", Integer, nullable=True),
)

shots = Table(
    "shots", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("scene_id", Integer, ForeignKey("scenes.id"), nullable=False),
    Column("shot_number", Integer, nullable=False),
    Column("duration_seconds", Integer, nullable=True),
    Column("shot_type", String(32), nullable=True),
    Column("camera_movement", String(32), nullable=True),
    Column("description", Text, nullable=False),
    Column("dialogue_excerpt", Text, nullable=True),
    Column("transition_in", String(32), nullable=True),
    Column("transition_out", String(32), nullable=True),
)

video_prompts = Table(
    "video_prompts", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("shot_id", Integer, ForeignKey("shots.id"), unique=True, nullable=False),
    Column("provider_target", String(32), nullable=False, default="generic"),
    Column("full_prompt", Text, nullable=False),
    Column("style_notes", Text, nullable=True),
    Column("character_refs", Text, nullable=True),
    Column("background_refs", Text, nullable=True),
    Column("style_refs", Text, nullable=True),
    Column("camera_instruction", Text, nullable=True),
    Column("lighting_notes", Text, nullable=True),
    Column("transition_notes", Text, nullable=True),
    Column("duration_seconds", Integer, nullable=True),
    Column("generation_status", String(32), nullable=False, default="pending"),
    Column("approval_id", String(36), nullable=True),
    Column("human_notes", Text, nullable=True),
)

storyboard = Table(
    "storyboard", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("episode_id", Integer, ForeignKey("episodes.id"), unique=True, nullable=False),
    Column("document_text", Text, nullable=False),
    Column("shot_count", Integer, nullable=True),
    Column("generated_at", String(32), nullable=True),
    Column("exported_at", String(32), nullable=True),
)

material_feed = Table(
    "material_feed", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("project_id", Integer, ForeignKey("projects.id"), nullable=False),
    Column("category", String(32), nullable=False),
    Column("name", String(256), nullable=False),
    Column("description", Text, nullable=True),
    Column("file_path", Text, nullable=True),
    Column("tags", Text, nullable=True),
    Column("usage_count", Integer, nullable=False, default=0),
    Column("added_at", String(32), nullable=True),
    Column("added_by", String(32), nullable=True, default="auto"),
)

# ═══ PIPELINE + CONTEXT ═══

pipeline_runs = Table(
    "pipeline_runs", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("project_id", Integer, ForeignKey("projects.id"), nullable=False),
    Column("stage", String(64), nullable=False),
    Column("started_at", String(32), nullable=False),
    Column("completed_at", String(32), nullable=True),
    Column("status", String(16), nullable=False, default="running"),
    Column("model_used", String(64), nullable=True),
    Column("tokens_used", Integer, nullable=True),
    Column("error_msg", Text, nullable=True),
)

project_context = Table(
    "project_context", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("project_id", Integer, ForeignKey("projects.id"), unique=True, nullable=False),
    Column("editorial_notes", Text, nullable=True, default=""),
    Column("director_notes", Text, nullable=True, default=""),
    Column("auto_context", Text, nullable=True, default=""),
    Column("updated_at", String(32), nullable=True),
)

# ═══ INDICES ═══

Index("ix_projects_entity", projects.c.entity)
Index("ix_projects_type", projects.c.project_type)
Index("ix_projects_status", projects.c.status)
Index("ix_edit_proposals_project", edit_proposals.c.project_id)
Index("ix_edit_proposals_status", edit_proposals.c.status)
Index("ix_references_project", references.c.project_id)
Index("ix_chapters_project", chapters.c.project_id)
Index("ix_episodes_project", episodes.c.project_id)
Index("ix_stage_exports_project", stage_exports.c.project_id)


def get_engine(db_path: str):
    """Create a SQLAlchemy engine for a project database."""
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    metadata.create_all(engine)
    return engine
