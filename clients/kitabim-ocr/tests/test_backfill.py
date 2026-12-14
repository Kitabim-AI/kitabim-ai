from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import fitz
import pytest

import backfill
from engine.recognize import LowConfidenceOcrError, PageOcrResult


def _create_sample_pdf(path: Path, num_pages: int = 4) -> None:
    doc = fitz.open()
    for _ in range(num_pages):
        doc.new_page(width=200, height=200)
    doc.save(path)
    doc.close()


def _make_wave_ocr_mock(per_page_fn):
    """Wrap a per-page async OCR fake into ``ocr_prepared_wave_with_meta`` shape
    so backfill tests exercise the default wave-batching production code path."""

    async def _fake_wave(doc, prepared_items, predictor, *, doc_lock, **kwargs):
        out = {}
        for item in prepared_items:
            with doc_lock:
                fitz_page = doc.load_page(item.page_number - 1)
            try:
                out[item.page_number] = await per_page_fn(
                    fitz_page, predictor, **kwargs
                )
            except Exception as exc:
                out[item.page_number] = exc
        return out

    return _fake_wave


def test_has_formatted_pipe_toc():
    assert (
        backfill.has_formatted_pipe_toc(
            "| بىرىنچى باب | 3 |\n| ئىككىنچى باب | 15 |", min_rows=2
        )
        is True
    )
    assert backfill.has_formatted_pipe_toc("| بىرىنچى باب | 3 |", min_rows=2) is False
    assert (
        backfill.has_formatted_pipe_toc(
            "1. بىرىنچى باب ....... 3\n2. ئىككىنچى باب ....... 15"
        )
        is False
    )


@pytest.mark.asyncio
async def test_backfill_single_book_skips_cover_reocrs_formatted_toc_and_dehyphenates(
    tmp_path: Path,
):
    client = MagicMock()

    def _fake_download(book_id: str, dest: Path):
        _create_sample_pdf(dest, num_pages=4)
        return dest

    client.download_book_pdf.side_effect = _fake_download
    client.get_book_pages.return_value = [
        {"pageNumber": 1, "text": "Cover text", "isToc": False},
        {
            "pageNumber": 2,
            "text": "مۇندەرىجە\n| باب بىر: خاتا | 1 |\n| باب ئىككى | 10 |",
            "isToc": True,
        },
        {"pageNumber": 3, "text": "Old p3", "isToc": False},
        {"pageNumber": 4, "text": "Old p4", "isToc": False},
    ]
    client.replace_book_ocr.return_value = {
        "pagesUpdated": 3,
        "pagesUnchanged": 1,
        "backupUri": "gs://bucket/backup.json.gz",
    }

    async def _fake_ocr_with_meta(fitz_page, predictor, **kwargs):
        pno = fitz_page.number + 1
        if pno == 2:
            return PageOcrResult(
                text="## مۇندەرىجە\n\n| باب بىر: توغرا | 1 |\n| باب ئىككى | 10 |",
                detected_page_number=None,
                ended_with_hyphen=False,
            )
        if pno == 3:
            return PageOcrResult(
                text="# باب بىر\n\nبۇ تەتقى-",
                detected_page_number=1,
                ended_with_hyphen=True,
            )
        if pno == 4:
            return PageOcrResult(
                text="قاتلار مۇھىم.",
                detected_page_number=2,
                ended_with_hyphen=False,
            )
        raise AssertionError(f"Unexpected OCR call for page {pno}")

    audit_log = tmp_path / "backfill_audit.jsonl"
    with (
        patch("backfill.get_recognition_predictor", new=AsyncMock(return_value="pred")),
        patch(
            "backfill.ocr_prepared_wave_with_meta",
            side_effect=_make_wave_ocr_mock(_fake_ocr_with_meta),
        ),
    ):
        entry = await backfill.backfill_single_book(
            "book-1",
            client,
            tmp_path,
            title="Test Book",
            audit_log_path=audit_log,
        )

    assert entry["ocrd_pages"] == 3
    assert entry["skipped_pages"] == 1
    assert entry["failed_pages"] == 0
    assert entry["dehyphenated_pairs"] == 1

    # Verify temporary directory was cleaned up
    assert not list(tmp_path.glob("backfill-book-1*"))

    # Verify replace_book_ocr payload
    sent_pages = client.replace_book_ocr.call_args.args[1]
    assert len(sent_pages) == 4
    assert sent_pages[0].skipped is True  # page 1 cover
    assert sent_pages[1].skipped is False  # page 2 formatted ToC re-OCR'd & healed
    assert sent_pages[1].is_toc is True
    assert "| باب بىر: توغرا | 1 |" in sent_pages[1].text
    assert sent_pages[2].skipped is False
    assert sent_pages[2].text == "# باب بىر\n\nبۇ تەتقىقاتلار"
    assert sent_pages[2].detected_page_number == 1
    assert sent_pages[3].text == "مۇھىم."
    assert sent_pages[3].detected_page_number == 2

    # Verify audit log written
    logged = json.loads(audit_log.read_text(encoding="utf-8").strip())
    assert logged["book_id"] == "book-1"
    assert logged["backup_uri"] == "gs://bucket/backup.json.gz"


