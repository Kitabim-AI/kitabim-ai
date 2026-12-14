"""
Headless API-Backed Pütük Optical Book Healer (`clients/kitabim-ocr/heal.py`)
=============================================================================
Heals OCR spelling errors (both OOV/unknown words and context-dependent real-word
Uyghur dot/vowel misrecognitions) across existing production or local Kitabim
books over the public HTTP API (`KitabimClient`), with zero direct Cloud SQL
connection required.

Key Properties:
  - **Fast (~30-90s/book on CPU)**: Does NOT re-run slow full-page Surya VLM OCR.
    Reuses each book's existing Surya 2.5 page structure (`headings`, `paragraphs`,
    `stanzas`, `footnotes`, `ToC pipe-tables`), runs `rfdetr_text_line.onnx` +
    `putukcnn48.onnx` on raw PDF renders, and aligns/heals words in-place.
  - **Safe Server Submission (`POST /books/{book_id}/replace-ocr`)**:
    - Strictly preserves Page 1 and front-matter calligraphic covers (`is_title_cover_page`)
      as `skipped=True`, while healing ToC pages and regular body pages regardless of
      `updated_by` / manual-edit flags (`force_overwrite_manual=True`).
    - Marks unchanged pages `skipped=True` so the server only touches modified
      pages and automatically writes a pre-heal `.jsonl.gz` GCS backup.
    - Stamps `ocr_version = "surya-2.5-v2+putuk-2.1"` so `GET /books/backfill-candidates`
      automatically tracks healed books and reports `pending_index_books` for
      `--max-server-backlog` throttling.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import shutil
import threading
import time
from typing import Any, Callable, Optional, Sequence

import fitz

from backfill import (
    _append_audit_log,
    _call_with_auth_recovery,
    _get_book_download_lock,
    _is_valid_pdf,
    load_skipped_books,
    prevent_macos_sleep,
)
from engine.dictionary import get_valid_words, load_cached_protected_words
from engine.putuk_onnx import (
    DEFAULT_TIEBREAK_MODEL,
    DisputedSlot,
    GeminiSlotTieBreaker,
    OpticalHealRecord,
    OpticalWitnessAligner,
    RecognizedLine,
    SuryaLineDetector,
    extract_base_page_tokens,
    get_putuk_recognizer,
    get_rfdetr_detector,
    recover_rtl_paragraphs,
    render_pdf_page_pil,
    resolve_gemini_api_key,
    verify_markdown_invariants_preserved,
    verify_pipe_row_structure_preserved,
)
from engine.recognize import OCR_ENGINE_VERSION
from engine.text_cleanup import (
    clean_toc_pipe_row_leaders,
    is_title_cover_page,
    is_toc_page,
    normalize_uyghur_chars,
)
from engine.uyghur_morphology import is_clean_uyghur_word
from engine.workdir import PageState
from kitabim_client.api import KitabimClient

logger = logging.getLogger("kitabim_ocr_client.heal")

PUTUK_HEALED_OCR_VERSION = f"{OCR_ENGINE_VERSION}+putuk-2.1"
DEFAULT_HEAL_WORKERS = 4


def verify_page_structure_preserved(
    orig_text: str,
    healed_text: str,
    *,
    allow_paragraph_splits: bool = False,
) -> bool:
    """Verify identical line count, blank-line boundaries, `#` heading levels, and pipe rows."""
    if orig_text == healed_text:
        return True
    if allow_paragraph_splits:
        return verify_markdown_invariants_preserved(orig_text, healed_text)
    orig_lines = orig_text.split("\n")
    new_lines = healed_text.split("\n")
    if len(orig_lines) != len(new_lines):
        return False
    for o_ln, n_ln in zip(orig_lines, new_lines):
        if bool(o_ln.strip()) != bool(n_ln.strip()):
            return False
        if (len(o_ln) - len(o_ln.lstrip("#"))) != (len(n_ln) - len(n_ln.lstrip("#"))):
            return False
        o_pipe = o_ln.lstrip().startswith("|") and "|" in o_ln.lstrip()[1:]
        n_pipe = n_ln.lstrip().startswith("|") and "|" in n_ln.lstrip()[1:]
        if o_pipe != n_pipe or (
            o_pipe and not verify_pipe_row_structure_preserved(o_ln, n_ln)
        ):
            return False
    return True


def _is_page_manually_edited(existing_page: dict[str, Any]) -> bool:
    if existing_page.get("isManuallyCorrected") or existing_page.get(
        "is_manually_corrected"
    ):
        return True
    updated_by = str(
        existing_page.get("updatedBy") or existing_page.get("updated_by") or ""
    ).strip()
    if not updated_by:
        return False
    system_actors = {
        "system",
        "ocr",
        "auto-correct",
        "auto_correct",
        "putuk-optical-healer",
        "surya-backfill",
    }
    return updated_by.lower() not in system_actors


def _page_has_oov_uyghur_token(text: str, aligner: OpticalWitnessAligner) -> bool:
    for tok in extract_base_page_tokens(text, skip_toc_pipe_rows=False):
        if len(tok.norm) >= 4 and is_clean_uyghur_word(tok.norm):
            if aligner.check_word_valid(tok.norm) is None:
                return True
    return False


async def _call_with_transient_and_auth_retry(
    client: KitabimClient,
    fn: Callable[[], Any],
    *,
    wait_on_auth_error: bool = True,
    auth_poll_interval: float = 3.0,
    on_auth_wait: Optional[Callable[[BaseException], Any]] = None,
    context_label: str = "API request",
    max_transient_retries: int = 10,
) -> Any:
    """Retry transient 5xx/429/network errors with backoff on top of auth recovery."""
    import httpx
    from kitabim_client.api import KitabimAPIError

    attempt = 0
    while True:
        try:
            return await _call_with_auth_recovery(
                client,
                fn,
                wait_on_auth_error=wait_on_auth_error,
                auth_poll_interval=auth_poll_interval,
                on_auth_wait=on_auth_wait,
                context_label=context_label,
            )
        except Exception as exc:
            is_transient_http = isinstance(exc, KitabimAPIError) and str(
                exc
            ).lstrip().startswith(("429 ", "500 ", "502 ", "503 ", "504 "))
            is_transport = isinstance(
                exc, (httpx.TransportError, TimeoutError, ConnectionError)
            )
            if (
                not (is_transient_http or is_transport)
                or attempt >= max_transient_retries
            ):
                raise
            attempt += 1
            delay = min(60.0, 5.0 * (1.6 ** (attempt - 1)))
            logger.warning(
                "Transient error during %s (attempt %d/%d, retrying in %.1fs): %s",
                context_label,
                attempt,
                max_transient_retries,
                delay,
                exc,
            )
            await asyncio.sleep(delay)


async def _ensure_heal_book_assets_async(
    book_id: str,
    client: KitabimClient,
    heal_dir: Path,
    *,
    wait_on_auth_error: bool = True,
    auth_poll_interval: float = 3.0,
    on_auth_wait: Optional[Callable[[BaseException], Any]] = None,
) -> tuple[Path, list[dict[str, Any]], dict[str, Any]]:
    """Download or reuse cached `book.pdf`, `existing_pages.json`, and `book_meta.json`."""
    async with _get_book_download_lock(book_id):
        heal_dir.mkdir(parents=True, exist_ok=True)
        pdf_path = heal_dir / "book.pdf"
        pages_path = heal_dir / "existing_pages.json"
        meta_path = heal_dir / "book_meta.json"

        # Check if backfill dir already has the PDF locally to avoid re-downloading
        sibling_backfill_pdf = heal_dir.parent / f"backfill-{book_id}" / "book.pdf"
        if not _is_valid_pdf(pdf_path) and _is_valid_pdf(sibling_backfill_pdf):
            shutil.copy2(sibling_backfill_pdf, pdf_path)

        if meta_path.is_file() and meta_path.stat().st_size > 0:
            book_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        else:
            book_meta = await _call_with_transient_and_auth_retry(
                client,
                lambda: client.get_book(book_id),
                wait_on_auth_error=wait_on_auth_error,
                auth_poll_interval=auth_poll_interval,
                on_auth_wait=on_auth_wait,
                context_label=f"fetching metadata for book {book_id}",
            ) or {"id": book_id}
            meta_path.write_text(
                json.dumps(book_meta, ensure_ascii=False), encoding="utf-8"
            )

        if pages_path.is_file() and pages_path.stat().st_size > 0:
            existing_pages = json.loads(pages_path.read_text(encoding="utf-8"))
        else:
            existing_pages = await _call_with_transient_and_auth_retry(
                client,
                lambda: client.get_book_pages(book_id),
                wait_on_auth_error=wait_on_auth_error,
                auth_poll_interval=auth_poll_interval,
                on_auth_wait=on_auth_wait,
                context_label=f"fetching pages for book {book_id}",
            )
            tmp_p = heal_dir / "existing_pages.json.part"
            tmp_p.write_text(
                json.dumps(existing_pages, ensure_ascii=False), encoding="utf-8"
            )
            tmp_p.replace(pages_path)

        if not _is_valid_pdf(pdf_path):
            part_pdf = heal_dir / "book.pdf.part"
            await _call_with_transient_and_auth_retry(
                client,
                lambda: client.download_book_pdf(book_id, part_pdf),
                wait_on_auth_error=wait_on_auth_error,
                auth_poll_interval=auth_poll_interval,
                on_auth_wait=on_auth_wait,
                context_label=f"downloading PDF for book {book_id}",
            )
            if part_pdf.exists():
                part_pdf.replace(pdf_path)

        return pdf_path, existing_pages, book_meta


def _load_heal_checkpoint(ckpt_path: Path) -> dict[int, dict[str, Any]]:
    if not ckpt_path.is_file():
        return {}
    by_pno: dict[int, dict[str, Any]] = {}
    try:
        for raw_line in ckpt_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if "page_number" in obj:
                    by_pno[int(obj["page_number"])] = obj
            except json.JSONDecodeError:
                continue
    except Exception:
        return {}
    return by_pno


async def heal_single_book(
    book_id: str,
    client: KitabimClient,
    work_root: Path,
    *,
    title: Optional[str] = None,
    scope: str = "all-pages",
    page_limit: int = 0,
    workers: int = DEFAULT_HEAL_WORKERS,
    line_detector: str = "rfdetr",
    llm_tiebreak: Optional[bool] = None,
    tiebreak_model: str = DEFAULT_TIEBREAK_MODEL,
    fix_paragraphs: bool = True,
    dry_run: bool = False,
    force_overwrite_manual: bool = True,
    target_ocr_version: str = PUTUK_HEALED_OCR_VERSION,
    valid_words: Optional[set[str]] = None,
    audit_log_path: Optional[Path] = None,
    wait_on_auth_error: bool = True,
    auth_poll_interval: float = 3.0,
    on_auth_wait: Optional[Callable[[BaseException], Any]] = None,
) -> dict[str, Any]:
    """Heal a single Kitabim book with Pütük ONNX + optional Tier-3 Gemini tie-breaking."""
    t0 = time.perf_counter()
    if target_ocr_version != PUTUK_HEALED_OCR_VERSION:
        safe_ver = "".join(
            ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in target_ocr_version
        )
        heal_dir = work_root / f"putuk-heal-{safe_ver}-{book_id}"
    else:
        heal_dir = work_root / f"putuk-heal-{book_id}"
    ckpt_path = heal_dir / "heal_checkpoint.jsonl"
    should_wait_auth = bool(wait_on_auth_error and not dry_run)
    completed_and_submitted = False

    try:
        pdf_path, existing_pages, book_meta = await _ensure_heal_book_assets_async(
            book_id,
            client,
            heal_dir,
            wait_on_auth_error=should_wait_auth,
            auth_poll_interval=auth_poll_interval,
            on_auth_wait=on_auth_wait,
        )
        effective_title = str(title or book_meta.get("title") or book_id)

        words_raw = (
            valid_words
            if valid_words is not None
            else await asyncio.to_thread(
                get_valid_words, base_url=getattr(client, "base_url", None)
            )
        )
        if not words_raw:
            raise RuntimeError(
                "Cannot run Pütük optical healer without words dictionary (words_dict.txt empty/unreachable)."
            )
        norm_words = {
            normalize_uyghur_chars(w.strip()) for w in words_raw if w and w.strip()
        }
        protected_raw = (
            set()
            if valid_words is not None
            else await asyncio.to_thread(load_cached_protected_words)
        )
        norm_protected = {
            normalize_uyghur_chars(p.strip()) for p in protected_raw if p and p.strip()
        }
        aligner = OpticalWitnessAligner(
            norm_words,
            protected_words=norm_protected,
            allow_visual_swaps=False,
        )

        use_tiebreak = (
            bool(resolve_gemini_api_key())
            if llm_tiebreak is None
            else bool(llm_tiebreak)
        )

        existing_by_num: dict[int, dict[str, Any]] = {}
        for p in existing_pages:
            pno = p.get("pageNumber") if "pageNumber" in p else p.get("page_number")
            if pno is not None:
                existing_by_num[int(pno)] = p

        doc = fitz.open(pdf_path)
        doc_lock = threading.Lock()
        meta_total = int(
            book_meta.get("totalPages") or book_meta.get("total_pages") or 0
        )
        total_pages = meta_total if meta_total > 0 else len(doc)

        ckpt_by_num = _load_heal_checkpoint(ckpt_path) if not dry_run else {}

        # Initialize all pages as skipped=True (unchanged passthrough)
        pages_by_num: dict[int, PageState] = {}
        eligible_pnos: list[int] = []

        for pno in range(1, total_pages + 1):
            ex = existing_by_num.get(pno, {})
            ex_text = str(ex.get("text") or "")
            ex_toc = bool(ex.get("isToc") or ex.get("is_toc"))
            det_pno = ex.get("detectedPageNumber")
            if det_pno is None:
                det_pno = ex.get("detected_page_number")

            pages_by_num[pno] = PageState(
                page_number=pno,
                text=ex_text,
                is_toc=ex_toc,
                confidence=1.0,
                status="skipped",
                detected_page_number=int(det_pno) if det_pno is not None else None,
                skipped=True,
            )

            # Skip empty, OCR-error placeholder, cover, or out-of-PDF-range pages (ToC pages ARE healed)
            if (
                pno > len(doc)
                or not ex_text.strip()
                or ex_text.lstrip().startswith("[OCR Error:")
            ):
                continue
            is_effective_toc = ex_toc or is_toc_page(ex_text)
            if not is_effective_toc and (
                pno == 1
                or is_title_cover_page(ex_text, effective_title, pno, is_toc=False)
            ):
                continue
            if scope == "oov-only" and not _page_has_oov_uyghur_token(ex_text, aligner):
                continue

            eligible_pnos.append(pno)

        if page_limit > 0:
            eligible_pnos = eligible_pnos[:page_limit]

        detector = (
            SuryaLineDetector() if line_detector == "surya" else get_rfdetr_detector()
        )
        recognizer = get_putuk_recognizer()

        render_errors = 0
        render_err_lock = threading.Lock()

        def _render_and_t1_page(
            pno: int,
        ) -> tuple[int, str, int, str, list[OpticalHealRecord], list[DisputedSlot]]:
            nonlocal render_errors
            orig_text = pages_by_num[pno].text
            page_is_toc = pages_by_num[pno].is_toc or is_toc_page(orig_text)
            if pno in ckpt_by_num:
                ck = ckpt_by_num[pno]
                ck_txt = str(ck.get("t1_text") or orig_text)
                return pno, ck_txt, int(ck.get("para_splits") or 0), ck_txt, [], []

            try:
                with doc_lock:
                    img = render_pdf_page_pil(doc, pno, preprocess=False)
                boxes = detector.detect(img)
                lines: list[RecognizedLine] = recognizer.recognize_boxes(img, boxes)
                structured_txt, para_splits = (
                    recover_rtl_paragraphs(orig_text, lines, is_toc=page_is_toc)
                    if (fix_paragraphs and not page_is_toc)
                    else (
                        clean_toc_pipe_row_leaders(orig_text)
                        if page_is_toc
                        else orig_text,
                        0,
                    )
                )
                t1_txt, t1_recs, p_disputes = aligner.align_and_heal_page_with_disputes(
                    structured_txt,
                    lines,
                    page_number=pno,
                    next_slot_id=1,
                    is_toc=page_is_toc,
                    defer_unverified_oov_to_disputes=use_tiebreak,
                    recover_paragraphs=False,
                )
                return pno, structured_txt, para_splits, t1_txt, t1_recs, p_disputes
            except Exception as page_exc:
                with render_err_lock:
                    render_errors += 1
                logger.warning(
                    "Skipping unreadable PDF page on book=%s page=%s (preserving existing text): %s",
                    book_id,
                    pno,
                    page_exc,
                )
                return pno, orig_text, 0, orig_text, [], []

        pool_workers = max(1, min(workers, max(1, len(eligible_pnos))))
        loop = asyncio.get_running_loop()
        try:
            with ThreadPoolExecutor(
                max_workers=pool_workers, thread_name_prefix="putuk-heal"
            ) as pool:
                t1_results = list(
                    await asyncio.gather(
                        *(
                            loop.run_in_executor(pool, _render_and_t1_page, pno)
                            for pno in eligible_pnos
                        )
                    )
                )
        finally:
            doc.close()

        # Re-index disputed slots across the entire book for batched Tier-3 Gemini tie-breaking
        from dataclasses import replace as dc_replace

        all_disputes: list[DisputedSlot] = []
        disputes_by_pno: dict[int, list[DisputedSlot]] = {}
        next_sid = 1
        for pno, _struct_txt, _psplits, _t1_txt, _t1_recs, p_disputes in t1_results:
            if not p_disputes:
                continue
            reindexed = []
            for s in p_disputes:
                rs = dc_replace(s, slot_id=next_sid)
                reindexed.append(rs)
                all_disputes.append(rs)
                next_sid += 1
            disputes_by_pno[pno] = reindexed

        llm_decisions: dict[int, str] = {}
        tiebreaker: Optional[GeminiSlotTieBreaker] = None
        if use_tiebreak and all_disputes:
            try:
                tiebreaker = GeminiSlotTieBreaker(model_name=tiebreak_model)
                llm_decisions = await asyncio.to_thread(
                    tiebreaker.resolve_slots, all_disputes
                )
            except Exception as llm_exc:
                logger.warning(
                    "Tier-3 Gemini tie-breaker failed on book=%s (%d slots, keeping Tier-1 text): %s",
                    book_id,
                    len(all_disputes),
                    llm_exc,
                )

        pages_modified = 0
        structural_mismatches = 0
        total_paragraph_splits = 0
        rule_counts: Counter[str] = Counter()
        sample_heals: list[dict[str, Any]] = []

        for pno, structured_txt, para_splits, t1_txt, t1_recs, _orig_disp in t1_results:
            orig_text = pages_by_num[pno].text
            p_disp = disputes_by_pno.get(pno, [])
            if p_disp and llm_decisions:
                final_txt, t3_recs = aligner.apply_resolved_disputes(
                    t1_txt, p_disp, llm_decisions
                )
                merged_recs = sorted([*t1_recs, *t3_recs], key=lambda r: r.char_offset)
            else:
                final_txt = t1_txt
                merged_recs = t1_recs

            if not verify_page_structure_preserved(
                structured_txt, final_txt
            ) or not verify_page_structure_preserved(
                orig_text, final_txt, allow_paragraph_splits=fix_paragraphs
            ):
                structural_mismatches += 1
                logger.error(
                    "Structural mismatch on book=%s page=%s; preserving original page!",
                    book_id,
                    pno,
                )
                continue

            total_paragraph_splits += para_splits
            if para_splits > 0:
                rule_counts["optical_paragraph_split"] += para_splits

            for r in merged_recs:
                rule_counts[r.rule_label] += 1
                if len(sample_heals) < 40:
                    sample_heals.append(
                        {
                            "page": pno,
                            "line": r.line_number,
                            "rule": r.rule_label,
                            "original": r.original_word,
                            "healed": r.healed_word,
                            "conf": r.putuk_diff_conf,
                            "context": r.line_context,
                        }
                    )

            if final_txt != orig_text:
                pages_modified += 1
                p_state = pages_by_num[pno]
                p_state.text = final_txt
                p_state.status = "ocrd"
                p_state.skipped = False

        ordered_pages = [pages_by_num[p] for p in range(1, total_pages + 1)]
        replace_res: dict[str, Any] = {}

        if not dry_run and page_limit <= 0:
            raw_expected_ver = book_meta.get("ocrVersion")
            if raw_expected_ver is None:
                raw_expected_ver = book_meta.get("ocr_version")
            expected_ver = (
                str(raw_expected_ver) if isinstance(raw_expected_ver, str) else None
            )

            def _submit() -> dict[str, Any]:
                try:
                    return client.replace_book_ocr(
                        book_id,
                        ordered_pages,
                        ocr_version=target_ocr_version,
                        force_overwrite_manual=force_overwrite_manual,
                        expected_ocr_version=expected_ver,
                    )
                except TypeError:
                    return client.replace_book_ocr(
                        book_id,
                        ordered_pages,
                        ocr_version=target_ocr_version,
                        force_overwrite_manual=force_overwrite_manual,
                    )

            replace_res = await _call_with_transient_and_auth_retry(
                client,
                _submit,
                wait_on_auth_error=should_wait_auth,
                auth_poll_interval=auth_poll_interval,
                on_auth_wait=on_auth_wait,
                context_label=f"submitting Pütük optical heal for book {book_id}",
            )
            completed_and_submitted = True

        elapsed_s = round(time.perf_counter() - t0, 2)
        audit_entry: dict[str, Any] = {
            "book_id": book_id,
            "title": effective_title,
            "dry_run": dry_run or page_limit > 0,
            "scope": scope,
            "ocr_version": target_ocr_version,
            "total_pages": total_pages,
            "pages_rendered": len(eligible_pnos) - render_errors,
            "render_errors": render_errors,
            "pages_modified": pages_modified,
            "structural_mismatches": structural_mismatches,
            "paragraph_splits": total_paragraph_splits,
            "total_word_heals": sum(
                v for k, v in rule_counts.items() if k != "optical_paragraph_split"
            ),
            "by_rule": dict(rule_counts),
            "disputed_slots_total": len(all_disputes),
            "disputed_slots_changed": sum(
                1
                for s in all_disputes
                if llm_decisions.get(s.slot_id, s.base_norm) != s.base_norm
            ),
            "pages_updated_server": replace_res.get(
                "pagesUpdated", replace_res.get("pages_updated", 0)
            ),
            "backup_uri": replace_res.get("backupUri", replace_res.get("backup_uri")),
            "elapsed_s": elapsed_s,
            "timestamp": time.time(),
        }
        if tiebreaker is not None:
            audit_entry["llm_usage"] = {
                "model": tiebreaker.model_name,
                "calls": tiebreaker.total_calls,
                "input_tokens": tiebreaker.total_input_tokens,
                "output_tokens": tiebreaker.total_output_tokens,
            }
        audit_entry["sample_heals"] = sample_heals

        if audit_log_path is not None and not dry_run:
            _append_audit_log(audit_log_path, audit_entry)

        return audit_entry
    finally:
        if completed_and_submitted:
            shutil.rmtree(heal_dir, ignore_errors=True)


async def run_heal(
    client: KitabimClient,
    work_root: Path,
    *,
    book_id: Optional[str] = None,
    limit: Optional[int] = None,
    page_limit: int = 0,
    scope: str = "all-pages",
    all_versions: bool = False,
    max_server_backlog: int = 3,
    dry_run: bool = False,
    workers: int = DEFAULT_HEAL_WORKERS,
    line_detector: str = "rfdetr",
    llm_tiebreak: Optional[bool] = None,
    tiebreak_model: str = DEFAULT_TIEBREAK_MODEL,
    fix_paragraphs: bool = True,
    audit_log_path: Optional[Path] = None,
    poll_interval: float = 30.0,
    target_ocr_version: str = PUTUK_HEALED_OCR_VERSION,
    skip_book_ids: Optional[Sequence[str]] = None,
    wait_on_auth_error: bool = True,
    auth_poll_interval: float = 3.0,
    on_auth_wait: Optional[Callable[[BaseException], Any]] = None,
) -> list[dict[str, Any]]:
    """Run sequential API-backed Pütük optical healing across Kitabim books."""
    effective_audit_log = audit_log_path or (work_root / "putuk_heal_audit.jsonl")
    extra_skipped: set[str] = {
        str(bid).strip() for bid in (skip_book_ids or []) if str(bid).strip()
    }
    should_wait_auth = bool(wait_on_auth_error and not dry_run)

    if book_id:
        with prevent_macos_sleep():
            res = await heal_single_book(
                book_id,
                client,
                work_root,
                scope=scope,
                page_limit=page_limit,
                workers=workers,
                line_detector=line_detector,
                llm_tiebreak=llm_tiebreak,
                tiebreak_model=tiebreak_model,
                fix_paragraphs=fix_paragraphs,
                dry_run=dry_run,
                target_ocr_version=target_ocr_version,
                audit_log_path=effective_audit_log,
                wait_on_auth_error=should_wait_auth,
                auth_poll_interval=auth_poll_interval,
                on_auth_wait=on_auth_wait,
            )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return [res]

    results: list[dict[str, Any]] = []
    processed = 0
    seen_ids: set[str] = set()

    with prevent_macos_sleep():
        while True:
            if limit is not None and processed >= limit:
                break

            skipped_ids = set(load_skipped_books(work_root).keys()) | extra_skipped
            excluded_ids = seen_ids | skipped_ids
            batch_limit = 1000

            cand_resp = await _call_with_transient_and_auth_retry(
                client,
                lambda _bl=batch_limit: client.get_backfill_candidates(
                    ocr_version=target_ocr_version, limit=_bl
                ),
                wait_on_auth_error=should_wait_auth,
                auth_poll_interval=auth_poll_interval,
                on_auth_wait=on_auth_wait,
                context_label="fetching Pütük heal candidates",
            )
            pending_backlog = int(
                cand_resp.get(
                    "pendingIndexBooks", cand_resp.get("pending_index_books", 0)
                )
                or 0
            )
            raw_candidates = cand_resp.get("candidates") or []

            remaining: list[dict[str, Any]] = []
            for c in raw_candidates:
                cid = str(c.get("id") or "")
                if not cid or cid in excluded_ids:
                    continue
                cur_ver = str(c.get("ocrVersion") or c.get("ocr_version") or "")
                if cur_ver == target_ocr_version:
                    continue
                if not all_versions and not cur_ver.startswith("surya-2.5"):
                    continue
                remaining.append(c)

            if not remaining:
                break

            if dry_run:
                for c in remaining:
                    if limit is not None and len(results) >= limit:
                        break
                    cid = str(c["id"])
                    seen_ids.add(cid)
                    entry = {
                        "book_id": cid,
                        "title": c.get("title"),
                        "total_pages": c.get("totalPages") or c.get("total_pages"),
                        "current_ocr_version": c.get("ocrVersion")
                        or c.get("ocr_version"),
                        "target_ocr_version": target_ocr_version,
                        "dry_run": True,
                    }
                    print(
                        f"[DRY-RUN] Heal candidate #{len(results) + 1}: {cid} "
                        f"({entry['title'] or '—'}, {entry['total_pages']} pages, ver={entry['current_ocr_version']})"
                    )
                    results.append(entry)
                break

            if pending_backlog >= max_server_backlog:
                logger.info(
                    "Server pending index backlog (%s) >= max_server_backlog (%s); sleeping %.1fs",
                    pending_backlog,
                    max_server_backlog,
                    poll_interval,
                )
                await asyncio.sleep(poll_interval)
                continue

            target = None
            for cand in remaining:
                cand_id = str(cand["id"])
                if hasattr(client, "acquire_book_lease"):
                    leased = await _call_with_transient_and_auth_retry(
                        client,
                        lambda _cid=cand_id: client.acquire_book_lease(
                            _cid, purpose=f"heal:{target_ocr_version}"
                        ),
                        wait_on_auth_error=should_wait_auth,
                        auth_poll_interval=auth_poll_interval,
                        on_auth_wait=on_auth_wait,
                        context_label=f"acquiring lease for book {cand_id}",
                    )
                    if not leased:
                        logger.info(
                            "Book %s is leased by another worker; trying next candidate",
                            cand_id,
                        )
                        continue
                target = cand
                break

            if target is None:
                await asyncio.sleep(poll_interval)
                continue

            target_id = str(target["id"])
            seen_ids.add(target_id)

            try:
                res = await heal_single_book(
                    target_id,
                    client,
                    work_root,
                    title=target.get("title"),
                    scope=scope,
                    page_limit=page_limit,
                    workers=workers,
                    line_detector=line_detector,
                    llm_tiebreak=llm_tiebreak,
                    tiebreak_model=tiebreak_model,
                    fix_paragraphs=fix_paragraphs,
                    dry_run=False,
                    target_ocr_version=target_ocr_version,
                    audit_log_path=effective_audit_log,
                    wait_on_auth_error=should_wait_auth,
                    auth_poll_interval=auth_poll_interval,
                    on_auth_wait=on_auth_wait,
                )
            except Exception as book_exc:
                if hasattr(client, "release_book_lease"):
                    client.release_book_lease(target_id)
                logger.error(
                    "Failed healing book=%s (%s); skipping for this run and continuing: %s",
                    target_id,
                    target.get("title"),
                    book_exc,
                    exc_info=True,
                )
                continue
            print(json.dumps(res, ensure_ascii=False))
            results.append(res)
            processed += 1

    return results
