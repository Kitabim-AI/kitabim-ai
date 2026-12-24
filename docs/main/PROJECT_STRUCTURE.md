# Kitabim.AI — Project Structure

## Table of Contents

1. [Overview](#overview)
2. [Repository Layout](#repository-layout)
3. [`packages/backend-core`](#packagesbackend-core)
4. [`services/backend`](#servicesbackend)
5. [`services/worker`](#servicesworker)
6. [`apps/frontend`](#appsfrontend)
7. [Technology Stack](#technology-stack)
8. [Data Flow](#data-flow)
9. [Deployment](#deployment)
10. [Key Files Reference](#key-files-reference)

---

## Overview

**Kitabim.AI** is a monorepo digital library and conversational query engine for Uyghur literature. It has four moving parts:

- An **OCR & structure ingestion pipeline** (worker + optional standalone `clients/kitabim-ocr` Surya/Pütük ONNX client) that extracts text page-by-page, solves printed page numbers, builds two-tier `book_sections`, and indexes vector + morphology-aware BM25 chunks.
- A **curation workspace** (frontend + backend) for morphological spell-checking, optical OCR auto-healing, dictionary lookups, and editorial review.
- A **RAG chat & TTS system** (`ChatOrchestrator` + `tts_service`) — an LLM-driven Google ADK agent loop searching `pgvector` + `pg_textsearch` BM25 passages and a Neo4j knowledge graph, with streaming/cached Gemini TTS playback for answers.
- **User identity & multi-client security**: `HS384` HMAC JWT auth with Web OAuth, native iOS Google/Apple OIDC, UserCheck signup domain gating, Apple App Attest / Google Play Integrity / Cloudflare Turnstile / CLI key client attestation, and role-based access control.

---

## Repository Layout

```
kitabim-ai/
├── apps/
│   └── frontend/            # React 19 + Vite + TypeScript SPA
├── clients/
│   └── kitabim-ocr/          # Standalone local OCR client (currently Surya OCR; not deployed, not containerized)
├── packages/
│   ├── backend-core/        # Shared Python: models, repos, LLM clients, services
│   └── shared/               # Generated OpenAPI TypeScript types (npm workspace)
├── services/
│   ├── backend/              # FastAPI HTTP API
│   └── worker/                 # ARQ background scanners + jobs
├── deploy/
│   ├── local/                 # Local Docker Compose rebuild scripts
│   └── gcp/                    # Production Docker Compose + deploy scripts
├── scripts/                    # Operational / diagnostic scripts
├── data/                        # Local uploads/covers volume (bind-mounted into containers)
├── docs/                         # Architecture & design docs
├── docker-compose.yml             # Local dev entry point
├── Dockerfile.backend              # Backend API image
└── Dockerfile.worker                # Worker image
```

PostgreSQL is **not** part of `docker-compose.yml` — it runs standalone on the host, and containers reach it at `host.docker.internal:5432`.

---

## `packages/backend-core`

Shared Python package imported by both `services/backend` and `services/worker` (added to `PYTHONPATH` in both Dockerfiles).

```
packages/backend-core/app/
├── core/
│   ├── config.py              # Settings dataclass (env-backed); no model names live here
│   ├── cache_config.py        # Redis TTLs and key templates
│   ├── characters.py          # Chat persona definitions
│   ├── i18n.py                # t() translation lookup
│   ├── pipeline.py            # Pipeline step / milestone constants shared by worker + backend
│   ├── prompts.py             # Base prompt templates
│   └── providers.py           # LLM/storage provider protocols
├── db/
│   ├── models.py               # SQLAlchemy ORM models (37 tables)
│   ├── session.py               # Async engine/session factory, build_db_ssl_context() Direct TLS, init/close hooks
│   ├── seeds.py                   # Default system_configs seeding
│   └── repositories/               # 24 repository modules (books, book_sections, pages, chunks, book_summaries,
│                                      users, refresh_tokens, ios_app_attest, system_configs, user_chat_usage,
│                                      user_tts_usage, tts_cache, rag_evaluations, auto_correct_rules, dictionary,
│                                      synonyms, proverbs, contact_submissions, conversation, reading_progress,
│                                      bookmarks, graph, graph_resolution, base)
├── decorators/
│   └── cache_decorator.py       # Shared async Redis caching decorator
├── llm/
│   ├── models.py                # GeminiLLM/ProtectedLLM client, stream_tts_pcm, CircuitBreaker & RedisRateLimiter
│   ├── chains.py                  # TextChain/StructuredChain .ainvoke()/.astream() wrappers
│   ├── cost_tracker.py              # Per-turn LLM token usage accumulator
│   └── pricing.py                     # Model token pricing lookup (system_configs + fallback table)
├── models/
│   ├── schemas.py                # Pydantic request/response schemas
│   └── user.py                     # UserRole enum, user Pydantic model
├── services/
│   ├── cache_service.py           # Redis caching wrapper (circuit-breaker protected)
│   ├── ocr_service.py                 # OCR image → text extraction (interactive Gemini Vision)
│   ├── batch_ocr_service.py             # Gemini Batch API OCR submission + result polling
│   ├── book_structure_service.py          # Printed page-number DP alignment + two-tier BookSection extraction
│   ├── chunking_service.py                  # Section-stream chunking, footnote binding, cross-page stitching & text_hash
│   ├── uyghur_morphology.py                   # Strip-and-reinflect Modern Uyghur morphological analyzer & lemmatizer
│   ├── uyghur_bm25.py                           # Morphology-aware Uyghur BM25 document & query lemmatizer (pg_textsearch)
│   ├── batch_embedding_service.py                 # Gemini Batch API embedding submission + result polling
│   ├── batch_summary_service.py                     # Gemini Batch API book summary submission + result polling
│   ├── library_showcase_service.py                    # Curated Library Discover shelves & summary format normalization
│   ├── knowledge_graph_service.py                       # Entity/relation extraction orchestration
│   ├── entity_resolution_service.py                       # Merge/split/unmerge algorithm (scope-parameterized)
│   ├── spell_check_service.py                               # Dictionary + morphological Uyghur spell-check
│   ├── ocr_auto_heal_service.py                               # Per-book optical 1-edit uniqueness OCR auto-healer
│   ├── auto_correct_service.py                                  # Bulk OCR auto-correction rule application
│   ├── tts_service.py, tts_limit_service.py                       # Q&A Gemini TTS streaming/MP3 cache & daily role quotas
│   ├── book_milestone_service.py                                    # Milestone transition helpers
│   ├── storage_service.py                                             # GCS (keyless ADC) / local filesystem storage abstraction
│   ├── pdf_service.py, docx_service.py                                  # PDF/DOCX parsing helpers
│   ├── token_service.py, user_service.py, chat_limit_service.py
│   ├── rag/                                                               # Retrieval primitives + ADK tools shared by the chat pipeline (see below)
│   └── chat/                                                                # ADK-native ChatOrchestrator — the chat pipeline (see below)
├── utils/
│   ├── circuit_breaker.py     # Generic Redis-backed CircuitBreaker
│   ├── rate_limiter.py          # RedisRateLimiter
│   ├── citation_fixer.py          # Post-processes malformed inline citations
│   ├── observability.py             # log_json(), request_id contextvar
│   ├── security.py, tts_text.py, categories.py, redis_lock.py, lru_cache.py, markdown.py, text.py, errors.py
├── queue.py                    # ARQ client (enqueue_job)
└── jobs.py                       # create_or_reset_job / update_job_status helpers
```

### `services/rag/` — shared retrieval primitives
```
app/services/rag/
├── context.py                 # QueryContext dataclass — per-request state threaded through tool calls
├── answer_builder.py            # Document/format_document/build_instructions (generate_answer_stream is now dead code)
├── query_rewriter.py              # Standalone pronoun-resolution helper
├── judge.py                         # LLM-as-judge scoring (faithfulness/answer_relevance/context_precision),
│                                        used by rag_eval_job
├── retrieval.py                     # vector_search, embed_query, find_books_by_title_in_question,
│                                        exact_phrase_chunk_search (keyword-only leg)
├── phrase_intent.py                    # detect_phrase_intent() — classifies quoted/"Exact phrase" questions
│                                          (keyword-search-rework-plan.md Phase 1)
├── keywords.py                        # Keyword lists used by fallback heuristics
├── llm_resources.py                     # Builds/caches the answer-generation LLM chain per model name
├── utils.py                               # normalize_uyghur, format_chat_history, empty-response text
├── handlers/
│   └── catalog.py                          # CatalogHandler — static helper class for catalog/author lookups, used by tools.py
└── agent/
    ├── prompts.py            # AGENT_SYSTEM_PROMPT for the retrieval agent
    ├── config.py               # AGENT_MAX_STEPS, grading thresholds, context-switch score threshold
    ├── tools.py                  # 20 ADK-callable tool functions + dispatch-with-retry
    └── reranker.py               # rerank_context() — LLM reranker, called only from chat/orchestrator.py
```

### `services/chat/` — the chat pipeline
```
app/services/chat/
├── context.py            # ChatRequestDTO (adds conversation_id), ToolDependencies
├── context_grading.py      # _build_human_message / _grade_context / _extract_used_book_ids
├── query_signals.py          # analyze_query_signals() — single-shot structured signal-extraction LLM call
├── history.py                   # Formats ConversationMessage rows into LLM-readable history text
├── answer_prompts.py              # build_answer_instructions() — citation/grammar prompt for the answer agent
├── answer_agent.py                   # build_answer_agent() — tools-less ADK Agent for answer synthesis
├── retrieval_agent.py                   # ALL_TOOLS + build_retrieval_agent() — the one retrieval agent, all 20 tools
├── exact_phrase.py                         # run_exact_phrase_retrieval() + page-hit formatting for the keyword-only leg
│                                              (Phase 1 of keyword-search-rework-plan.md), driven by rag/phrase_intent.py
└── orchestrator.py                         # ChatOrchestrator — the pipeline itself, see below
```

`ChatOrchestrator` is the only chat pipeline — both `POST /api/chat/` (via its non-streaming `answer()` wrapper) and `POST /api/chat/stream` (via `stream_response()`) build one unconditionally. It runs a two-agent pipeline (retrieval agent → grading → answer agent) on an ADK `Runner`, persists every turn to `conversations`/`conversation_messages` via `ConversationRepository`, and is what backs the frontend's conversation-history sidebar. It uses the `rag/agent/` tool implementations and system prompt directly, but has its own copy of the answer-synthesis citation prompt (`answer_prompts.py`) rather than sharing `rag/answer_builder.py` (whose own `generate_answer_stream()` is now unused dead code, left over from a deleted legacy pipeline — see `docs/superpowers/plans/2026-08-12-adk-chat-consolidation.md`). Before any of that, `detect_phrase_intent()` (`rag/phrase_intent.py`) checks the question for a quoted phrase or the explicit "Exact phrase" UI flag; if it matches, the turn is answered by `chat/exact_phrase.py`'s keyword-only leg instead (no vector/graph fusion), with page-finding phrasing ("find pages with...") rendered as raw page hits rather than an LLM-synthesized answer.

---

## `services/backend`

```
services/backend/
├── main.py                  # FastAPI app factory, multi-client attestation (enforce_app_id), CORS, rate limiting, /health
├── api/endpoints/            # One router module per resource (25 files): ai, attest, auth, auto_correct_rules,
│                                 bookmarks, books, cache, chat, contact, dictionary, english_uyghur,
│                                 graph_admin, history_dictionary, names_dictionary, proverbs, questions,
│                                 quran, share, spell_check, stats, synonyms, system_configs, tts, users, words
├── auth/
│   ├── android_integrity.py    # Google Play Integrity token verification (ADC + package/hash/verdict checks)
│   ├── app_attest.py           # Self-hosted Apple DCAppAttestService & Cloudflare Turnstile verification
│   ├── dependencies.py           # get_current_user, CLI API key resolution, require_role() dependency factory
│   ├── email_domain_guard.py       # UserCheck pre-signup disposable email domain gate
│   ├── jwt_handler.py                # HS384/HS256/HS512 HMAC JWT issue/verify, multi-key kid rotation
│   ├── mobile_id_tokens.py             # Native Google & Apple iOS OIDC ID-token JWKS verification
│   ├── oauth_providers.py                # OAuth state JWTs, admin promotion & placeholder email guards
│   └── providers/                          # google_provider.py, facebook_provider.py, twitter_provider.py,
│                                               instagram_provider.py, base_provider.py
├── locales/                      # i18n translation files (t() lookups)
├── requirements.txt                # Backend + worker shared Python deps
└── requirements.postgres.txt         # Postgres/pgvector-specific deps
```

The worker adds `services/worker/requirements.worker.txt` on top of these two files for its own image.

---

## `services/worker`

```
services/worker/
├── worker.py                # ARQ WorkerSettings entrypoint (arq worker.WorkerSettings)
├── manual_scan.py             # CLI to trigger a scanner pass on demand
├── jobs/                        # Per-unit-of-work executors (11)
│   ├── ocr_job.py                  # Renders a page, calls Gemini Vision (or submits a batch_ocr_job if ocr_batch_enabled)
│   ├── spell_check_job.py            # Dictionary + morphological Uyghur spell-check per page
│   ├── structure_job.py                # Solves printed page numbers & extracts two-tier book_sections
│   ├── chunking_job.py                   # Section-stream chunking, contextual text_hash vector carry-over & chunk_bm25 upsert
│   ├── embedding_job.py                    # Vectorizes unembedded chunks (interactive path)
│   ├── auto_correct_job.py                   # Applies active auto-correction rules to open page_spell_issues
│   ├── book_auto_correct_job.py                # Admin/editor-triggered per-book optical OCR auto-healer (ocr_auto_heal_service)
│   ├── summary_job.py                            # Generates + embeds book summary (or submits batch_summary_job if summary_batch_enabled)
│   ├── knowledge_graph_job.py                      # Extracts entities/relations, writes to Neo4j
│   ├── graph_resolution_job.py                       # Resolves/merges duplicate graph entities against Neo4j candidates
│   └── rag_eval_job.py                                 # Post-turn async judge scoring for rag_evaluations (enqueued by ChatOrchestrator)
└── scanners/                             # Periodic pollers + the event-driven dispatcher (17)
    ├── ocr_scanner.py                        # Leases idle pages per book, enqueues ocr_job
    ├── batch_ocr_poller_scanner.py              # Polls in-flight batch_ocr_jobs, ingests results when Gemini finishes
    ├── spell_check_scanner.py                    # Leases OCR'd pages, enqueues spell_check_job
    ├── structure_scanner.py                        # Leases OCR/spell-check-complete books, enqueues structure_job
    ├── chunking_scanner.py                           # Leases structured books / re-opened pages, enqueues chunking_job
    ├── embedding_scanner.py                            # Leases chunked pages; dispatches embedding_job or submits batch_embedding_job
    ├── batch_embedding_poller_scanner.py                  # Polls in-flight batch_embedding_jobs, writes vectors back
    ├── auto_correct_scanner.py                              # Claims auto-correctable spell issues, enqueues auto_correct_job
    ├── summary_scanner.py                                     # Leases ready books missing latest-format summaries, enqueues summary_job
    ├── batch_summary_poller_scanner.py                          # Polls in-flight batch_summary_jobs, cleans/embeds/upserts summaries
    ├── graph_scanner.py                                           # Leases ready books, enqueues knowledge_graph_job (implemented, NOT scheduled in cron_jobs)
    ├── graph_resolution_scanner.py                                  # Claims graph_resolution_queue rows, dispatches graph_resolution_job per scope
    ├── event_dispatcher.py                                            # Reacts to pipeline_events for immediate next-step triggering
    ├── gcs_discovery_scanner.py                                         # Discovers PDFs uploaded directly to GCS
    ├── pipeline_driver.py                                                 # State machine: retries, book ready/error transitions, auto-enqueues summary_job
    ├── stale_watchdog_scanner.py                                            # Recovers pages/books stuck mid-processing via Redis worker heartbeats
    └── maintenance_scanner.py                                                 # Cleans up processed pipeline_events
```

16 of these 17 scanners are wired into `WorkerSettings.cron_jobs` — `graph_scanner.py` is the one exception (see [WORKER_DESIGN.md](WORKER_DESIGN.md)). Each scanner uses a fresh `async with async_session_factory()` per page/batch it processes — no session is held or shared across pages within a run. `ocr_job`, `chunking_job`, `embedding_job`, and `spell_check_job` additionally take a Redis `MultiPageLock` (namespaced per stage via a `prefix` argument) around their claimed page IDs as a second line of defense against double-processing.

---

## `apps/frontend`

```
apps/frontend/src/
├── components/       # admin/ auth/ chat/ common/ graph/ layout/ library/ pages/ reader/ share/ spell-check/ ui/
│                        chat/: AgentThinkingSteps, ChatInterface, ReferenceModal
│                        library/: SearchTabBar + searchTabsConfig.ts + DictionaryScopeDropdown drive the home
│                                   search box's 7 top-level tabs (Ask/Books/Content/History/Proverbs/Dictionary/Quran)
│                                   with 5 Dictionary sub-targets (Dictionary/Names/Synonyms/Spell-check/English-Uyghur);
│                                   per-tab result rendering lives in HomeSearchTabResults, ContentResultsList,
│                                   LookupResultsList (dictionary/names/history/synonyms/en-ug), QuranResultsList,
│                                   and SpellCheckResult
│                        reader/: BookCoverPage renders the book cover as the opening page of the reader
│                        share/: ShareModal (whole-book share, `?lang=en` OG + `/en/` deep link), ShareChatModal (single
│                                 Q&A share, backed by `/api/share/qa`), ShareSearchResultModal (page/quote share,
│                                 `?lang=en` OG + `/en/` deep link)
├── hooks/               # useAuth, useBookActions, useBooks, useChat, useContentSearch, useLookupSearch,
│                            usePendingCorrections, useQuoteHighlight, useScrollStabilizer, useScrollToPage,
│                            useSpellCheck, useSpellingCheck, useTextSelectionShare, useUyghurInput (14)
│                            useScrollStabilizer: keeps the visible reader page stationary while
│                            off-screen-above placeholders resolve to real content during ordinary
│                            scrolling; useScrollToPage handles the equivalent for the initial
│                            jump-to-page settle window
│                            useTextSelectionShare: tracks in-page text selection to surface a "share this
│                            quote" popover (reader only); useQuoteHighlight highlights a quoted passage in
│                            the reader once navigated to from a chat citation — both used from PageItem.tsx
├── services/              # authService, contactService, geminiService, pdfService, persistenceService,
│                             searchTabsService, userService (7)
│                             geminiService.ts is legacy-named — despite the name, it calls the Kitabim backend
│                             (/api/chat/*, /api/ai/ocr/), never Gemini directly; it owns chatWithBookStream()
│                             (the SSE transport) and the conversation CRUD calls (getUserConversations,
│                             getConversationMessages, deleteConversation, createConversation)
│                             searchTabsService.ts is the client for the non-"Ask" home search tabs — thin wrappers
│                             over the existing dictionary/names/history/proverbs/synonyms/english-uyghur/quran
│                             search endpoints plus the new `/api/books/content-search` and
│                             `/api/dictionary/check-spelling` endpoints
├── context/                 # React context providers
├── constants/                  # Static config
├── i18n/, locales/               # I18nContext, localePath (/en/ subpath routing), ug.json & en.json translations
├── utils/                          # Shared client-side helpers (incl. bookLocalization.ts for titleEn/authorEn)
└── tests/                            # Vitest specs mirroring components/hooks/context/services
```

PDF rendering uses self-hosted `pdf.js` (`3.11.174`) vendored in `apps/frontend/public/vendor/pdfjs/` (`pdf.min.js` + `pdf.worker.min.js`) and loaded at runtime with SHA-384 Subresource Integrity (`pdfService.ts`), not an npm dependency — there is no `pdfjs-dist` entry in `package.json`.

Standalone desktop OCR tooling lives in `clients/kitabim-ocr/` (not deployed via Docker Compose), including `batch_ocr.py` for resumable multi-book Surya + Pütük ONNX OCR runs.

---

## Technology Stack

### Frontend
- **Framework**: React 19.2
- **Build**: Vite 6.2, TypeScript 5.8
- **Styling**: Tailwind CSS 3.4
- **Testing**: Vitest 4 + Testing Library
- **Graph visualization**: `react-force-graph-2d`
- **PDF rendering**: `pdf.js` v3.11.174 via CDN with SHA-384 SRI (not bundled)
- **Dev server port**: 3000 (Vite); containerized runtime served by `nginx:1.28-alpine` (OpenSSL 3.5+)

### Backend & Worker
- **Runtime**: Python 3.13 (`python:3.13-slim-trixie`, OpenSSL 3.5+ enforced at build time for `X25519MLKEM768` outbound TLS 1.3)
- **Framework**: FastAPI + Uvicorn
- **ORM / DB driver**: SQLAlchemy 2.0 (async) + `asyncpg` (Direct TLS `verify-ca` in production), raw sequential SQL migrations (`packages/backend-core/migrations/`)
- **Database**: PostgreSQL 17 + `pgvector` (`Vector(3072)` embeddings) + `pg_textsearch` (`chunk_bm25` morphology-aware BM25) + `pg_trgm`
- **Graph DB**: Neo4j 5.26 (Bolt protocol, Cypher queries)
- **Queue / cache**: Redis 7 + ARQ
- **AI stack**: `google-adk` (`google-adk[gcp]==2.14.1` — agent tool orchestration for `ChatOrchestrator`'s retrieval + answer agents) and `google-genai` (direct generation, embeddings, Batch API, Gemini Decisions API `gemini-decision-2`, and Gemini TTS)
- **Other notable deps**: `pymupdf` (PDF parsing/rendering), `PyJWT>=2.10.1` (`HS384`/`HS256`/`HS512` JWTs & JWKS OIDC), `cbor2` (Apple App Attest CBOR), `google-auth[requests]>=2.29` (Google Play Integrity ADC), `publicsuffix2` (UserCheck `eTLD+1` domain gating), `slowapi` (rate limiting), `neo4j` (driver), `flashrank`, `tenacity` (retry), `python-docx`

### Infrastructure
- **Local dev**: `docker-compose.yml` runs Redis, backend, worker, frontend, and Neo4j as containers; PostgreSQL runs standalone on the host (`host.docker.internal:5432`).
- **Production (GCP)**: `deploy/gcp/docker-compose.yml` runs backend, worker, frontend, Redis, Neo4j, and `nginx:1.28-alpine` (hybrid post-quantum `X25519MLKEM768` TLS 1.3 termination) on a single Compute Engine VM (`kitabim-prod`, IAP-only SSH `--tunnel-through-iap`, keyless GCE Attached Service Account ADC for GCS), connected over VPC private IP to Cloud SQL for PostgreSQL 17 (`ENCRYPTED_ONLY`, `DB_SSL_MODE=verify-ca`).

---

## Data Flow

1. **Upload / Backfill** → backend saves the PDF to GCS (or ingests pre-OCR'd pages from `clients/kitabim-ocr`), creating `books`/`pages` rows.
2. **OCR → Spell-check → Structure → Chunking (+ BM25) → Embedding** run as an event-driven pipeline: each worker scanner leases `idle` pages/books, the matching job processes them, and the event dispatcher triggers downstream steps via `pipeline_events` (see `SYSTEM_DESIGN.md` §6A for the full sequence).
3. **Book ready** → summary generation (`summary_job` / `batch_summary_jobs`) runs automatically; knowledge-graph extraction (`knowledge_graph_job`) runs on manual admin trigger when `kg_enabled=true`.
4. **Chat & TTS** → both streaming and non-streaming endpoints build a `ChatOrchestrator` unconditionally (retrieval agent → `gemini-decision-2` reranking → answer agent), persisting conversation history and telemetry to `rag_evaluations`, while `/api/tts/answer` streams or serves cached MP3 audio for Q&A answers.

---

## Deployment

- **Local rebuild**: `./deploy/local/rebuild-and-restart.sh [backend|worker|frontend|all]`
- **Local URLs**: Frontend `http://localhost:30080`, Backend `http://localhost:30800`, Neo4j Browser `http://localhost:37474` (Bolt on `37687`)
- **Production deploy**: `./deploy/gcp/scripts/deploy.sh [tag]` — builds and pushes `linux/amd64` `kitabim-backend`, `kitabim-worker`, and `kitabim-frontend` images, syncs config over IAP (`--tunnel-through-iap`), and updates `deploy/gcp/docker-compose.yml` (including `nginx:1.28-alpine`) on `kitabim-prod`.

---

## Key Files Reference

| File | Purpose |
|------|---------|
| `packages/backend-core/app/core/config.py` | Env-backed `Settings` dataclass (DB Direct TLS, `HS384` JWTs, OIDC alg allowlists, multi-client attestation). Holds no AI model names — those live only in `system_configs`. |
| `packages/backend-core/app/db/models.py` | All 37 SQLAlchemy ORM table definitions. |
| `packages/backend-core/app/db/repositories/conversation_repository.py` | `ConversationRepository` — CRUD + soft-delete for `conversations`/`conversation_messages`, used by `ChatOrchestrator`. |
| `packages/backend-core/app/services/chat/orchestrator.py` | `ChatOrchestrator` — the unified chat pipeline; `stream_response()` for `POST /api/chat/stream`, `answer()` for `POST /api/chat/`. |
| `packages/backend-core/app/services/batch_ocr_service.py` / `batch_embedding_service.py` / `batch_summary_service.py` | Gemini Batch API submission + polling for OCR, embeddings, and book summaries. |
| `packages/backend-core/app/db/seeds.py` | Default `system_configs` rows, including default model names, security gates, and pipeline-tuning toggles. |
| `packages/backend-core/app/llm/models.py` | `ProtectedLLM`/`GeminiEmbeddings`/`stream_tts_pcm` clients wrapping `google-genai`, with per-call-type `CircuitBreaker`s and `RedisRateLimiter`. |
| `packages/backend-core/app/services/rag/agent/tools.py` | The 20 ADK-callable tool functions used by the retrieval agent. |
| `services/backend/auth/android_integrity.py` | Google Play Integrity `decodeIntegrityToken` verifier bound to single-use attestation challenges and `ANDROID_PACKAGE_NAME`. |
| `services/backend/auth/app_attest.py` | Self-hosted Apple `DCAppAttestService` X.509/CBOR verifier and Cloudflare Turnstile verifier. |
| `services/backend/main.py` | FastAPI app factory — `enforce_app_id` multi-client verification, router registration, CORS, rate limiting, `/health`. |
| `services/worker/worker.py` | ARQ `WorkerSettings` entrypoint wiring 16 scheduled cron scanners and 11 jobs into the worker process. |
