"""
routers/voice_library.py — FastAPI router for the global voice profile library.

Endpoints:
  GET    /voice-library                          — Search/list voice profiles
  POST   /voice-library                          — Create a new voice profile entry
  GET    /voice-library/{entry_id}               — Get a single entry
  DELETE /voice-library/{entry_id}               — Remove an entry
  POST   /voice-library/from-project/{project_slug} — Save a project's computed voice to the library
  POST   /projects/{project_id}/voice/borrow     — Borrow a voice profile for a project
"""
import json
import logging
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from core.voice_library import VoiceLibrary
from core.voice import compute_voice_profile

log = logging.getLogger("we.voice_library")

router = APIRouter(tags=["voice-library"])

# Singleton library instance — initialised on first use
_library: Optional[VoiceLibrary] = None

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
PROJECTS_DIR = Path(__file__).resolve().parent.parent / "projects"


def _get_library() -> VoiceLibrary:
    """Lazy-init the VoiceLibrary singleton."""
    global _library
    if _library is None:
        db_path = DATA_DIR / "voice_library.db"
        _library = VoiceLibrary(db_path)
    return _library


# ── Request / Response Models ────────────────────────────────────────────────

class CreateVoiceEntry(BaseModel):
    name: str
    profile: dict = Field(..., description="Voice metrics dict (from compute_voice_profile)")
    sample_text: str = ""
    tags: list[str] = Field(default_factory=list)
    entity: str = ""
    project_slug: str = ""
    source_title: str = ""
    source_author: str = ""
    description: str = ""
    profile_mode: str = "full"


class BorrowRequest(BaseModel):
    voice_entry_id: str
    purpose: str = "reference"


class FromProjectRequest(BaseModel):
    name: str = ""
    sample_text: str = ""
    tags: list[str] = Field(default_factory=list)
    entity: str = ""
    source_title: str = ""
    source_author: str = ""
    description: str = ""


# ── Endpoints ────────────────────────────────────────────────────────────────

@router.get("/voice-library")
async def search_voice_profiles(
    q: str = Query("", description="Free-text search query"),
    tags: str = Query("", description="Comma-separated tags to filter by"),
    entity: str = Query("", description="Entity name to filter by"),
    limit: int = Query(20, ge=1, le=100, description="Max results"),
):
    """Search and list voice profiles in the library."""
    lib = _get_library()
    tag_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else None
    results = lib.search(
        query=q,
        tags=tag_list,
        entity=entity or None,
        limit=limit,
    )
    log.info("Voice library search: q=%r tags=%r entity=%r => %d results",
             q, tag_list, entity, len(results))
    return {"count": len(results), "entries": results}


@router.post("/voice-library", status_code=201)
async def create_voice_entry(req: CreateVoiceEntry):
    """Create a new voice profile entry in the library."""
    lib = _get_library()
    entry_id = lib.save_profile(
        name=req.name,
        profile=req.profile,
        sample_text=req.sample_text,
        tags=req.tags,
        entity=req.entity or None,
        project_slug=req.project_slug or None,
        source_title=req.source_title,
        source_author=req.source_author,
        description=req.description,
        profile_mode=req.profile_mode,
    )
    log.info("Created voice entry '%s' => %s", req.name, entry_id)
    return {"id": entry_id, "name": req.name}


@router.get("/voice-library/{entry_id}")
async def get_voice_entry(entry_id: str):
    """Retrieve a single voice profile entry by ID."""
    lib = _get_library()
    entry = lib.get(entry_id)
    if not entry:
        raise HTTPException(404, f"Voice entry {entry_id} not found")
    return entry


@router.delete("/voice-library/{entry_id}")
async def delete_voice_entry(entry_id: str):
    """Remove a voice profile entry from the library."""
    lib = _get_library()
    deleted = lib.delete(entry_id)
    if not deleted:
        raise HTTPException(404, f"Voice entry {entry_id} not found")
    log.info("Deleted voice entry %s", entry_id)
    return {"deleted": True, "id": entry_id}


@router.post("/voice-library/from-project/{project_slug}", status_code=201)
async def save_from_project(project_slug: str, req: FromProjectRequest):
    """Save a project's computed voice profile to the global library.

    Reads the project's voice profile from its stored data (voice_profile.json
    or the project DB) and creates a library entry from it.
    """
    lib = _get_library()

    # Locate the project directory
    project_dir = PROJECTS_DIR / project_slug
    if not project_dir.is_dir():
        raise HTTPException(404, f"Project '{project_slug}' not found")

    # Try to load existing voice profile from common locations
    profile = None
    sample = req.sample_text

    # Strategy 1: voice_profile.json in the project dir
    vp_path = project_dir / "voice_profile.json"
    if vp_path.exists():
        try:
            profile = json.loads(vp_path.read_text())
            log.info("Loaded voice profile from %s", vp_path)
        except (json.JSONDecodeError, OSError) as e:
            log.warning("Failed to read %s: %s", vp_path, e)

    # Strategy 2: Compute from original manuscript text
    if profile is None:
        original_dir = project_dir / "original"
        if original_dir.is_dir():
            docx_files = list(original_dir.glob("*.docx"))
            if docx_files:
                try:
                    from core.documents import read_docx_text
                    text = read_docx_text(docx_files[0])
                    if text.strip():
                        profile = compute_voice_profile(text)
                        if not sample:
                            sample = text[:2000]
                        log.info("Computed voice profile from %s", docx_files[0])
                except Exception as e:
                    log.warning("Failed to compute voice from docx: %s", e)

    # Strategy 3: plain text files
    if profile is None:
        txt_files = list(project_dir.glob("*.txt"))
        for tf in txt_files:
            try:
                text = tf.read_text(encoding="utf-8")
                if len(text.strip()) > 100:
                    profile = compute_voice_profile(text)
                    if not sample:
                        sample = text[:2000]
                    log.info("Computed voice profile from %s", tf)
                    break
            except Exception as e:
                log.warning("Failed to read %s: %s", tf, e)

    if profile is None:
        raise HTTPException(
            422,
            f"Could not derive a voice profile for project '{project_slug}'. "
            "Ensure the project has a voice_profile.json, an original/ docx, or text files.",
        )

    name = req.name or f"{project_slug} voice"
    entry_id = lib.save_profile(
        name=name,
        profile=profile,
        sample_text=sample,
        tags=req.tags,
        entity=req.entity or None,
        project_slug=project_slug,
        source_title=req.source_title,
        source_author=req.source_author,
        description=req.description,
    )
    log.info("Saved project '%s' voice as library entry %s", project_slug, entry_id)
    return {"id": entry_id, "name": name, "project_slug": project_slug}


@router.post("/projects/{project_id}/voice/borrow")
async def borrow_voice(project_id: str, req: BorrowRequest):
    """Borrow a voice profile from the library for use in a project.

    The project_id here is used as the project_slug for the borrowing record.
    """
    lib = _get_library()
    try:
        lib.borrow(
            project_slug=project_id,
            entry_id=req.voice_entry_id,
            purpose=req.purpose,
        )
    except ValueError as e:
        raise HTTPException(404, str(e))

    # Return the borrowings list so the caller can see what's active
    borrowings = lib.get_borrowings(project_id)
    log.info("Project '%s' borrowed voice %s (purpose: %s)",
             project_id, req.voice_entry_id, req.purpose)
    return {
        "project_id": project_id,
        "borrowed": req.voice_entry_id,
        "purpose": req.purpose,
        "total_borrowings": len(borrowings),
    }
