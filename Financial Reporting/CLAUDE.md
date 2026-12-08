# Financial Reporting — Claude Notes

## Service Overview
- **Port:** 8091
- **Entry:** `uvicorn main:app --host 0.0.0.0 --port 8091`
- **Auth:** Bearer token via `FINANCIAL_BEARER_TOKEN` env var

## Entity DBs
Each entity has its own SQLite file in `data/`:
- `wiggleworm.db` — WW Media parent (holding company)
- `dengjen.db` — DengJen Entertainment
- `lizard_brain.db` — Lizard Brain
- `basement_productions.db` — Basement Productions
- `market_app.db` — Trading bot / Market App

**Never cross-query entity databases.** Each entity's books are legally separate.

## Accounting Rules
- Double-entry: every transaction has balanced debits and credits
- Two layers: accrual (journal_entries) and cash basis (cash_events)
- Revenue sharing: subsidiaries owe 20% of revenue to WW Media
- All outputs require Jonathan's approval (except trading bot data imports)

## Key Files
- `db/schema.py` — all SQLAlchemy models
- `db/session.py` — per-entity DB routing + account seeding
- `services/double_entry.py` — journal entry engine
- `services/revenue_sharing.py` — 20%/80% auto-calc
- `services/trading_bot_sync.py` — import from bot logs
- `services/forecasting.py` — 12-month projections

## Adding Transactions
Use `POST /entity/{entity}/transaction` with journal entry lines,
or convenience endpoints:
- `POST /entity/{entity}/transaction/revenue`
- `POST /entity/{entity}/transaction/expense`

## Revenue Sharing Workflow
1. `GET /intercompany/revenue_sharing?from=YYYY-MM-DD&to=YYYY-MM-DD` — calculate
2. Review with Jonathan
3. `POST /intercompany/revenue_sharing/approve?from=...&to=...&approved_by=jonathan` — record

## Cron
Daily at 00:15 UTC: `POST /import/trading_bot` syncs trading bot logs.
