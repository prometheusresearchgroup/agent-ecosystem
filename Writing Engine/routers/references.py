"""Writing Engine — Source material and reference management."""
import logging
from fastapi import APIRouter, HTTPException, Query
from typing import Optional

logger = logging.getLogger("we.references")
router = APIRouter(prefix="/projects/{project_id}/references")


@router.get("")
def list_references(project_id: int, material_type: Optional[str] = None):
    """List source materials and references for a project."""
    return {"project_id": project_id, "references": [], "message": "References — Phase 2"}


@router.post("")
def add_reference(project_id: int):
    """Add a source material reference (by file path, not copied)."""
    return {"project_id": project_id, "status": "not_implemented", "message": "Phase 2"}


@router.post("/import-cia")
def import_cia_references(project_id: int):
    """Import verified investigations from CIA Intel as references."""
    return {"project_id": project_id, "status": "not_implemented", "message": "Phase 2"}
