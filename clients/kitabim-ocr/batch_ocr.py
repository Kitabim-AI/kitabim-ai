from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import shutil
import signal
import threading
import time
from pathlib import Path
from typing import Any, Optional

import fitz

from backfill import (
    DEFAULT_CHECKPOINT_OVERLAP_PAGES,
    _append_audit_log,
    _append_page_checkpoint,
    _call_with_auth_recovery,
    _is_valid_pdf,
    _load_page_checkpoint,
    acquire_surya_gpu_lock_async,
)
from engine.config import (
    get_configured_concurrency,
    get_configured_engine,
    get_configured_page_timeout,
    is_wave_batching_enabled,
    resolve_concurrency,
)
from engine.line_ends import apply_cross_page_dehyphenation
from engine.recognize import (
    LowConfidenceOcrError,
    PageOcrResult,
    apply_putuk_fusion_wave_async,
    get_effective_ocr_version,
    get_recognition_predictor,
    ocr_page_with_meta,
    ocr_prepared_wave_with_meta,
    prepare_page_wave_async,
)
from engine.text_cleanup import is_toc_page
from engine.workdir import PageState
from kitabim_client.api import KitabimClient

logger = logging.getLogger("kitabim_ocr_client.batch_ocr")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _load_uploaded_manifest(manifest_path: Path) -> dict[str, dict[str, Any]]:
    if not manifest_path.exists():
        return {}
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        logger.warning("Failed to read %s: %s", manifest_path, exc)
        return {}


def _save_uploaded_manifest(
    manifest_path: Path, manifest: dict[str, dict[str, Any]]
) -> None:
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = manifest_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(manifest_path)


def discover_input_pdfs(input_dir: Path) -> list[Path]:
    """Return sorted non-hidden PDFs in ``input_dir``."""
    if not input_dir.exists():
        return []
    pdfs = [
        p
        for p in input_dir.iterdir()
        if p.is_file() and not p.name.startswith(".") and p.suffix.lower() == ".pdf"
    ]
    return sorted(pdfs, key=lambda p: p.name.lower())


