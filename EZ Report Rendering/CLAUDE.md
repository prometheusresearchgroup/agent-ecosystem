# EZ Report Rendering — Claude Notes

## Service Overview
- **Port:** 8092
- **Entry:** `uvicorn main:app --host 0.0.0.0 --port 8092`
- **Depends on:** Financial Reporting API (port 8091)
- **Auth:** Bearer token via `EZ_REPORT_BEARER_TOKEN` env var

## Architecture
Thin rendering service: calls Financial Reporting API → Jinja2 templates → WeasyPrint PDF.
No database. No business logic. Pure render + delivery.

## Key Files
- `renderer.py` — all render functions (pnl, balance sheet, cash flow, tax, consolidated, master)
- `charts.py` — Matplotlib chart generation (returns base64 PNG)
- `templates/` — Jinja2 HTML templates (one per report type + base.html + master_report.html)
- `static/style.css` — shared report styling

## Available Endpoints
```
GET /render/pnl/{entity}?from=&to=&method=accrual|cash&format=html|pdf
GET /render/balance_sheet/{entity}?as_of=&format=html|pdf
GET /render/cash_flow/{entity}?from=&to=&format=html|pdf
GET /render/tax/{entity}?from=&to=&format=html|pdf
GET /render/consolidated?from=&to=&format=html|pdf
GET /render/trading_performance?from=&to=&format=html|pdf
GET /render/master?from=&to=&format=html|pdf&deliver=email
```

## PDF Generation
WeasyPrint is used for PDF output. If not installed, falls back to HTML file.
Install: `pip install weasyprint` (requires system libs: libpango, libcairo, etc.)

## Monthly Cron
`0 8 1 * * curl -X GET "http://localhost:8092/render/master?deliver=email"`

## Jinja2 Filters
- `| currency` → formats float as $1,234.56
- `| pct` → formats float as 12.3%
