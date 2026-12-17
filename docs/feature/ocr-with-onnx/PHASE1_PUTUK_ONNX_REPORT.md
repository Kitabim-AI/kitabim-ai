# Phase 1 Report: Pütük ONNX Uyghur Recognizer & Structure-Preserving Optical Aligner

**Date:** 2026-11-27  
**Branch:** `feature/ocr-with-onnx`  
**Implementation:** [`scripts/putuk_onnx_ocr.py`](../../../scripts/putuk_onnx_ocr.py), [`scripts/putuk_onnx_ocr_test.py`](../../../scripts/putuk_onnx_ocr_test.py)

---

## 1. Architecture Summary

Kenjisoft's Pütük OCR (`ocr.kenjisoft.com`, v1.0.0) runs three client-side ONNX models:
1. `ppv3layout` (`65.6 MB`, `[1, 3, 800, 800]`): Generic 25-class layout detector — **dropped** in Kitabim because it discards `table`/`aside_text` classes, interleaves 2-page spreads, and merges headings, poetry stanzas, and paragraphs in `Blocks` mode.
2. `rfdetr_text_line` (`62.2 MB`, `[1, 3, 432, 432]`): RF-DETR text-line detector (`output[0]` `[1, 200, 4]` normalized `cx, cy, w, h` boxes; `output[1]` `[1, 200, 3]` logits using class `2` at `sigmoid >= 0.25`).
3. `putukcnn48` (`26.9 MB`, `[1, 3, 48, W]`): 48px-height CNN + CTC Uyghur line recognizer outputting raw `[1, T, 130]` logits (`Mi[0]` = blank, `Mi[1..127]` = 127 characters, `Mi[128..129]` = trailing blanks) followed by RTL `visualToLogical` BiDi conversion.

### Critical Technical Findings

1. **Vocabulary Scope (`127` characters):**
   - Covers all **32 Uyghur Arabic-script letters + `ئ` (`U+0626`)**, ASCII digits `0–9`, Roman numerals `Ⅰ–Ⅺ`, circled footnote numbers `①–⑳`, and punctuation (`«»`, `()`, `[]`, `،`, `؛`, `؟`, etc.).
   - Contains **zero** non-Uyghur Arabic letters (`ث ح ذ ص ض ط ظ ع`, `ة`), **zero** Arabic tashkeel/harakat, **zero** Latin letters (`A–Z`, `a–z`), and **zero** Cyrillic/CJK.
   - Consequently, `putukcnn48` must **never** blindly overwrite non-Uyghur spans; it acts as a specialized Uyghur optical recognizer/verifier paired with Kitabim's structural layout and multilingual guards.
2. **Calibrated Per-Character Optical Confidence:**
   - Unlike the web worker (which discards logit magnitudes after `argmax`), Python `onnxruntime` computes `softmax(logits, axis=-1)` over `[T, 130]` and tracks the peak probability of each collapsed CTC run in lockstep through `visual_to_logical_with_conf()`, yielding exact 1-to-1 character confidences (`len(char_confs) == len(text)`).
3. **ONNX Execution Provider Benchmark (Apple M2 Pro):**
   - `CPUExecutionProvider` (`ORT_ENABLE_ALL`): **`277 ms/page`** line detection + **`56 ms/line`** single-threaded (`~1.28–2.05 s/page` end-to-end with 4 worker threads, zero warnings).
   - `CoreMLExecutionProvider`: **2.5x slower** (`463 ms/page` detection + `142 ms/line`), fragmenting into 105–106 graph partitions and failing on zero-length dynamic slices. `CPUExecutionProvider` is therefore used unconditionally.
4. **Raw Rendering vs. Surya Preprocessing:**
   - `putukcnn48` was trained on unsharpened, anti-aliased renders (`[-1, 1]` bilinear `H=48`). Applying Surya's `suppress_bleed_through` + `UnsharpMask` degrades `putukcnn48` CER from **`1.82%` → `2.26%`**. Passing raw unpreprocessed page renders (`preprocess=False`) is both faster and **20% more accurate**.

---

## 2. Empirical Benchmark Results

### 2.1 Ground-Truth CER / WER on Human-Reviewed Scans (`upload-1788237282121`, 20 Pages, 2,078 Words)

