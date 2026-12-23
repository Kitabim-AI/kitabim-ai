from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import fitz
import pytest

import batch_ocr
import main
from engine.recognize import PageOcrResult


def _make_pdf(path: Path, num_pages: int = 3) -> Path:
    doc = fitz.open()
    for i in range(num_pages):
        page = doc.new_page()
        page.insert_text((72, 72), f"Page {i + 1}")
    doc.save(path)
    doc.close()
    return path


def test_discover_input_pdfs_filters_and_sorts(tmp_path: Path):
    (tmp_path / ".hidden.pdf").write_bytes(b"x")
    (tmp_path / "notes.txt").write_text("hi", encoding="utf-8")
    (tmp_path / "b.PDF").write_bytes(b"x")
    (tmp_path / "a.pdf").write_bytes(b"x")

    found = batch_ocr.discover_input_pdfs(tmp_path)
    assert [p.name for p in found] == ["a.pdf", "b.PDF"]


@pytest.mark.asyncio
async def test_run_batch_new_books_ocrs_pushes_and_skips_uploaded(tmp_path: Path):
    input_dir = tmp_path / "input"
    input_dir.mkdir()
    _make_pdf(input_dir / "book_a.pdf", num_pages=3)
    _make_pdf(input_dir / "book_b.pdf", num_pages=2)
    work_root = tmp_path / "work"

    pushed: list[tuple[str, list, str, str]] = []

    mock_client = MagicMock()
    mock_client.config_path = tmp_path / "token.json"
    mock_client.base_url = "https://kitabim.ai/api"
    mock_client.get_backfill_candidates.return_value = {"pendingIndexBooks": 0}

    def _fake_push(pdf_path, pages, filename=None, ocr_version=None):
        pushed.append((pdf_path.name, pages, filename, ocr_version))
        return {"bookId": f"new-{pdf_path.stem}"}

    mock_client.push_new_book.side_effect = _fake_push

    async def _fake_prepare(doc, page_nums, doc_lock, max_parallel_pages=4):
        return [(pno, None) for pno in page_nums]

    async def _fake_ocr_wave(
        doc,
        prepared_wave,
        predictor,
        doc_lock=None,
        timeout=None,
        max_parallel_pages=4,
        defer_putuk_fusion_out=None,
    ):
        assert doc_lock is not None
        with doc_lock:
            pass
        if defer_putuk_fusion_out is not None:
            defer_putuk_fusion_out.append("dummy_target")
        return {
            pno: PageOcrResult(
                text=f"مەزمۇن {pno}",
                detected_page_number=str(pno),
                ended_with_hyphen=False,
            )
            for pno, _ in prepared_wave
        }

    fuse_mock = AsyncMock()

    with (
        patch.object(
            batch_ocr, "get_recognition_predictor", AsyncMock(return_value="pred")
        ),
        patch.object(batch_ocr, "prepare_page_wave_async", _fake_prepare),
        patch.object(batch_ocr, "ocr_prepared_wave_with_meta", _fake_ocr_wave),
        patch.object(batch_ocr, "apply_putuk_fusion_wave_async", fuse_mock),
        patch.object(batch_ocr, "is_wave_batching_enabled", return_value=True),
        patch.object(batch_ocr, "apply_cross_page_dehyphenation", return_value=1),
    ):
        res1 = await batch_ocr.run_batch_new_books(
            input_dir,
            mock_client,
            work_root,
            concurrency=4,
            ocr_version="surya-2.5-v2+putuk-2.3",
        )
        assert len(res1) == 2
        assert [r["filename"] for r in res1] == ["book_a.pdf", "book_b.pdf"]
        assert [r["book_id"] for r in res1] == ["new-book_a", "new-book_b"]
        assert fuse_mock.await_count == 2
        assert pushed[0][0] == "book_a.pdf"
        assert pushed[0][3] == "surya-2.5-v2+putuk-2.3"
        assert pushed[0][1][0].skipped is True  # cover page 1 skipped
        assert pushed[0][1][1].text == "مەزمۇن 2"

        # Second run skips already-uploaded PDFs in uploaded_books.json
        res2 = await batch_ocr.run_batch_new_books(
            input_dir,
            mock_client,
            work_root,
            concurrency=4,
            ocr_version="surya-2.5-v2+putuk-2.3",
        )
        assert res2 == []
        assert len(pushed) == 2


def test_main_batch_new_cli_dispatch(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("KITABIM_BASE_URL", "https://kitabim.ai/api")
    monkeypatch.setenv("KITABIM_WORK_DIR", str(tmp_path / "work"))
    called: dict = {}

    async def _fake_run(input_dir, client, work_root, **kwargs):
        called["input_dir"] = input_dir
        called["dry_run"] = kwargs.get("dry_run")
        called["limit"] = kwargs.get("limit")
        return []

    import sys as _sys

    with (
        patch("batch_ocr.run_batch_new_books", _fake_run),
        patch.object(
            _sys,
            "argv",
            [
                "main.py",
                "batch-new",
                "--input-dir",
                str(tmp_path),
                "--dry-run",
                "--limit",
                "5",
            ],
        ),
    ):
        main.main()

    assert called["input_dir"] == tmp_path
    assert called["dry_run"] is True
    assert called["limit"] == 5