@pytest.mark.asyncio
async def test_backfill_single_book_reocrs_unformatted_toc_and_marks_failed_pages_skipped(
    tmp_path: Path,
):
    client = MagicMock()
    client.download_book_pdf.side_effect = lambda b, dest: _create_sample_pdf(
        dest, num_pages=3
    )
    client.get_book_pages.return_value = [
        {"pageNumber": 1, "text": "Cover", "isToc": False},
        {"pageNumber": 2, "text": "مۇندەرىجە\nباب بىر .... 1", "isToc": True},
        {"pageNumber": 3, "text": "Existing body page 3", "isToc": False},
    ]
    client.replace_book_ocr.return_value = {"pagesUpdated": 1, "pagesUnchanged": 2}

    async def _fake_ocr(fitz_page, predictor, **kwargs):
        pno = fitz_page.number + 1
        if pno == 2:
            return PageOcrResult(
                text="## مۇندەرىجە\n\n| باب بىر | 1 |\n| باب ئىككى | 5 |",
                detected_page_number=None,
                ended_with_hyphen=False,
            )
        raise LowConfidenceOcrError("blurry scan")

    with (
        patch("backfill.get_recognition_predictor", new=AsyncMock(return_value="pred")),
        patch(
            "backfill.ocr_prepared_wave_with_meta",
            side_effect=_make_wave_ocr_mock(_fake_ocr),
        ),
    ):
        entry = await backfill.backfill_single_book("book-2", client, tmp_path)

    assert entry["ocrd_pages"] == 1
    assert entry["failed_pages"] == 1
    sent_pages = client.replace_book_ocr.call_args.args[1]
    # Unformatted ToC page 2 was re-OCR'd
    assert sent_pages[1].skipped is False
    assert "| باب بىر | 1 |" in sent_pages[1].text
    # Failed page 3 fell back to skipped=True preserving existing text
    assert sent_pages[2].skipped is True
    assert sent_pages[2].text == "Existing body page 3"


@pytest.mark.asyncio
async def test_run_backfill_throttles_on_server_backlog_and_supports_dry_run(
    tmp_path: Path,
):
    client = MagicMock()
    client.get_backfill_candidates.side_effect = [
        {
            "candidates": [{"id": "b1", "title": "Book 1", "totalPages": 10}],
            "pending_index_books": 3,
        },
        {
            "candidates": [{"id": "b1", "title": "Book 1", "totalPages": 10}],
            "pendingIndexBooks": 1,
        },
        {"candidates": [], "pending_index_books": 0},
    ]

    with (
        patch(
            "backfill.backfill_single_book",
            new=AsyncMock(return_value={"book_id": "b1", "ocrd_pages": 9}),
        ) as mock_single,
        patch("asyncio.sleep", new=AsyncMock()) as mock_sleep,
    ):
        results = await backfill.run_backfill(
            client,
            tmp_path,
            max_server_backlog=3,
            poll_interval=0.01,
        )

    assert len(results) == 1
    assert results[0]["book_id"] == "b1"
    mock_sleep.assert_awaited_once_with(0.01)
    mock_single.assert_awaited_once()

    # Dry run mode should never invoke backfill_single_book
    client.get_backfill_candidates.side_effect = [
        {
            "candidates": [{"id": "b2", "title": "Book 2", "totalPages": 20}],
            "pending_index_books": 0,
        }
    ]
    with patch("backfill.backfill_single_book", new=AsyncMock()) as mock_dry_single:
        dry_res = await backfill.run_backfill(client, tmp_path, dry_run=True)

    assert len(dry_res) == 1
    assert dry_res[0]["dry_run"] is True
    mock_dry_single.assert_not_awaited()


