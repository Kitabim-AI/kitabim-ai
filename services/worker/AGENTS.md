# AGENTS.md — Worker

## Service Purpose
ARQ async worker that processes all background jobs via Redis. Runs the full document processing pipeline (GCS discovery → OCR → Spell-Check → Structure → Chunking → Embedding → Summary) plus auto-correction, Neo4j knowledge graph extraction/entity resolution, and RAG quality evaluation jobs.

## Code Location
- **Worker-specific code lives here** (`services/worker/`): `worker.py`, `jobs/`, `scanners/`
- **Shared business logic** lives in `packages/backend-core/app/` (DB, services, utils, queue)
- Both are on `PYTHONPATH` in the Docker image

## Structure
```
services/worker/
  worker.py                              ← ARQ WorkerSettings entry point
  manual_scan.py                         ← Utility for manually triggering spell-check scan
  jobs/
    auto_correct_job.py                  ← Page-batch auto-correction application job
    book_auto_correct_job.py             ← Per-book OCR optical & rule auto-heal job
    chunking_job.py                      ← Section-aware text chunking & BM25 sidecar job
    embedding_job.py                     ← Vector embedding generation job
    graph_resolution_job.py              ← Neo4j entity deduplication & resolution job
    knowledge_graph_job.py               ← Book Neo4j knowledge graph extraction job
    ocr_job.py                           ← Gemini multimodal OCR execution for page batches
    rag_eval_job.py                      ← Asynchronous RAG answer judge evaluation job
    spell_check_job.py                   ← Uyghur lexicon & morphology spell-check job
    structure_job.py                     ← Printed-page alignment & two-tier section extraction job
    summary_job.py                       ← Book analytical summary generation & embedding job
  scanners/
    auto_correct_scanner.py              ← Claims pages needing auto-correct, enqueues auto_correct_job
    batch_embedding_poller_scanner.py    ← Polls Gemini Batch API embedding jobs
    batch_ocr_poller_scanner.py          ← Polls Gemini Batch API OCR jobs
    batch_summary_poller_scanner.py      ← Polls Gemini Batch API book summary jobs
    chunking_scanner.py                  ← Claims books/pages needing chunking, enqueues chunking_job
    embedding_scanner.py                 ← Claims chunks needing embeddings (Batch or online job)
    event_dispatcher.py                  ← Dispatches PipelineEvent triggers across stages
    gcs_discovery_scanner.py             ← Discovers new PDF uploads in Google Cloud Storage
    graph_resolution_scanner.py          ← Claims queued entities for graph_resolution_job
    graph_scanner.py                     ← Claims ready books for knowledge_graph_job (manual/on-demand)
    maintenance_scanner.py               ← Prunes processed PipelineEvent history
    ocr_scanner.py                       ← Claims idle OCR pages (Batch or ocr_job)
    pipeline_driver.py                   ← Main state machine advancing book milestones & retries
    spell_check_scanner.py               ← Claims OCR'd pages needing spell_check_job
    stale_watchdog_scanner.py            ← Detects dead worker heartbeats & resets stale claims
    structure_scanner.py                 ← Claims OCR/spell-checked books for structure_job
    summary_scanner.py                   ← Claims ready books needing summaries (Batch or summary_job)
  tests/
    jobs/                          ← Unit tests for each job
    scanners/                      ← Unit tests for each scanner
```

## Run (Dev)
```bash
PYTHONPATH=packages/backend-core:services/worker arq worker.WorkerSettings
```

## Dependencies
- Redis (required — job queue)
- PostgreSQL (required — job state and results)
- Google Cloud Storage (production `STORAGE_BACKEND=gcs`; local dev uses `./data/` with `STORAGE_BACKEND=local`)
- Shared `./data/` directory for intermediate files

## Notes
- Queue is required; there is no local fallback mode.
- Worker-specific code belongs in `services/worker/`. Shared/reusable code belongs in `packages/backend-core/app/`.
- Local dev uses Docker Compose (`./deploy/local/rebuild-and-restart.sh worker`).

## Standard Rules
- **GLOBAL RULES**: Refer to the root `AGENTS.md` for standardized project rules.
- **SCRIPTS**: All operational/debug scripts MUST go in the root `scripts/` folder.
- **DOCS**: All new documentation MUST go in `docs/<branch-name>/` (e.g. `docs/main/`). Run `git branch --show-current` for the branch name.
