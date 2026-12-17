# Kitabim OCR Preview & Web UI

## Overview
Web application and preview server providing a local browser-based GUI for managing OCR sessions, reviewing recognized pages, redacting or editing text, re-running OCR on low-confidence pages, and pushing completed documents to Kitabim.

## Interface
- `[app_server.py:AppState]`: Dataclass holding global session, client, queue, and backfill manager state for the landing web application.
- `[app_server.py:BackfillManager]`: Controller managing sequential automatic and on-demand production book backfilling (oldest upload first), pause-after-current-book handling, live page state tracking, and on-demand PDF page image rendering.
- `[app_server.py:create_landing_app]`: Constructs the unified FastAPI landing, review, and backfill monitor web application.
- `[app_server.py:serve_app]`: Starts the Uvicorn web server and opens the browser to the application landing page.
- `[app_server.py:list_local_sessions]`: Discovers and enumerates existing OCR session directories and metadata.
- `[app_server.py:get_app_html]`: Returns HTML template populated with localized translation bundles (pinning `@oddbird/popover-polyfill@0.7.3` with SHA-384 Subresource Integrity).
- `[server.py:create_app]`: Constructs FastAPI application for reviewing and correcting a single session.
- `[server.py:serve]`: Starts the single-session review server on localhost.
- `[server.py:RedoRequest]`: Request payload schema for re-processing selected pages.
- `[server.py:UpdatePageRequest]`: Request payload schema for updating page text and TOC flags.
- `[server.py:list_pages_response]`: Serializes page list and review metadata.
- `[server.py:render_page_png]`: Renders PDF page to PNG with `pypdfium2` recovery and placeholder PNG fallback when a page's PDF image stream is corrupted.
- `[server.py:get_page_image_bytes]`: Returns page image PNG bytes from cache or on-demand rendering.
- `[server.py:update_page_response]`: Applies user edits to a page and persists changes.
- `[server.py:redo_pages_response]`: Executes async re-OCR on requested page numbers.
- `[server.py:push_response]`: Triggers API upload of the current session to Kitabim.

## Invariants
- `[app_server.py:create_landing_app]`: Background OCR tasks run sequentially through `[../engine/queue.py:BookQueueManager]` and coordinate GPU access via `[../backfill.py:acquire_surya_gpu_lock]` (`$KITABIM_WORK_DIR/.surya_gpu.lock`) to avoid overloading hardware.
- `[server.py:create_app]`: All page updates and redo operations lock against `[../engine/workdir.py:OcrWorkDir.save_lock]`.

## Side Effects
- `[app_server.py:serve_app]`, `[server.py:serve]`: Binds TCP socket on `127.0.0.1:8765` and launches default web browser.
- `[server.py:render_page_png]`: Writes rendered PNG files under `pages/` in the book work directory.
- `[server.py:update_page_response]`: Overwrites `book.json` and `pages.json` metadata on disk.
- `[server.py:push_response]`: Transmits HTTP requests pushing book data to remote Kitabim API.

## Verification
- Run: `pytest clients/kitabim-ocr/tests`