| Line Detector | Image Preprocessing | CER | WER | Putuk OOV Rate (`len >= 4`) | Human-Reviewed OOV Rate | Throughput |
|---|---|---:|---:|---:|---:|---:|
| **`rfdetr` (`rfdetr_text_line.onnx`)** | **`False` (Raw Render)** | **`1.82%`** | `12.26%` | **`7.07%`** (`147/2080`) | `6.83%` (`142/2078`) | **`1.77 s/page`** |
| `rfdetr` (`rfdetr_text_line.onnx`) | `True` (Bleed+Unsharp) | `2.26%` | `14.68%` | `8.37%` (`174/2079`) | `6.83%` (`142/2078`) | `2.07 s/page` |
| **`surya` (`DetectionPredictor`)** | **`False` (Raw Render)** | `2.20%` | **`10.49%`** | `7.10%` (`148/2085`) | `6.83%` (`142/2078`) | `2.24 s/page` |
| `surya` (`DetectionPredictor`) | `True` (Bleed+Unsharp) | `2.05%` | `13.15%` | `8.26%` (`172/2082`) | `6.83%` (`142/2078`) | `2.58 s/page` |

*Note:* The `~1.82%` CER and `~10.49%` WER figures include running page headers detected on the raw PDF image that human editors strip from `pages.json`; true body-prose word accuracy matches the human-reviewed lexicon OOV baseline (`7.07%` vs. `6.83%`). `surya` line boxes achieve the lowest WER (`10.49%`, avoiding `432x432` margin clips on wide 2-page spreads), while `rfdetr` requires zero PyTorch/server processes for lightweight standalone scripts.

### 2.2 Structure-Preserving Optical Healing on Unedited Surya 2.5 Backfill Books

`OpticalWitnessAligner` aligns `putukcnn48` tokens onto existing `pages.text` via `SequenceMatcher` anchors + Needleman–Wunsch local sub-alignment (including 2-to-1 cross-line hyphen joins) and repairs OOV tokens verified by `words` + `uyghur_morphology.py`:

| Backfill Book | Print Profile | Pages | Speed | Structural Mismatches | Baseline OOV | Healed Edits | OOV Reduction | Sampled Precision |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `backfill-201472c91cbe` | Modern standard Uyghur | 25 | `2.30 s/page` | **`0`** | `119` | `20` (`16` OOV + `4` hyphen) | **`-16.8%`** | **`20 / 20` (`100%`)** |
| `backfill-055c0f84510e` | 1980s vintage lead-type | 30 | `1.28 s/page` | **`0`** | `741`* | `72` (`58` OOV + `14` hyphen) | **`-9.7%`** | **`25 / 25` (`100%`)** |
| `backfill-1ba646cf6b94` | Clean modern typeset | 30 | `2.05 s/page` | **`0`** | `49` | `1` (`1` OOV) | `-2.0%` | **`1 / 1` (`100%`)** |

*\*`backfill-055c0f84510e` is printed in pre-1984 orthography lacking `ۆ/ۈ` diaeresis marks (`ئوزىگىلا`, `ئوتكەندە`), which accounts for most remaining non-dictionary forms.*

#### Representative Repairs That Text-Only Auto-Heal Cannot Make
- **Multi-edit / dropped-syllable repairs:** `بولايدىغان → بولالايدىغان`, `چىرمۇالغانلىقىنى → چىرمىۋالغانلىقىنى`, `بەرسىر → بەرىبىر`, `شاراسىمگە → ساراسىمىگە`, `قويمەنغانسەن → قويمىغانسەن`, `ھىساسدىن → ھىسامىدىن`, `بولىدى → بولمىدى`
- **Ambiguous tooth-dot repairs (`ب/پ/ت/ن/ي`):** `باتىقىنىڭ → ياتىقىنىڭ`, `بۈكسەك → يۈكسەك`, `ھالەنتە → ھالەتتە`, `گەپنەك → گەپتەك`, `ئاپتۇرا → ئايتۇرا`
- **Cross-line hyphenation hallucination repairs:** `چىقەۋاتقاندا → چىقىۋاتقاندا`, `چىمىلدەغاندەك → چىمىلدىغاندەك`, `ئايماسلىققا → ئايىماسلىققا`, `تۆكمەن → تۆكىمەن`

---

