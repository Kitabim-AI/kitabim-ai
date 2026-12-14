# Phase 2 & Phase 3: Pütük ONNX Optical Healer & `kitabim-ocr` Inline Fusion

## 1. Architecture Overview

Building on Phase 1 ([`PHASE1_PUTUK_ONNX_REPORT.md`](./PHASE1_PUTUK_ONNX_REPORT.md)), Phases 2 and 3 integrate Kenjisoft's **Pütük OCR v1.0.0** Uyghur word recognizer (`putukcnn48.onnx`) and text-line detector (`rfdetr_text_line.onnx`) across both **existing PostgreSQL books** and **new/backfilled `kitabim-ocr` sessions** while keeping Kitabim's Surya 2.5 page/layout structure 100% intact:

```
┌────────────────────────────────────────────────────────────────────────────┐
│ Shared Core Module: clients/kitabim-ocr/engine/putuk_onnx.py               │
│  • PutukLineRecognizer (putukcnn48.onnx, CPUExecutionProvider, 130-CTC)    │
│  • RfDetrLineDetector (rfdetr_text_line.onnx, 432x432) & SuryaLineDetector │
│  • assign_lines_to_regions() — scopes physical lines to Surya valid_blocks │
│  • OpticalWitnessAligner — Tier-1 OOV/hyphen heal + Tier-3 dispute queue   │
│  • GeminiSlotTieBreaker — batched constrained Interactions API (store=False)│
└───────────────────┬────────────────────────────────────┬───────────────────┘
                    │                                    │
                    ▼                                    ▼
┌───────────────────────────────────────┐ ┌──────────────────────────────────┐
│ Phase 2: Existing DB Book Healer      │ │ Phase 3: Inline kitabim-ocr      │
│ scripts/heal_db_books_with_putuk.py   │ │ clients/kitabim-ocr/engine/      │
│ • Dry-run default + .jsonl.gz backup  │ │ recognize.py & config.py         │
│ • --scope issues-only | all-pages     │ │ • Preserves raw_image pre-filter │
│ • Syncs page_spell_issues in-place    │ │ • Scopes lines to valid_blocks   │
│ • Marks chunks/structure dirty + Redis│ │ • Batches Tier-3 across waves    │
└───────────────────────────────────────┘ └──────────────────────────────────┘
```

### Key Engineering Safeguards
1. **Raw Unpreprocessed Crops for `putukcnn48`:** Surya 2.5 continues receiving `_preprocess_rendered_image(raw_image)` (bleed-through suppression + `UnsharpMask`), while `putukcnn48` receives `raw_image` directly — preserving the **20% relative CER improvement** (`1.82%` vs `2.26%` CER) measured in Phase 1.
2. **Block-Scoped Line Grouping (`assign_lines_to_regions`):** In Phase 3 (`recognize.py`), detected physical lines are filtered and ordered strictly within Surya's kept `valid_blocks` (prose/heading blocks in reading order first, followed by `FOOTNOTE_LABELS`, excluding discarded `PageHeader`/`PageFooter`/marginalia/tables). This eliminates 2-page spread column interleaving and keeps footnotes aligned at the bottom.
3. **Zero Structural Regressions:** Every healed page is verified to preserve exact line counts, blank-line paragraph/stanza boundaries, `#` Markdown heading levels, ToC `| title | page |` pipe rows, and multilingual spans (vocalized Arabic tashkeel, non-Uyghur Arabic letters, Latin, Cyrillic, CJK).
4. **Lexicon-Unbound `v2.1` Optical + Contextual Arbitration (`surya-2.5-v2+putuk-2.1`):**
   - **Why `v2.1` removes dictionary gatekeeping on Pütük:** Agglutinative Uyghur forms, historical proper names + case suffixes (`سۇچىڭنىڭ`, `ئېلقىش`), dialectal forms (`چەنتۇ`, `مىتكوت`), and compound nouns (`كۈيئوغلى`) routinely fall outside any static `1.4M` `words` table, while VLM decoders occasionally hallucinate or echo nearby valid words (`قىزلىرىمىزغا` instead of `قولىمىزغا`, `ئېچىشلىق` instead of `ئېچىنىشلىق`, `كېلەلىگەنلىكتىن` instead of `كېلەلمىگەنلىكتىن`).
   - **Tier 1 (Direct CPU Optical Heal):** When `W_base` is OOV and `putukcnn48` reads a verified Uyghur word/phrase at `min_conf >= 0.80` (or unverified OOV passing `_has_plausible_uyghur_orthography` in CPU-only mode at `min_conf >= 0.90`), heals directly on CPU — including same-line `1 → 2` missing-space splits where both words are verified (`optical_space_split`, e.g. `سانجاقبولۇپ → سانجاق بولۇپ`), cross-line explicit or faded-hyphen joins (`optical_hyphen_join`, e.g. `يېزىلغاندى → يېزىلغانىدى`), `2 → 1` garbled-hyphen merges (`optical_garble_merge`, e.g. `يىروپ-يىرورۇق → يوپيورۇق`), and internal 1–3 char phantom-letter deletions with boundary anti-clipping guards.
   - **Tier 3 (Constrained Gemini Contextual Arbitrator — 0 dictionary filter on Pütük):** Routes all remaining optical disagreements — including unverified-OOV vs. unverified-OOV pairs (`defer_unverified_oov_to_disputes=True` with 1-edit valid-word candidate expansion), equal-length visual dot/vowel families, and non-equal-length valid-word disagreements (`ئېچىشلىق` vs `ئېچىنىشلىق`, `قىزلىرىمىزغا` vs `قولىمىزغا`, `تاقسەن` vs `تاقەت`) — to `GeminiSlotTieBreaker` (`gemini-3.5-flash-lite`, `store=False`).