async def ocr_and_push_new_book(
    pdf_path: Path,
    client: KitabimClient,
    work_root: Path,
    *,
    pdf_sha256: Optional[str] = None,
    engine: Optional[str] = None,
    concurrency: Optional[int] = None,
    audit_log_path: Optional[Path] = None,
    ocr_version: Optional[str] = None,
    checkpoint_overlap: int = DEFAULT_CHECKPOINT_OVERLAP_PAGES,
    predictor: Any = None,
    install_signal_handlers: bool = True,
) -> dict[str, Any]:
    """Run Surya-2.5 + Pütük ONNX + Gemini Decision 2 OCR on a local PDF and upload as a new book."""
    t0 = time.time()
    ocr_version = ocr_version or get_effective_ocr_version()
    target_engine = (engine or get_configured_engine()).strip().lower()
    target_concurrency = resolve_concurrency(
        target_engine, concurrency or get_configured_concurrency()
    )
    file_hash = pdf_sha256 or _sha256_file(pdf_path)
    short_hash = file_hash[:12]

    if not _is_valid_pdf(pdf_path):
        raise ValueError(f"Invalid or unreadable PDF: {pdf_path}")

    work_root.mkdir(parents=True, exist_ok=True)
    tmp_dir = work_root / f"newbook-{short_hash}"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = tmp_dir / "checkpoint.jsonl"
    completed = False

    prev_sigint = signal.getsignal(signal.SIGINT) if install_signal_handlers else None
    prev_sigterm = signal.getsignal(signal.SIGTERM) if install_signal_handlers else None

    def _cleanup_on_signal(signum, frame):
        raise KeyboardInterrupt(f"Batch OCR interrupted by signal {signum}")

    try:
        if install_signal_handlers:
            try:
                signal.signal(signal.SIGINT, _cleanup_on_signal)
                signal.signal(signal.SIGTERM, _cleanup_on_signal)
            except ValueError:
                pass

        if predictor is None:
            predictor = await get_recognition_predictor(target_engine)

        doc = fitz.open(pdf_path)
        doc_lock = threading.Lock()
        total_pages = len(doc)

        checkpoint_by_num = _load_page_checkpoint(
            checkpoint_path,
            ocr_version=ocr_version,
            overlap_pages=checkpoint_overlap,
        )

        pages_by_num: dict[int, PageState] = {}
        fresh_page_numbers: set[int] = set()
        hyphen_ended_pages: set[int] = set()
        todo_pages: list[int] = []
        skipped_count = 0
        failed_count = 0

        for page_number in range(1, total_pages + 1):
            if page_number == 1:
                pages_by_num[page_number] = PageState(
                    page_number=page_number,
                    text="",
                    is_toc=False,
                    confidence=1.0,
                    status="skipped",
                    skipped=True,
                )
                skipped_count += 1
                continue

            ckpt = checkpoint_by_num.get(page_number)
            if ckpt is not None:
                ended_hyphen = bool(ckpt.get("ended_with_hyphen", False))
                pages_by_num[page_number] = PageState(
                    page_number=page_number,
                    text=ckpt["text"],
                    is_toc=bool(ckpt.get("is_toc", False)),
                    confidence=1.0,
                    status="ocrd",
                    detected_page_number=ckpt.get("detected_page_number"),
                    skipped=False,
                    ended_with_hyphen=ended_hyphen,
                )
                fresh_page_numbers.add(page_number)
                if ended_hyphen:
                    hyphen_ended_pages.add(page_number)
                continue

            todo_pages.append(page_number)

        def _record_page_success(page_number: int, res: PageOcrResult) -> None:
            detected_toc = is_toc_page(res.text)
            pages_by_num[page_number] = PageState(
                page_number=page_number,
                text=res.text,
                is_toc=detected_toc,
                confidence=1.0,
                status="ocrd",
                detected_page_number=res.detected_page_number,
                skipped=False,
                ended_with_hyphen=res.ended_with_hyphen,
            )
            fresh_page_numbers.add(page_number)
            if res.ended_with_hyphen:
                hyphen_ended_pages.add(page_number)
            _append_page_checkpoint(
                checkpoint_path,
                {
                    "ocr_version": ocr_version,
                    "page_number": page_number,
                    "text": res.text,
                    "is_toc": detected_toc,
                    "detected_page_number": res.detected_page_number,
                    "ended_with_hyphen": res.ended_with_hyphen,
                },
            )

        def _record_page_failure(page_number: int, exc: BaseException) -> None:
            nonlocal failed_count
            failed_count += 1
            logger.warning(
                "New-book OCR failed on file=%s page=%s (marking skipped=True): %s",
                pdf_path.name,
                page_number,
                exc,
            )
            pages_by_num[page_number] = PageState(
                page_number=page_number,
                text="",
                is_toc=False,
                confidence=0.0,
                status="failed",
                error=str(exc),
                skipped=True,
            )

        def _finalize_wave(
            wave_pages: list[int], wave_outcomes: dict[int, Any]
        ) -> None:
            for pno in wave_pages:
                outcome = wave_outcomes.get(pno)
                if isinstance(outcome, PageOcrResult):
                    _record_page_success(pno, outcome)
                else:
                    _record_page_failure(
                        pno,
                        outcome
                        if isinstance(outcome, BaseException)
                        else RuntimeError("Missing wave OCR result"),
                    )

        use_wave_batching = is_wave_batching_enabled()
        next_prep_task: Optional[asyncio.Task] = None
        pending_fusion_task: Optional[asyncio.Task] = None
        try:
            if todo_pages and use_wave_batching:
                wave_size = max(1, target_concurrency)
                waves = [
                    todo_pages[i : i + wave_size]
                    for i in range(0, len(todo_pages), wave_size)
                ]
                page_timeout = get_configured_page_timeout()
                next_prep_task = asyncio.create_task(
                    prepare_page_wave_async(
                        doc,
                        waves[0],
                        doc_lock,
                        max_parallel_pages=target_concurrency,
                    )
                )
                for w_idx, wave_pnos in enumerate(waves):
                    assert next_prep_task is not None
                    wave_prep_exc: Optional[Exception] = None
                    try:
                        prepared_wave = await next_prep_task
                    except Exception as exc:
                        wave_prep_exc = exc
                        prepared_wave = []
                    next_prep_task = (
                        asyncio.create_task(
                            prepare_page_wave_async(
                                doc,
                                waves[w_idx + 1],
                                doc_lock,
                                max_parallel_pages=target_concurrency,
                            )
                        )
                        if (w_idx + 1) < len(waves)
                        else None
                    )
                    if wave_prep_exc is not None:
                        if pending_fusion_task is not None:
                            await pending_fusion_task
                            pending_fusion_task = None
                        for pno in wave_pnos:
                            _record_page_failure(pno, wave_prep_exc)
                        continue

                    deferred_fusion: list[Any] = []
                    try:
                        outcomes = await ocr_prepared_wave_with_meta(
                            doc,
                            prepared_wave,
                            predictor,
                            doc_lock=doc_lock,
                            timeout=page_timeout,
                            max_parallel_pages=target_concurrency,
                            defer_putuk_fusion_out=deferred_fusion,
                        )
                    except TypeError:
                        outcomes = await ocr_prepared_wave_with_meta(
                            doc,
                            prepared_wave,
                            predictor,
                            doc_lock=doc_lock,
                            timeout=page_timeout,
                            max_parallel_pages=target_concurrency,
                        )

                    if pending_fusion_task is not None:
                        await pending_fusion_task
                        pending_fusion_task = None

                    if deferred_fusion:

                        async def _fuse_and_record(
                            _pnos: list[int] = list(wave_pnos),
                            _out: dict[int, Any] = outcomes,
                            _targets: list[Any] = list(deferred_fusion),
                        ) -> None:
                            try:
                                await apply_putuk_fusion_wave_async(_targets)
                            except Exception as fuse_exc:
                                logger.warning(
                                    "Background Pütük wave fusion error on file=%s (keeping Surya text): %s",
                                    pdf_path.name,
                                    fuse_exc,
                                )
                            _finalize_wave(_pnos, _out)

                        pending_fusion_task = asyncio.create_task(_fuse_and_record())
                    else:
                        _finalize_wave(wave_pnos, outcomes)

                if pending_fusion_task is not None:
                    await pending_fusion_task
                    pending_fusion_task = None
            elif todo_pages:
                sem = asyncio.Semaphore(max(1, target_concurrency))
                page_timeout = get_configured_page_timeout()

                async def _ocr_one(page_number: int) -> None:
                    async with sem:
                        try:
                            with doc_lock:
                                fitz_page = doc.load_page(page_number - 1)
                            res = await ocr_page_with_meta(
                                fitz_page,
                                predictor,
                                max_parallel_pages=target_concurrency,
                                timeout=page_timeout,
                            )
                            _record_page_success(page_number, res)
                        except (
                            LowConfidenceOcrError,
                            TimeoutError,
                            asyncio.TimeoutError,
                            Exception,
                        ) as exc:
                            _record_page_failure(page_number, exc)

                await asyncio.gather(*(_ocr_one(p) for p in todo_pages))
        finally:
            if pending_fusion_task is not None and not pending_fusion_task.done():
                pending_fusion_task.cancel()
                try:
                    await pending_fusion_task
                except (asyncio.CancelledError, Exception):
                    pass
            if next_prep_task is not None and not next_prep_task.done():
                next_prep_task.cancel()
                try:
                    await next_prep_task
                except (asyncio.CancelledError, Exception):
                    pass
            doc.close()

        if total_pages > 1 and len(fresh_page_numbers) == 0:
            raise RuntimeError(
                f"Aborting upload for {pdf_path.name}: 0/{total_pages} pages succeeded ({failed_count} failed)"
            )

        ordered_pages = [pages_by_num[p] for p in sorted(pages_by_num)]
        dehyphenated_pairs = apply_cross_page_dehyphenation(
            ordered_pages,
            fresh_page_numbers=fresh_page_numbers,
            hyphen_ended_pages=hyphen_ended_pages,
        )

        push_res = await _call_with_auth_recovery(
            client,
            lambda: client.push_new_book(
                pdf_path,
                ordered_pages,
                filename=pdf_path.name,
                ocr_version=ocr_version,
            ),
            context_label=f"uploading new book {pdf_path.name}",
        )
        completed = failed_count == 0
        elapsed_s = round(time.time() - t0, 2)
        new_book_id = (
            str(push_res.get("bookId") or push_res.get("book_id") or "")
            if isinstance(push_res, dict)
            else ""
        )

        audit_entry = {
            "filename": pdf_path.name,
            "sha256": file_hash,
            "book_id": new_book_id,
            "ocr_version": ocr_version,
            "total_pages": total_pages,
            "ocrd_pages": len(fresh_page_numbers),
            "resumed_pages": len(checkpoint_by_num),
            "skipped_pages": skipped_count,
            "failed_pages": failed_count,
            "dehyphenated_pairs": dehyphenated_pairs,
            "elapsed_s": elapsed_s,
            "timestamp": time.time(),
        }
        if audit_log_path is not None:
            _append_audit_log(audit_log_path, audit_entry)
        return audit_entry
    finally:
        if install_signal_handlers:
            try:
                if prev_sigint is not None:
                    signal.signal(signal.SIGINT, prev_sigint)
                if prev_sigterm is not None:
                    signal.signal(signal.SIGTERM, prev_sigterm)
            except ValueError:
                pass
        if completed:
            shutil.rmtree(tmp_dir, ignore_errors=True)


