"""
JMAP client — wraps Stalwart's JMAP API (RFC 8620/8621).
Manages session state, method calls, and response parsing.
"""
import base64
import os
import httpx
from typing import Any, Optional

STALWART_API_URL = os.getenv("STALWART_API_URL", "http://localhost:8093")
STALWART_ADMIN_TOKEN = os.getenv("STALWART_ADMIN_TOKEN", "")
STALWART_ADMIN_USER = os.getenv("STALWART_ADMIN_USER", "")
STALWART_ADMIN_PASS = os.getenv("STALWART_ADMIN_PASS", "")

# Entity → Stalwart account ID mapping (usernames configured at install time)
ENTITY_ACCOUNTS = {
    "wiggleworm": "admin",
    "dengjen": "admin",
    "lizard_brain": "admin",
    "basement_productions": "admin",
    "market_app": "marketapp",
    "prometheus": "pr-info",
}

# Per-entity Stalwart credentials (overrides global admin auth when set)
ENTITY_CREDENTIALS: dict[str, tuple[str, str]] = {}
for _ent in ENTITY_ACCOUNTS:
    _user = os.getenv(f"STALWART_USER_{_ent.upper()}", "")
    _pass = os.getenv(f"STALWART_PASS_{_ent.upper()}", "")
    if _user and _pass:
        ENTITY_CREDENTIALS[_ent] = (_user, _pass)

# Each entity has its own domain
ENTITY_EMAILS = {
    "wiggleworm":          f"admin@{os.getenv('EMAIL_DOMAIN_WIGGLEWORM', 'wiggleworm.media')}",
    "dengjen":             f"admin@{os.getenv('EMAIL_DOMAIN_DENGJEN', 'dengjen.com')}",
    "lizard_brain":        f"admin@{os.getenv('EMAIL_DOMAIN_LIZARD_BRAIN', 'lizardbrain.media')}",
    "basement_productions": f"admin@{os.getenv('EMAIL_DOMAIN_BASEMENT', 'basement.productions')}",
    "market_app":          f"marketapp@{os.getenv('EMAIL_DOMAIN_MARKET_APP', 'wiggleworm.media')}",
    "prometheus":          f"info@{os.getenv('EMAIL_DOMAIN_PROMETHEUS', 'prometheusresearch.tech')}",
}


class JMAPError(Exception):
    pass