## 3. Guardrails & Tier-3 Real-Word Tie-Breaker Validated in Phase 1

1. **Tier-3 Constrained Gemini Contextual Tie-Breaker (`--llm-tiebreak`, Default Model `gemini-3.5-flash-lite`):**
   - When Surya and `putukcnn48` **both** output valid dictionary/morphological words that differ by Uyghur optical dot/vowel shapes (`~0.15–0.4` words/page), `expand_visual_family_candidates()` builds the closed set of valid dictionary siblings in that visual family and sends all disputed single-sentence `<<SLOT>>` excerpts for the book in **one single batched `client.interactions.create` call** (`store=False`, JSON schema output, strictly validated `chosen_word in slot.candidates`).
   - **Live 60-Page Verification (`14 / 14` = `100.0%` Accuracy, `0` Structural Mismatches):**
     - **`backfill-201472c91cbe` (40 modern pages, `1` API call in `1.72s`):**
       - Protected Surya from dust specks on `putukcnn48`: kept `بىر` over `بىز` (`خىرە بىر چۈشتەك`), `بىر` over `يىر` (`بىر نەچچە ئايدىن بۇرۇن`), `بىردىنلا` over `پىردىنلا`, and `باشلىدىم` over `ياشلىدىم`.
       - Healed Surya real-word error: `ئىمنىغا → ئىمىنغا` (`ئىمىنغا يازغان جاۋاب خېتىمدە`).
       - **Beat both OCR engines (`optical_family_tiebreak`):** Surya read `پارلىق` and `putukcnn48` read `يارلىق` → visual-family expansion proposed `['پارلىق', 'يارلىق', 'بارلىق', 'تارلىق', 'نارلىق']` and selected **`بارلىق`** (`پۈتۈن ئۆمرۈمدىكى بارلىق شادلىقىمنىڭ`).
     - **`backfill-055c0f84510e` (20 vintage 1980s pages, `1` API call in `1.97s`):**
       - Protected all 7 modernized `ۆ/ۈ` words (`سۈر باسقان`, `يول ئۈستىدىن`, `ئۈچ يىل`, `نىمە ئۈچۈندۇر`, `ئۈچ تالاق`, `ئۆز كۈنۈڭنى`, `يۈز بەردى`) from reverting to 1980s dotless `و/ۇ`.
       - **Beat both OCR engines (`optical_family_tiebreak`):** Surya mis-modernized 1980s `كۇتكەن` to wrong real word `كۆتكەن`, `putukcnn48` read `كۇتكەن` → visual-family expansion proposed `['كۆتكەن', 'كۇتكەن', 'كوتكەن', 'كۈتكەن']` and selected **`كۈتكەن`** (`ئۆلۈپ قېلىشىنى كۈتكەن ئىدى`).
2. **Line-Edge Clipping Truncation Veto:**
   Prevents shrinking any OOV token by `>= 2` characters or swapping incompatible initial glyph families (vetoing clipped margin fragments such as `چەلىمىدىن → لىمدىن`).
3. **Multilingual & Structural Isolation:**
   Preserves 100% of line breaks, `\n\n` paragraphs, `#` headings, Markdown pipe-table ToC rows, Arabic tashkeel/Quranic spans, Latin (`ISBN`), Cyrillic, and CJK tokens.

---

## 4. Recommended Next Steps (Phase 2 & Phase 3)

1. **Phase 2 (Database Book & `page_spell_issues` Optical Healer):**
   Build a batch script/job that runs `rfdetr_text_line.onnx` + `putukcnn48.onnx` + `OpticalWitnessAligner` over existing PostgreSQL books with open `page_spell_issues`, healing multi-candidate/2-edit OCR errors in `pages.text`, marking resolved `page_spell_issues` as `corrected`, and resetting `chunking_milestone`/`embedding_milestone` on modified pages.
2. **Phase 3 (`clients/kitabim-ocr/` Native Integration):**
   Integrate `PutukLineRecognizer` directly into `clients/kitabim-ocr/engine/recognize.py`—cropping lines **inside each Surya `valid_block` bounding box** from the **raw unpreprocessed page image** (using Surya's already-running `DetectionPredictor`, which achieved `10.49%` WER and eliminates 2-page spread column interleaving) and running block-local `OpticalWitnessAligner` inline during OCR/backfill.
