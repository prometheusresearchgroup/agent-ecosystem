"""
live_learner.py — Adaptive confidence from approval/rejection history per pipeline stage.
Same pattern as book editor's live_learner.py.
"""
import json
from pathlib import Path
from datetime import datetime

STATE_FILE = Path(__file__).parent / "data" / "learner_state.json"

RECALC_WINDOW = 10
KILL_SWITCH_REJECTION_RATE = 0.70
BOOST_APPROVAL_RATE = 0.80
DEFAULT_MULTIPLIER = 1.0

# Pipeline stage types tracked
STAGE_TYPES = [
    "EPISODIC_BREAKDOWN",
    "SCREENPLAY",
    "SHOT_PLAN",
    "STORYBOARD",
    "VIDEO_PROMPT",
]


def _ensure_state_dir():
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)


def _load_state() -> dict:
    _ensure_state_dir()
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    return {"types": {}, "updated_at": None}


def _save_state(state: dict):
    _ensure_state_dir()
    state["updated_at"] = datetime.utcnow().isoformat()
    STATE_FILE.write_text(json.dumps(state, indent=2))


def _get_type_state(state: dict, stage_type: str) -> dict:
    if stage_type not in state["types"]:
        state["types"][stage_type] = {
            "approvals": 0,
            "rejections": 0,
            "total": 0,
            "multiplier": DEFAULT_MULTIPLIER,
            "kill_switch": False,
            "boosted": False,
        }
    return state["types"][stage_type]


def record_decision(stage_type: str, approved: bool):
    """Record an approval or rejection."""
    state = _load_state()
    ts = _get_type_state(state, stage_type)

    if approved:
        ts["approvals"] += 1
    else:
        ts["rejections"] += 1
    ts["total"] += 1

    if ts["total"] % RECALC_WINDOW == 0:
        _recalculate(ts)

    _save_state(state)


def _recalculate(ts: dict):
    total = ts["total"]
    if total == 0:
        return
    approval_rate = ts["approvals"] / total
    rejection_rate = ts["rejections"] / total

    if rejection_rate >= KILL_SWITCH_REJECTION_RATE and total >= RECALC_WINDOW:
        ts["kill_switch"] = True
        ts["multiplier"] = 0.5
        ts["boosted"] = False
        return

    if approval_rate >= BOOST_APPROVAL_RATE and total >= RECALC_WINDOW:
        ts["boosted"] = True
        ts["kill_switch"] = False
        ts["multiplier"] = 1.2
        return

    ts["kill_switch"] = False
    ts["boosted"] = False
    ts["multiplier"] = round(0.7 + approval_rate * 0.4, 3)


def get_multiplier(stage_type: str) -> float:
    state = _load_state()
    ts = _get_type_state(state, stage_type)
    return ts["multiplier"]


def is_kill_switched(stage_type: str) -> bool:
    state = _load_state()
    ts = _get_type_state(state, stage_type)
    return ts.get("kill_switch", False)


def get_status() -> dict:
    state = _load_state()
    result = {}
    for stype, ts in state.get("types", {}).items():
        total = ts.get("total", 0)
        result[stype] = {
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