5. **Cover & Pipe-ToC Protection Only (No `updated_by` Blocking):** Both `heal.py` (`force_overwrite_manual=True`), `scripts/heal_db_books_with_putuk.py`, and backend `PagesRepository.bulk_replace_pages` strictly preserve Page 1, front-matter calligraphic inner-title pages (`is_title_cover_page`), and formatted pipe-table ToC pages (`has_formatted_pipe_toc`), while allowing body pages to be healed regardless of `updated_by` flags.

---

## 2. Phase 2A: Healing Production / Remote Books Over API (`python main.py heal`)

Because production PostgreSQL runs on Cloud SQL (private IP), [`clients/kitabim-ocr/heal.py`](../../../clients/kitabim-ocr/heal.py) (`python main.py heal`) heals already-backfilled `surya-2.5-v2` books directly over `KITABIM_BASE_URL` (`https://kitabim.ai/api`) with **zero backend deployment required**:

- Discovers unhealed `surya-2.5*` books via `GET /books/backfill-candidates?ocr_version=surya-2.5-v2+putuk-2.1` and throttles automatically using `pending_index_books` (`--max-server-backlog 3`).
- Downloads `book.pdf` + `existing_pages`, runs Pütük ONNX + Tier-3 `GeminiSlotTieBreaker` locally on CPU (`~30-90s/book` without re-running Surya VLM), and submits `POST /books/{id}/replace-ocr` with `forceOverwriteManual=True` and `skipped=True` on covers, formatted pipe-table ToCs, and unchanged pages (triggering an automatic pre-heal GCS `.jsonl.gz` backup on the server).

```bash
cd clients/kitabim-ocr

# 1. List candidate surya-2.5-v2 books on production ready for Pütük optical healing
.venv/bin/python main.py heal --dry-run --limit 10

# 2. Preview exact word heals on a single production book (0 server writes)
.venv/bin/python main.py heal --book-id dbd310c05e85 --page-limit 15 --dry-run

# 3. Heal production books sequentially with automatic worker-backlog throttling
.venv/bin/python main.py heal --limit 10 --max-server-backlog 3

# 4. Ultra-fast OOV-only mode (renders only pages that contain >= 1 OOV word)
.venv/bin/python main.py heal --scope oov-only --limit 20
```

Live dry-run verification against production `dbd310c05e85` (*لېيىغان بۇلاق*, `surya-2.5-v2`, first `8` body pages in `15.8s`, `0` structural mismatches) healed `12/12` (`100%` precision) Surya OCR errors including `بېلىسقى → بېلىقى`, `تەچچە → نەچچە`, `خاتىرىلىسى → خاتىرىلىرى`, `كىتابلىسى → كىتابلىرى`, `ئۇششۈك → ئۈششۈك`, `ئېتىسبارەن → ئېتىبارەن`, `ھېكايىسلەر → ھېكايىلەر`, `رەساملىق → رەسساملىق`, `قىسمىلىق → قىسىملىق`, `سۈيىقىست → سۇيىقەست`, and `ئېچىسلغان → ئېچىلغان`.

---

## 3. Phase 2B: Direct PostgreSQL Book Healer (`scripts/heal_db_books_with_putuk.py`)

### CLI Usage

```bash
# 1. Fast targeted dry-run: render ONLY pages that currently have open spell issues
./venv/bin/python scripts/heal_db_books_with_putuk.py \
    --book-id 960af8ffa115 --scope issues-only --llm-tiebreak \
    --markdown-out /tmp/putuk_heal_960af8ffa115.md

# 2. Full-book dry-run (catches real-word dot errors even on pages with 0 open OOV issues)
./venv/bin/python scripts/heal_db_books_with_putuk.py \
    --book-id 201472c91cbe --scope all-pages --llm-tiebreak

# 3. Heal top N books ranked by open page_spell_issues and commit to PostgreSQL
./venv/bin/python scripts/heal_db_books_with_putuk.py \
    --top-books 5 --scope issues-only --llm-tiebreak --apply

# 4. Restore any book from its automatic pre-apply backup if ever needed
./venv/bin/python scripts/heal_db_books_with_putuk.py \
    --restore-backup ~/.cache/kitabim-ocr/putuk-heal-backups/<book_id>-<timestamp>.jsonl.gz
```

