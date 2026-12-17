# Kitabim OCR Engine

## Overview
Core OCR processing, layout analysis, dictionary validation, queue scheduling, and local workspace persistence for the standalone Kitabim OCR desktop client. It coordinates Surya OCR model inference, image preprocessing (bleed-through suppression, dot enhancement), Uyghur text cleanup, line-end dehyphenation, and sequential background queue management.

## Interface
- `[config.py:get_configured_engine]`: Resolves configured OCR engine from `KITABIM_OCR_ENGINE` or `OCR_ENGINE` (default `'surya'`).
- `[config.py:get_configured_concurrency]`: Reads concurrency from `KITABIM_OCR_CONCURRENCY` or `OCR_CONCURRENCY` (default 4).
- `[config.py:resolve_concurrency]`: Resolves concurrency clamped to `[config.py:MAX_SURYA_CONCURRENCY]` (4).
- `[config.py:get_configured_page_timeout]`: Reads per-page timeout from `KITABIM_OCR_PAGE_TIMEOUT` (default 120.0s).
- `[config.py:get_configured_max_retries]`: Reads retry limit from `KITABIM_OCR_MAX_RETRIES` (default 2).
- `[config.py:apply_surya_token_limits]`: Applies `SURYA_MAX_TOKENS_FULL_PAGE` environment limit (default 2500).
- `[config.py:is_bleed_through_suppression_enabled]`: Reads `KITABIM_OCR_BLEED_THROUGH_SUPPRESSION` toggle.
- `[config.py:get_configured_zoom_factor]`: Reads `KITABIM_OCR_ZOOM_FACTOR` (clamped [1.5, 5.0], default 3.0).
- `[config.py:is_dot_enhancement_enabled]`: Reads `KITABIM_OCR_DOT_ENHANCEMENT` toggle.
- `[config.py:is_putuk_fusion_enabled]`: Reads `KITABIM_OCR_PUTUK_FUSION` toggle (default `True` for real Surya sessions).
- `[config.py:is_putuk_paragraph_recovery_enabled]`: Reads `KITABIM_OCR_PUTUK_PARAGRAPH_RECOVERY` toggle (default `True`).
- `[config.py:is_putuk_llm_tiebreak_enabled]`: Reads `KITABIM_OCR_PUTUK_LLM_TIEBREAK` toggle for Tier-3 Gemini real-word dot tie-breaking.
- `[config.py:get_putuk_tiebreak_model]`: Reads `KITABIM_OCR_PUTUK_TIEBREAK_MODEL` (default `'gemini-decision-2'`).
- `[putuk_onnx.py:_verify_file_sha384]` / `[putuk_onnx.py:ensure_putuk_model]` / `[putuk_onnx.py:ensure_rfdetr_model]`: Downloads `putukcnn48.onnx` and `rfdetr_text_line.onnx` over HTTPS and enforces quantum-resistant SHA-384 digest verification on both cached and freshly downloaded ONNX weights before loading them into ONNX Runtime.
- `[putuk_onnx.py:_verify_file_sha384]` / `[putuk_onnx.py:ensure_putuk_model]`: Downloads `putukcnn48.onnx` and `rfdetr_text_line.onnx` from HuggingFace Hub and enforces quantum-resistant SHA-384 digest verification on both cached and freshly downloaded ONNX weights before session initialization.
- `[putuk_onnx.py:_verify_file_sha384]` / `[putuk_onnx.py:ensure_putuk_model]`: Downloads ONNX weights (`putukcnn48.onnx`, `rfdetr_text_line.onnx`) when missing and enforces pinned quantum-resistant SHA-384 digest verification before model session initialization.
- `[putuk_onnx.py:_resolve_onnx_providers]`: Defaults (`auto` / `cpu`) to multi-threaded `CPUExecutionProvider` so lightweight Pütük/RF-DETR ONNX runs concurrently alongside `llama-server` without CUDA stream dynamic-shape thread races or GPU VRAM contention; supports explicit `KITABIM_PUTUK_ONNX_PROVIDER=cuda` with mutex-serialized inference and automatic `CPUExecutionProvider` fallback.
- `[putuk_onnx.py:PutukLineRecognizer]`: Native ONNX Runtime line recognizer for `putukcnn48.onnx` (`130`-class CTC + RTL `visualToLogical` BiDi decoding + per-character softmax confidences).
- `[putuk_onnx.py:RfDetrLineDetector]`: Native ONNX Runtime text-line detector (`rfdetr_text_line.onnx`, `432x432`).
- `[putuk_onnx.py:assign_lines_to_regions]`: Assigns physical line boxes to ordered Surya `valid_blocks` regions, eliminating 2-page spread column interleaving and placing footnotes last.
- `[putuk_onnx.py:detect_paragraph_start_lines]` / `[putuk_onnx.py:recover_rtl_paragraphs]`: Detects skew-tolerant RTL right-margin paragraph indentations on physical line bboxes and projects paragraph breaks (`\n\n`) onto merged prose/dialogue blocks while preserving headings, pipe-tables, poems, colophons, and footnotes.
- `[putuk_onnx.py:OpticalWitnessAligner]`: Optical word aligner, RTL paragraph splitter, and contextual arbitrator that heals OOV OCR errors and collects disputed visual-family real-word pairs without touching headings, stanzas, or pipe-tables.
- `[putuk_onnx.py:GeminiSlotTieBreaker]`: Batched constrained Gemini Decisions API (`v1beta` `client.decisions.create`, `gemini-decision-2`, zero output tokens, `0.60` confidence floor) tie-breaker for disputed Uyghur OCR words, with `client.interactions.create` fallback for explicit generative model overrides.
- `[uyghur_morphology.py:analyze_uyghur_word]` / `[uyghur_morphology.py:extract_verified_lemmas]`: Pure-stdlib recursive Uyghur agglutinative nominal/verbal suffix analyzer and lemmatizer used by `StandaloneUyghurLexiconValidator`.
- `[dictionary.py:fetch_and_cache_words]`: Downloads dictionary bundle from Kitabim API and writes cache file.
- `[dictionary.py:load_cached_words]`: Loads cached words set from disk.
- `[dictionary.py:get_valid_words]`: Retrieves valid words set via in-memory cache, disk cache, or remote API.
- `[line_ends.py:get_line_detector]`: Thread-safe getter for process-wide Surya text-line detector.
- `[line_ends.py:read_line_end_words]`: Detects normalized words ending with line-break hyphens on page margins.
- `[line_ends.py:read_bottom_line_end_word]`: Crops only the bottom body line to verify a trailing hyphenated stem.
- `[line_ends.py:join_cross_page_hyphenated_words]`: Joins words split by line-break hyphens across contiguous body pages `(p, p + 1)`.
- `[line_ends.py:apply_cross_page_dehyphenation]`: Applies cross-page dehyphenation across contiguous freshly Surya-OCR'd body pages.
- `[queue.py:BookQueueManager]`: Sequential background queue manager coordinating single-book OCR execution.
  - `[queue.py:BookQueueManager.enqueue]`: Enqueues session ID and transitions metadata status.
  - `[queue.py:BookQueueManager.cancel]`: Cancels pending queued session before execution.
  - `[queue.py:BookQueueManager.reset_interrupted_sessions]`: Resets lingering active sessions to idle or completed.
  - `[queue.py:BookQueueManager.recover_queue]`: Recovers and re-enqueues unfinished sessions on startup.
  - `[queue.py:BookQueueManager.wait_all]`: Waits for all active and queued sessions to complete.
