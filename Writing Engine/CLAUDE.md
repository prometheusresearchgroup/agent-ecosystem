# Wiggle Worm Writing Engine

## Service Overview
- **Port:** 8095
- **Entry:** `uvicorn main:app --host 0.0.0.0 --port 8095`
- **Auth:** Bearer token via `WRITING_ENGINE_TOKEN` env var (optional)
- **API docs:** http://localhost:8095/docs
- **DB:** Master registry at `data/writing_engine.db` + per-project `projects/{slug}/memory.db`
- **systemd:** `ww-writing-engine`

## Purpose
Unified writing engine serving all Wiggle Worm entities. Consolidates the
Book Editor and Production Studio into one service with 5 project type "faces".

## Project Types (Faces)
| Face | Pipeline | Output |
|------|----------|--------|
| book_editing | ingest → analyze → propose edits → approve → apply → export | Edited DOCX |
| article | instruction set → outline → draft → audit → edit → publish | HTML + DOCX |
| research_paper | same as article with academic formatting | HTML + DOCX + bibliography |
| book_writing | instruction set → outline → chapter drafts → edit → compile → publish | Full manuscript DOCX |
| screenplay | ingest → episodes → screenplay → shots → storyboard → video prompts | Screenplay + storyboard |

## Universal Flow
1. **Instruction Set** — narration type, tone, audience, style references, progression arc
2. **Outline** — first user approval gate, DOCX auto-exported
3. **Writing/Drafting** — face-specific
4. **Editing** — voice preservation, accuracy audit, quality sweep
5. **Publishing** — DOCX + HTML output, routed to entity folder

## Stage Exports
DOCX auto-generated at every approval gate:
- `exports/001_outline_{date}.docx`
- `exports/002_first_draft_{date}.docx`
- `exports/003_edit_pass_{date}.docx`
- `exports/004_final_{date}.docx`

## Entity-Aware Output Routing
Source material referenced by tokenized paths: `{ENTITY:prometheus}/papers/file.md`
Output goes to the correct entity folder via `config.ENTITY_PATHS`.

## Voice Library
Global searchable collection at `data/voice_library.db`.
Voice profiles can be borrowed across projects and entities.

## Key Paths
| Component | Path |
|-----------|------|
| Core modules | `core/` (voice, scoring, learning, memory, documents, references) |
| Editing modules | `editing/` (proposals, narrative_energy, regime_detector, thesis_momentum) |
| Face pipelines | `faces/` (book_editing, article, research_paper, book_writing, screenplay) |
| Output pipeline | `output/` (HTML, DOCX, scientific format, bibliography, appendices) |
| References | `references/` (CIA bridge) |
| Project data | `projects/{slug}/` (per-project SQLite + files) |

## Integration Points
- **Memory Cortex** (8101) — cross-project learning
- **Approval Hub** (8096) — Jonathan's approval workflow
- **Content Pipeline** (8098) — publishing/distribution
- **CIA Intel** (8102) — import verified investigations as references