@pytest.mark.asyncio
async def test_backfill_single_book_skips_secondary_calligraphy_title_pages(
    tmp_path: Path,
):
    client = MagicMock()
    client.download_book_pdf.side_effect = lambda b, dest: _create_sample_pdf(
        dest, num_pages=4
    )
    client.get_book.return_value = {"id": "b-cover", "title": "باياۋاندىكى گۈلخان"}
    client.get_book_pages.return_value = [
        {"pageNumber": 1, "text": "Outer cover", "isToc": False},
        {
            "pageNumber": 2,
            "text": "غۇلام ئۆمەر\n\n# باياۋاندىكى گۈلخان\n\n(تارىخىي رومان)\n\nشىنجاڭ خەلق نەشرىياتى",
            "isToc": False,
        },
        {
            "pageNumber": 3,
            "text": "# باياۋاندىكى گۈلخان\n\nبىرىنچى باب مەزمۇنى ئۇزۇن ئابزاس تېكىستى بولۇپ، بۇ بەتتە ھېكايىنىڭ ئاساسىي ۋەقەلىكى باشلىنىدۇ ۋە داۋاملىشىدۇ.",
            "isToc": False,
        },
        {"pageNumber": 4, "text": "Body page 4", "isToc": False},
    ]
    client.replace_book_ocr.return_value = {"pagesUpdated": 2, "pagesUnchanged": 2}

    async def _fake_ocr(fitz_page, predictor, **kwargs):
        pno = fitz_page.number + 1
        if pno in (1, 2):
            raise AssertionError(
                f"Page {pno} is a cover/title page and must be skipped"
            )
        return PageOcrResult(
            text=f"New Surya text {pno}",
            detected_page_number=pno - 2,
            ended_with_hyphen=False,
        )

    with (
        patch("backfill.get_recognition_predictor", new=AsyncMock(return_value="pred")),
        patch(
            "backfill.ocr_prepared_wave_with_meta",
            side_effect=_make_wave_ocr_mock(_fake_ocr),
        ),
    ):
        entry = await backfill.backfill_single_book("b-cover", client, tmp_path)

    assert entry["ocrd_pages"] == 2
    assert entry["skipped_pages"] == 2
    sent_pages = client.replace_book_ocr.call_args.args[1]
    assert sent_pages[0].skipped is True  # page 1 outer cover
    assert sent_pages[1].skipped is True  # page 2 inner calligraphy title page
    assert sent_pages[2].skipped is False  # page 3 has long body prose -> OCR'd
    assert sent_pages[3].skipped is False


@pytest.mark.asyncio
async def test_backfill_single_book_resumes_from_local_checkpoint_with_overlap(
    tmp_path: Path,
):
    client = MagicMock()
    client.download_book_pdf.side_effect = lambda b, dest: _create_sample_pdf(
        dest, num_pages=6
    )
    client.get_book_pages.return_value = [
        {"pageNumber": p, "text": f"Old page {p}", "isToc": False} for p in range(1, 7)
    ]
    client.replace_book_ocr.return_value = {"pagesUpdated": 5, "pagesUnchanged": 1}

    class _SimulatedPowerLoss(BaseException):
        pass

    first_run_ocrd: list[int] = []

    async def _crash_on_page_6(fitz_page, predictor, **kwargs):
        pno = fitz_page.number + 1
        if pno == 6:
            raise _SimulatedPowerLoss("Simulated laptop battery death on page 6")
        first_run_ocrd.append(pno)
        if pno == 3:
            return PageOcrResult(
                text="بۇ تەتقى-",
                detected_page_number=2,
                ended_with_hyphen=True,
            )
        if pno == 4:
            return PageOcrResult(
                text="قاتلار داۋامى.",
                detected_page_number=3,
                ended_with_hyphen=False,
            )
        return PageOcrResult(
            text=f"Surya text {pno}",
            detected_page_number=pno - 1,
            ended_with_hyphen=False,
        )

    with (
        patch("backfill.get_recognition_predictor", new=AsyncMock(return_value="pred")),
        patch(
            "backfill.ocr_prepared_wave_with_meta",
            side_effect=_make_wave_ocr_mock(_crash_on_page_6),
        ),
    ):
        with pytest.raises(_SimulatedPowerLoss):
            await backfill.backfill_single_book(
                "b-ckpt", client, tmp_path, concurrency=1, checkpoint_overlap=2
            )

    # Pages 2, 3, 4, 5 were OCR'd and checkpointed before page 6 crashed; workdir still exists
    assert first_run_ocrd == [2, 3, 4, 5]
    ckpt_dir = tmp_path / "backfill-b-ckpt"
    assert (ckpt_dir / "book.pdf").exists()
    assert (ckpt_dir / "checkpoint.jsonl").exists()
    client.replace_book_ocr.assert_not_called()

    # Append a simulated half-written JSON line at the end of checkpoint.jsonl
    with open(ckpt_dir / "checkpoint.jsonl", "a", encoding="utf-8") as f:
        f.write('{"ocr_version": "surya-2.5-v2", "page_number": 6, "text": "trunc')

    second_run_ocrd: list[int] = []

    async def _succeed_on_resume(fitz_page, predictor, **kwargs):
        pno = fitz_page.number + 1
        second_run_ocrd.append(pno)
        if pno == 4:
            return PageOcrResult(
                text="قاتلار داۋامى.",
                detected_page_number=3,
                ended_with_hyphen=False,
            )
        return PageOcrResult(
            text=f"Surya text {pno}",
            detected_page_number=pno - 1,
            ended_with_hyphen=False,
        )

    with (
        patch("backfill.get_recognition_predictor", new=AsyncMock(return_value="pred")),
        patch(
            "backfill.ocr_prepared_wave_with_meta",
            side_effect=_make_wave_ocr_mock(_succeed_on_resume),
        ),
    ):
        entry = await backfill.backfill_single_book(
            "b-ckpt", client, tmp_path, concurrency=1, checkpoint_overlap=2
        )

    # PDF was NOT re-downloaded on resume
    assert client.download_book_pdf.call_count == 1
    # Pages 2 & 3 were loaded from checkpoint; pages 4 & 5 were re-OCR'd (2-page overlap) + page 6
    assert second_run_ocrd == [4, 5, 6]
    assert entry["resumed_pages"] == 2
    assert entry["ocrd_pages"] == 5
    # Cross-page dehyphenation between checkpointed page 3 and re-OCR'd page 4 still worked
    assert entry["dehyphenated_pairs"] == 1
    sent_pages = client.replace_book_ocr.call_args.args[1]
    assert sent_pages[2].text == "بۇ تەتقىقاتلار"
    assert sent_pages[3].text == "داۋامى."
    # Workdir cleaned up after successful completion
    assert not ckpt_dir.exists()


