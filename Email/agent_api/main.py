"""
Email Agent API — Wiggleworm Media Ecosystem
Port: 8090

Wraps Stalwart JMAP API with a simplified REST interface for AI agents.
All entity email operations go through this service.

Usage:
    uvicorn main:app --host 0.0.0.0 --port 8090
"""
import os
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, Depends
from fastapi.middleware.cors import CORSMiddleware
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from starlette.requests import Request

from auth import verify_token
from jmap_client import JMAPClient, ENTITY_ACCOUNTS, ENTITY_EMAILS
from models import SendRequest, ReplyRequest, EmailMessage, EmailMessageFull, AccountInfo

STALWART_API_URL = os.getenv("STALWART_API_URL", "http://localhost:8093")

limiter = Limiter(key_func=get_remote_address)

app = FastAPI(
    title="Wiggleworm Email Agent API",
    description="Simplified REST email interface for AI agents — wraps Stalwart JMAP",
    version="1.0.0",
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8092"],  # EZ Report Rendering only
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["*"],
)


def _client(entity: str) -> JMAPClient:
    try:
        return JMAPClient(entity)
    except ValueError as e:
        raise HTTPException(400, str(e))


def _jmap_to_message(raw: dict) -> dict:
    """Normalize JMAP email object to our simplified format."""
    from_field = raw.get("from", [{}])
    from_addr = from_field[0].get("email", "") if from_field else ""
    to_field = raw.get("to", [])
    to_addrs = [t.get("email", "") for t in to_field]

    return {
        "id": raw.get("id", ""),
        "from_address": from_addr,
        "to": to_addrs,
        "subject": raw.get("subject", "(no subject)"),
        "date": raw.get("receivedAt", ""),
        "preview": raw.get("preview", ""),
        "has_attachments": raw.get("hasAttachment", False),
        "read": "$seen" in raw.get("keywords", {}),
    }


# ---- ENDPOINTS ----

@app.post("/email/send")
@limiter.limit("100/minute")
def send_email(request: Request, body: SendRequest, actor: str = Depends(verify_token)):
    """Send email from any entity address."""
    client = _client(body.from_entity)
    try:
        result = client.send_email(
            to=body.to,
            subject=body.subject,
            body=body.body,
            html_body=body.html_body,
            cc=body.cc,
            bcc=body.bcc,
        )
        return result
    except Exception as e:
        raise HTTPException(500, f"Send failed: {e}")


@app.get("/email/inbox")
@limiter.limit("100/minute")
def list_inbox(
    request: Request,
    entity: str = Query(...),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    actor: str = Depends(verify_token),
):
    """List inbox messages for an entity."""
    client = _client(entity)
    try:
        raw_emails = client.list_inbox(limit=limit, position=offset)
        return {
            "entity": entity,
            "email": ENTITY_EMAILS.get(entity, ""),
            "count": len(raw_emails),
            "offset": offset,
            "messages": [_jmap_to_message(e) for e in raw_emails],
        }
    except Exception as e:
        raise HTTPException(500, f"Inbox fetch failed: {e}")


@app.get("/email/inbox/{message_id}")
@limiter.limit("100/minute")
def get_message(
    request: Request,
    message_id: str,
    entity: str = Query(...),
    actor: str = Depends(verify_token),
):
    """Get full message content."""
    client = _client(entity)
    try:
        raw = client.get_email(message_id)
        if not raw:
            raise HTTPException(404, f"Message {message_id} not found")

        body_values = raw.get("bodyValues", {})

        text_parts = raw.get("textBody", [])
        html_parts = raw.get("htmlBody", [])

        body_text = None
        if text_parts:
            part_id = text_parts[0].get("partId")
            body_text = body_values.get(part_id, {}).get("value")

        body_html = None
        if html_parts:
            part_id = html_parts[0].get("partId")
            body_html = body_values.get(part_id, {}).get("value")

        msg = _jmap_to_message(raw)
        msg.update({
            "body_text": body_text,
            "body_html": body_html,
            "cc": [a.get("email", "") for a in raw.get("cc", [])],
            "attachments": raw.get("attachments", []),
        })
        return msg
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"Message fetch failed: {e}")


