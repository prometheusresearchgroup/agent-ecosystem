# Approval Hub — Claude Notes

## Service Overview
- **Port:** 8096
- **Entry:** `uvicorn main:app --host 0.0.0.0 --port 8096`
- **Auth:** Bearer token via `APPROVAL_HUB_BEARER_TOKEN` env var (optional; if unset, open on localhost)
- **UI:** http://localhost:8096/ (Jonathan's dashboard)
- **API docs:** http://localhost:8096/docs

## Purpose
Central queue for ALL bot proposals across every Wiggleworm entity.
Every bot that produces output submits here. Jonathan approves/rejects/revises.
Immutable audit log records every event.

## Entities
- `wiggleworm` — Wiggleworm Media LLC (holding company)
- `dengjen` — DengJen Entertainment
- `lizard_brain` — Lizard Brain
- `basement_productions` — Basement Productions

Note: Trading bot is autonomous (explicit exception in bible) — does NOT use Approval Hub.

## Key Endpoints

### Bots submit here:
```
POST /propose
{
  "entity": "dengjen",
  "bot_name": "content_bot",
  "output_type": "post",          # generic | file | http_post | log | post
  "draft_content": "...",          # JSON string or plain text
  "destination": "{\"url\": \"...\"}"  # optional; routing target on approval
}
→ {"proposal_id": "...", "status": "pending", "created_at": "..."}
```

### Jonathan reviews:
```
GET  /queue                    # all pending
GET  /queue?entity=dengjen     # entity-filtered
GET  /proposal/{id}            # single proposal
POST /proposal/{id}/approve    # approve + auto-route
POST /proposal/{id}/reject     # reject
POST /proposal/{id}/revise     # request revision (comment required)
GET  /audit                    # full immutable audit log
GET  /audit?proposal_id={id}   # single proposal history
```

## Output Routing (on approve)
| output_type | What happens |
|-------------|-------------|
| file | Writes `draft_content` to `destination.path` |
| http_post | POSTs JSON to `destination.url` (optional bearer token) |
| log | Appends to `/var/log/ww-approvals/{entity}/` |
| generic | Appended to entity log; no external action |

## Database
Single SQLite: `data/approval_hub.db`
- `proposals` table — all proposals with status + reviewer fields
- `audit_log` table — immutable event trail (never updated, only inserted)

## Integrating a New Bot
1. Bot calls `POST /propose` with entity, bot_name, output_type, draft_content
2. Jonathan sees it in the UI at http://localhost:8096/
3. Jonathan approves → routing fires automatically
4. Bot can poll `GET /proposal/{id}` to check status + revision notes

## Notes
- Audit log is append-only — no delete/update endpoints exposed
- `revision_requested` status: bot should read `reviewer_comment` and resubmit
- UI auto-refreshes every 30 seconds
- `/var/log/ww-approvals/` is created on first use
