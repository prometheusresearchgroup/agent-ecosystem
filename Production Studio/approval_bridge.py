"""
approval_bridge.py — Submit production artifacts to Approval Hub (8096).
All bot outputs require Jonathan's approval. This module handles the submit
and status-check cycle.

Never blocks the pipeline — always returns immediately with a proposal_id.
"""
import json
import os
import logging
from typing import Optional

import httpx

logger = logging.getLogger(__name__)

APPROVAL_HUB_URL = os.getenv("APPROVAL_HUB_URL", "http://localhost:8096")


def propose(entity: str, stage: str, artifact_type: str, content: str,
            destination: dict = None) -> Optional[str]:
    """
    Submit a production artifact for Jonathan's approval.
    Returns proposal_id (UUID string) or None on failure.
    """
    try:
        payload = {
            "entity": entity,
            "bot_name": f"production_studio_{stage}",
            "output_type": artifact_type,
            "draft_content": content[:50_000],
            "destination": json.dumps(destination) if destination else None,
        }
        resp = httpx.post(f"{APPROVAL_HUB_URL}/propose", json=payload, timeout=10.0)
        resp.raise_for_status()
        return resp.json().get("proposal_id")
    except Exception as e:
        logger.warning(f"Approval bridge: propose failed: {e}")
        return None


def check_status(proposal_id: str) -> str:
    """Returns: 'pending' | 'approved' | 'rejected' | 'revision_requested'"""
    try:
        resp = httpx.get(f"{APPROVAL_HUB_URL}/proposal/{proposal_id}", timeout=5.0)
        resp.raise_for_status()
        return resp.json().get("status", "unknown")
    except Exception as e:
        logger.warning(f"Approval bridge: check_status failed: {e}")
        return "unknown"
