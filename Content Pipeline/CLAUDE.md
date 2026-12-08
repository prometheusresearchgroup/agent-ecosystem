# Content Pipeline — Claude Notes

## Service Overview
- **Port:** 8098
- **Entry:** `uvicorn main:app --host 0.0.0.0 --port 8098`
- **Auth:** Bearer token via `CONTENT_PIPELINE_BEARER_TOKEN` env var (optional)
- **API docs:** http://localhost:8098/docs
- **DB:** `data/content_pipeline.db` (SQLite)

## Purpose
Content calendar, asset management, and publishing workflow for all Wiggleworm entities.
Content flows: `draft → bot_review → pending_approval → approved → published`

## Entities & Content Types
```python
VALID_ENTITIES = {"wiggleworm", "dengjen", "lizard_brain", "basement_productions"}
CONTENT_TYPES = {
    "wiggleworm":          ["tweet", "article", "announcement", "press_release"],
    "dengjen":             ["tweet", "article", "video", "announcement", "short"],
    "lizard_brain":        ["episode", "short", "tweet", "article"],
    "basement_productions":["episode", "short", "tweet", "news_segment"],
}
VALID_PLATFORMS = {"x", "peertube", "odysee", "rumble", "vimeo", "file"}
```

## API — Content Management

```
POST  /content              → create (status: draft)
GET   /content?entity=&status=&content_type=&limit=&offset=
GET   /content/{id}         → full item + assets
PATCH /content/{id}         → edit draft/rejected only (rejected→draft on edit)
POST  /content/{id}/submit  → submit draft for bot review → Orchestrator
POST  /content/{id}/assets  → attach asset metadata
GET   /calendar?entity=&from=&to= → items grouped by scheduled_for date
```

## API — Workflow Callbacks (internal)

```
POST /content/{id}/review-complete → called by Orchestrator when content_review run finishes
POST /content/{id}/approved        → called by Approval Hub when Jonathan approves
POST /content/{id}/rejected        → called by Approval Hub on rejection
```

## API — Publishing

```
POST /content/{id}/publish?platforms_override=x,file → dispatch to platforms
GET  /content/{id}/publish_log
GET  /publish_log?platform=&status=&limit=
```

## Workflow Integration

### Submit Flow
1. `POST /content/{id}/submit` → Content Pipeline registers `content_review` workflow in Orchestrator → starts run
2. Orchestrator enqueues: step 0 = `neutrality_check` (bot: `neutrality_checker`), step 1 = `format_check` (bot: `formatting_bot`)
3. Bots poll `GET /tasks/available?bot_name=...` on Orchestrator, claim, complete
4. When Orchestrator run completes → POSTs to `/content/{id}/review-complete`
5. Content Pipeline posts proposal to Approval Hub with `destination: {type: http_post, url: /content/{id}/approved}`
6. Jonathan approves in Approval Hub UI → Approval Hub POSTs to `/content/{id}/approved`
7. Item status = `approved` → ready to publish

### Publish Flow
```
POST /content/{item_id}/publish
→ dispatches to all configured platforms
→ always adds "file" publisher for archival
→ writes publish_log
→ if any success → status = "published"
```

## Platform Publishers
| Platform  | Status       | Requires |
|-----------|-------------|---------|
| file      | Always works | nothing |
| x         | Skipped until keys set | X_API_KEY, X_API_SECRET, X_ACCESS_TOKEN, X_ACCESS_SECRET |
| peertube  | Skipped until Item 9 | PEERTUBE_URL, PEERTUBE_TOKEN |
| odysee    | Skipped until keys set | ODYSEE_CHANNEL_CLAIM_ID, ODYSEE_AUTH_TOKEN |
| rumble    | Always skipped | no public API |
| vimeo     | Skipped until keys set | VIMEO_ACCESS_TOKEN |

Published files: `/root/wiggleworm/media/{entity}/{type}/{id_title}/content.txt`

## Database Tables
- `content_items` — all content with status + orchestrator/approval tracking
- `content_assets` — file metadata attached to items (script, image, video, audio, etc.)
- `publish_log` — one row per platform per publish attempt

## Fallback: Orchestrator Down
If Orchestrator is unavailable at submit time, falls back to posting directly to Approval Hub (skips bot review).

## systemd
```bash
systemctl status ww-content-pipeline
systemctl restart ww-content-pipeline
journalctl -u ww-content-pipeline -f
# or
tail -f /var/log/ww-content-pipeline.log
```