@pytest.mark.asyncio
async def test_backfill_wave_batching_double_buffers_and_prefetches_next_book(
    tmp_path: Path,
):
    from types import SimpleNamespace

    client = MagicMock()

    def _fake_download(book_id: str, dest: Path):
        doc = fitz.open()
        for i in range(5):
            p = doc.new_page(width=300, height=400)
            p.draw_rect(fitz.Rect(30, 40, 260, 180), fill=(0, 0, 0))
        doc.save(dest)
        doc.close()
        return dest

    client.download_book_pdf.side_effect = _fake_download
    client.get_book_pages.side_effect = lambda bid: [
        {"pageNumber": p, "text": f"Old {bid} p{p}", "isToc": False}
        for p in range(1, 6)
    ]
    client.replace_book_ocr.return_value = {"pagesUpdated": 4, "pagesUnchanged": 1}
    client.get_backfill_candidates.side_effect = [
        {
            "candidates": [
                {"id": "wave-b1", "title": "Wave Book 1", "totalPages": 5},
                {"id": "wave-b2", "title": "Wave Book 2", "totalPages": 5},
            ],
            "pending_index_books": 0,
        },
        {
            "candidates": [
                {"id": "wave-b2", "title": "Wave Book 2", "totalPages": 5},
            ],
            "pending_index_books": 0,
        },
        {"candidates": [], "pending_index_books": 0},
    ]

    wave_sizes: list[int] = []

    def _fake_predictor(images, full_page=True):
        wave_sizes.append(len(images))
        out = []
        for idx in range(len(images)):
            blk = MagicMock()
            blk.label = "Text"
            blk.html = f"<p>Wave OCR text {idx + 1}</p>"
            blk.reading_order = 0
            blk.skipped = False
            blk.error = False
            blk.confidence = 0.98
            blk.polygon = [[30.0, 40.0], [260.0, 40.0], [260.0, 180.0], [30.0, 180.0]]
            out.append(SimpleNamespace(blocks=[blk]))
        return out

    with (
        patch(
            "backfill.get_recognition_predictor",
            new=AsyncMock(return_value=_fake_predictor),
        ),
        patch("engine.recognize._is_phantom_bleed_through_block", return_value=False),
    ):
        results = await backfill.run_backfill(
            client, tmp_path, concurrency=2, max_server_backlog=3
        )

    assert len(results) == 2
    # Each 5-page book skips p1 cover -> 4 pages OCR'd in two synchronized waves of 2
    assert wave_sizes == [2, 2, 2, 2]
    # Both books downloaded once each (wave-b2 reused prefetched PDF + existing_pages.json)
    assert client.download_book_pdf.call_count == 2
    assert client.get_book_pages.call_count == 2
    assert not list(tmp_path.glob("backfill-*"))


@pytest.mark.asyncio
async def test_backfill_single_book_non_wave_path_when_wave_batching_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("KITABIM_OCR_WAVE_BATCHING", "0")
    client = MagicMock()
    client.download_book_pdf.side_effect = lambda b, dest: _create_sample_pdf(
        dest, num_pages=2
    )
    client.get_book_pages.return_value = [
        {"pageNumber": 1, "text": "Cover", "isToc": False},
        {"pageNumber": 2, "text": "Old p2", "isToc": False},
    ]
    client.replace_book_ocr.return_value = {"pagesUpdated": 1, "pagesUnchanged": 1}

    async def _fake_single_page_ocr(fitz_page, predictor, **kwargs):
        return PageOcrResult(
            text="Non-wave page 2",
            detected_page_number=1,
            ended_with_hyphen=False,
        )

    with (
        patch("backfill.get_recognition_predictor", new=AsyncMock(return_value="pred")),
        patch(
            "backfill.ocr_page_with_meta", side_effect=_fake_single_page_ocr
        ) as mock_p,
    ):
        entry = await backfill.backfill_single_book("book-nowave", client, tmp_path)

    assert entry["ocrd_pages"] == 1
    assert mock_p.call_count == 1