class JMAPClient:
    """
    Manages a JMAP session and executes method calls against Stalwart.
    """

    def __init__(self, entity: str):
        if entity not in ENTITY_ACCOUNTS:
            raise ValueError(f"Unknown entity '{entity}'")
        self.entity = entity
        self.username = ENTITY_ACCOUNTS[entity]
        self.email = ENTITY_EMAILS[entity]
        self._session: Optional[dict] = None
        self._account_id: Optional[str] = None
        self._base_url = STALWART_API_URL

    def _auth_headers(self) -> dict:
        # Per-entity credentials take priority
        if self.entity in ENTITY_CREDENTIALS:
            user, pw = ENTITY_CREDENTIALS[self.entity]
            creds = base64.b64encode(f"{user}:{pw}".encode()).decode()
            auth = f"Basic {creds}"
        elif STALWART_ADMIN_TOKEN:
            auth = f"Bearer {STALWART_ADMIN_TOKEN}"
        elif STALWART_ADMIN_USER and STALWART_ADMIN_PASS:
            creds = base64.b64encode(f"{STALWART_ADMIN_USER}:{STALWART_ADMIN_PASS}".encode()).decode()
            auth = f"Basic {creds}"
        else:
            auth = ""
        return {
            "Authorization": auth,
            "Content-Type": "application/json",
        }

    def _get_session(self) -> dict:
        if not self._session:
            resp = httpx.get(
                f"{self._base_url}/.well-known/jmap",
                headers=self._auth_headers(),
                timeout=10,
            )
            resp.raise_for_status()
            self._session = resp.json()
            # Find account ID for this user
            accounts = self._session.get("accounts", {})
            for account_id, info in accounts.items():
                if info.get("name") == self.username:
                    self._account_id = account_id
                    break
            if not self._account_id and accounts:
                # Fall back to first account
                self._account_id = list(accounts.keys())[0]
        return self._session

    def _call(self, methods: list[list]) -> dict:
        """Execute a JMAP API call (batch method request)."""
        session = self._get_session()
        # Always use our configured base URL — Stalwart's session may return
        # an internal hostname (mail.wiggleworm.media) not reachable from here
        api_url = f"{self._base_url}/jmap/"

        payload = {
            "using": [
                "urn:ietf:params:jmap:core",
                "urn:ietf:params:jmap:mail",
                "urn:ietf:params:jmap:submission",
            ],
            "methodCalls": methods,
        }
        resp = httpx.post(
            api_url,
            json=payload,
            headers=self._auth_headers(),
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()

    def list_mailboxes(self) -> list[dict]:
        result = self._call([
            ["Mailbox/get", {"accountId": self._account_id, "ids": None}, "0"]
        ])
        return result["methodResponses"][0][1].get("list", [])

    def _get_inbox_id(self) -> Optional[str]:
        mailboxes = self.list_mailboxes()
        for mb in mailboxes:
            if mb.get("role") == "inbox":
                return mb["id"]
        return None

    def list_inbox(self, limit: int = 50, position: int = 0) -> list[dict]:
        inbox_id = self._get_inbox_id()
        if not inbox_id:
            return []

        result = self._call([
            ["Email/query", {
                "accountId": self._account_id,
                "filter": {"inMailbox": inbox_id},
                "sort": [{"property": "receivedAt", "isAscending": False}],
                "limit": limit,
                "position": position,
            }, "q0"],
            ["Email/get", {
                "accountId": self._account_id,
                "#ids": {"resultOf": "q0", "name": "Email/query", "path": "/ids"},
                "properties": ["id", "from", "to", "subject", "receivedAt", "preview", "hasAttachment", "keywords"],
            }, "g0"],
        ])

        emails = result["methodResponses"][1][1].get("list", [])
        return emails

    def get_email(self, email_id: str) -> Optional[dict]:
        result = self._call([
            ["Email/get", {
                "accountId": self._account_id,
                "ids": [email_id],
                "properties": [
                    "id", "from", "to", "cc", "bcc", "subject",
                    "receivedAt", "textBody", "htmlBody", "bodyValues",
                    "attachments", "keywords",
                ],
                "fetchTextBodyValues": True,
                "fetchHTMLBodyValues": True,
            }, "g0"],
        ])
        emails = result["methodResponses"][0][1].get("list", [])
        return emails[0] if emails else None

    def _get_identity_id(self) -> Optional[str]:
        """Get or create a JMAP identity for this entity's email."""
        result = self._call([
            ["Identity/get", {"accountId": self._account_id, "ids": None}, "ig0"]
        ])
        identities = result["methodResponses"][0][1].get("list", [])
        for ident in identities:
            if ident.get("email") == self.email:
                return ident["id"]
        # No identity found — create one
        display = self.entity.replace("_", " ").title()
        result = self._call([
            ["Identity/set", {
                "accountId": self._account_id,
                "create": {"new": {"name": display, "email": self.email}}
            }, "ic0"]
        ])
        created = result["methodResponses"][0][1].get("created", {})
        if "new" in created:
            return created["new"]["id"]
        return None

    def send_email(
        self,
        to: list[str],
        subject: str,
        body: str,
        html_body: Optional[str] = None,
        cc: list[str] = None,
        bcc: list[str] = None,
    ) -> dict:
        """Create and send an email via JMAP."""
        # Get Sent mailbox ID and identity
        mailboxes = self.list_mailboxes()
        sent_id = next((mb["id"] for mb in mailboxes if mb.get("role") == "sent"), None)
        identity_id = self._get_identity_id()

        body_parts = [{"partId": "text", "type": "text/plain"}]
        body_values = {"text": {"value": body, "isEncodingProblem": False, "isTruncated": False}}

        if html_body:
            body_parts.append({"partId": "html", "type": "text/html"})
            body_values["html"] = {"value": html_body, "isEncodingProblem": False, "isTruncated": False}

        email_obj = {
            "from": [{"email": self.email, "name": self.entity.replace("_", " ").title()}],
            "to": [{"email": addr} for addr in to],
            "cc": [{"email": addr} for addr in (cc or [])],
            "bcc": [{"email": addr} for addr in (bcc or [])],
            "subject": subject,
            "bodyValues": body_values,
            "textBody": [{"partId": "text", "type": "text/plain"}],
            "htmlBody": [{"partId": "html", "type": "text/html"}] if html_body else None,
            "keywords": {"$seen": True},
            "mailboxIds": {sent_id: True} if sent_id else {},
        }
        if not html_body:
            del email_obj["htmlBody"]

        submission_obj = {
            "emailId": "#draft",
            "envelope": {
                "mailFrom": {"email": self.email},
                "rcptTo": [{"email": addr} for addr in to + (cc or []) + (bcc or [])],
            },
        }
        if identity_id:
            submission_obj["identityId"] = identity_id

        result = self._call([
            ["Email/set", {
                "accountId": self._account_id,
                "create": {"draft": email_obj},
            }, "c0"],
            ["EmailSubmission/set", {
                "accountId": self._account_id,
                "create": {"sendIt": submission_obj},
                "onSuccessDestroyEmail": [],
            }, "s0"],
        ])

        created = result["methodResponses"][0][1].get("created", {})
        email_id = created.get("draft", {}).get("id")

        submission = result["methodResponses"][1][1]
        submission_created = submission.get("created", {})

        return {
            "email_id": email_id,
            "submission_id": list(submission_created.keys())[0] if submission_created else None,
            "status": "sent" if submission_created else "error",
            "errors": submission.get("notCreated"),
        }

    def delete_email(self, email_id: str) -> dict:
        """Move email to Trash."""
        mailboxes = self.list_mailboxes()
        trash_id = next((mb["id"] for mb in mailboxes if mb.get("role") == "trash"), None)

        if trash_id:
            result = self._call([
                ["Email/set", {
                    "accountId": self._account_id,
                    "update": {email_id: {"mailboxIds": {trash_id: True}}},
                }, "u0"],
            ])
        else:
            result = self._call([
                ["Email/set", {
                    "accountId": self._account_id,
                    "destroy": [email_id],
                }, "d0"],
            ])
        return {"deleted": email_id}

    def search_emails(self, query: str, limit: int = 20) -> list[dict]:
        """Full-text search across mailboxes."""
        result = self._call([
            ["Email/query", {
                "accountId": self._account_id,
                "filter": {"text": query},
                "sort": [{"property": "receivedAt", "isAscending": False}],
                "limit": limit,
            }, "q0"],
            ["Email/get", {
                "accountId": self._account_id,
                "#ids": {"resultOf": "q0", "name": "Email/query", "path": "/ids"},
                "properties": ["id", "from", "to", "subject", "receivedAt", "preview"],
            }, "g0"],
        ])
        return result["methodResponses"][1][1].get("list", [])

    def get_mailbox_stats(self) -> dict:
        """Return mailbox statistics."""
        mailboxes = self.list_mailboxes()
        total_emails = sum(mb.get("totalEmails", 0) for mb in mailboxes)
        unread = sum(mb.get("unreadEmails", 0) for mb in mailboxes)
        return {
            "entity": self.entity,
            "email": self.email,
            "mailboxes": len(mailboxes),
            "total_emails": total_emails,
            "unread_emails": unread,
        }
