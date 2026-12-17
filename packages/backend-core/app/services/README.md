# Backend Services (`app/services`)

## Overview
Houses core business logic and domain processing pipelines for Kitabim AI, including document ingestion (PDF/DOCX), OCR text extraction, chunking, embeddings, spell checking, auto-correction, entity resolution, storage providers, rate limiting, and user management.

## Interface
- `[ocr_service.py:ocr_page_with_gemini]` — Performs single-page OCR text recognition via Gemini multimodal models.
- `[batch_ocr_service.py:submit_batch_ocr_job]` / `[batch_ocr_service.py:poll_and_process_batch_ocr_jobs]` — Manages batch OCR jobs.
- `[pdf_service.py:read_pdf_page_count]` / `[pdf_service.py:extract_pdf_cover]` / `[pdf_service.py:create_page_stubs]` — Extracts PDF page counts, rendered covers, and initializes page records.
- `[docx_service.py:extract_docx_pages]` / `[docx_service.py:extract_docx_cover]` — Ingests DOCX files, extracting text, headings, footnotes, and covers.
- `[book_structure_service.py:BookStructureService]` — Deterministic printed-page alignment (`solve_content_page_numbers`) and two-tier section extraction (`extract_book_sections`).
- `[chunking_service.py:ChunkingService]` — Splits book sections into overlapping semantic chunks (`chunk_book_sections`) with page-local footnotes, cross-page prose stitching, and `text_hash` computation.
- `[batch_embedding_service.py:submit_batch_embedding_job]` / `[batch_embedding_service.py:poll_and_process_batch_embedding_jobs]` — Book-scoped and page-scoped Gemini Batch embedding pipeline.
- `[batch_summary_service.py:submit_batch_summary_job]` / `[batch_summary_service.py:poll_and_process_batch_summary_jobs]` — Multi-book and single-book Gemini Batch API summary generation, cleaning, and vector embedding ingestion.
- `[spell_check_service.py:run_spell_check_for_page]` — Uyghur spell checker identifying unknown words and calculating OCR correction confidences, backed by exact dictionary lookup plus dynamic Uyghur morphological validation and variant fallback.
- `[uyghur_morphology.py:analyze_uyghur_word]` / `[uyghur_morphology.py:is_word_verified_by_lexicon]` / `[uyghur_morphology.py:extract_verified_lemmas]` — Strip-and-reinflect Uyghur morphological analyzer and lemmatizer covering nominal, verbal (converbs, finite/evidential tenses, participles, verbal nouns, velar devoicing), copula, and closed-class pronoun paradigms under Modern Uyghur *Imla* rules.
- `[uyghur_bm25.py:UyghurBM25Lemmatizer]` / `[uyghur_bm25.py:get_uyghur_bm25_lemmatizer]` / `[uyghur_bm25.py:lemmatize_bm25_query_async]` — Morphology-aware Uyghur BM25 document and query lemmatizer for PostgreSQL `pg_textsearch` (`chunks.bm25_text`), supporting dual personal-name/verb indexing, OOV outer-case peeling, and zero-RAM B-tree query probing.
- `[ocr_auto_heal_service.py:UyghurOcrAutoHealer]` / `[ocr_auto_heal_service.py:auto_heal_book_pages]` — High-precision per-book Uyghur OCR auto-healer combining active `AutoCorrectRule`s, 32-letter 1-edit uniqueness veto, honorific proper-name protection, and `PipelineEvent` line-level audit logging.
- `[auto_correct_service.py:apply_auto_corrections_to_page]` — Applies deterministic auto-correction rules to page text.
- `[entity_resolution_service.py:resolve_entity]` / `[entity_resolution_service.py:execute_merge]` — Entity deduplication, vector similarity matching, and alias management.
- `[storage_service.py:StorageProvider]` / `[storage_service.py:storage]` — Unified file storage provider abstraction (`FileSystemStorageProvider`, `GCSStorageProvider`).
- `[cache_service.py:CacheService]` / `[cache_service.py:cache_service]` — Redis caching service providing get, set, delete, and pattern invalidation.
- `[chat_limit_service.py:ChatLimitService]` — Enforces daily query limits per user or IP address using Redis Lua atomic counters.
- `[tts_service.py:tts_service]` — Gemini Text-to-Speech synthesis and streaming PCM/cached 64 kbps MP3 pipeline strictly scoped to Global and Reader Q&A answers.
- `[tts_limit_service.py:TtsLimitService]` / `[tts_limit_service.py:tts_limit_service]` — Enforces role-based daily quotas on uncached Gemini TTS syntheses (cached MP3 playback is free and unlimited).
- `[library_showcase_service.py:build_library_showcase]` / `[library_showcase_service.py:clean_book_summary]` — Builds curated shelves for the Library Discover view and normalizes/validates structured book summaries (`is_latest_book_summary_format`).
- `[token_service.py:store_refresh_token]` / `[token_service.py:validate_refresh_token]` — Refresh token hashing, validation, and revocation.
- `[user_service.py:get_user_by_id]` / `[user_service.py:create_user]` / `[user_service.py:update_user_role]` — User account management and role administration.
- `[book_milestone_service.py:BookMilestoneService]` — Manages lifecycle milestone transitions for books across pipeline stages.
- [Chat Orchestration Subsystem](./chat/README.md) — Conversational agent, context grading, and query routing.
- [RAG Subsystem](./rag/README.md) — Retrieval-augmented generation, embeddings, reranking, and evaluation.

## Invariants
- `[token_service.py:hash_token]` — Refresh tokens are stored strictly as SHA-256 hashes and never in plaintext.
- `[chunking_service.py:ChunkingService]` — Respects heading hierarchy and avoids splitting mid-sentence across chunk boundaries.
- `[spell_check_service.py:run_spell_check_for_page]` — Skips standalone numerals, punctuation, and known entity names during spell checking.
- `[storage_service.py:get_storage_provider]` — Instantiates `GCSStorageProvider` when `STORAGE_BACKEND=gcs` (requiring `GCS_DATA_BUCKET` and `GCS_MEDIA_BUCKET`), otherwise falls back to `FileSystemStorageProvider`; under keyless GCE Metadata Server credentials without a local private key, `generate_signed_url` returns `None` so download routes fall back to short-lived symmetric HMAC download tickets.

## Side Effects
- Reads and writes uploaded files and rendered page images to local disk (`./data/`) or Google Cloud Storage.
- Executes batch jobs and model inferences against Google Gemini API.
- Mutates records in PostgreSQL database tables across multiple domains.
- Modifies Redis cache entries, rate limit counters, and distributed lock keys.

## Verification
- Run: `pytest packages/backend-core/tests`
