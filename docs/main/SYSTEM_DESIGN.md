# System Design — Kitabim.AI

## 1) Overview

Kitabim.AI is a monorepo platform for OCR digitization, editorial curation, and RAG-powered conversational reading of Uyghur-language books. It combines a FastAPI backend, an asynchronous ARQ worker pipeline, a React/Vite frontend, PostgreSQL (with pgvector) for metadata and embeddings, and Neo4j for a GraphRAG knowledge graph of entities extracted from book text.

All AI calls — OCR, chat, embeddings, summarization, knowledge-graph extraction, reranking/judge scoring, and Q&A Text-to-Speech — go through **Google Gemini** models. Model names are never hardcoded: they are read from the `system_configs` table at request time (`ocr_gemini_model`, `rag_gemini_chat_model`, `summary_gemini_model`, `embed_gemini_model`, `kg_gemini_extraction_model`, `rag_gemini_reranker_model`, `rag_gemini_judge_model`, `tts_gemini_model`, optionally `gemini_agent_loop_model`), so operators can change models without a deploy. If a required key is missing, the call fails loudly (`RuntimeError`) rather than silently falling back.

The AI layer is built on two Google first-party stacks:
- **`google-genai`** — direct generation, structured (Pydantic-schema) extraction, and embedding calls used throughout OCR, summarization, knowledge-graph extraction, and ChatOrchestrator's signal-extraction call.
- **`google-adk`** — powers `ChatOrchestrator`'s two-agent pipeline: a free-form ReAct retrieval agent, and a tool-less answer agent for synthesis.

The backend API and worker are two separate deployable services that share one Python package, `packages/backend-core`, for models, repositories, LLM clients, and business logic.

## 2) Goals & Non-Goals

**Goals**
- Efficient, page-level OCR and indexing of PDFs using Gemini Vision.
- High-quality, robust RAG for book- and library-level Q&A in Uyghur.
- A maintainable, modular architecture built entirely on the Google first-party AI stack (no LangChain, no third-party LLM SDKs).
- Observability: request telemetry, user thumbs-up/down feedback, and per-request tool-execution traces.

**Non-Goals (current)**
- Multi-tenant billing.
- Corpus-wide/batch RAG metrics scoring (e.g. a periodic Ragas run) — but each `ChatOrchestrator` turn does get an async, single-turn LLM-judge score (faithfulness/answer relevance/context precision, via `rag_eval_job`, gated by `rag_judge_scoring_enabled`, default `true`); user thumbs-up/down feedback (`POST /api/chat/feedback`) remains the primary immediate review signal.

## 3) Architecture (High-Level)

### Core Services

- **Backend API (`services/backend`)**
  - FastAPI application (Python 3.13) built on `packages/backend-core`.
  - Handles auth (symmetric HMAC JWT + web OAuth + native mobile OIDC + multi-client attestation), book/page CRUD, uploads, backfill leases, Library Showcase shelves, RAG chat (sync + SSE streaming), Q&A Text-to-Speech (streaming PCM + cached MP3), persisted chat conversation history, dictionary/proverb/Quran lookups, and admin/stats endpoints.
  - Enqueues pipeline jobs to Redis/ARQ; does not run any pipeline processing itself.
  - Uses PostgreSQL (via SQLAlchemy 2.0 async + asyncpg, over Direct TLS `verify-ca` in production) for metadata, `pgvector` for embeddings, and `pg_textsearch` for morphology-aware Uyghur BM25 retrieval.
  - Talks to Neo4j (Bolt protocol) for knowledge-graph reads.
  - Redis-backed response caching (books, categories, system configs, RAG query/embedding/rewrite results, stats) with per-key TTLs.
  - Circuit breakers around the Redis cache and each class of Gemini call (text, OCR, embedding) so LLM/cache outages degrade gracefully instead of cascading.

- **Worker (`services/worker`)**
  - ARQ worker process; runs the same `packages/backend-core` code as the backend.
  - **Scanners** (`services/worker/scanners/`): periodic pollers that atomically lease `idle`-milestone pages/books and enqueue the matching job — OCR, spell-check, structure, chunking, embedding, summary, knowledge-graph, entity-resolution, auto-correct, plus Batch API pollers, GCS discovery, a staleness watchdog, and maintenance cleanup.
  - **Event dispatcher**: reacts to `pipeline_events` (a transactional-outbox table) to trigger the next pipeline step immediately after a milestone succeeds, instead of waiting for the next scanner poll.
  - **Jobs** (`services/worker/jobs/`): the actual per-page/per-book AI or data-processing executors.

- **Frontend (`apps/frontend`)**
  - React 19 SPA built with Vite, served by Nginx.
  - Reader UI with real-time book/page milestone polling, curation/spell-check workspace, admin dashboard, and streaming chat UI (renders `planning`, `tool_call`, `agent_thinking`, `grading`, and `chunk` SSE events as they arrive).
  - Home page search is a paginated tab bar (`SearchTabBar`, 11 tabs per page with a More/Back toggle) covering chat, catalog browse, full-text content search, and independent reference lookups — see §6D.

