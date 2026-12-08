"""Writing Engine — Edit proposal management endpoints."""
import logging
from fastapi import APIRouter, HTTPException, Query
from typing import Optional

logger = logging.getLogger("we.editing")
router = APIRouter(prefix="/projects/{project_id}/edits")


@router.get("")
def list_edit_proposals(project_id: int, status: Optional[str] = None, limit: int = Query(50, le=200)):
    """List edit proposals for a project."""
    # Phase 2: Wire to editing/proposals.py
    return {"project_id": project_id, "proposals": [], "message": "Edit proposals — Phase 2"}


@router.post("/propose")
def propose_edits(project_id: int):
    """Generate edit proposals for the current draft."""
    return {"project_id": project_id, "status": "not_implemented", "message": "Edit proposal generation — Phase 2"}


@router.post("/{edit_id}/approve")
def approve_edit(project_id: int, edit_id: int, approved_by: str = "jonathan"):
    """Approve an edit proposal."""
    return {"edit_id": edit_id, "status": "approved", "message": "Phase 2"}


@router.post("/{edit_id}/reject")
def reject_edit(project_id: int, edit_id: int, reason: str = ""):
    """Reject an edit proposal."""
    return {"edit_id": edit_id, "status": "rejected", "message": "Phase 2"}