async def run_batch_new_books(
    input_dir: Path,
    client: KitabimClient,
    work_root: Path,
    *,
    limit: Optional[int] = None,
    max_server_backlog: int = 8,
    dry_run: bool = False,
    engine: Optional[str] = None,
    concurrency: Optional[int] = None,
    audit_log_path: Optional[Path] = None,
    manifest_path: Optional[Path] = None,
    poll_interval: float = 30.0,
    ocr_version: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Sequentially OCR all PDFs in ``input_dir`` and upload each as a new book."""
    ocr_version = ocr_version or get_effective_ocr_version()
    effective_audit_log = audit_log_path or (work_root / "new_books_audit.jsonl")
    effective_manifest_path = manifest_path or (work_root / "uploaded_books.json")

    pdfs = discover_input_pdfs(input_dir)
    manifest = _load_uploaded_manifest(effective_manifest_path)

    pending: list[tuple[Path, str]] = []
    for pdf_path in pdfs:
        file_hash = _sha256_file(pdf_path)
        if file_hash in manifest:
            logger.info(
                "Skipping already-uploaded PDF %s (book_id=%s)",
                pdf_path.name,
                manifest[file_hash].get("book_id"),
            )
            continue
        pending.append((pdf_path, file_hash))

    if limit is not None and limit > 0:
        pending = pending[:limit]

    if dry_run:
        logger.info(
            "Dry run: %d total PDFs in %s, %d pending upload (%s)",
            len(pdfs),
            input_dir,
            len(pending),
            ocr_version,
        )
        return [
            {
                "filename": p.name,
                "sha256": h,
                "status": "pending",
                "ocr_version": ocr_version,
            }
            for p, h in pending
        ]

    if not pending:
        logger.info("No pending PDFs to process in %s.", input_dir)
        return []

    target_engine = (engine or get_configured_engine()).strip().lower()
    results: list[dict[str, Any]] = []

    async with acquire_surya_gpu_lock_async(work_root):
        predictor = await get_recognition_predictor(target_engine)
        for idx, (pdf_path, file_hash) in enumerate(pending, start=1):
            while max_server_backlog > 0:
                try:
                    cands = await _call_with_auth_recovery(
                        client,
                        lambda: client.get_backfill_candidates(
                            ocr_version=ocr_version, limit=1
                        ),
                        context_label="checking server indexing backlog",
                    )
                    pending_idx = int((cands or {}).get("pendingIndexBooks") or 0)
                    if pending_idx < max_server_backlog:
                        break
                    logger.info(
                        "Server indexing backlog is %d (>= %d); sleeping %.0fs before %s...",
                        pending_idx,
                        max_server_backlog,
                        poll_interval,
                        pdf_path.name,
                    )
                    await asyncio.sleep(poll_interval)
                except Exception as exc:
                    logger.warning(
                        "Could not check pendingIndexBooks (%s); proceeding anyway.",
                        exc,
                    )
                    break

            logger.info(
                "[%d/%d] Processing new book %s (%s)...",
                idx,
                len(pending),
                pdf_path.name,
                ocr_version,
            )
            try:
                entry = await ocr_and_push_new_book(
                    pdf_path,
                    client,
                    work_root,
                    pdf_sha256=file_hash,
                    engine=target_engine,
                    concurrency=concurrency,
                    audit_log_path=effective_audit_log,
                    ocr_version=ocr_version,
                    predictor=predictor,
                )
            except Exception as exc:
                logger.exception(
                    "[%d/%d] Failed new book %s (continuing batch): %s",
                    idx,
                    len(pending),
                    pdf_path.name,
                    exc,
                )
                _append_audit_log(
                    work_root / "new_books_errors.jsonl",
                    {
                        "filename": pdf_path.name,
                        "sha256": file_hash,
                        "error": str(exc),
                        "timestamp": time.time(),
                    },
                )
                continue
            manifest[file_hash] = entry
            _save_uploaded_manifest(effective_manifest_path, manifest)
            results.append(entry)
            logger.info(
                "[%d/%d] Uploaded %s -> book_id=%s (%d pages, %d dehyphenated, %.1fs)",
                idx,
                len(pending),
                pdf_path.name,
                entry.get("book_id"),
                entry.get("total_pages", 0),
                entry.get("dehyphenated_pairs", 0),
                entry.get("elapsed_s", 0.0),
            )

    return results
