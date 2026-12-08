"""
Pydantic models for the Email Agent API.
"""
from typing import Optional
from pydantic import BaseModel, EmailStr


class SendRequest(BaseModel):
    """Send an email from a named entity account."""
    from_entity: str  # wiggleworm | dengjen | lizard_brain | basement_productions | market_app
    to: list[str]     # recipient email addresses
    subject: str
    body: str
    html_body: Optional[str] = None
    cc: list[str] = []
    bcc: list[str] = []
    attachments: list[str] = []  # file paths (must exist on server)


class ReplyRequest(BaseModel):
    body: str
    html_body: Optional[str] = None
    cc: list[str] = []


class EmailMessage(BaseModel):
    id: str
    from_address: str
    to: list[str]
    subject: str
    date: str
    preview: str
    has_attachments: bool = False
    read: bool = False


class EmailMessageFull(EmailMessage):
    body_text: Optional[str] = None
    body_html: Optional[str] = None
    attachments: list[dict] = []


class AccountInfo(BaseModel):
    entity: str
    email_address: str
    display_name: str
    mailbox_size_mb: float = 0.0