def test_local_skipped_books_persistence_and_manual_list_format(tmp_path: Path):
    # Supports hand-edited plain JSON list of book IDs
    (tmp_path / "skipped_books.json").write_text(
        '["legacy-skip-1", "legacy-skip-2"]', encoding="utf-8"
    )
    loaded = backfill.load_skipped_books(tmp_path)
    assert set(loaded.keys()) == {"legacy-skip-1", "legacy-skip-2"}

    # Skipping a book also cleans up any unstarted prefetched directory
    prefetch_dir = tmp_path / "backfill-skip-me"
    prefetch_dir.mkdir(parents=True)
    (prefetch_dir / "book.pdf").write_bytes(b"%PDF-1.4")

    entry = backfill.skip_book_locally(
        tmp_path,
        "skip-me",
        title="چوڭ لۇغەت",
        author="ئاپتور",
        total_pages=850,
        reason="Scanned dictionary",
    )
    assert entry["book_id"] == "skip-me"
    assert entry["title"] == "چوڭ لۇغەت"
    assert entry["total_pages"] == 850
    assert not prefetch_dir.exists()

    ordered = backfill.list_skipped_books(tmp_path)
    assert ordered[0]["book_id"] == "skip-me"
    assert len(ordered) == 3

    assert backfill.unskip_book_locally(tmp_path, "legacy-skip-1") is True
    assert backfill.unskip_book_locally(tmp_path, "non-existent") is False
    assert set(backfill.load_skipped_books(tmp_path).keys()) == {
        "skip-me",
        "legacy-skip-2",
    }


@pytest.mark.asyncio
async def test_run_backfill_excludes_locally_skipped_books_with_limit(tmp_path: Path):
    backfill.skip_book_locally(tmp_path, "b-skip-1", title="Skip 1")

    client = MagicMock()
    client.get_backfill_candidates.return_value = {
        "candidates": [
            {"id": "b-skip-1", "title": "Skip 1", "totalPages": 100},
            {"id": "b-skip-2", "title": "Skip 2", "totalPages": 200},
            {"id": "b-process", "title": "Process Me", "totalPages": 30},
        ],
        "pending_index_books": 0,
    }

    with patch(
        "backfill.backfill_single_book",
        new=AsyncMock(return_value={"book_id": "b-process", "ocrd_pages": 29}),
    ) as mock_single:
        results = await backfill.run_backfill(
            client,
            tmp_path,
            limit=1,
            skip_book_ids=["b-skip-2"],
        )

    assert len(results) == 1
    assert results[0]["book_id"] == "b-process"
    mock_single.assert_awaited_once()
    assert mock_single.await_args.args[0] == "b-process"
    # Requested batch_limit accounted for the 2 skipped IDs so limit=1 did not starve
    assert client.get_backfill_candidates.call_args.kwargs["limit"] == 3


@pytest.mark.asyncio
async def test_backfill_single_book_isolates_jbig2_render_error_and_completes_book(
    tmp_path: Path,
):
    from types import SimpleNamespace

    client = MagicMock()

    def _fake_download(book_id: str, dest: Path):
        doc = fitz.open()
        for i in range(4):
            p = doc.new_page(width=300, height=400)
            p.draw_rect(fitz.Rect(30, 40 + i * 15, 260, 180 + i * 15), fill=(0, 0, 0))
        doc.save(dest)
        doc.close()
        return dest

    client.download_book_pdf.side_effect = _fake_download
    client.get_book_pages.return_value = [
        {"pageNumber": 1, "text": "Cover", "isToc": False},
        {"pageNumber": 2, "text": "Old page 2", "isToc": False},
        {
            "pageNumber": 3,
            "text": "[OCR Error: code=3: cannot decode jbig2 globals]",
            "isToc": False,
        },
        {"pageNumber": 4, "text": "Old page 4", "isToc": False},
    ]
    client.replace_book_ocr.return_value = {"pagesUpdated": 2, "pagesUnchanged": 2}

    orig_open = fitz.open

    def _open_with_corrupt_p3(*args, **kwargs):
        real_doc = orig_open(*args, **kwargs)
        orig_load = real_doc.load_page

        def _load_page(idx: int):
            p = orig_load(idx)
            if idx == 2:  # 1-indexed page 3
                bad = MagicMock(wraps=p)
                bad.rect = p.rect
                bad.get_pixmap.side_effect = RuntimeError(
                    "code=3: cannot decode jbig2 globals"
                )
                return bad
            return p

        real_doc.load_page = _load_page  # type: ignore[method-assign]
        return real_doc

    def _fake_predictor(images, full_page=True):
        out = []
        for idx, _ in enumerate(images, start=1):
            blk = SimpleNamespace(
                label="Text",
                html=f"<p>يېڭى تېكىست {idx}.</p>",
                reading_order=0,
                confidence=0.98,
                skipped=False,
                error=False,
                polygon=[[30, 40], [260, 40], [260, 180], [30, 180]],
            )
            out.append(SimpleNamespace(blocks=[blk]))
        return out

    with (
        patch("backfill.fitz.open", side_effect=_open_with_corrupt_p3),
        patch("engine.recognize._try_render_page_with_pdfium", return_value=None),
        patch("engine.recognize._is_phantom_bleed_through_block", return_value=False),
        patch(
            "backfill.get_recognition_predictor",
            new=AsyncMock(return_value=_fake_predictor),
        ),
    ):
        entry = await backfill.backfill_single_book(
            "201472c91cbe", client, tmp_path, concurrency=2
        )

    assert entry["total_pages"] == 4
    assert entry["ocrd_pages"] == 2
    assert entry["skipped_pages"] == 1
    assert entry["failed_pages"] == 1

    sent_pages = client.replace_book_ocr.call_args.args[1]
    assert sent_pages[0].skipped is True  # cover
    assert sent_pages[1].skipped is False and "يېڭى تېكىست" in sent_pages[1].text
    assert sent_pages[2].status == "failed"
    assert sent_pages[2].skipped is True
    assert "cannot decode jbig2 globals" in (sent_pages[2].error or "")
    assert sent_pages[2].text == "[OCR Error: code=3: cannot decode jbig2 globals]"
    assert sent_pages[3].skipped is False and "يېڭى تېكىست" in sent_pages[3].text


