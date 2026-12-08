# AI Audit Department — Claude Notes

## Service Overview
- **Port:** 8099
- **Entry:** `uvicorn main:app --host 0.0.0.0 --port 8099`
- **Auth:** Bearer token via `AI_AUDIT_BEARER_TOKEN` env var (optional)
- **API docs:** http://localhost:8099/docs
- **DB:** `data/ai_audit.db` (SQLite)

## Purpose
Automated multi-AI audit chain for bias, accuracy, and slant detection.
Required before significant content publishes, contract reviews, and quarterly financial checks.
Protects the LLC corporate veil and Jonathan's reputation.

## Reviewer Chain
| Reviewer   | Task Type   | Primary AI | Dimension                        |
|-----------|-------------|------------|----------------------------------|
| accuracy  | analyze     | Claude     | Factual errors, inconsistencies  |
| bias      | bias_check  | Gemini     | Ideological slant, unfair framing|
| slant     | research    | Grok       | Perspective gaps, missing context|
| lead      | coordinate  | Claude     | Synthesizes all three findings   |

All fall back to Grok via FALLBACK_CHAIN when Claude/Gemini keys are unset.

## API

```
POST /audit                     → submit content for audit (returns immediately, runs async)
{
  "entity":      "dengjen",
  "doc_type":    "contract" | "content" | "financial_report" | "general",
  "subject":     "My Announcement",
  "content":     "full text...",
  "triggered_by": "manual"
}

GET  /audits?entity=&status=&doc_type=&risk_level=
GET  /audit/{id}               → full detail: run + findings + report
GET  /audit/{id}/report        → synthesized report only (complete audits)
POST /audit/{id}/approved      → Approval Hub callback on Jonathan approve
DELETE /audit/{id}
GET  /usage                    → AI cost summary
```

## Risk Levels
- **low** — no significant concerns, approve
- **medium** — some concerns, review before publishing
- **high** — significant issues, revise required
- **critical** — do not publish without legal/leadership review

## Workflow
1. `POST /audit` → creates run (pending), spawns background thread
2. Thread: accuracy → bias → slant (3 sequential AI calls)
3. Lead synthesis (1 AI call)
4. Report saved to DB → POST to Approval Hub with `destination: http_post → /audit/{id}/approved`
5. Jonathan reviews in Approval Hub UI → approves → callback marks `jonathan_approved=True`

## Current Key Status
- GROK_API_KEY: ✅ live (all calls route here as fallback)
- ANTHROPIC_API_KEY: ❌ empty (Claude unavailable → Grok fallback)
- GEMINI_API_KEY: ❌ empty (Gemini unavailable → Grok fallback)

## Trigger Points (from ecosystem bible)
- New contracts between entities
- Significant content pieces before publishing
- Quarterly financial review reports
- Any content with legal/regulatory implications

## systemd
```bash
systemctl status ww-ai-audit
systemctl restart ww-ai-audit
tail -f /var/log/ww-ai-audit.log
```