- **Gemini Infrastructure**
  - Interactive (real-time) API for embeddings, chat, Q&A TTS synthesis, reranking/judge scoring (`gemini-decision-2`), and entity extraction.
  - Gemini **Batch API**, feature-flagged per pipeline stage, for lower-cost high-volume processing at the expense of latency (async submit + poll instead of an immediate response): OCR (`ocr_batch_enabled`, default `true`), book summary generation (`summary_batch_enabled`, default `true`), and embedding (`embed_batch_enabled`, default `false`).
  - File API for transient image uploads during interactive OCR, and for uploading batch-job JSONL input files.

- **Google Cloud Storage (GCS)**
  - Private bucket for original PDFs (source of truth).
  - Public, CDN-fronted bucket for book cover images.

### Architecture Diagram
```mermaid
flowchart LR
  FE[Frontend<br/>React 19 + Vite] -->|/api, SSE| BE[Backend API<br/>FastAPI]
  BE -->|enqueue jobs| RQ[(Redis / ARQ)]
  RQ --> WK[Worker<br/>ARQ scanners + jobs]
  BE --> GEM[Gemini API<br/>google-genai / google-adk]
  WK --> GEM
  BE --> DB[(PostgreSQL<br/>+ pgvector)]
  WK --> DB
  WK -.->|transactional outbox| DB
  DB -.->|pipeline_events poll| WK
  BE <-->|PDFs / covers| GCS[(Google Cloud Storage)]
  WK <-->|PDFs / covers| GCS
  BE <--cache--> CACHE[(Redis Cache)]
  BE --> N4J[(Neo4j<br/>Knowledge Graph)]
  WK --> N4J
```

## 4) Monorepo Structure
```
apps/frontend          # React/Vite SPA
clients/kitabim-ocr      # Standalone local OCR client (currently Surya OCR; not deployed, not containerized)
packages/backend-core   # Shared models, repositories, LLM clients, services
packages/shared          # Generated OpenAPI TypeScript types, shared by the frontend
services/backend        # FastAPI HTTP API
services/worker         # ARQ scanners + background jobs
scripts/                 # Operational / diagnostic scripts
deploy/local             # Local Docker Compose rebuild scripts
deploy/gcp                # Production Docker Compose + deploy scripts
docs/                      # Architecture & design docs
docker-compose.yml          # Local dev entry point (Redis, backend, worker, frontend, Neo4j)
```
PostgreSQL itself is **not** containerized in local dev — it runs standalone on the host and containers reach it via `host.docker.internal:5432`.

## 5) Data Model

### PostgreSQL (37 tables)

**`books`**
- `status`: `pending`, `ocr_processing`, `ocr_done`, `indexing`, `ready`, `error`.
- `pipeline_step`: current active stage (`ocr`, `spell_check`, `structure`, `chunking`, `embedding`, `ready`, `failed`).
- Book-level milestones, denormalized from pages/stages for fast status reads: `ocr_milestone`, `spell_check_milestone`, `structure_milestone`, `chunking_milestone`, `embedding_milestone`, `graph_milestone` — each one of `idle`, `in_progress`, `succeeded`/`complete`, `failed`, `error`/`partial_failure`.
- `ocr_version`, `ocr_backfill_at`, `ocr_backup_uri`, `summary_retry_count`: track standalone `clients/kitabim-ocr` backfill provenance, pre-backfill `.jsonl.gz` snapshots, and batch summary retry budgets.
- `has_graph` (surfaced to the frontend) is derived purely from `graph_milestone == "complete"` — there is no live Neo4j existence check.
- `visibility`: `public` / `private` — books are only public after editorial sign-off.

**`pages`**
- `status`: `pending`, `ocr_processing`, `ocr_done`, `chunked`, `indexing`, `indexed`, `error`.
- Per-page milestones: `ocr_milestone`, `spell_check_milestone`, `chunking_milestone`, `embedding_milestone`.
- `detected_page_number` and `content_page_number`: raw OCR header/footer printed page candidates and deterministically solved logical book page numbers.
- `text`, `is_indexed`, `is_toc`, `retry_count`, `worker_id`/`claimed_at` (atomic page-leasing for parallel workers).

**`book_sections`**
- Two-tier structural hierarchy (`chapter` → `work`) extracted per book by `BookStructureService` (`structure_job`), recording titles, normalized search titles, printed/PDF page spans, and block index boundaries.

**`pipeline_events`**
- Transactional outbox: `page_id`, `event_type`, `processed`, plus structured JSON telemetry. Polled by the worker's event dispatcher to trigger the next pipeline step immediately after a milestone succeeds.

