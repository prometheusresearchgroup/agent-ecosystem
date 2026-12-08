# CIA Intelligence Aggregator — Basement Productions

## Service Overview
- **Port:** 8102
- **Entry:** `uvicorn main:app --host 0.0.0.0 --port 8102`
- **Auth:** Bearer token via `CIA_INTEL_BEARER_TOKEN` env var (optional)
- **API docs:** http://localhost:8102/docs
- **Dashboard:** http://localhost:8102/dashboard
- **DB:** `data/cia_intel.db` (SQLite)
- **systemd:** `ww-cia-intel`

## Purpose
Global news intelligence aggregation service. Polls 32+ sources across 8 categories,
detects propaganda and coordinated messaging, maps correlations geographically,
and produces weekly "Black Ops / Grey Man Intel Reports" for Jonathan's approval.

## Source Categories (51 sources)
| Category | Sources | Reliability | Poll |
|----------|---------|-------------|------|
| Wire services | AP, Reuters, AFP | 85-90 | 15min |
| International | BBC, Al Jazeera, France24, DW, NHK, SCMP, Guardian, etc. | 60-78 | 30min |
| Social/X | Grok x_search queries | 45-50 | 6h |
| State media | RT, Xinhua, TASS | 20-25 | 60min |
| Alternative | The Intercept, ProPublica, Bellingcat, OCCRP | 58-65 | 60min |
| Financial | Bloomberg, FT, Nikkei Asia | 78-82 | 30min |
| Academic/Think tanks | RAND, Brookings, CSIS, CFR | 80-85 | 6h |
| Government | White House, State Dept | 0 (propaganda detection only) | 60min |
| Materials Science | arXiv cond-mat, Nature Materials, ScienceDaily | 75-95 | 6h |
| Cosmology | arXiv astro-ph, NASA JWST, ESA, Astrobites, ScienceDaily | 70-95 | 6h |
| Physics | arXiv hep-ex/hep-ph/plasm-ph, CERN, Fermilab, Symmetry | 70-95 | 6h |

## Event Categories (10)
financial, political, military, social, technological, environmental, health,
materials_science, cosmology, physics

## Filtering Rules
1. Political messaging from gov officials → auto-flagged, reliability=0
2. Identical messaging across 3+ sources within 24h → flagged as coordinated
3. "Sources say" with no specifics → auto-dismissed
4. Source reliability < 30 → auto-dismissed (except state media)
5. Duplicate stories (cosine > 0.9) → merged
6. Unsourced claims from low-reliability sources → dismissed

## Analysis Pipeline (Weekly — Sunday 02:00 UTC)
1. **Source Validator** (Claude analyze) — credibility check (FIRST — enriches downstream)
2. **Propaganda Detector** (rule-based) — state media echoes (early flag)
3. **Provenance Analyzer** (AI Router analyze) — source event tracing, spin detection
4. **Narrative Scanner** (Gemini bias_check) — coordinated messaging
5. **Correlation Engine** (multi-signal + entity salience + Three Musketeers)
6. **Correlation Decay** — age out stale links (-0.05/week, archive <0.3)
7. **Omission Hunter** (Grok research) — missing stories (benefits from all prior)
8. **Brief Compiler** (Claude coordinate) → Approval Hub
9. **Report Compiler** (Claude draft) → HTML report + map + X thread

## Correlation Fidelity (Three Musketeers Optimized)
- **Multi-signal**: requires 2+ independent signal types for CONFIRMED status
- **Entity salience**: TF-IDF downweighting — common entities (>15% frequency) filtered
- **Signal types**: entity_overlap, geographic, temporal, keyword
- **Status tiers**: confirmed (2+ signals or 3+ sources) | provisional | archived
- **Confidence decay**: -0.05/week for unreinforced correlations, archive below 0.3
- **Memory integration**: per-step publishing of correlations, provenance, propaganda findings

## API
```
GET  /health                     — Service health
GET  /stats                      — System-wide statistics
GET  /dashboard                  — Live intelligence dashboard (HTML)
GET  /dashboard/data             — Dashboard data (JSON, polled every 60s)

# Sources
GET  /sources                    — List sources (?category=&active=)
POST /sources                    — Add source
PUT  /sources/{id}               — Update source
POST /sources/{id}/poll          — Manually poll a source
POST /sources/poll-all           — Poll all active sources (background)

# Articles
GET  /articles                   — Browse articles (?source_id=&dismissed=&search=)
GET  /articles/stats             — Article statistics

# Analysis
POST /analyze/filter             — Run filtering rules
POST /analyze/nlp?limit=100      — Run NLP (entity extraction via Gemini CLI)
POST /analyze/dedup              — Run duplicate detection
POST /analyze/coordinated-messaging — Detect coordinated messaging
POST /analyze/propaganda         — Run propaganda detection
POST /analyze/correlations       — Run rule-based correlation discovery
POST /analyze/provenance         — Run provenance analysis on multi-source events (background)
POST /analyze/provenance/{id}    — Analyze single event provenance
GET  /analyze/provenance         — List all provenance records
GET  /analyze/provenance/{id}    — Get provenance for specific event
POST /analyze/full-cycle         — Run full analysis pipeline (background)
GET  /analyze/stats              — Analysis pipeline statistics

# Events
GET  /events                     — Browse events (?category=&coordinated=&propaganda=)
GET  /events/{id}                — Event detail with articles
POST /events/cluster             — Trigger event clustering
GET  /events/map-data            — Events with lat/lon for maps

# Correlations
GET  /correlations               — Browse correlations
GET  /correlations/graph         — D3.js-ready nodes + edges

# Briefs
GET  /briefs                     — List intel briefs
GET  /briefs/{id}                — Brief detail (JSON)
GET  /briefs/{id}/report         — HTML Intel Report
GET  /briefs/{id}/map            — Leaflet.js intelligence map
GET  /briefs/{id}/x-thread       — X thread draft
POST /briefs/compile             — Compile new weekly brief (background)
POST /briefs/{id}/approved       — Approval Hub callback
```

## Scheduled Jobs
| Job | Interval | Description |
|-----|----------|-------------|
| poll_all | 30min | Poll all active RSS/YouTube sources |
| filter_dedup | 30min | Run filtering + dedup pass |
| cluster | 1h | Event clustering |
| weekly_analysis | Sun 02:00 UTC | Full analysis cycle |
| weekly_brief | Sun 03:00 UTC | Compile + submit brief |

## Integration Points
- **AI Router** — All AI calls via `route()` / `route_ensemble()`
- **Memory Cortex** (8101) — Publish insights, query analogical patterns
- **Approval Hub** (8096) — Brief submitted for Jonathan's review
- **Content Pipeline** (8098) — Approved report published as content
- **Hub** (8100) — Registered in service registry
- **Health Monitor** — Included in health checks

## Cost
~$3.20/month: Gemini CLI ($0) for high-volume NLP, Grok for x_search + research,
Claude for coordinate/draft (weekly only).
