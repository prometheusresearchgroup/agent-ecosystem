"""
live_learner.py — Adaptive confidence from edit approval/rejection history.

Adapted from the trading bot's live_learner.py. Tracks approval/rejection rates
per proposal_type and adjusts confidence multipliers accordingly.

Kill-switch: if a proposal type has >70% rejection rate -> mandatory review.
Boost: if a type has >80% approval rate -> increase auto-apply aggressiveness.

Dependencies: stdlib only. No external API calls.
"""
import json
import logging
import math
from pathlib import Path
from typing import Optional
from datetime import datetime

logger = logging.getLogger(__name__)


STATE_FILE = Path(__file__).parent / "data" / "learner_state.json"

# After this many decisions, recalculate multipliers
RECALC_WINDOW = 10

# Decay: recent decisions count more heavily
DECAY_HALF_LIFE = 20  # decisions — older than this decay by 0.5 per half-life

# Thresholds
KILL_SWITCH_REJECTION_RATE = 0.70
BOOST_APPROVAL_RATE = 0.80
DEFAULT_MULTIPLIER = 1.0


def _ensure_state_dir():
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)


def _load_state() -> dict:
    """Load learner state from disk."""
    _ensure_state_dir()
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    return {"types": {}, "updated_at": None}


def _save_state(state: dict):
    """Persist learner state to disk."""
    _ensure_state_dir()
    state["updated_at"] = datetime.utcnow().isoformat()
    STATE_FILE.write_text(json.dumps(state, indent=2))


def _get_type_state(state: dict, proposal_type: str) -> dict:
    """Get or initialize state for a proposal type."""
    if proposal_type not in state["types"]:
        state["types"][proposal_type] = {
            "approvals": 0,
            "rejections": 0,
            "total": 0,
            "decisions": [],  # ordered list of booleans (True=approved)
            "multiplier": DEFAULT_MULTIPLIER,
            "kill_switch": False,
            "boosted": False,
        }
    # Backwards-compat: add decisions list if missing from old state
    if "decisions" not in state["types"][proposal_type]:
        ts = state["types"][proposal_type]
        ts["decisions"] = (
            [True] * ts.get("approvals", 0) + [False] * ts.get("rejections", 0)
        )
    return state["types"][proposal_type]


def record_decision(proposal_type: str, approved: bool):
    """Record an approval or rejection and recalculate if window reached."""
    proposal_type = proposal_type.upper()  # Normalize case
    state = _load_state()
    ts = _get_type_state(state, proposal_type)

    if approved:
        ts["approvals"] += 1
    else:
        ts["rejections"] += 1
    ts["total"] += 1
    ts["decisions"].append(approved)

    # Recalculate every RECALC_WINDOW decisions
    if ts["total"] % RECALC_WINDOW == 0:
        _recalculate(ts)

    _save_state(state)
    logger.info(
        "Recorded %s decision for %s (total=%d, multiplier=%.3f)",
        "APPROVED" if approved else "REJECTED",
        proposal_type,
        ts["total"],
        ts["multiplier"],
    )


def _windowed_rate(decisions: list[bool]) -> tuple[float, float]:
    """Compute weighted approval/rejection rates with exponential decay.

    The most recent DECAY_HALF_LIFE decisions count at full weight.
    Older decisions decay by 0.5 per additional half-life of age.

    Returns (weighted_approval_rate, weighted_rejection_rate).
    """
    n = len(decisions)
    if n == 0:
        return 0.0, 0.0

    weighted_approvals = 0.0
    weighted_total = 0.0

    for i, approved in enumerate(decisions):
        # age = how many decisions ago (0 = most recent)
        age = n - 1 - i
        # Weight: full (1.0) for the most recent DECAY_HALF_LIFE decisions,
        # then exponential decay for older ones
        if age <= DECAY_HALF_LIFE:
            weight = 1.0
        else:
            excess = age - DECAY_HALF_LIFE
            weight = math.pow(0.5, excess / DECAY_HALF_LIFE)

        weighted_total += weight
        if approved:
            weighted_approvals += weight

    if weighted_total == 0:
        return 0.0, 0.0

    approval_rate = weighted_approvals / weighted_total
    rejection_rate = 1.0 - approval_rate
    return approval_rate, rejection_rate


def _recalculate(ts: dict):
    """Recalculate multiplier based on weighted approval/rejection rates."""
    total = ts["total"]
    if total == 0:
        return

    decisions = ts.get("decisions", [])
    if decisions:
        approval_rate, rejection_rate = _windowed_rate(decisions)
    else:
        # Fallback for legacy state without decisions list
        approval_rate = ts["approvals"] / total
        rejection_rate = ts["rejections"] / total

    # Kill switch: too many rejections
    if rejection_rate >= KILL_SWITCH_REJECTION_RATE and total >= RECALC_WINDOW:
        ts["kill_switch"] = True
        ts["multiplier"] = 0.5  # Halve confidence
        ts["boosted"] = False
        logger.warning(
            "Kill switch activated: weighted rejection rate %.1f%% (total=%d)",
            rejection_rate * 100,
            total,
        )
        return

    # Boost: high approval rate
    if approval_rate >= BOOST_APPROVAL_RATE and total >= RECALC_WINDOW:
        ts["boosted"] = True
        ts["kill_switch"] = False
        ts["multiplier"] = 1.2  # 20% boost
        return

    # Normal: scale linearly between 0.7 and 1.1
    ts["kill_switch"] = False
    ts["boosted"] = False
    ts["multiplier"] = round(0.7 + approval_rate * 0.4, 3)


def get_multiplier(proposal_type: str) -> float:
    """Get the current confidence multiplier for a proposal type."""
    state = _load_state()
    ts = _get_type_state(state, proposal_type.upper())
    return ts["multiplier"]


def is_kill_switched(proposal_type: str) -> bool:
    """Check if a proposal type has been kill-switched (mandatory review)."""
    state = _load_state()
    ts = _get_type_state(state, proposal_type.upper())
    return ts.get("kill_switch", False)


def get_status() -> dict:
    """Return current learner status for all proposal types."""
    state = _load_state()
    result = {}
    for ptype, ts in state.get("types", {}).items():
        total = ts.get("total", 0)
        result[ptype] = {
            "approvals": ts.get("approvals", 0),
            "rejections": ts.get("rejections", 0),
            "total": total,
            "approval_rate": round(ts["approvals"] / total, 3) if total > 0 else 0.0,
            "multiplier": ts.get("multiplier", DEFAULT_MULTIPLIER),
            "kill_switch": ts.get("kill_switch", False),
            "boosted": ts.get("boosted", False),
        }
    result["updated_at"] = state.get("updated_at")
    return result


def sync_from_db(db_path: Path):
    """Rebuild learner state from the edit_proposals table."""
    import sqlite3
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """SELECT proposal_type, status, COUNT(*) as cnt
           FROM edit_proposals
           WHERE status IN ('APPROVED', 'AUTO_APPLIED', 'APPLIED', 'REJECTED')
           GROUP BY proposal_type, status"""
    ).fetchall()
    conn.close()

    state = {"types": {}, "updated_at": None}
    for row in rows:
        ptype = row["proposal_type"]
        ts = _get_type_state(state, ptype)
        if row["status"] in ("APPROVED", "AUTO_APPLIED", "APPLIED"):
            ts["approvals"] += row["cnt"]
        elif row["status"] == "REJECTED":
            ts["rejections"] += row["cnt"]
        ts["total"] += row["cnt"]

    for ts in state["types"].values():
        _recalculate(ts)

    _save_state(state)
    return state