**`chunks` & `chunk_bm25`**
- `chunks`: Section-scoped semantic passages with `pgvector(3072)` embeddings, cross-page spans (`page_start`..`page_end`), optional `section_id` FK, and `text_hash` (allowing existing embeddings to carry over unchanged during OCR/text re-chunking).
- `chunk_bm25`: Sidecar table (`ChunkBM25`) storing morphology-aware lemmatized Uyghur text (`uyghur_bm25.py`) indexed by PostgreSQL `pg_textsearch` for hybrid lexical + vector retrieval.

**`book_summaries`**
- One 3–4 section analytical Uyghur summary + `pgvector(3072)` embedding per ready book, used for Library Showcase synopses, `get_book_summary`, and hierarchical book discovery.

**`batch_ocr_jobs` / `batch_embedding_jobs` / `batch_summary_jobs`**
- One row per Gemini Batch API submission (`gemini_batch_id`, `status` — `submitting | submitted | running | succeeded | failed | cancelled`, GCS input/output URIs, page/book/chunk ID arrays). Written by `batch_ocr_service.py`, `batch_embedding_service.py`, and `batch_summary_service.py` when `ocr_batch_enabled` (default `true`), `embed_batch_enabled` (default `false`), or `summary_batch_enabled` (default `true`) is active, and polled every minute by `batch_ocr_poller_scanner`, `batch_embedding_poller_scanner`, and `batch_summary_poller_scanner`.

**`conversations` / `conversation_messages`**
- Persisted, resumable chat history: one `conversations` row per chat thread (`user_id`, optional `book_id`, `is_global`, `title` auto-derived from the book or first question, soft-deleted via `deleted_at`), and one `conversation_messages` row per turn (`role` — `user`/`model`, `content`, `agent_steps`/`used_book_ids` JSONB, optional `eval_id` linking to `rag_evaluations`). Backed by `ConversationRepository`.

**Dictionary & reference tables (9 tables)**: `dictionary`, `words`, `synonyms`, `history_dictionary`, `names_dictionary`, `english_uyghur_dictionary`, `uyghur_english_dictionary`, `proverbs`, `quran` — power reference search tabs, morphological spell-check validation, and the retrieval agent's dedicated dictionary/Quran lookup tools.

**Curation tables**: `page_spell_issues`, `auto_correct_rules` — per-page spell-check findings and reusable OCR auto-correction rules.

**Reader, TTS & Attestation tables**: `reading_progress` (last active page & completion percentage per user/book), `bookmarks` (saved reader page bookmarks), `tts_audio_cache` (SHA-256 content-addressed Q&A TTS MP3 metadata, duration, tokens & USD cost), `user_tts_usage` (daily uncached TTS synthesis quota counters), and `ios_app_attest_keys` (registered Apple `DCAppAttestService` Secure Enclave device public keys and monotonic assertion counters).

**Platform tables**: `users` (role: `admin` | `editor` | `reader`), `refresh_tokens`, `user_chat_usage` (daily chat-quota tracking), `rag_evaluations` (per-request RAG telemetry, optionally linked to a `conversation_id` — including per-turn `input_tokens`/`output_tokens`/`cost_usd` and a nullable `judge_cost_usd` backfilled after async LLM-judge scoring completes), `system_configs` (runtime-tunable settings, see below), `contact_submissions`.

**Graph resolution tables**: `graph_resolution_queue` (one row per extracted entity awaiting dedup, claimed by `graph_resolution_scanner`), `graph_resolution_reviews` (ambiguous merge decisions parked for a human admin), `graph_merge_log` (pre-delete snapshot of every merged node + its edges, enabling `unmerge`) — see [KNOWLEDGE_GRAPH_DESIGN.md](KNOWLEDGE_GRAPH_DESIGN.md) for the full resolution pipeline.

### `system_configs` — runtime configuration
A key/value table (seeded with defaults, editable via the admin dashboard) that drives model selection and pipeline tuning without a redeploy — including `rag_gemini_chat_model`, `ocr_gemini_model`, `summary_gemini_model` (default `gemini-3.7-flash`), `embed_gemini_model` (`gemini-embedding-2`), `kg_gemini_extraction_model`, `rag_gemini_reranker_model` and `rag_gemini_judge_model` (default `gemini-decision-2`), `tts_gemini_model` and `tts_enabled`, `gemini_agent_loop_model` (optional override), `rag_reranker_enabled`, `rag_judge_scoring_enabled`, `rag_chat_cost_enabled` (default `true`), `kg_enabled` (default `false`), `ocr_batch_enabled` (default `true`), `summary_batch_enabled` (default `true`), `embed_batch_enabled` (default `false`), `auth_usercheck_enabled` / `auth_blocked_email_domains`, `security_enforce_get_attestation`, and batch-size/timeout/retention/pricing (`sys_llm_model_pricing`) knobs.

