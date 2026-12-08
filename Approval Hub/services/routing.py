"""
Approval Hub — Output Routing Service

When Jonathan approves a proposal, this module routes the content
to its destination based on `output_type` and `destination` config.

Supported route types:
  file       — write content to destination.path
  http_post  — POST content JSON to destination.url (with optional bearer token)
  log        — append to entity-specific log file
  generic    — no auto-routing; marked action_taken with note

Returns: {"status": "ok", "detail": ...} or raises RuntimeError on failure.
"""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import httpx

LOG_BASE = Path("/var/log/ww-approvals")


def _ts() -> str:
    return datetime.now(timezone.utc).isoformat()


def route_approved_proposal(proposal: dict) -> dict:
    """
    Attempt to route an approved proposal to its destination.
    Returns detail dict. Raises RuntimeError on hard failure.
    """
    output_type = proposal.get("output_type", "generic")
    raw_dest = proposal.get("destination")
    destination = json.loads(raw_dest) if raw_dest else {}
    content = proposal.get("draft_content", "")

    if output_type == "file":
        return _route_file(proposal, destination, content)
    elif output_type == "http_post":
        return _route_http_post(proposal, destination, content)
    elif output_type == "log":
        return _route_log(proposal, destination, content)
    else:
        # generic / unknown — log it, mark done
        return _route_generic(proposal, content)


def _route_file(proposal: dict, destination: dict, content: str) -> dict:
    path = destination.get("path")
    if not path:
        raise RuntimeError("file route missing destination.path")
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return {"type": "file", "path": str(p), "bytes_written": len(content)}


def _route_http_post(proposal: dict, destination: dict, content: str) -> dict:
    url = destination.get("url")
    if not url:
        raise RuntimeError("http_post route missing destination.url")
    token = destination.get("bearer_token") or os.getenv("APPROVAL_HUB_ROUTE_TOKEN", "")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        payload = json.loads(content)
    except json.JSONDecodeError:
        payload = {"content": content}
    with httpx.Client(timeout=30) as client:
        resp = client.post(url, json=payload, headers=headers)
        resp.raise_for_status()
    return {"type": "http_post", "url": url, "status_code": resp.status_code}


def _route_log(proposal: dict, destination: dict, content: str) -> dict:
    entity = proposal.get("entity", "unknown")
    log_dir = LOG_BASE / entity
    log_dir.mkdir(parents=True, exist_ok=True)
    filename = destination.get("filename", f"approved_{proposal['id'][:8]}.txt")
    log_path = log_dir / filename
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(f"[{_ts()}] proposal={proposal['id']}\n{content}\n\n")
    return {"type": "log", "path": str(log_path)}


def _route_generic(proposal: dict, content: str) -> dict:
    entity = proposal.get("entity", "unknown")
    log_dir = LOG_BASE / entity
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "approved_generic.log"
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(f"[{_ts()}] proposal={proposal['id']} bot={proposal.get('bot_name')}\n{content}\n\n")
    return {"type": "generic", "logged_to": str(log_path)}