@pytest.mark.asyncio
async def test_backfill_single_book_pauses_and_resumes_on_auth_expiry_before_submit(
    tmp_path: Path,
):
    import asyncio
    import base64
    import time
    from kitabim_client.auth import AuthError, _save_token_config

    def _jwt(exp: float) -> str:
        h = base64.urlsafe_b64encode(b'{"alg":"none"}').rstrip(b"=").decode()
        p = (
            base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode())
            .rstrip(b"=")
            .decode()
        )
        return f"{h}.{p}.sig"

    token_path = tmp_path / "token.json"
    token_path.write_text(json.dumps({"access_token": _jwt(time.time() - 60)}))

    client = MagicMock()
    client.base_url = "http://localhost:8000"
    client.config_path = token_path
    client.download_book_pdf.side_effect = lambda b, dest: _create_sample_pdf(
        dest, num_pages=2
    )
    client.get_book_pages.return_value = [
        {"pageNumber": 1, "text": "Cover", "isToc": False},
        {"pageNumber": 2, "text": "Old p2", "isToc": False},
    ]

    submit_attempts = {"n": 0}
    waiting_seen = asyncio.Event()

    def _replace_ocr(*args, **kwargs):
        submit_attempts["n"] += 1
        if submit_attempts["n"] == 1:
            raise AuthError("Token expired in headless mode")
        return {"pagesUpdated": 1, "pagesUnchanged": 1}

    client.replace_book_ocr.side_effect = _replace_ocr

    phases: list[str] = []

    def _on_progress(evt: dict):
        ph = evt.get("phase")
        if ph:
            phases.append(str(ph))
        if ph == "waiting_for_auth":
            waiting_seen.set()

    async def _fake_ocr(fitz_page, predictor, **kwargs):
        return PageOcrResult(
            text="Fresh OCR text",
            detected_page_number=1,
            ended_with_hyphen=False,
        )

    wake_evt = asyncio.Event()

    async def _simulate_external_relogin():
        await asyncio.wait_for(waiting_seen.wait(), timeout=2.0)
        _save_token_config(token_path, _jwt(time.time() + 3600), refresh_token="ref_ok")
        wake_evt.set()

    with (
        patch("backfill.get_recognition_predictor", new=AsyncMock(return_value="pred")),
        patch(
            "backfill.ocr_prepared_wave_with_meta",
            side_effect=_make_wave_ocr_mock(_fake_ocr),
        ),
    ):
        relogin_task = asyncio.create_task(_simulate_external_relogin())
        entry = await backfill.backfill_single_book(
            "book-auth-resume",
            client,
            tmp_path,
            on_progress=_on_progress,
            auth_poll_interval=0.05,
            auth_wake_event=wake_evt,
        )
        await relogin_task

    assert entry["book_id"] == "book-auth-resume"
    assert entry["ocrd_pages"] == 1
    assert entry["failed_pages"] == 0
    assert submit_attempts["n"] == 2
    assert "waiting_for_auth" in phases
    assert phases[-1] == "completed"