### Neo4j (Knowledge Graph)
Stores only entities and their relationships extracted from book chunks — no `Book`, `Author`, or `Chunk` nodes live in the graph; those stay in PostgreSQL.

**Nodes**
- `Entity` — keyed by a stable `id` (uuid, unique constraint `entity_id_unique`), never by name. `canonical_name` (NFC-normalized display name, not unique) and `type` (Person, Location, Event, Organization, HistoricalEra, Concept, Other), optional `subtype`. See [KNOWLEDGE_GRAPH_DESIGN.md](KNOWLEDGE_GRAPH_DESIGN.md) for the full property schema.

**Relationships**
- `RELATED_TO` (directed, `Entity` → `Entity`) — `book_id` (the PostgreSQL book UUID the relationship was extracted from) and `rel_type` (the semantic relation, e.g. `LIVED_IN`, `BORN_IN`, `FRIEND_OF`). Multiple books can contribute independent `RELATED_TO` edges between the same two entities; edges are deleted per-`book_id` when a book is reprocessed or removed, and orphaned `Entity` nodes are cleaned up afterward.

Knowledge-graph extraction and ingestion are gated by the `kg_enabled` system config (disabled by default).

## 6) Key Flows

### A) PDF Processing Workflow (event-driven pipeline)
1. **Upload / Backfill**: user uploads a PDF/DOCX via the backend (storing the file in the private GCS data bucket and creating `book`/`page` rows), or an authorized `clients/kitabim-ocr` worker leases a legacy PDF (`POST /api/books/{id}/lease`) and uploads local Surya 2.5 + Pütük ONNX OCR pages (`POST /api/books/{id}/replace-ocr`), archiving a `.jsonl.gz` snapshot first.
2. **OCR**: for un-OCR'd PDF pages, `ocr_scanner` leases `idle` pages. Since `ocr_batch_enabled` defaults to `true`, `ocr_job` submits claimed pages as a Gemini Batch API job (`batch_ocr_jobs` row) polled by `batch_ocr_poller_scanner` (see [WORKER_DESIGN.md](WORKER_DESIGN.md)); when `ocr_batch_enabled` is off, it calls Gemini Vision directly via `google-genai` (`ocr_gemini_model`).
3. **Spell-Check**: `spell_check_scanner` / `spell_check_job` applies active `auto_correct_rules` inline and validates tokens against the `words` lexicon + dynamic Uyghur morphological analyzer (`uyghur_morphology.py`), recording unknown words with valid OCR confusion candidates in `page_spell_issues`. When `spell_check_enabled` is `"true"`, downstream structure/chunking waits for `spell_check_milestone` to reach a terminal state.
4. **Structure Extraction**: once a book's pages finish OCR (and spell-check when enabled), `structure_scanner` claims the book (`structure_milestone = 'in_progress'`) and `structure_job` runs `BookStructureService` to solve printed-page alignment (`pages.content_page_number`) and extract two-tier `book_sections` (`chapter` → `work`).
5. **Section-Stream Chunking & BM25 Sidecar**: once `structure_milestone == 'complete'`, `chunking_scanner` / `chunking_job` splits leaf `book_sections` into overlapping semantic chunks (stitching cross-page prose while keeping footnotes page-local), carries over existing embeddings whenever `chunks.text_hash` is unchanged, and populates morphology-aware lemmatized Uyghur BM25 rows in `chunk_bm25` (`pg_textsearch`).
6. **Embedding**: `embedding_job` vectorizes any chunks with `embedding IS NULL` using `embed_gemini_model` (`chunks.embedding`, `pgvector(3072)`). When `embed_batch_enabled` is `"true"`, `embedding_scanner` submits `batch_embedding_jobs` polled by `batch_embedding_poller_scanner`.
7. **Finalization & Summary Ingestion**: once every page reaches its terminal mandatory milestones, `pipeline_driver` marks the book `status = 'ready'` and enqueues `summary_job` (which routes through `batch_summary_service` / `batch_summary_poller_scanner` when `summary_batch_enabled == 'true'`, or generates + embeds the 3–4 section summary inline). Knowledge-graph extraction (`knowledge_graph_job`) is gated by `kg_enabled` (default `false`) and triggered manually via "Reprocess Graph".
8. **Watchdog & Maintenance**: `stale_watchdog_scanner` (heartbeat-aware) and `maintenance_scanner` continuously recover stuck claims and prune processed `pipeline_events`.

### B) RAG Chat — `ChatOrchestrator`

One chat pipeline, `ChatOrchestrator` (`packages/backend-core/app/services/chat/orchestrator.py`), serves every request. Both `POST /api/chat/` (via its non-streaming `answer()` wrapper) and `POST /api/chat/stream` (via `stream_response()`) build one unconditionally — there is no feature flag and no alternate pipeline to select between. Per request it:

