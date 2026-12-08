"""CIA Intel — Hypothesis + Assumption Matrix endpoints."""
import os
import sys
from fastapi import APIRouter

router = APIRouter(prefix="/hypotheses", tags=["hypotheses"])

_PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
if _PT_ROOT not in sys.path:
    sys.path.insert(0, _PT_ROOT)

from memory.hypothesis import (
    get_active_hypotheses, get_resolved_hypotheses,
    get_hypothesis_stats,
)
from memory.assumption import (
    Assumption, store_assumption,
    get_all_assumptions, get_flagged_assumptions, get_assumption_stats,
)

# Use MASTER store DB
_MASTER_DB = os.path.join(_PT_ROOT, "data", "memory", "master.db")


@router.get("")
def list_hypotheses(domain: str = None, status: str = "active", limit: int = 50):
    """List hypotheses relevant to CIA Intel."""
    if status == "active":
        hyps = get_active_hypotheses(_MASTER_DB, domain=domain)
    else:
        hyps = get_resolved_hypotheses(_MASTER_DB, domain=domain, limit=limit)
    return {"hypotheses": hyps[:limit], "total": len(hyps)}


@router.get("/stats")
def hypothesis_stats():
    """Get hypothesis statistics."""
    return get_hypothesis_stats(_MASTER_DB)


# ── Assumption Matrix ────────────────────────────────────────────────────────

@router.get("/assumptions")
def list_assumptions(status: str = None, domain: str = None, limit: int = 50):
    """List assumptions from the matrix."""
    asms = get_all_assumptions(_MASTER_DB, status=status, domain=domain, limit=limit)
    return {"assumptions": asms, "total": len(asms)}


@router.get("/assumptions/flagged")
def flagged_assumptions(limit: int = 20):
    """List assumptions flagged for attention (≥2 of 3 hypotheses confirmed)."""
    flagged = get_flagged_assumptions(_MASTER_DB, limit=limit)
    return {"flagged": flagged, "total": len(flagged)}


@router.get("/assumptions/stats")
def assumption_statistics():
    """Get assumption matrix statistics."""
    return get_assumption_stats(_MASTER_DB)


@router.post("/assumptions")
def create_assumption(
    statement: str,
    domain: str = "geopolitical",
    provenance: str = "human",
    provenance_detail: str = "",
):
    """Create a new assumption (enters wave state for triad generation)."""
    import json
    asm = Assumption(
        statement=statement,
        domain=domain,
        provenance=provenance,
        provenance_detail=provenance_detail,
        source_service="cia_intel",
        tags=json.dumps(["cia_intel", domain]),
    )
    asm_id = store_assumption(_MASTER_DB, asm)
    return {"id": asm_id, "status": "wave"}
