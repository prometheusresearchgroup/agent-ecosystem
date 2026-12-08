# Wiggleworm Hub — Claude Notes

## Service Overview
- **Port:** 8100
- **Entry:** `uvicorn main:app --host 0.0.0.0 --port 8100`
- **Auth:** Bearer token via `HUB_BEARER_TOKEN` env var (optional; if unset, open on localhost)
- **TUI:** `ww-hub-ui` — terminal UI application (runs in SSH session)
- **API docs:** http://localhost:8100/docs

## Purpose
Unified dashboard wrapping all 8 Wiggleworm services. Two components:
1. **Backend** (port 8100) — FastAPI proxy/aggregator, runs as systemd service
2. **TUI** — Terminal UI app using `textual`, launched on-demand via `ww-hub-ui`

## Usage
```bash
ww-hub-ui          # Launch the terminal dashboard
# Keybindings: d=Dashboard, r=Refresh, q=Quit
# Mouse: click sidebar items to navigate, click service cards to drill in
```

## Architecture
- `config.py` — Service registry + department map (add new services here)
- `routers/proxy.py` — Generic reverse proxy: `/api/{service_id}/{path}`
- `routers/aggregation.py` — Cross-service endpoints: `/hub/health`, `/hub/overview`, `/hub/services`
- `routers/claude_stub.py` — Claude interaction placeholder
- `hub_client.py` — Async HTTP client for TUI → Hub API
- `tui.py` — Terminal UI application (textual)
- `static/` — Legacy web frontend (kept for API docs access)

## Key Endpoints
```
GET  /health           — Hub health check
GET  /hub/health       — All 8 services health (parallel)
GET  /hub/overview     — Dashboard summary (health + summaries)
GET  /hub/services     — Service registry
GET  /hub/departments  — Department configuration
POST /hub/claude       — Claude interaction stub
GET  /api/{svc}/{path} — Proxy to backend service
POST /api/{svc}/{path} — Proxy to backend service
```

## Adding a New Service
1. Add one dict entry to `SERVICES` in `config.py`
2. Restart Hub
3. New service appears in sidebar, dashboard, and health checks automatically

## Proxied Services
| ID | Name | Port |
|----|------|------|
| trading_bot | Trading Bot | 8080 |
| financial_reporting | Financial Reporting | 8091 |
| ez_rendering | EZ Report Rendering | 8092 |
| book_editor | Book Editor | 8095 |
| approval_hub | Approval Hub | 8096 |
| orchestrator | Orchestrator | 8097 |
| content_pipeline | Content Pipeline | 8098 |
| ai_audit | AI Audit Dept | 8099 |