@pytest.mark.asyncio
async def test_run_backfill_pauses_on_auth_expiry_fetching_candidates_and_resumes(
    tmp_path: Path,
):
    from kitabim_client.api import KitabimAuthError

    client = MagicMock()
    calls = {"n": 0}
    wait_calls = {"n": 0}

    def _get_candidates(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise KitabimAuthError("401 from Kitabim API: Token expired")
        if calls["n"] == 2:
            return {
                "candidates": [{"id": "b1", "title": "Book 1", "totalPages": 5}],
                "pending_index_books": 0,
            }
        return {"candidates": [], "pending_index_books": 0}

    client.get_backfill_candidates.side_effect = _get_candidates

    async def _fake_wait(exc):
        wait_calls["n"] += 1

    with patch(
        "backfill.backfill_single_book",
        new=AsyncMock(return_value={"book_id": "b1", "ocrd_pages": 4}),
    ) as mock_single:
        results = await backfill.run_backfill(
            client,
            tmp_path,
            on_auth_wait=_fake_wait,
        )

    assert len(results) == 1
    assert results[0]["book_id"] == "b1"
    assert wait_calls["n"] == 1
    assert calls["n"] == 3
    mock_single.assert_awaited_once()


@pytest.mark.asyncio
async def test_run_backfill_stamps_putuk_fusion_version_and_skips_already_healed_books(
    tmp_path: Path,
):
    from engine.recognize import PUTUK_FUSION_OCR_VERSION
    from kitabim_client.api import KitabimAPIError

    client = MagicMock()
    cand_calls = {"n": 0}

    def _get_candidates(ocr_version, limit):
        cand_calls["n"] += 1
        if cand_calls["n"] == 1:
            raise KitabimAPIError("502 from Kitabim API: Bad Gateway")
        if cand_calls["n"] in (2, 3):
            assert ocr_version == PUTUK_FUSION_OCR_VERSION
            return {
                "candidates": [
                    {
                        "id": "healed-1",
                        "title": "Already Healed",
                        "totalPages": 50,
                        "ocrVersion": "surya-2.5-v2+putuk-2.1",
                    },
                    {
                        "id": "legacy-1",
                        "title": "Legacy Corrupt",
                        "totalPages": 10,
                        "ocrVersion": None,
                    },
                    {
                        "id": "legacy-2",
                        "title": "Legacy Clean",
                        "totalPages": 15,
                        "ocrVersion": None,
                    },
                ],
                "pending_index_books": 0,
            }
        return {"candidates": [], "pending_index_books": 0}

    client.get_backfill_candidates.side_effect = _get_candidates

    async def _fake_single(book_id, *args, **kwargs):
        assert kwargs.get("ocr_version") == PUTUK_FUSION_OCR_VERSION
        if book_id == "legacy-1":
            raise RuntimeError("Corrupt PDF header")
        return {
            "book_id": book_id,
            "ocr_version": kwargs.get("ocr_version"),
            "ocrd_pages": 14,
        }

    with (
        patch("backfill.backfill_single_book", side_effect=_fake_single) as mock_single,
        patch("asyncio.sleep", new=AsyncMock()),
    ):
        results = await backfill.run_backfill(client, tmp_path)

    # healed-1 skipped; legacy-1 isolated after failure; legacy-2 completed cleanly
    assert [c.args[0] for c in mock_single.await_args_list] == ["legacy-1", "legacy-2"]
    assert len(results) == 1
    assert results[0]["book_id"] == "legacy-2"
    assert results[0]["ocr_version"] == PUTUK_FUSION_OCR_VERSION


@pytest.mark.asyncio
async def test_backfill_single_book_pipelines_putuk_fusion_behind_next_gpu_wave(
    tmp_path: Path,
):
    import asyncio
    from PIL import Image

    client = MagicMock()
    client.download_book_pdf.side_effect = lambda b, dest: _create_sample_pdf(
        dest, num_pages=5
    )
    client.get_book_pages.return_value = [
        {"pageNumber": p, "text": f"Old p{p}", "isToc": False} for p in range(1, 6)
    ]
    client.replace_book_ocr.return_value = {"pagesUpdated": 4, "pagesUnchanged": 1}

    events: list[str] = []
    wave1_fusion_running = asyncio.Event()
    wave2_vlm_entered = asyncio.Event()

    async def _fake_wave_vlm(
        doc,
        prepared_items,
        predictor,
        *,
        doc_lock,
        defer_putuk_fusion_out=None,
        **kwargs,
    ):
        pnos = [it.page_number for it in prepared_items]
        events.append(f"vlm_start:{pnos}")
        if pnos == [4, 5]:
            # Wave 2 VLM MUST enter while Wave 1's fusion is still running in the background!
            assert wave1_fusion_running.is_set()
            wave2_vlm_entered.set()
        out = {}
        dummy_img = Image.new("RGB", (20, 20), "white")
        for pno in pnos:
            res = PageOcrResult(
                text=f"raw_p{pno}",
                detected_page_number=pno - 1,
                ended_with_hyphen=False,
            )
            out[pno] = res
            if defer_putuk_fusion_out is not None:
                defer_putuk_fusion_out.append((pno, res, dummy_img, []))
        events.append(f"vlm_end:{pnos}")
        return out

    async def _fake_fusion_wave(targets, **kwargs):
        pnos = [t[0] for t in targets]
        events.append(f"fuse_start:{pnos}")
        if pnos == [2, 3]:
            wave1_fusion_running.set()
            await asyncio.wait_for(wave2_vlm_entered.wait(), timeout=2.0)
        for pno, res, _img, _regs in targets:
            res.text = f"healed_p{pno}"
        events.append(f"fuse_end:{pnos}")

    with (
        patch("backfill.get_recognition_predictor", new=AsyncMock(return_value="pred")),
        patch("backfill.ocr_prepared_wave_with_meta", side_effect=_fake_wave_vlm),
        patch("backfill.apply_putuk_fusion_wave_async", side_effect=_fake_fusion_wave),
    ):
        entry = await backfill.backfill_single_book(
            "b-pipelined", client, tmp_path, concurrency=2
        )

    assert entry["ocrd_pages"] == 4
    assert entry["failed_pages"] == 0
    # Prove Wave 2 VLM started BEFORE Wave 1 fusion finished (overlap!)
    assert events.index("vlm_start:[4, 5]") < events.index("fuse_end:[2, 3]")
    # Prove every page still received its Pütük-healed text in exact order
    sent_pages = client.replace_book_ocr.call_args.args[1]
    assert [p.text for p in sent_pages[1:]] == [
        "healed_p2",
        "healed_p3",
        "healed_p4",
        "healed_p5",
    ]


@pytest.mark.asyncio
async def test_acquire_surya_gpu_lock_falls_back_cleanly_on_fuse_enosys(tmp_path: Path):
    import errno
    import fcntl as real_fcntl

    fallback_lock = tmp_path / "local-tmp-gpu.lock"
    orig_flock = real_fcntl.flock
    calls = []

    def _fake_flock(fd, op):
        calls.append(op)
        # First lock attempt (on simulated Drive FUSE mount) raises ENOSYS
        if len(calls) == 1:
            raise OSError(errno.ENOSYS, "Function not implemented")
        return orig_flock(fd, op)

    with (
        patch("backfill._fallback_local_gpu_lock_path", return_value=fallback_lock),
        patch("backfill.fcntl.flock", side_effect=_fake_flock),
    ):
        async with backfill.acquire_surya_gpu_lock_async(tmp_path / "drive-fuse") as lp:
            assert lp == fallback_lock


def test_resolve_onnx_providers_defaults_to_cpu_and_supports_explicit_cuda(monkeypatch):
    from engine.putuk_onnx import _resolve_onnx_providers

    fake_ort_cuda = MagicMock()
    fake_ort_cuda.get_available_providers.return_value = [
        "CUDAExecutionProvider",
        "CPUExecutionProvider",
    ]
    monkeypatch.delenv("KITABIM_PUTUK_ONNX_PROVIDER", raising=False)
    assert _resolve_onnx_providers(fake_ort_cuda) == ["CPUExecutionProvider"]

    monkeypatch.setenv("KITABIM_PUTUK_ONNX_PROVIDER", "auto")
    assert _resolve_onnx_providers(fake_ort_cuda) == ["CPUExecutionProvider"]

    monkeypatch.setenv("KITABIM_PUTUK_ONNX_PROVIDER", "cuda")
    providers = _resolve_onnx_providers(fake_ort_cuda)
    assert providers[0][0] == "CUDAExecutionProvider"
    assert providers[1] == "CPUExecutionProvider"

    monkeypatch.setenv("KITABIM_PUTUK_ONNX_PROVIDER", "cpu")
    assert _resolve_onnx_providers(fake_ort_cuda) == ["CPUExecutionProvider"]


def test_putuk_cuda_failure_auto_falls_back_to_cpu_session(monkeypatch):
    import numpy as np
    from engine.putuk_onnx import PutukLineRecognizer

    cuda_sess = MagicMock()
    cuda_sess.get_providers.return_value = [
        "CUDAExecutionProvider",
        "CPUExecutionProvider",
    ]
    cuda_sess.run.side_effect = RuntimeError(
        "CUDA failure 700: an illegal memory access was encountered"
    )

    cpu_sess = MagicMock()
    cpu_sess.get_providers.return_value = ["CPUExecutionProvider"]
    expected_out = np.zeros((1, 8, 130), dtype=np.float32)
    cpu_sess.run.return_value = [expected_out]

    rec = PutukLineRecognizer.__new__(PutukLineRecognizer)
    rec._model_path = "/tmp/fake_putukcnn48.onnx"
    rec._sess_options = MagicMock()
    rec._run_lock = __import__("threading").Lock()
    rec.session = cuda_sess
    rec.input_name = "input"
    rec.output_name = "output"

    import onnxruntime as ort

    monkeypatch.setattr(ort, "InferenceSession", lambda *a, **kw: cpu_sess)
    res = rec._run_session(np.zeros((1, 3, 48, 96), dtype=np.float32))
    assert res is expected_out
    assert rec.session is cpu_sess
    assert cpu_sess.run.call_count == 1


def test_resolve_config_path_honors_arg_and_env(monkeypatch, tmp_path: Path):
    import main as main_mod

    env_tok = tmp_path / "env-token.json"
    arg_tok = tmp_path / "arg-token.json"
    monkeypatch.setenv("KITABIM_TOKEN_PATH", str(env_tok))
    assert main_mod._resolve_config_path() == env_tok
    assert main_mod._resolve_config_path(arg_tok) == arg_tok