- `[recognize.py:LowConfidenceOcrError]`: Exception raised on empty or low-confidence OCR output for non-blank pages.
- `[recognize.py:PageOcrResult]`: Dataclass returned by `ocr_page_with_meta` carrying `text`, `detected_page_number`, and `ended_with_hyphen`.
- `[recognize.py:get_recognition_predictor]`: Instantiates or returns Surya recognition predictor.
- `[recognize.py:ocr_page]`: Async page OCR executor orchestrating zoom, preprocessing, inference, Table-of-Contents line-aware recovery and pipe-table formatting, and retry loops.
- `[recognize.py:ocr_page_with_meta]`: Async page OCR executor returning `PageOcrResult` with bleed-through-safe sidecar `detected_page_number` and `ended_with_hyphen`.
- `[recognize.py:prepare_page_wave_async]`: Pre-renders and filters waves of PDF pages on background threads with per-page MuPDF error isolation and non-blank `pypdfium2` recovery.
- `[recognize.py:ocr_prepared_wave_with_meta]`: Executes synchronized full-page VLM batch inference on prepared page waves, isolating per-page render or inference failures without aborting the book.
- `[recognize.py:is_page_blank]`: Checks rendered Pixmap variance against blank page threshold.
- `[recognize.py:suppress_bleed_through]`: Cleans background show-through ink from scanned pages.
- `[recognize.py:enhance_dots_and_contrast]`: Enhances diacritics and dots for Uyghur Arabic script.
- `[recognize.py:get_adaptive_page_zoom]`: Computes rendering zoom factor based on input page dimensions.
- `[text_cleanup.py:clean_uyghur_text]`: Sanitizes OCR output, strips isolated page numbers, and normalizes typography.
- `[text_cleanup.py:strip_page_numbers_with_capture]`: Strips isolated header/footer page numbers and captures the printed page number sidecar.
- `[text_cleanup.py:extract_standalone_page_number]`: Extracts pure-digit printed page candidates (`1 <= n <= 5000`) from header/footer lines.
- `[text_cleanup.py:normalize_uyghur_chars]`: Normalizes unicode codepoints for Uyghur Arabic characters.
- `[text_cleanup.py:is_toc_page]`: Evaluates if page text represents a Table of Contents.
- `[text_cleanup.py:clean_toc_pipe_row_leaders]`: Strips printed dot/underscore leaders from the title cell of `| Title | Page |` ToC pipe rows while preserving pipe counts and page-number cells.
- `[text_cleanup.py:is_block_repetition_loop]`: Identifies degenerate looping hallucinations while preserving punctuated literary vocalizations and table rows.
- `[text_cleanup.py:is_hallucinated_arabic_block]`: Identifies unvocalized non-Uyghur Arabic bleed-through hallucinations while preserving Turkic consonants and vocalized quotations.
- `[text_cleanup.py:is_hallucinated_ghost_text]`: Identifies pseudo-Uyghur bleed-through hallucinations with garbled internal syllable loops or extreme content-word duplication.
- `[text_cleanup.py:is_degenerate_ocr_output]`: Enforces upper bounds on character counts and catches per-block or consecutive-line runaway loops without rejecting structured quiz/form pages.
- `[workdir.py:PageState]`: Dataclass modeling individual page OCR results, sidecar `detected_page_number`, `skipped`, and review state.
- `[workdir.py:OcrWorkDir]`: Local filesystem manager for session state, `book.json`, `pages.json`, and rendered PNGs (including `[workdir.py:OcrWorkDir.clear_images]` to purge cached `pages/*` images after cloud push).