1. Gets-or-creates a `conversations` row (`ConversationRepository`), deriving a title from the current book or the first ~40 characters of the question. This happens on both endpoints now, including the non-streaming one and first-turn requests — a prior flag-gated design left some requests without conversation persistence (see the note at the end of this section).
2. Checks first for a deterministic **short-work request**: `detect_short_work_intent` (`rag/short_work_intent.py`) flags quoted, "locate/show the full text of" style questions (Uyghur locate-verb markers, 1–2 quoted spans, no authorship marker) with no LLM call. If it applies, `resolve_short_work` (`rag/toc_lookup_service.py`) resolves the quoted title against the book's OCR'd table of contents (`Page.is_toc`, `parse_toc_entries`), bounds a page range against the next ToC entry (capped by `toc_short_work_max_pages`, default 10), and verifies the resolved start page. On a match, the turn skips signal extraction, the retrieval agent, reranking, and the answer agent entirely — the answer is assembled directly from the ToC-bounded page text (`_format_short_work_answer`), since Gemini otherwise tends to hedge on reproducing full texts verbatim.
3. Otherwise, skips retrieval entirely for exact-phrase/quoted questions (`detect_phrase_intent`, `rag/phrase_intent.py`): a keyword-only leg (`chat/exact_phrase.py`, via `rag/retrieval.py`'s `exact_phrase_chunk_search` → `ChunksRepository.keyword_search`) answers directly from `pages.text_search` matches, rendering page-finding phrasing ("find pages with...") as raw page hits instead of an LLM-synthesized answer.
4. Otherwise (neither the short-work nor the exact-phrase gate applied), loads the last 6 messages of that conversation as pre-processing context, and runs a single-shot structured Gemini signal-extraction call (`analyze_query_signals`, `chat/query_signals.py`) that classifies intent (`catalog`, `dictionary`, `identity`, `summary`, `relationship`, `passage`, `quran`), pronoun-coreference needs, and volume-shift requests, alongside DB lookups for title/author matches. The extracted `intent` is read directly by the orchestrator, and so are the catalog-related fields consumed by step 5 below; the rest feeds the retrieval agent's prompt hints.
5. Checks the just-extracted signal for a clean **`author_of`/`books_by` catalog match** (`_resolve_catalog_shortcut`, `orchestrator.py`) — reusing the `find_books_by_title`/`get_books_by_author` DB lookups step 4's own call already made, not a new detection pass. When the match is unambiguous (a single matched title for `author_of`, or any author-matched books for `books_by`) and the question isn't composite, the answer is templated directly (`_format_catalog_answer`) with no LLM call, skipping the retrieval agent, reranking, and the answer agent entirely — the same style of shortcut as the short-work path in step 2, added because the retrieval agent could already answer these via its own `get_book_author`/`get_books_by_author` tools, but only after two full LLM turns the signal-extraction call's own tool calls had already made unnecessary. Anything ambiguous or unresolved falls through to step 6 unaffected.
6. Otherwise, builds a **retrieval agent** (`chat/retrieval_agent.py`) — `AGENT_SYSTEM_PROMPT` over all 20 tools (`services/rag/agent/tools.py`: passage search, summary-based book discovery, knowledge-graph lookup, catalog/author/title/volume metadata tools, per-page retrieval, query rewriting, and dictionary/proverb/name/spelling/Quran lookups) — and runs it via an ADK `Runner` backed by a persistent `DatabaseSessionService` (wired in `services/backend/main.py`), streaming `tool_call`/`tool_result`/`agent_thinking` events.
7. Grades the collected context — by default via an LLM reranker (`rerank_context`, gated by `rag_reranker_enabled`, default `true`) that replaces the relative-score selection with real semantic reranking, falling back to `_grade_context` (`chat/context_grading.py`) if the reranker call fails, times out, or is disabled — then extracts used book IDs with `_extract_used_book_ids`. Skipped for the short-work path (step 2) and the catalog-shortcut path (step 5).
8. Builds a separate, tools-less **answer agent** (`chat/answer_agent.py`) to stream the final answer, using its own citation-instruction prompt (`chat/answer_prompts.py`). Skipped for the short-work path (step 2) and the catalog-shortcut path (step 5), both of which format their answer directly instead.
9. Persists both the user and model messages via `ConversationRepository.save_turn()`, writes a `rag_evaluations` row linked to the conversation — including per-turn LLM token/cost usage (`input_tokens`, `output_tokens`, `cost_usd`, tracked across the signal-extraction, retrieval agent, reranker, and answer agent calls via `CostTracker`/`app/llm/cost_tracker.py` and `app/llm/pricing.py`) — enqueues `rag_eval_job` for async LLM-judge scoring of the turn (gated by `rag_judge_scoring_enabled`, default `true`, which also backfills a `judge_cost_usd` column once scoring completes), and emits a `done` event carrying `conversationId` — on every turn, streaming or not.

The REST endpoints `POST/GET /api/chat/conversations`, `GET /api/chat/conversations/{id}/messages`, and `DELETE /api/chat/conversations/{id}` (all under `require_reader` auth) back the frontend's conversation-history sidebar (list, resume, delete).

> **Prior design note:** this stage used to run `ChatOrchestrator` alongside a legacy `RAGService`/`HandlerRegistry` pipeline (dispatching to a `DeterministicRAGHandler` or `LLMRoutedRAGHandler`), selected per-request by a `use_adk_chat_v2` flag and `conversationId` presence — with the non-streaming endpoint unable to reach `ChatOrchestrator` at all, and no conversation persistence on the legacy path. That pipeline has been deleted; see `docs/main/CHAT_RAG_DESIGN.md` for full current-state detail and `docs/superpowers/plans/2026-08-12-adk-chat-consolidation.md` for the migration.

### D) Home Search / Library Discovery

The home page's search box drives a single tab bar (`SearchTabBar`) covering 11 modes grouped into **7 top-level tabs** (`ask`, `books`, `content`, `history`, `proverbs`, `dictionary`, `quran`) plus an inline **`DictionaryScopeDropdown`** inside the `dictionary` tab covering 5 sub-targets (`dictionary`, `names`, `synonyms`, `spell-check`, `en-ug`, persisted in `localStorage` under `kitabim_last_dictionary_tab`). Only the active tab's hook performs a live, debounced fetch against its own existing lookup endpoint (dictionary/proverb/Quran/etc. — no LLM involved); the rest are cheap no-ops. The `content` tab is the one exception requiring pagination: `GET /api/books/content-search` (backed by `PagesRepository.search_content_pages`, an exact-phrase Postgres full-text match returning `book_title`, `book_title_en`, `book_author`, and `book_author_en`) returns snippet hits paginated for infinite scroll, page size 40 by default (matching, but not read from, the `sys_collection_page_size` system config).

### D2) Multilingual & Multi-Script UI (`ug` RTL / `uly` / `cyr` / `en` LTR) & Cross-Lingual Experience

- **URL routing (`/`, `/uly/`, `/cyr/`, `/en/` subpaths):** Default Uyghur Arabic script (UEY) RTL lives at `/`; ULY (`ug-Latn`, LTR) lives at `/uly/`; Uyghur Cyrillic (`ug-Cyrl`, LTR) lives at `/cyr/`; English (`en`, LTR) lives at `/en/` (same origin, shared cookies, zero Nginx/DNS/SSL/OAuth/Turnstile changes). `apps/frontend/index.html` detects `/^\/(en|uly|cyr)(\/|$)/i` pre-paint and sets the corresponding `lang` and `dir`, while `localePath.ts`, `I18nContext.tsx`, and `AppContext.tsx` keep language, URL prefix, and `popstate` synchronized.
- **Canonical UEY data & script conversion:** PostgreSQL, OCR, embeddings, graph data, and RAG answers stay canonical in UEY for `ug`, `uly`, and `cyr`. `apps/frontend/src/utils/uyghurScript.ts` dispatches display conversion (`uyghurTranslit.ts` for 2008 Wikipedia/BGN-PCGN 2023 ULY; `uyghurCyrillic.ts` for authentic Uyghur Cyrillic), Markdown conversion, reverse search/chat input (`inputToUey`), short page badges, and list separators. `Accept-Language` and `?language=` normalize `uly`/`cyr` to `ug` on the backend. Share endpoints (`/api/share/book/{id}`, `/api/share/page/{id}/{page}`) support `?lang=en|uly|cyr` for localized OpenGraph metadata.
- **Cross-lingual chat & question isolation:** Answer language follows the active UI language (`Accept-Language` / `response_lang`). English UI always answers in English (assistant branded **`Zérekchaq`**; ULY **`Zërekchaq`**; Cyrillic **`Зерәкчақ`**) even if the user quotes Uyghur. `rag_evaluations.language` (migration `136`) isolates homepage featured questions, recent standalone questions, cached answers, and admin question filtering (`All | UG | EN` pills in `AdminQuestions.tsx`).
- **Localized book metadata & summaries:** Migrations `137` and `138` add nullable `book_summaries.summary_en`, `books.title_en`, and `books.author_en`. Frontend components localize titles and authors via `apps/frontend/src/utils/bookLocalization.ts` (`getBookDisplayTitle` / `getBookDisplayAuthor`), falling back cleanly to Uyghur RTL when English metadata is missing.
- **Discover/Gallery & Library parity:** Clicking a book card in either Discover or All Books opens `BookPreviewModal` first (showing `summary_en` in English mode when present). Continue Reading, Reading History, Hero Spotlight, and Bookmarks cover alt text also convert canonical UEY titles/authors when `uly` or `cyr` is active. In the Discover Hero Spotlight carousel, clicking either the short synopsis text or its inline `more...` link opens `BookPreviewModal`.

### E) Per-Book OCR Auto-Healing (`book_auto_correct_job` & `kitabim-ocr heal`)

In addition to periodic `auto_correct_scanner` sweeps over `page_spell_issues`, editors/admins can trigger a high-precision per-book auto-heal pass (`POST /api/books/{book_id}/auto-correct`, enqueueing `book_auto_correct_job`). `UyghurOcrAutoHealer` (`ocr_auto_heal_service.py`) combines active `AutoCorrectRule`s with a conservative 32-letter 1-edit lexicon uniqueness veto and honorific proper-name protection, records line-level audit telemetry in `pipeline_events`, and resets affected pages for re-chunking/re-embedding. For deeper optical dot/character ambiguities on scanned PDFs, the standalone `clients/kitabim-ocr` tool provides `python main.py heal`, aligning physical line crops via Pütük ONNX (`putukcnn48.onnx` + `rfdetr_text_line.onnx`) and resolving real-word visual-family disputes through the Gemini Decisions API (`gemini-decision-2`).

### F) Q&A Text-to-Speech (`tts_router` / `tts_service`)

Authenticated readers can listen to any Global or Reader Q&A answer via `POST /api/tts/answer` (supplying `messageId` or `evalId`). On a content-hash cache hit (`tts_audio_cache` + private storage MP3), the backend serves `audio/mpeg` (`64 kbps`) immediately at zero API cost and zero quota charge. On a cache miss, `TtsLimitService` checks the user's role-based daily uncached synthesis quota (`user_tts_usage` + Redis Lua atomic counter), and `TtsService` streams live `24 kHz` 16-bit signed LE mono `audio/pcm` chunks from `tts_gemini_model` while transcoding to MP3 in the background and persisting token/USD cost metadata for future listeners.

## 7) Gemini Integration Strategy
- **`google-genai` SDK** — used for every direct (non-agentic) AI call: the File API for OCR image uploads, OCR text extraction, book summarization (`summary_gemini_model` + `batch_summary_service`), structured knowledge-graph entity/relation extraction (Pydantic schemas), Gemini Decisions API (`gemini-decision-2`) reranking and judge evaluation, Gemini TTS PCM streaming (`stream_tts_pcm`), embedding generation (`gemini-embedding-2`), and `ChatOrchestrator`'s signal-extraction and query-rewrite calls.
- **Google ADK (`google-adk`)** — used for `ChatOrchestrator`'s two-agent pipeline: a free-form ReAct retrieval `Agent` over the 20-tool registry, and a tool-less answer `Agent` for synthesis, both run through an ADK `Runner`.

## 8) Reliability & Observability
- **Idempotency**: jobs use deterministic keys (e.g. `ocr_{book_id}_{page_number}`, `summary:{book_id}`) so retries and concurrent workers converge on the same result.
- **Per-page locking**: `ocr_job`, `chunking_job`, `embedding_job`, and `spell_check_job` each wrap their claimed page IDs in a `MultiPageLock` (Redis `SET NX`, namespaced per pipeline stage) so the same page can't be double-processed even if a scanner double-claims it.
- **Batch job resilience**: `batch_ocr_poller_scanner`, `batch_embedding_poller_scanner`, and `batch_summary_poller_scanner` enforce wall-clock timeouts (`ocr_batch_timeout_hours`, `embed_batch_timeout_hours`, `summary_batch_timeout_hours`, default 24h) and retry budgets (`ocr_max_retry_count`, `embed_batch_max_retry_count`, `summary_batch_max_retry_count`) so stuck Gemini Batch API jobs fail cleanly rather than blocking indefinitely.
- **Cleanup**: transient Gemini File API uploads are deleted after each OCR call.
- **Circuit breakers**: independent breakers protect Redis and each class of Gemini call (text, OCR, embedding) so an outage in one degrades gracefully instead of cascading.
- **Caching**: Redis caches books, library showcase shelves, category lists, system configs, RAG query/embedding/rewrite/summary-search results, UserCheck domain verdicts, and stats, each with its own TTL.
- **Worker tracking**: the admin dashboard exposes live job state and per-page pipeline progress.
- **Feedback & telemetry**: `rag_evaluations` captures per-request metrics, per-turn LLM token/cost usage (`input_tokens`/`output_tokens`/`cost_usd`, with an async-backfilled `judge_cost_usd`; surfaced in the chat UI when `rag_chat_cost_enabled` is on), and thumbs-up/down feedback for manual review; `ChatOrchestrator` turns additionally get an async LLM-judge score (`rag_eval_job`).

## 9) Scalability
- **Concurrency**: ARQ workers process pages/books in parallel; pages are leased atomically (`worker_id`/`claimed_at`) and external OCR backfill workers coordinate exclusive Redis book leases (`POST /api/books/{id}/lease`).
- **Storage**: GCS (`GCS_DATA_BUCKET` + `GCS_MEDIA_BUCKET`) handles all binary artifacts (source PDFs, OCR backup snapshots, cached TTS MP3s, and public covers).
- **Hybrid vector + lexical search**: PostgreSQL handles both `pgvector` similarity search (HNSW index on `chunks.embedding`, IVFFlat on `book_summaries.embedding`, plus `text_hash` vector carry-over across re-chunking) and `pg_textsearch` morphology-aware Uyghur BM25 ranking (`chunk_bm25`).
- **Graph queries**: Neo4j handles multi-hop Cypher traversals for GraphRAG subgraphs independently of the relational store.

## 10) Security & Post-Quantum Hardening
- **Server-side secret isolation & keyless GCP IAM**: All Gemini API keys stay server-side. Production containers authenticate to Google Cloud Storage via the Compute Engine VM's attached service account (**GCE Metadata Server ADC**) with zero static JSON service-account key files on disk.
- **Multi-client API attestation (`enforce_app_id` / `verify_client`)**: Protects `/api/*` without deploy-coupled static client secrets across native, web, and staff channels:
  1. **iOS App Attest (`DCAppAttestService`)**: Verifies Apple Secure Enclave X.509 certificate chains and monotonic assertions (`auth/app_attest.py`, `/api/attest/ios/*`) to mint short-lived `X-Kitabim-Client-Token` JWTs (`client="ios"`).
  2. **Android Play Integrity**: Decodes and validates Google Play Integrity tokens bound to a single-use challenge (`auth/android_integrity.py`, `POST /api/attest/android/verify`, `ANDROID_PACKAGE_NAME`) via Google ADC (`google-auth[requests]`) to mint `client="android"` `X-Kitabim-Client-Token` JWTs scoped to the configured package name.
  3. **Web Browser Proof**: Enforces `X-Kitabim-Client: web` (triggering CORS preflight), `Origin` / `Sec-Fetch-Site` validation, and optional Cloudflare Turnstile `24h` `HttpOnly` clearance cookies (`/api/attest/web/turnstile`).
  4. **Staff & CLI Workers**: Accepts authenticated `admin`/`editor` Bearer JWTs or named revocable `X-Kitabim-CLI-Key` headers (`CLI_API_KEYS`).
- **Authentication, OAuth/OIDC & Signup Domain Gate**:
  - Symmetric HMAC JWTs (`PyJWT`, default **`HS384`** with zero-downtime multi-algorithm `HS256`/`HS384`/`HS512` rotation via `kid` lookup and >=256-bit secret/hex-entropy enforcement) with RBAC (`admin`, `editor`, `reader`).
  - Web OAuth 2.0 (Google, Facebook, Twitter/X with PKCE; dormant `instagram_provider.py` class) plus native mobile OIDC (`POST /api/auth/{google,apple}/token`) verified against cached Google/Apple JWKS with configurable `OIDC_ALLOWED_ALGORITHMS` (`RS256,ES256`).
  - Pre-signup disposable/invalid email domain gate (`auth/email_domain_guard.py`) backed by `api.usercheck.com` and asymmetric `eTLD+1` Redis caching.
- **Hybrid Post-Quantum Transport & Database TLS**:
  - Edge `nginx:1.28-alpine` (OpenSSL 3.5+) and `python:3.13-slim-trixie` backend/worker images (build-time asserted OpenSSL >= 3.5) negotiate **NIST FIPS 203 ML-KEM (`X25519MLKEM768`)** hybrid post-quantum key exchange over TLS 1.3 (`ssl_ecdh_curve X25519MLKEM768:X25519:secp384r1` and 256-bit AEAD TLS 1.2 ciphers).
  - Cloud SQL for PostgreSQL enforces `sslMode=ENCRYPTED_ONLY`, and `asyncpg` connects over Direct TLS (`DB_SSL_MODE=verify-ca`) verified against `/etc/cloudsql/server-ca.pem`.
  - Production VM SSH is restricted exclusively to **Cloud IAP TCP forwarding** (`35.235.240.0/20`, `--tunnel-through-iap`); direct public internet port `22` is closed.
- **Artifact Integrity & Privacy**:
  - Keyed `HMAC-SHA256` IP hashing (`hash_ip_address` with >=32-char `IP_SALT`) prevents rainbow-table IP reversal in rate-limit and telemetry logs.
  - Pinned **SHA-384** digest checks protect downloaded ONNX OCR weights (`putukcnn48.onnx`, `rfdetr_text_line.onnx`), and **SHA-384 Subresource Integrity (SRI)** protects CDN-loaded `pdf.js` (`3.11.174`) and `@oddbird/popover-polyfill` (`0.7.3`).
- **Private storage & rate limiting**: Private GCS data bucket for source PDFs, OCR backups, and TTS cache (downloads served via 120s symmetric HMAC download tickets under keyless ADC); `slowapi` per-route IP rate limiting across FastAPI endpoints.