### Verified Local PostgreSQL Results

| Book ID | Title | Scope | Pages Rendered | Word Heals | Open `page_spell_issues` (`Before -> After`) | Structural Mismatches | Elapsed |
|---|---|---|---:|---:|---:|---:|---:|
| `960af8ffa115` | تاختا كۆۋرۈك | `issues-only` | `15 / 263` | **`56`** (`50` optical OOV, `2` LLM tie-breaks, `4` text auto-heals) | `74 -> 53` (`-19` healed, `-3` false positives) | **`0`** | `37.5s` |
| `201472c91cbe` | ئۆلۈۋىلىش سەنئىتى | `all-pages` (first 25p) | `25 / 520` | **`139`** (`101` optical OOV, `6` hyphen joins, `15` LLM tie-breaks, `16` rules, `1` text) | `1567 -> 1524` (`-45` healed on first 25p alone) | **`0`** | `58.2s` |
| `884044a59258` | `test_book_ocr` | `all-pages` (`--apply` + `--restore-backup`) | `4 / 5` | **`7`** (`7` optical OOV) | `6 -> 5` (round-trip restored 1:1) | **`0`** | `11.2s` |

Sample verified heals from `960af8ffa115` (`تاختا كۆۋرۈك`):
- **Tier-1 Optical OOV:** `كۆلۈپ → كۆنۈپ`, `چاقىرىۋاتىدىم → چاقىرتقانىدىم`, `ئاۋازچىلىق → ئاۋارىچىلىق`, `زەھبەرلىرى → رەھبەرلىرى`, `كەتتىنىڭ توپلىق → كەنتىنىڭ توپىلىق`, `مۇڭگۈزلۈك → مۈڭگۈزلۈك`, `مۇرىسىنى → مۈرىسىنى`, `ئەدىبالغا → ئەدىيالغا`, `دەشەتلىك → دەھشەتلىك`.
- **Tier-3 Real-Word Tie-Breaks (`gemini-3.5-flash-lite`):**
  - `پۇلى كۆپ بولغىنى بىلەن [ئىنسانى → ئىنسابى] يوقكەن`
  - `[پوپتۇ → بوپتۇ]، سىلىنىڭ دېگەنلىرى بويىچە قىلايلى`

---

## 4. Phase 3: Inline `kitabim-ocr` Integration

Both `ocr_prepared_wave_with_meta()` (used by `main.py backfill` and wave-batched sessions) and `ocr_page_with_meta()` / `ocr_page()` (used by single-page interactive sessions in `preview/app_server.py`) now run block-scoped Pütük optical fusion automatically whenever Surya `RecognitionPredictor` is active and a local words dictionary cache (`words_dict.txt`) is available.

In a live 3-page `Surya 2.5` wave benchmark (`backfill-201472c91cbe` pages `15-17`), inline Pütük fusion + Tier-3 tie-breaking added **`+0.21s` total (`+0.3%`, `66.08s` -> `66.29s`)** while preserving `100%` of line/block structure (`lines_equal=True`) and healing `ئوقۇتقۇچىلىرىمە → ئوقۇتقۇچىلىرىم`.

### Environment Variables (`clients/kitabim-ocr/.env`)

| Variable | Default | Description |
|---|---|---|
| `KITABIM_OCR_PUTUK_FUSION` | `true` | Enable/disable inline Pütük ONNX optical word fusion after Surya page recognition. |
| `KITABIM_OCR_PUTUK_LINE_DETECTOR` | `rfdetr` | Line detector for Pütük crops (`rfdetr` uses fast `277ms` ONNX CPU detector; `surya` reuses Surya's `DetectionPredictor`). |
| `KITABIM_OCR_PUTUK_LLM_TIEBREAK` | `true` if `GEMINI_API_KEY` is set | Enable batched Tier-3 constrained Gemini tie-breaking across disputed valid-word pairs in each wave. |
| `KITABIM_OCR_PUTUK_TIEBREAK_MODEL` | `gemini-3.5-flash-lite` | Gemini model used by `GeminiSlotTieBreaker` (`client.interactions.create`, `store=False`). |
| `KITABIM_PUTUK_MODEL_DIR` | `~/.cache/kitabim-ocr/models` | Local cache directory for `putukcnn48.onnx` (`26.9 MB`) and `rfdetr_text_line.onnx` (`62.2 MB`); auto-assembled on first use if missing. |

### Verification Commands

```bash
# Standalone Phase 1 + Phase 2 unit tests
PYTHONPATH=. ./venv/bin/pytest scripts/putuk_onnx_ocr_test.py -q

# kitabim-ocr engine & backfill test suite (including Phase 3 fusion tests)
cd clients/kitabim-ocr && .venv/bin/pytest tests/engine/ tests/test_backfill.py -q
```