## Invariants
- `[queue.py:BookQueueManager]`: Exactly one book session undergoes OCR processing at any given time; FIFO ordering serialized with `asyncio.Lock` and `threading.RLock`.
- `[config.py:resolve_concurrency]`: Surya OCR parallelism is strictly clamped between 1 and `[config.py:MAX_SURYA_CONCURRENCY]` (4).
- `[workdir.py:OcrWorkDir._write_atomic]`: Session metadata writes are serialized through atomic temporary file swaps `.{filename}.tmp.<pid>.<tid>`.
- `[line_ends.py:get_line_detector]`: Single detector instance loaded under process-wide `[line_ends.py:_detector_lock]`.

## Side Effects
- `[dictionary.py:fetch_and_cache_words]`: Issues network HTTP GET requests to `${KITABIM_BASE_URL}/dictionary/words-bundle` and writes disk cache to `~/.cache/kitabim-ocr/words_dict.txt`.
- `[workdir.py:OcrWorkDir.save]`: Writes session JSON files (`book.json`, `pages.json`) and stores page image PNGs under `pages/` on local disk.
- `[queue.py:BookQueueManager._process_loop]`: Mutates local session statuses (`processing`, `completed`, `failed`) on the filesystem.

## Verification
- Run: `pytest clients/kitabim-ocr/tests`
