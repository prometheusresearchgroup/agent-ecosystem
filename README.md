# Agent Ecosystem

**A self-hosted, multi-model AI operations stack for a one-person media company, built so that AI proposes and a human approves.**

I run a small holding company (Wiggleworm Media) with several brands: publishing, film, satire and research. Instead of hiring staff, I designed a set of cooperating AI services on one Linux VPS. They draft, research, audit, schedule, report and send mail. **No bot output reaches the outside world without passing through a human-approval queue.** That rule is architectural, not a guideline.

It has run on my server through 2026. I designed the architecture and the rules, and directed the build with AI coding agents (mostly Claude Code). About 51,000 lines of Python across 11 services.

> This repository is the **code**. Every database is excluded: approvals, audit history, ledgers, mail and project content. So is every credential. See `.env.example`.

---

## Architecture

```
                         ┌──────────────────────────┐
   bots / scripts ─────▶ │  ai_router.py            │──▶ Claude  (coordinate, draft, analyze)
                         │  task-based routing,     │──▶ Gemini  (bias check, legal, compliance)
                         │  fallback chain, per-    │──▶ Grok    (research, news, X search)
                         │  entity cost logging,    │──▶ Gemini CLI (subscription, $0)
                         │  ensemble + arbiter      │
                         └────────────┬─────────────┘
                                      │
   ┌──────────────┐   steps   ┌───────▼──────┐  every output   ┌───────────────┐
   │ Orchestrator │──────────▶│  bot work    │────────────────▶│ Approval Hub  │──▶ human
   │  :8097       │  retry →  └──────────────┘                 │  :8096        │  approve /
   └──────────────┘  escalate                                  │ immutable log │  reject / revise
                                                               └───────▲───────┘
   ┌──────────────┐ accuracy → bias → slant → synthesis                │
   │  AI Audit    │─────────────────────────────────────────────────────┘
   │  :8099       │  (Claude)   (Gemini) (Grok)   (Claude)
   └──────────────┘
   Content Pipeline :8098 · Writing Engine :8095 · Email :8090 · Financial :8091
   Report Rendering :8092 · CIA Intel :8102 · Hub (dashboard + terminal UI) :8100
```

## The services

| Service | Port | What it does | ~Lines |
|---|---|---|---|
| **`ai_router.py`** | (library) | One entry point to every model. Routes by *task type*, falls back down a chain if a provider is down, logs token use and cost **per entity**, can inject memory context, and has an **ensemble mode** where two models answer and a third arbitrates under stated constraints. | 800 |
| **Approval Hub** | 8096 | The central queue for **every** bot proposal across every brand. Approve, reject or revise; each event is written to an immutable audit log. Approved items fire callbacks downstream. | 670 |
| **Orchestrator** | 8097 | A multi-step workflow engine. Bots claim and complete steps, the engine advances the workflow, and failed steps retry N times before escalating to the Approval Hub. | 1,100 |
| **AI Audit** | 8099 | A cross-model audit chain run before significant content, contracts or quarterly finance: **accuracy** (Claude) → **bias** (Gemini) → **slant** (Grok) → **lead synthesis** (Claude). The report goes to the Approval Hub. Using different vendors means one model's blind spots get checked by another's. | 1,000 |
| **Content Pipeline** | 8098 | Content calendar and publishing workflow: `draft → bot_review → pending_approval → approved → published`. | 1,200 |
| **Writing Engine** | 8095 | Long-form writing for books, papers and scripts: concept graphs, an accuracy auditor, citation linking, a voice library, outline audits and quality sweeps. Used on *The Ledger of Time*, my research papers and book two. | 24,000 |
| **Email** | 8090 | An agent API over a self-hosted Stalwart mail server (JMAP), with a scoped mailbox and token per brand. | 700 |
| **Financial Reporting** | 8091 | Per-entity double-entry ledgers (a separate SQLite database per company), chart-of-accounts seeding, and imports. | 3,100 |
| **Report Rendering** | 8092 | Financial API → Jinja2 → WeasyPrint PDFs: P&L, balance sheet, cash flow, tax summary, consolidated report. | 800 |
| **CIA Intel** | 8102 | A news-intelligence aggregator: polls 32+ sources, flags coordinated messaging, and drafts weekly briefings. Includes a case study: AI-generated video summaries were quarantined and replaced with verbatim transcripts, then kept so the two can be compared for bias and omissions. | 10,800 |
| **Production Studio** | — | Video and show production pipeline. Superseded by the Writing Engine's "faces". | 3,700 |
| **Hub** | 8100 | A unified dashboard over all services: a FastAPI aggregator plus a terminal UI (`textual`) for SSH sessions. | 1,300 |

Also: `health_monitor.py` (per-minute health checks), `session_distiller.py` (summarizes AI working sessions into memory), `musketeers_brief.py` (three-model ensemble briefings), and `deploy/` (systemd units, launcher scripts, crontab).

## Design rules
1. **AI proposes, a human approves.** Every outbound action goes through the Approval Hub. The one deliberate exception, an autonomous trading bot, lives in a separate repository with automated risk controls in place of the human gate.
2. **Right model for the job, and never a single point of failure.** Routing is by task, with a fallback chain.
3. **Models check each other.** Audits deliberately use different vendors for accuracy, bias and slant.
4. **Know what it costs.** Every call is logged with tokens and USD per entity and task type.
5. **Everything is a small service.** FastAPI + SQLite + systemd. Each one is independently restartable and observable.

## Running it
Python 3.11+, Linux, systemd.

```bash
git clone https://github.com/prometheusresearchgroup/agent-ecosystem.git
cd agent-ecosystem
python3 -m venv .venv && . .venv/bin/activate
pip install -r "Approval Hub/requirements.txt" -r "Orchestrator/requirements.txt"   # etc., per service
cp .env.example .env        # add at least one LLM key, and generate your own bearer tokens

cd "Approval Hub" && uvicorn main:app --host 127.0.0.1 --port 8096
```

Every service follows the same pattern: `cd "<Service>" && uvicorn main:app --port <port>`. The `deploy/` folder has the systemd units and launchers I use. They contain my server's paths, so treat them as examples.

**Honest notes**
- Built for **one owner on one server**, not multi-tenant SaaS. Auth is a bearer token per service. **Bind to `127.0.0.1`** (as above) or put the services behind a firewall or reverse proxy. Don't expose these ports to the internet.
- Services find `ai_router.py` through a `sys.path` insert pointing at the parent folder. Keep the layout as-is.
- The memory package some services import (`memory/`, FAISS tiers) lives in the [Living Brain](https://github.com/prometheusresearchgroup/living_brain) repository under `lab/memory`. Memory features degrade gracefully without it.
- CIA Intel and Production Studio are currently paused on my server.

## How this was built
I'm not a career software engineer. I designed the system: the services, the approval rule, the audit chain and the routing table. I wrote the specifications, made the calls and reviewed the results. AI coding agents wrote most of the code. Each service's `CLAUDE.md` is the working brief I gave the agents, left in place on purpose so you can see how the system was directed.

## License
MIT. See `LICENSE`.

---
*Related: [Living Brain](https://github.com/prometheusresearchgroup/living_brain) · [Prometheus Research Group](https://prometheusresearch.tech) · Portfolio: [rhetroiluso.com](https://rhetroiluso.com)*
