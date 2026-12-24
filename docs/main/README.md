# Kitabim.ai Documentation

Kitabim.ai is a monorepo platform for OCR digitization, editorial curation, and cross-lingual RAG-powered conversational reading of Uyghur-language books — with both a default **Uyghur (`ug`, RTL at `/`)** interface and a full **English (`en`, LTR at `/en/`)** interface. This directory contains the technical documentation for the platform.

---

## Documentation Index

### Architecture & Design

| Document | Contents |
|----------|----------|
| [SYSTEM_DESIGN.md](SYSTEM_DESIGN.md) | System architecture, data model, AI model configuration, key flows |
| [PROJECT_STRUCTURE.md](PROJECT_STRUCTURE.md) | Monorepo layout, service responsibilities, worker jobs/scanners, key files |
| [WORKER_DESIGN.md](WORKER_DESIGN.md) | Event-driven pipeline architecture, state machine, worker components |
| [BOOK_PROCESSING_DIAGRAM.md](BOOK_PROCESSING_DIAGRAM.md) | Visual diagrams of the book processing pipeline |

### Pipeline Stages

| Document | Contents |
|----------|----------|
| [DOCUMENT_DISCOVERY_DESIGN.md](DOCUMENT_DISCOVERY_DESIGN.md) | Manual upload + GCS bucket discovery, duplicate detection, DOCX vs. PDF entry paths |
| [OCR_DESIGN.md](OCR_DESIGN.md) | Gemini Vision OCR, soft-skip retries, table-of-contents detection, batch OCR mode |
| [CHUNKING_DESIGN.md](CHUNKING_DESIGN.md) | Two-tier book structure extraction (`book_sections`), section-stream chunking, morphology-aware BM25 sidecar, TOC page handling |
| [EMBEDDING_DESIGN.md](EMBEDDING_DESIGN.md) | Gemini embedding generation, pgvector storage, `text_hash` vector carry-over, batch embedding mode |
| [SPELLCHECK_DESIGN.md](SPELLCHECK_DESIGN.md) | Lexicon + Uyghur morphological spellcheck, active auto-correct rules, and per-book OCR auto-healing |
| [SUMMARY_DESIGN.md](SUMMARY_DESIGN.md) | Book-level 4-section analytical summary generation (2-pass `draft` → `polish` Uyghur copy-edit + English `summary_en`) + embedding (online & Gemini Batch API modes) |
| [CHAT_RAG_DESIGN.md](CHAT_RAG_DESIGN.md) | `ChatOrchestrator` — cross-lingual retrieval (`ug`/`en`), Google ADK agent tools, reranking, judge scoring, tool reference |
| [KNOWLEDGE_GRAPH_DESIGN.md](KNOWLEDGE_GRAPH_DESIGN.md) | Entity/relationship extraction and entity resolution into Neo4j (GraphRAG) |

`ChatOrchestrator` (`packages/backend-core/app/services/chat/`) is the only chat pipeline today — it persists conversation history and backs both `POST /api/chat/` and `POST /api/chat/stream`. A legacy alternate pipeline (`RAGService`/`HandlerRegistry`) was deleted during the ADK-chat consolidation — see `docs/superpowers/plans/2026-08-12-adk-chat-consolidation.md` for the migration.

### Other

| Document | Contents |
|----------|----------|
| [UI_CSS_STANDARD.md](UI_CSS_STANDARD.md) | Frontend Tailwind conventions, dark mode, multilingual RTL/LTR & logical CSS handling |
| [REQUIREMENTS.md](REQUIREMENTS.md) | Product requirements, user roles/permissions, feature specifications |
| [openapi.json](openapi.json) | Generated OpenAPI specification for the REST API |

---

## Quick Start for Developers

1. **Understanding the system:**
   - Start with [SYSTEM_DESIGN.md](SYSTEM_DESIGN.md) for the architecture overview.
   - Read [WORKER_DESIGN.md](WORKER_DESIGN.md) to understand the book processing pipeline.
   - Check [PROJECT_STRUCTURE.md](PROJECT_STRUCTURE.md) for codebase layout and where things live.
   - For the chat assistant specifically, read [CHAT_RAG_DESIGN.md](CHAT_RAG_DESIGN.md).

2. **Local development:**
   - Rebuild and restart: `./deploy/local/rebuild-and-restart.sh [all|backend|worker|frontend]`
   - Frontend: http://localhost:30080 · Backend API: http://localhost:30800 · Neo4j Browser: http://localhost:37474
   - Worker logs: `docker compose logs -f worker` · Backend logs: `docker compose logs -f backend`

3. **Production:**
   - Deploy: `./deploy/gcp/scripts/deploy.sh [tag]`
   - Deployment layout: `deploy/gcp/`

---

## Technology Stack

- **Database:** PostgreSQL 17 with `pgvector` (HNSW index on `chunks`, IVFFlat on `book_summaries`) and `pg_textsearch` morphology-aware Uyghur BM25 (`chunk_bm25`) + Neo4j 5.26 graph database
- **Cache/Queue:** Redis 7
- **Backend:** Python 3.13 (`python:3.13-slim-trixie`, OpenSSL 3.5+), FastAPI, SQLAlchemy 2.0 (async) + `asyncpg` (Direct TLS `verify-ca` in production), `PyJWT` (`HS384`/`HS256`/`HS512`)
- **Worker:** ARQ (async Redis queue)
- **Frontend:** React 19, Vite, TypeScript, Tailwind CSS (multilingual `ug` RTL at `/`, `uly` LTR at `/uly/`, `cyr` LTR at `/cyr/`, `en` LTR at `/en/`, self-hosted `/vendor/pdfjs/`, served behind `nginx:1.28-alpine` with OpenSSL 3.5+)
- **AI:** Google Gemini — models are read from `system_configs` at request time, never hardcoded (see [SYSTEM_DESIGN.md](SYSTEM_DESIGN.md#7-gemini-integration-strategy) for current defaults). Built on `google-genai` (direct generation, embeddings, Gemini Decisions API `gemini-decision-2` reranker/judge, Gemini TTS audio, and Batch API) and `google-adk` (`ChatOrchestrator`'s retrieval + answer agent tool execution).
- **Storage:** Google Cloud Storage (`GCS_DATA_BUCKET` + `GCS_MEDIA_BUCKET` via keyless GCE Metadata Server ADC) + local `./data/` volume
- **Deployment:** Docker Compose on GCP Compute Engine with hybrid Post-Quantum TLS 1.3 (`X25519MLKEM768`), Cloud SQL `ENCRYPTED_ONLY` Direct TLS, and IAP-only SSH (`--tunnel-through-iap`)

---

## Related Resources

- [Project root README](../../README.md)
- [FastAPI docs](https://fastapi.tiangolo.com/)
- [Google ADK docs](https://github.com/google/adk-python)
- [Google GenAI SDK docs](https://github.com/googleapis/python-genai)
- [Gemini API docs](https://ai.google.dev/gemini-api/docs)
- [pgvector docs](https://github.com/pgvector/pgvector)
