# Email Server — Claude Notes

## Service Overview
- **Email Agent API Port:** 8090
- **Stalwart JMAP Port:** 8093 (internal)
- **Entry:** `uvicorn main:app --host 0.0.0.0 --port 8090` (from `agent_api/`)
- **Backend:** Stalwart Mail Server (Rust, SMTP + IMAP + JMAP)

## Architecture
```
Agent → POST /email/send
     → Email Agent API (8090, FastAPI)
     → JMAPClient (jmap_client.py)
     → Stalwart JMAP API (8093)
     → SMTP outbound (port 25/465/587)
```

## Entity Accounts
| Entity | Stalwart Username | Email |
|--------|------------------|-------|
| wiggleworm | admin | admin@DOMAIN |
| dengjen | dengjen | dengjen@DOMAIN |
| lizard_brain | lizardbrain | lizardbrain@DOMAIN |
| basement_productions | basement | basement@DOMAIN |
| market_app | marketapp | marketapp@DOMAIN |

## Key Files
- `agent_api/main.py` — FastAPI endpoints (8090)
- `agent_api/jmap_client.py` — JMAP session + method calls
- `agent_api/auth.py` — bearer token validation
- `agent_api/models.py` — Pydantic request/response models
- `stalwart/etc/stalwart.toml` — Stalwart configuration (fill in domain)
- `setup/install.sh` — VPS installation script
- `setup/dns_checklist.md` — DNS setup guide

## Prerequisites Before Launch
1. PTR record — Hostinger support ticket required
2. DNS A/MX/SPF/DKIM/DMARC records at registrar
3. Port 25 unblocked by Hostinger (support ticket)
4. Run `setup/install.sh <domain.com>` on VPS
5. Set env vars: STALWART_ADMIN_TOKEN, EMAIL_DOMAIN, EMAIL_BEARER_TOKEN

## Required .env Variables
```
STALWART_API_URL=http://localhost:8093
STALWART_ADMIN_TOKEN=<set after install>
EMAIL_DOMAIN=<yourdomain.com>
EMAIL_BEARER_TOKEN=<master token>
EMAIL_TOKEN_WIGGLEWORM=<entity token>
EMAIL_TOKEN_DENGJEN=<entity token>
EMAIL_TOKEN_LIZARD_BRAIN=<entity token>
EMAIL_TOKEN_BASEMENT=<entity token>
EMAIL_TOKEN_MARKET_APP=<entity token>
```

## Rate Limiting
100 requests/minute per IP (slowapi). Adjust in `main.py` if needed.
