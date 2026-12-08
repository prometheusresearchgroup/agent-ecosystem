"""
Claude Interaction Stub — placeholder for future AI Router integration.
"""
from datetime import datetime, timezone

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(prefix="/hub")


class ClaudeMessage(BaseModel):
    message: str


@router.post("/claude")
async def claude_chat(msg: ClaudeMessage):
    return {
        "response": (
            "Claude interaction is not yet wired to a live backend. "
            "This will connect to the AI Router (ai_router.py) for "
            "multi-provider AI responses. For now, use Claude Code CLI directly."
        ),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "status": "stub",
    }
