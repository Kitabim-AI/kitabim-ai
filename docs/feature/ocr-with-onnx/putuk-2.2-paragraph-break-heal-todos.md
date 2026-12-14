# Pütük v2.2 Paragraph-Break Bulk Heal (TODOs)

**Branch:** `feature/ocr-with-onnx`  
**Date:** 2026-12-02  
**Status:** Planned / Deferred Execution  
**Estimated Runtime:** ~2.5–3 hours (in parallel with running Auto-Backfill)

---

## 1. Context & Why Version Bump Works Safely

- All **275 books** completed before `08:24` on `2026-12-02` currently carry `ocrVersion = "surya-2.5-v2+putuk-2.1"`, which matches `PUTUK_HEALED_OCR_VERSION` in [`heal.py`](file:///Users/Omarjan/Projects/kitabim-ai/clients/kitabim-ocr/heal.py#L74) — causing `python main.py heal` to skip them (`cur_ver == target_ocr_version`).
- Bumping both inline fusion and healer stamps to **`surya-2.5-v2+putuk-2.2`**:
  - **Does NOT trigger Auto-Backfill re-OCR**: Both CLI backfill ([`backfill.py`](file:///Users/Omarjan/Projects/kitabim-ai/clients/kitabim-ocr/backfill.py#L124)) and GUI Auto-Backfill ([`app_server.py`](file:///Users/Omarjan/Projects/kitabim-ai/clients/kitabim-ocr/preview/app_server.py#L4778-L4781)) skip any book whose `ocrVersion` starts with `"surya-2.5-v2"`.
  - **Targets only `surya-2.5*` books below `2.2` in `heal`**: [`run_heal`](file:///Users/Omarjan/Projects/kitabim-ai/clients/kitabim-ocr/heal.py#L728-L733) filters for `cur_ver.startswith("surya-2.5")` and `cur_ver != "surya-2.5-v2+putuk-2.2"`, picking up the `surya-2.5-v2+putuk-2.1` books and stamping each `surya-2.5-v2+putuk-2.2` upon completion.
  - **Zero contention with Auto-Backfill**: Running `heal --no-llm-tiebreak --workers 2` uses 2 CPU threads, zero GPU (does not acquire `.surya_gpu.lock`), and zero Gemini calls.

---

## 2. Action Checklist

### Step 1: Bump OCR Version String to `surya-2.5-v2+putuk-2.2`
- [ ] Update `PUTUK_FUSION_OCR_VERSION` in [`clients/kitabim-ocr/engine/recognize.py`](file:///Users/Omarjan/Projects/kitabim-ai/clients/kitabim-ocr/engine/recognize.py#L67):
  ```python
  PUTUK_FUSION_OCR_VERSION = f"{OCR_ENGINE_VERSION}+putuk-2.2"
  ```
- [ ] Update `PUTUK_HEALED_OCR_VERSION` (and module docstring) in [`clients/kitabim-ocr/heal.py`](file:///Users/Omarjan/Projects/kitabim-ai/clients/kitabim-ocr/heal.py#L74):
  ```python
  PUTUK_HEALED_OCR_VERSION = f"{OCR_ENGINE_VERSION}+putuk-2.2"
  ```
- [ ] Update fallback strings and docs for consistency:
  - [ ] [`clients/kitabim-ocr/kitabim_client/api.py`](file:///Users/Omarjan/Projects/kitabim-ai/clients/kitabim-ocr/kitabim_client/api.py#L184): fallback `effective_ocr_version = "surya-2.5-v2+putuk-2.2"`
  - [ ] [`clients/kitabim-ocr/preview/app_server.py`](file:///Users/Omarjan/Projects/kitabim-ai/clients/kitabim-ocr/preview/app_server.py#L4048): UI badge fallback `'surya-2.5-v2+putuk-2.2'`
  - [ ] [`clients/kitabim-ocr/README.md`](file:///Users/Omarjan/Projects/kitabim-ai/clients/kitabim-ocr/README.md#L33-L34): CLI docs `ocr_version=surya-2.5-v2+putuk-2.2`

### Step 2: Run Unit Tests
- [ ] Verify version bump and candidate filtering invariants in `clients/kitabim-ocr`:
  ```bash
  cd clients/kitabim-ocr
  .venv/bin/pytest tests/test_heal.py tests/test_backfill.py tests/engine/test_recognize.py tests/preview/test_app_server.py
  ```

### Step 3: Restart Auto-Backfill on the New Stamp (and Optional Skip for Post-08:24 Books)
- [ ] Restart the running `kitabim-ocr` app / Auto-Backfill process so any newly completed backfill books from that point onward are stamped `surya-2.5-v2+putuk-2.2` directly (and automatically skipped by `heal`).
- [ ] *(Optional optimization)* Books finished by Auto-Backfill **after `08:24` on `2026-12-02` but before the `2.2` restart** (#45–#50+) already have paragraph breaks yet still carry `surya-2.5-v2+putuk-2.1`. Either:
  - Let `heal` visit them harmlessly (unchanged pages stay `skipped=True` and the book gets re-stamped `surya-2.5-v2+putuk-2.2`), **or**
  - Pass `--skip-book <book_id>` for those post-`08:24` IDs from `$KITABIM_WORK_DIR/backfill_audit.jsonl` to save ~30–60s per book.

### Step 4: Dry-Run Candidate Check
- [ ] Confirm `heal` selects only the `surya-2.5-v2+putuk-2.1` books and targets `surya-2.5-v2+putuk-2.2`:
  ```bash
  cd clients/kitabim-ocr
  .venv/bin/python main.py heal --dry-run --limit 20
  ```

### Step 5: Run Bulk Paragraph-Break Heal in Parallel with Auto-Backfill
- [ ] Launch headless bulk `heal` alongside Auto-Backfill (~2.5–3 hours for ~275 books):
  ```bash
  cd clients/kitabim-ocr
  .venv/bin/python main.py heal --no-llm-tiebreak --max-server-backlog 20 --workers 2
  ```

### Step 6: Post-Run Verification
- [ ] Check `$KITABIM_WORK_DIR/putuk_heal_audit.jsonl` to confirm `ocr_version == "surya-2.5-v2+putuk-2.2"`, non-zero `paragraph_splits` where expected, and `structural_mismatches == 0`.
- [ ] Run `.venv/bin/python main.py heal --dry-run` and verify `0` remaining `surya-2.5-v2+putuk-2.1` candidates.