@app.post("/email/inbox/{message_id}/reply")
@limiter.limit("100/minute")
def reply_to_message(
    request: Request,
    message_id: str,
    entity: str = Query(...),
    body: ReplyRequest = ...,
    actor: str = Depends(verify_token),
):
    """Reply to a message."""
    client = _client(entity)
    try:
        # Fetch original to get reply address
        original = client.get_email(message_id)
        if not original:
            raise HTTPException(404, f"Message {message_id} not found")

        from_field = original.get("from", [{}])
        reply_to = [from_field[0].get("email")] if from_field else []
        if not reply_to or not reply_to[0]:
            raise HTTPException(400, "Cannot determine reply address from original message")

        subject = original.get("subject", "")
        if not subject.startswith("Re:"):
            subject = f"Re: {subject}"

        result = client.send_email(
            to=reply_to,
            subject=subject,
            body=body.body,
            html_body=body.html_body,
            cc=body.cc,
        )
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"Reply failed: {e}")


@app.delete("/email/inbox/{message_id}")
@limiter.limit("100/minute")
def delete_message(
    request: Request,
    message_id: str,
    entity: str = Query(...),
    actor: str = Depends(verify_token),
):
    """Archive/delete a message (moves to Trash)."""
    client = _client(entity)
    try:
        return client.delete_email(message_id)
    except Exception as e:
        raise HTTPException(500, f"Delete failed: {e}")


@app.get("/email/search")
@limiter.limit("100/minute")
def search_email(
    request: Request,
    query: str = Query(..., min_length=2),
    entity: str = Query(...),
    limit: int = Query(20, ge=1, le=100),
    actor: str = Depends(verify_token),
):
    """Full-text search across mailboxes."""
    client = _client(entity)
    try:
        raw_emails = client.search_emails(query=query, limit=limit)
        return {
            "query": query,
            "entity": entity,
            "count": len(raw_emails),
            "results": [_jmap_to_message(e) for e in raw_emails],
        }
    except Exception as e:
        raise HTTPException(500, f"Search failed: {e}")


@app.get("/email/accounts")
def list_accounts(actor: str = Depends(verify_token)):
    """List all configured entity email accounts."""
    domain = os.getenv("EMAIL_DOMAIN", "example.com")
    return {
        "domain": domain,
        "accounts": [
            AccountInfo(
                entity=entity,
                email_address=ENTITY_EMAILS.get(entity, f"{username}@{domain}"),
                display_name=entity.replace("_", " ").title(),
            ).model_dump()
            for entity, username in ENTITY_ACCOUNTS.items()
        ],
    }


@app.get("/email/status")
def server_status(actor: str = Depends(verify_token)):
    """Server health and queue depth."""
    import httpx
    stalwart_token = os.getenv("STALWART_ADMIN_TOKEN", "")
    stalwart_url = os.getenv("STALWART_API_URL", "http://localhost:8093")

    status = {
        "agent_api": "ok",
        "port": 8090,
        "stalwart_url": stalwart_url,
    }

    try:
        headers = {"Authorization": f"Bearer {stalwart_token}"} if stalwart_token else {}
        resp = httpx.get(f"{stalwart_url}/api/queue/messages", headers=headers, timeout=5)
        if resp.status_code == 200:
            data = resp.json()
            status["stalwart"] = "ok"
            status["queue_depth"] = len(data) if isinstance(data, list) else data.get("total", 0)
        else:
            status["stalwart"] = f"http_{resp.status_code}"
            status["queue_depth"] = None
    except Exception as e:
        status["stalwart"] = f"unreachable: {e}"
        status["queue_depth"] = None

    return status


@app.get("/health")
def health():
    return {"service": "email_agent_api", "status": "ok", "port": 8090}
