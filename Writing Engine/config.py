"""
Wiggle Worm Writing Engine — Configuration

Entity paths, face configs, and service settings.
All paths are configurable via environment variables for server migration.
"""
import os
from pathlib import Path

# ── Root paths (configurable for server migration) ─────────────────────
ECOSYSTEM_ROOT = Path(os.getenv(
    "WW_ECOSYSTEM_ROOT",
    "/root/rhetroiluso"
))

WW_ROOT = ECOSYSTEM_ROOT / "Wiggle Worm Media"
ENGINE_ROOT = Path(__file__).parent

# ── Entity paths ───────────────────────────────────────────────────────
ENTITY_PATHS = {
    "wiggleworm": {
        "root": WW_ROOT / "Wiggle Worm Media",
        "projects": "Structure/Wiggle_worm_business/",
        "output": "Structure/Wiggle_worm_business/Content/",
    },
    "basement_productions": {
        "root": WW_ROOT / "Basement Productions",
        "projects": "Structure/Basement_Productions_business/Shows/Projects/",
        "output": "Structure/Basement_Productions_business/Shows/",
    },
    "dengjen": {
        "root": WW_ROOT / "DengJen",
        "projects": "projects/",
        "output": "projects/",
    },
    "lizard_brain": {
        "root": WW_ROOT / "Lizard Brain",
        "projects": "Structure/Lizard_Brain_business/",
        "output": "Structure/Lizard_Brain_business/",
    },
    "project_prometheus": {
        "root": ECOSYSTEM_ROOT / "project_prometheus",
        "projects": "scientific_articles/",
        "output": "scientific_articles/",
    },
}

VALID_ENTITIES = list(ENTITY_PATHS.keys())

# ── Project types ("faces") ────────────────────────────────────────────
VALID_PROJECT_TYPES = [
    "book_editing",
    "article",
    "research_paper",
    "book_writing",
    "screenplay",
]

FACE_CONFIGS = {
    "book_editing": {
        "voice_mode": "full",
        "scorer_signals": "editorial",
        "copy_structure": ["original", "human_approved", "ai_auto"],
        "requires_source": True,
        "pipeline_stages": [
            "created", "ingesting", "analyzed",
            "proposing", "editing", "reviewing",
            "exporting", "complete",
        ],
    },
    "article": {
        "voice_mode": "full",
        "scorer_signals": "editorial",
        "copy_structure": ["original", "working", "exports"],
        "requires_source": False,
        "pipeline_stages": [
            "created", "instruction_set",
            "outline_draft", "outline_approved",
            "writing", "draft_complete",
            "auditing", "editing", "edit_approved",
            "final_sweep", "publishing", "complete",
        ],
    },
    "research_paper": {
        "voice_mode": "full",
        "scorer_signals": "editorial",
        "copy_structure": ["original", "working", "exports"],
        "requires_source": False,
        "pipeline_stages": [
            "created", "instruction_set",
            "outline_draft", "outline_approved",
            "writing", "draft_complete",
            "auditing", "editing", "edit_approved",
            "final_sweep", "publishing", "complete",
        ],
    },
    "book_writing": {
        "voice_mode": "full",
        "scorer_signals": "editorial",
        "copy_structure": ["original", "working", "exports"],
        "requires_source": False,
        "pipeline_stages": [
            "created", "instruction_set",
            "outline_draft", "outline_approved",
            "chapter_drafting", "chapters_complete",
            "editing", "edit_approved",
            "compiling", "final_sweep",
            "publishing", "complete",
        ],
    },
    "screenplay": {
        "voice_mode": "creative",
        "scorer_signals": "production",
        "copy_structure": ["original", "working", "exports", "material_feed"],
        "requires_source": True,
        "pipeline_stages": [
            "created", "ingesting", "analyzed",
            "instruction_set",
            "outline_draft", "outline_approved",
            "episodic", "episodes_approved",
            "screenplay", "screenplay_approved",
            "shotplan", "storyboard", "videoprompts",
            "complete",
        ],
    },
}

# ── Service settings ───────────────────────────────────────────────────
PORT = int(os.getenv("WRITING_ENGINE_PORT", "8095"))
WRITING_ENGINE_TOKEN = os.getenv("WRITING_ENGINE_TOKEN", "")

# ── Integration endpoints ──────────────────────────────────────────────
APPROVAL_HUB_URL = os.getenv("APPROVAL_HUB_URL", "http://localhost:8096")
MEMORY_CORTEX_URL = os.getenv("MEMORY_CORTEX_URL", "http://localhost:8101")
CIA_INTEL_URL = os.getenv("CIA_INTEL_URL", "http://localhost:8102")
CONTENT_PIPELINE_URL = os.getenv("CONTENT_PIPELINE_URL", "http://localhost:8098")

# ── Voice settings ─────────────────────────────────────────────────────
VOICE_LIBRARY_DB = ENGINE_ROOT / "data" / "voice_library.db"

# ── Composite scorer signal sets ───────────────────────────────────────
# Each face selects which signal set to use
SCORER_SIGNAL_SETS = {
    "editorial": {
        "voice_preservation": 0.25,
        "thesis_alignment": 0.25,
        "readability_delta": 0.15,
        "information_preservation": 0.15,
        "narrative_flow": 0.10,
        "word_economy": 0.10,
    },
    "production": {
        "voice_preservation": 0.30,
        "narrative_coherence": 0.25,
        "format_compliance": 0.20,
        "visual_specificity": 0.15,
        "character_consistency": 0.10,
    },
}

# ── Editing thresholds ─────────────────────────────────────────────────
AUTO_APPLY_VOICE_THRESHOLD = 70      # Auto-apply edits with voice score >= this
KILL_SWITCH_REJECTION_RATE = 0.70    # Kill switch if rejection rate exceeds this
CLUSTER_SIMILARITY_THRESHOLD = 0.85  # Dedup threshold


def get_entity_root(entity: str) -> Path:
    """Get the root path for an entity."""
    cfg = ENTITY_PATHS.get(entity)
    if not cfg:
        raise ValueError(f"Unknown entity: {entity}. Valid: {VALID_ENTITIES}")
    return Path(cfg["root"])


def get_output_dir(entity: str, project_type: str, project_slug: str) -> Path:
    """Compute the output directory for a project."""
    cfg = ENTITY_PATHS.get(entity)
    if not cfg:
        raise ValueError(f"Unknown entity: {entity}")
    base = Path(cfg["root"]) / cfg["output"]
    return base / project_type / project_slug


def resolve_entity_path(tokenized_path: str) -> Path:
    """Resolve a tokenized path like {ENTITY:prometheus}/papers/file.md to absolute."""
    if not tokenized_path.startswith("{ENTITY:"):
        return Path(tokenized_path)
    # Extract entity name
    end = tokenized_path.index("}")
    entity = tokenized_path[8:end]
    remainder = tokenized_path[end + 1:].lstrip("/")
    root = get_entity_root(entity)
    return root / remainder


def tokenize_path(absolute_path: str) -> str:
    """Convert an absolute path to a tokenized path for portability."""
    path = str(absolute_path)
    for entity, cfg in ENTITY_PATHS.items():
        root = str(cfg["root"])
        if path.startswith(root):
            remainder = path[len(root):].lstrip("/")
            return f"{{ENTITY:{entity}}}/{remainder}"
    return path  # Can't tokenize — return as-is
