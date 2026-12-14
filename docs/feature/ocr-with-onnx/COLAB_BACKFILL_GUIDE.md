# Parallel GPU OCR Backfill on Google Colab

This guide explains how to run the **Kitabim OCR Backfill** (`surya-2.5-v2+putuk-2.1`: custom Uyghur Surya 2.5 v2 GGUF + Pütük ONNX + `gemini-3.5-flash` Tier-3 tie-breaker) on **Google Colab** in parallel alongside your local Mac daemon.

---

## 1. Architecture & Parallel Safety

- **Zero Book Collisions:** Every worker (your Mac and 1+ Colab GPU notebooks) acquires an exclusive server-side Redis book lease (`POST /books/{book_id}/lease`) before starting a book and renews it automatically while pages are processed.
- **Server Backlog Pacing:** Both Mac and Colab honor `--max-server-backlog 8` (`pendingIndexBooks` from `GET /books/backfill-candidates`), pausing automatically if the production ARQ indexing queue ever reaches 8 books.
- **Google Drive Checkpointing & 24h Resume:** Each Colab worker writes its per-page checkpoints and audit log to `/content/drive/MyDrive/kitabim-colab-bundle/work/worker-<SLOT>`. When a 24-hour Colab runtime resets, clicking **Reconnect -> Run All** resumes the in-progress book from its exact checkpointed page.
- **CUDA Acceleration:**
  - Surya 2.5 runs via Linux CUDA `llama-server` (`8` parallel slots, cached in `/content/drive/MyDrive/kitabim-colab-bundle/cache/`) + PyTorch CUDA layout/detection server.
  - RF-DETR (`rfdetr_text_line.onnx`) and Pütük (`putukcnn48.onnx`) run on multi-threaded `CPUExecutionProvider` concurrently alongside GPU `llama-server` (preventing multi-threaded CUDA stream dynamic-shape collisions and GPU VRAM contention; `KITABIM_PUTUK_ONNX_PROVIDER=cuda` is also supported with mutex-serialized inference and automatic CPU fallback).

---

## 2. Quick Start (Already Uploaded to Google Drive)

Everything is pre-staged in **`My Drive/kitabim-colab-bundle/`**:

```text
My Drive/kitabim-colab-bundle/
├── Kitabim_GPU_Backfill_v2.ipynb       # Worker 1 Colab notebook (WORKER_SLOT = 1, L4 GPU)
├── Kitabim_GPU_Backfill_Worker2.ipynb  # Worker 2 Colab notebook (WORKER_SLOT = 2, T4 GPU)
├── kitabim-ocr-src.tar.gz              # Current clients/kitabim-ocr source archive
├── .env.colab                          # Colab runtime configuration
├── colab-token.json                    # Kitabim API access + refresh token
├── models/
│   ├── surya-2.5-uyghur-v2.gguf        # Fine-tuned Uyghur Surya 2.5 v2 weights (1.13 GB)
│   ├── surya-2.5-uyghur-v2-mmproj.gguf # Vision projector weights (195.5 MB)
│   ├── putukcnn48.onnx                 # Pütük line recognizer (25.7 MB)
│   └── rfdetr_text_line.onnx           # RF-DETR line detector (59.4 MB)
└── work/
    └── skipped_books.json              # Known unreadable/non-Uyghur PDF skip list
```

### Steps to Run in Colab
1. Open **`Kitabim_GPU_Backfill.ipynb`** in Google Colab.
2. Confirm the runtime is set to **L4 GPU** (**Runtime -> Change runtime type -> L4 GPU** — recommended for best books-per-Compute-Unit efficiency on Google AI Ultra's `2,000` monthly CUs; **T4 GPU** also works).
3. Click **Runtime -> Run all** (`Cmd+F9` / `Ctrl+F9`) and approve the Google Drive mount prompt.
4. Once Cell 4 begins streaming backfill progress, you can close the browser tab — Google AI Ultra's **Background Execution** keeps the VM running for up to 24 hours.
5. *(Optional — 2+ Parallel Colab Tabs)*: To run a second Colab L4 worker simultaneously, open another Colab session, set `WORKER_SLOT = 2` in Cell 1, and click **Run all**.

---

## 3. Refreshing Code or Auth Token Later

- **Refresh the 7-day `colab-token.json` (or repackage updated `clients/kitabim-ocr` code):**
  ```bash
  clients/kitabim-ocr/.venv/bin/python scripts/prepare_colab_backfill_bundle.py --skip-models --refresh-token
  ```
  Then replace `colab-token.json` (and `kitabim-ocr-src.tar.gz` if code changed) inside `My Drive/kitabim-colab-bundle/`.
