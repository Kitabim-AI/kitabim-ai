# Kitabim.ai Project Information

## Project Conventions

### Documentation
- **Location:** All documentation files MUST be created in the `/docs` folder
- **Format:** Markdown (.md)
- **Index:** See `/docs/README.md` for complete documentation index
- **Types:**
  - Architecture docs (e.g., `SYSTEM_DESIGN.md`, `WORKER_DESIGN.md`)
  - Operations guides (e.g., `VM_MONITORING.md`)
  - Optimization guides (e.g., `PIPELINE_OPTIMIZATIONS.md`)
  - Feature docs (e.g., `book-summary-rag.md`)
  - Migration guides (e.g., `MIGRATION_015_*.md`)
  - API specs (e.g., `openapi.json`)
- **Standards:**
  - Include "Last Updated" date
  - Add status indicator (✅ Current, ⚠️ Outdated, 🚧 Draft)
  - Use Table of Contents for docs >500 lines
  - Include examples for technical guides
- **Test Files:** Place in `/tests/fixtures/` NOT in `/docs/`

### Code Organization
- **Backend Core:** `/packages/backend-core/` - Shared Python code (37 ORM models, 24 repositories, services, ADK RAG, Direct TLS `session.py`)
- **Services:**
  - `/services/backend/` - FastAPI REST API (25 routers, auth, iOS App Attest & Turnstile verification)
  - `/services/worker/` - ARQ background workers (17 scanners, 11 jobs)
- **Frontend:** `/apps/frontend/` - React 19 / Vite SPA (`nginx:1.28-alpine`)
- **Standalone OCR Client:** `/clients/kitabim-ocr/` - Non-containerized local/Colab GPU tool (Surya 2.5 Uyghur v2 + Pütük ONNX + `gemini-decision-2`)
- **Migrations:** `/packages/backend-core/migrations/` - Numbered SQL migration scripts (`001`–`135+`)

### Database & Security Posture
- **Primary:** PostgreSQL 17 + `pgvector(3072)` + `pg_textsearch` BM25 (local: standalone host `localhost:5432`; production: Cloud SQL `kitabim-ai-prod-db` on `10.158.0.5` with `ENCRYPTED_ONLY` and `DB_SSL_MODE=verify-ca`)
- **Graph:** Neo4j 5.26 + Graph Data Science (Entity & relationship GraphRAG)
- **Cache/Queue:** Redis 7 (ARQ queues, L0–L2 cache, `MultiPageLock`, book leases, rate limits)
- **Post-Quantum & Cloud Security:** OpenSSL 3.5+ containers (`python:3.13-slim-trixie`, `nginx:1.28-alpine`) with `X25519MLKEM768` hybrid TLS 1.3, 512-bit `HS384` HMAC JWTs, keyless GCE Metadata Server GCS auth (`ai-kitabim-prod-sa`), IAP-only SSH (`--tunnel-through-iap`), keyed `HMAC-SHA256` IP hashing, and SHA-384 / SRI artifact verification
- **Always verify schema before writing migrations:**
  ```bash
  psql -d kitabim-ai -c "\d table_name"
  ```

### Performance & Safety
- **Zero-risk changes:** Configuration-only optimizations (env vars, batch sizes)
- **High-risk changes:** Schema changes, concurrent job increases, multiple workers
- **Always prioritize:** Data integrity > Speed

### Environment Files
- **Local:** `.env` (root level)
- **Production:** `deploy/gcp/.env`
- **Never commit:** Keep `.env` files in `.gitignore`

## Pipeline Optimizations (applied 2026-03-14)

### Safe Pipeline Speed Improvements (~2x speedup)

1. **MAX_PARALLEL_PAGES:** raised to 6 (env var, `.env.template`)
2. **EMBED_BATCH_SIZE:** raised to 50 (env var, `.env.template`)
3. **scanner_book_limit:** raised to 20 (migration 021)

**Impact:** 300-page book processing: ~30min → ~15min

## Architecture Notes

### Worker Pipeline Stages
1. **GCS Discovery** → Finds new PDFs in GCS bucket (`uploads/`)
2. **OCR** → Gemini Vision (interactive or Batch API) or pushed from `clients/kitabim-ocr`
3. **Spell Check** → Uyghur dictionary + morphological analyzer validation (runs in parallel after OCR)
4. **Structure** → Printed page-number alignment and two-tier `BookSection` (`chapter → work`) extraction
5. **Chunking** → Section-scoped semantic chunking + Uyghur BM25 lemmatized sidecar
6. **Embedding** → Generates `3072`-dim vectors via Gemini Embedding v2 (interactive or Batch API)
7. **Summary & Graph** → Book summaries (`summary_job` / Batch API) and manual Neo4j GraphRAG extraction + scheduled `graph_resolution_job`

### Safety Mechanisms
- **Database:** `SELECT FOR UPDATE SKIP LOCKED` prevents race conditions
- **Jobs:** ARQ queue with Redis backing
- **Retries:** Configurable retry counts with exponential backoff
- **Circuit Breaker:** LLM failures trigger graceful degradation

## API Optimization Patterns

### Caching Strategy
- **Books List:** 30min (guests), 10min (authenticated), skip (admins)
- **Individual Books:** Until status changes to 'ready'
- **RAG Search:** Per query hash
- **Categories:** Long TTL (infrequent changes)

### Query Optimization
- **includeStats param:** Only load pipeline stats when needed (admin view)
- **Indexes:** Composite indexes on (title, author, upload_date)
- **Batch operations:** Use `get_batch_stats()` instead of N+1 queries

---

*Last Updated: 2026-12-17 (✅ Current)*
