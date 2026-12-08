"""Writing Engine — Screenplay/production-specific endpoints."""
import logging
from fastapi import APIRouter, HTTPException, Query
from typing import Optional

logger = logging.getLogger("we.production")
router = APIRouter(prefix="/projects/{project_id}")


@router.post("/episodes/generate")
def generate_episodes(project_id: int, episode_count: int = 6, target_runtime: int = 30):
    """Generate episode breakdown from story analysis."""
    return {"project_id": project_id, "status": "not_implemented", "message": "Screenplay face — Phase 2"}


@router.get("/episodes")
def list_episodes(project_id: int):
    """List episodes for a screenplay project."""
    return {"project_id": project_id, "episodes": [], "message": "Phase 2"}


@router.post("/episodes/{episode_id}/screenplay")
def generate_screenplay(project_id: int, episode_id: int):
    """Generate screenplay for an episode."""
    return {"status": "not_implemented", "message": "Phase 2"}


@router.post("/screenplays/{screenplay_id}/shots")
def generate_shots(project_id: int, screenplay_id: int):
    """Generate shot plan for a screenplay."""
    return {"status": "not_implemented", "message": "Phase 2"}


@router.post("/episodes/{episode_id}/storyboard")
def generate_storyboard(project_id: int, episode_id: int):
    """Generate storyboard for an episode."""
    return {"status": "not_implemented", "message": "Phase 2"}


@router.post("/episodes/{episode_id}/videoprompts")
def generate_videoprompts(project_id: int, episode_id: int):
    """Generate video prompts for an episode."""
    return {"status": "not_implemented", "message": "Phase 2"}


@router.get("/material")
def list_material(project_id: int, category: Optional[str] = None):
    """List material feed entries."""
    return {"project_id": project_id, "materials": [], "message": "Phase 2"}
