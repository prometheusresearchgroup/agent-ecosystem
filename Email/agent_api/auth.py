"""
Bearer token authentication for the Email Agent API.
One token per entity/agent identity (from .env).
"""
import os
from fastapi import HTTPException, Security
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

security = HTTPBearer()

# Load per-entity tokens from environment
ENTITY_TOKENS: dict[str, str] = {
    "wiggleworm": os.getenv("EMAIL_TOKEN_WIGGLEWORM", ""),
    "dengjen": os.getenv("EMAIL_TOKEN_DENGJEN", ""),
    "lizard_brain": os.getenv("EMAIL_TOKEN_LIZARD_BRAIN", ""),
    "basement_productions": os.getenv("EMAIL_TOKEN_BASEMENT", ""),
    "market_app": os.getenv("EMAIL_TOKEN_MARKET_APP", ""),
    "prometheus": os.getenv("EMAIL_TOKEN_PROMETHEUS", ""),
}

# Master token (full access)
MASTER_TOKEN = os.getenv("EMAIL_BEARER_TOKEN", "")

# All valid tokens → entity mapping (reversed)
TOKEN_TO_ENTITY: dict[str, str] = {}
for entity, token in ENTITY_TOKENS.items():
    if token:
        TOKEN_TO_ENTITY[token] = entity
if MASTER_TOKEN:
    TOKEN_TO_ENTITY[MASTER_TOKEN] = "master"


def verify_token(credentials: HTTPAuthorizationCredentials = Security(security)) -> str:
    """
    Validate bearer token and return entity name (or 'master').
    Raises 401 if invalid.
    """
    token = credentials.credentials

    # If no tokens configured, allow all (dev mode)
    if not TOKEN_TO_ENTITY:
        return "master"

    if token not in TOKEN_TO_ENTITY:
        raise HTTPException(401, "Invalid or missing bearer token")

    return TOKEN_TO_ENTITY[token]


def require_master(actor: str = Security(verify_token)):
    """Dependency: require master token for admin operations."""
    if actor != "master" and MASTER_TOKEN:
        raise HTTPException(403, "This endpoint requires the master API token")
    return actor
