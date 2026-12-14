from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import fitz
import pytest

from engine.putuk_onnx import RecognizedLine
import heal as heal_mod
import main as main_mod


def _make_pdf(dest: Path, num_pages: int = 4) -> Path:
    doc = fitz.open()
    for _ in range(num_pages):
        p = doc.new_page(width=400, height=520)
        p.draw_rect(fitz.Rect(40, 60, 360, 400), fill=(0, 0, 0))
    doc.save(dest)
    doc.close()
    return dest


def _line(text: str, conf: float = 0.99) -> RecognizedLine:
    return RecognizedLine(
        text=text,
        char_confs=tuple([conf] * len(text)),
        bbox=(45, 70, 355, 110),
        det_score=0.98,
    )


@pytest.mark.asyncio
async def test_heal_single_book_submits_only_modified_pages_and_preserves_protected(
    tmp_path: Path,
):
    book_id = "book_heal_1"
    pdf_src = _make_pdf(tmp_path / "src.pdf", num_pages=4)

    existing_pages = [
        # Page 1: Cover page -> must stay skipped=True
        {"pageNumber": 1, "text": "كىتاب مۇقاۋىسى", "isToc": False},
        # Page 2: Body page with OOV `مۇرىسى` + Tier-3 dispute `ئىمنىغا` -> modified, skipped=False
        {
            "pageNumber": 2,
            "text": (
                "## بىرىنچى باب\n\n"
                "ئۇنىك مۇرىسى ئاغرىپ، ئىمنىغا يازدى. ئۇنىڭ مۈرىسى ساقايدى، "
                "ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى."
            ),
            "isToc": False,
            "detectedPageNumber": 5,
        },
        # Page 3: Formatted pipe-table ToC page with OOV `مۇرىسى` -> healed in-place preserving pipes & page numbers!
        {
            "pageNumber": 3,
            "text": "## مۇندەرىجە\n\n| بىرىنچى باب: مۇرىسى | 5 |\n| ئىككىنچى باب | 20 |",
            "isToc": True,
            "updatedBy": "editor@kitabim.ai",
        },
        # Page 4: Body page with `updatedBy` set -> must NOT be blocked by `updatedBy`; clean so skipped=True
        {
            "pageNumber": 4,
            "text": (
                "ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى. "
                "ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى."
            ),
            "isToc": False,
            "detectedPageNumber": 7,
            "updatedBy": "editor@kitabim.ai",
        },
    ]

    client = MagicMock()
    client.base_url = "https://kitabim.ai/api"
    client.get_book.return_value = {
        "id": book_id,
        "title": "تېست كىتاب",
        "totalPages": 4,
        "ocrVersion": "surya-2.5-v2",
    }
    client.get_book_pages.return_value = existing_pages

    def _dl_pdf(bid: str, dest: Path):
        dest.write_bytes(pdf_src.read_bytes())
        return dest

    client.download_book_pdf.side_effect = _dl_pdf
    client.replace_book_ocr.return_value = {
        "pagesUpdated": 2,
        "pagesUnchanged": 2,
        "backupUri": "backups/ocr_pre_backfill/book_heal_1.jsonl.gz",
    }

    lexicon = {
        "مۇندەرىجە",
        "بىرىنچى",
        "ئىككىنچى",
        "باب",
        "ئۇنىڭ",
        "مورىسى",
        "مۈرىسى",
        "ئاغرىپ",
        "ئاغرىدى",
        "ئىمنىغا",
        "ئىمىنغا",
        "يازدى",
        "ساقايدى",
    }

    class FakeDetector:
        def detect(self, img):
            return [(45, 70, 355, 110, 0.99)]

    call_idx = {"n": 0}

    class FakeRecognizer:
        def recognize_boxes(self, img, boxes):
            call_idx["n"] += 1
            if call_idx["n"] == 2:
                return [
                    _line("مۇندەرىجە"),
                    _line("بىرىنچى باب مۈرىسى .... 5"),
                    _line("ئىككىنچى باب .... 20"),
                ]
            return [
                _line("بىرىنچى باب"),
                _line(
                    "ئۇنىڭ مۈرىسى ئاغرىپ، ئىمىنغا يازدى. ئۇنىڭ مۈرىسى ساقايدى، "
                    "ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى."
                ),
            ]

    class FakeTieBreaker:
        total_calls = 1
        total_input_tokens = 120
        total_output_tokens = 20
        model_name = "gemini-3.5-flash-lite"

        def __init__(self, model_name: str = "gemini-3.5-flash-lite"):
            self.model_name = model_name

        def resolve_slots(self, slots):
            return {s.slot_id: "ئىمىنغا" for s in slots if s.base_norm == "ئىمنىغا"}

    with (
        patch("heal.get_rfdetr_detector", return_value=FakeDetector()),
        patch("heal.get_putuk_recognizer", return_value=FakeRecognizer()),
        patch("heal.GeminiSlotTieBreaker", FakeTieBreaker),
    ):
        audit = await heal_mod.heal_single_book(
            book_id,
            client,
            tmp_path / "work",
            valid_words=lexicon,
            llm_tiebreak=True,
            workers=1,
        )

    assert (
        audit["pages_rendered"] == 3
    )  # Pages 2, 3 (ToC), and 4 rendered; only Page 1 cover skipped!
    assert audit["pages_modified"] == 2  # Page 2 body + Page 3 pipe-ToC healed!
    assert audit["structural_mismatches"] == 0
    assert (
        audit["total_word_heals"] == 4
    )  # 3 on Page 2 + `مۇرىسى->مۈرىسى` on Page 3 ToC!

    client.replace_book_ocr.assert_called_once()
    call_args, call_kwargs = client.replace_book_ocr.call_args
    submitted_pages = call_args[1]
    assert len(submitted_pages) == 4
    assert call_kwargs["ocr_version"] == heal_mod.PUTUK_HEALED_OCR_VERSION
    assert call_kwargs["force_overwrite_manual"] is True

    # Page 1 and 4 are skipped=True; Pages 2 and 3 (ToC) have skipped=False!
    assert [p.skipped for p in submitted_pages] == [True, False, False, True]
    assert submitted_pages[1].detected_page_number == 5
    assert submitted_pages[1].text == (
        "## بىرىنچى باب\n\n"
        "ئۇنىڭ مۈرىسى ئاغرىپ، ئىمىنغا يازدى. ئۇنىڭ مۈرىسى ساقايدى، "
        "ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى."
    )
    assert submitted_pages[2].is_toc is True
    assert submitted_pages[2].text == (
        "## مۇندەرىجە\n\n| بىرىنچى باب: مۈرىسى | 5 |\n| ئىككىنچى باب | 20 |"
    )
    assert heal_mod.clean_toc_pipe_row_leaders(
        "# مۇندەرىجە\n\n|تۆتىنچى باب كۈچ سىنىشىشتىن كېيىن...... | 51 |\n|ئالتىنچى باب قۇياش... | 81 |"
    ) == (
        "# مۇندەرىجە\n\n| تۆتىنچى باب كۈچ سىنىشىشتىن كېيىن | 51 |\n| ئالتىنچى باب قۇياش | 81 |"
    )


@pytest.mark.asyncio
async def test_heal_scope_oov_only_skips_rendering_clean_pages(tmp_path: Path):
    book_id = "book_oov_scope"
    pdf_src = _make_pdf(tmp_path / "src.pdf", num_pages=3)

    existing_pages = [
        {"pageNumber": 1, "text": "مۇقاۋا", "isToc": False},
        {
            "pageNumber": 2,
            "text": (
                "ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى. "
                "ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى."
            ),
            "isToc": False,
        },  # 0 OOV words!
        {
            "pageNumber": 3,
            "text": (
                "ئۇنىك مۇرىسى ئاغرىدى، ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى. "
                "ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى."
            ),
            "isToc": False,
        },  # Has OOV words!
    ]
    client = MagicMock()
    client.base_url = "https://kitabim.ai/api"
    client.get_book.return_value = {"id": book_id, "title": "تېست", "totalPages": 3}
    client.get_book_pages.return_value = existing_pages
    client.download_book_pdf.side_effect = lambda bid, d: (
        d.write_bytes(pdf_src.read_bytes()),
        d,
    )[1]

    lexicon = {"ئۇنىڭ", "مورىسى", "مۈرىسى", "ساقايدى", "ئاغرىدى"}

    det_calls = {"n": 0}

    class FakeDetector:
        def detect(self, img):
            det_calls["n"] += 1
            return [(45, 70, 355, 110, 0.99)]

    class FakeRecognizer:
        def recognize_boxes(self, img, boxes):
            return [
                _line(
                    "ئۇنىڭ مۈرىسى ئاغرىدى، ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى. "
                    "ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى."
                )
            ]

    with (
        patch("heal.get_rfdetr_detector", return_value=FakeDetector()),
        patch("heal.get_putuk_recognizer", return_value=FakeRecognizer()),
    ):
        audit = await heal_mod.heal_single_book(
            book_id,
            client,
            tmp_path / "work",
            scope="oov-only",
            dry_run=True,
            valid_words=lexicon,
            llm_tiebreak=False,
        )

    # Page 2 had 0 OOV words, so ONLY Page 3 was rendered! And dry_run=True never called replace_book_ocr!
    assert det_calls["n"] == 1
    assert audit["pages_rendered"] == 1
    assert audit["pages_modified"] == 1
    client.replace_book_ocr.assert_not_called()


@pytest.mark.asyncio
async def test_run_heal_filters_surya_v2_candidates_by_default(tmp_path: Path):
    client = MagicMock()
    client.get_backfill_candidates.return_value = {
        "pendingIndexBooks": 0,
        "candidates": [
            {
                "id": "legacy_1",
                "title": "Legacy",
                "totalPages": 50,
                "ocrVersion": "easyocr-v1",
            },
            {
                "id": "surya_1",
                "title": "Surya Book",
                "totalPages": 80,
                "ocrVersion": "surya-2.5-v2",
            },
            {
                "id": "done_1",
                "title": "Already Healed",
                "totalPages": 90,
                "ocrVersion": heal_mod.PUTUK_HEALED_OCR_VERSION,
            },
        ],
    }

    res = await heal_mod.run_heal(client, tmp_path, dry_run=True)
    assert [r["book_id"] for r in res] == ["surya_1"]

    res_all = await heal_mod.run_heal(client, tmp_path, dry_run=True, all_versions=True)
    assert [r["book_id"] for r in res_all] == ["legacy_1", "surya_1"]


def test_main_cli_heal_subcommand_parses_and_dispatches():
    parser = main_mod.build_parser()
    args = parser.parse_args(
        [
            "heal",
            "--book-id",
            "960af8ffa115",
            "--scope",
            "oov-only",
            "--dry-run",
            "--no-llm-tiebreak",
            "--workers",
            "2",
        ]
    )
    assert args.command == "heal"
    assert args.book_id == "960af8ffa115"
    assert args.scope == "oov-only"
    assert args.dry_run is True
    assert args.no_llm_tiebreak is True
    assert args.workers == 2


@pytest.mark.asyncio
async def test_heal_single_book_isolates_jbig2_render_error_and_completes_book(
    tmp_path: Path,
):
    book_id = "book_jbig2"
    pdf_src = _make_pdf(tmp_path / "src.pdf", num_pages=4)

    existing_pages = [
        {"pageNumber": 1, "text": "مۇقاۋا", "isToc": False},
        # Page 2: Already marked `[OCR Error: ...]` from Surya backfill -> skipped without rendering
        {
            "pageNumber": 2,
            "text": "[OCR Error: code=3: cannot decode jbig2 globals]",
            "isToc": False,
        },
        # Page 3: Throws JBIG2 error at render time -> isolated, existing text preserved
        {
            "pageNumber": 3,
            "text": (
                "ئۇنىك مۇرىسى ئاغرىدى، ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى. "
                "ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى."
            ),
            "isToc": False,
        },
        # Page 4: Clean renderable body page with OOV -> healed and submitted!
        {
            "pageNumber": 4,
            "text": (
                "ئۇنىك مۇرىسى ئاغرىدى، ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى. "
                "ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى."
            ),
            "isToc": False,
        },
    ]

    client = MagicMock()
    client.base_url = "https://kitabim.ai/api"
    client.get_book.return_value = {"id": book_id, "title": "تېست", "totalPages": 4}
    client.get_book_pages.return_value = existing_pages
    client.download_book_pdf.side_effect = lambda bid, d: (
        d.write_bytes(pdf_src.read_bytes()),
        d,
    )[1]
    client.replace_book_ocr.return_value = {"pagesUpdated": 1, "pagesUnchanged": 3}

    lexicon = {"ئۇنىڭ", "مورىسى", "مۈرىسى", "ساقايدى", "ئاغرىدى"}

    def _fake_render(doc, pno, preprocess=False):
        if pno == 3:
            raise RuntimeError("code=3: cannot decode jbig2 globals")
        from PIL import Image

        return Image.new("RGB", (400, 520), color=(255, 255, 255))

    class FakeDetector:
        def detect(self, img):
            return [(45, 70, 355, 110, 0.99)]

    class FakeRecognizer:
        def recognize_boxes(self, img, boxes):
            return [
                _line(
                    "ئۇنىڭ مۈرىسى ئاغرىدى، ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى. "
                    "ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى، ئۇنىڭ مۈرىسى ساقايدى."
                )
            ]

    with (
        patch("heal.render_pdf_page_pil", side_effect=_fake_render),
        patch("heal.get_rfdetr_detector", return_value=FakeDetector()),
        patch("heal.get_putuk_recognizer", return_value=FakeRecognizer()),
    ):
        audit = await heal_mod.heal_single_book(
            book_id,
            client,
            tmp_path / "work",
            valid_words=lexicon,
            llm_tiebreak=False,
            workers=2,
        )

    assert audit["render_errors"] == 1
    assert (
        audit["pages_rendered"] == 1
    )  # Page 4 rendered; Page 3 counted in render_errors; Page 2 skipped!
    assert audit["pages_modified"] == 1
    submitted = client.replace_book_ocr.call_args.args[1]
    assert [p.skipped for p in submitted] == [True, True, True, False]
    assert "ئۇنىڭ مۈرىسى ئاغرىدى" in submitted[3].text


@pytest.mark.asyncio
async def test_heal_single_book_recovers_merged_rtl_paragraphs_and_words(
    tmp_path: Path,
):
    book_id = "book_para_heal"
    pdf_src = _make_pdf(tmp_path / "src.pdf", num_pages=2)

    existing_pages = [
        {"pageNumber": 1, "text": "مۇقاۋا", "isToc": False},
        {
            "pageNumber": 2,
            "text": (
                "ئۇنىك مۇرىسى ئاغرىپ تۇراتتى، دەپ جاۋاب بەردى ئۇ. "
                "— سەن قەيەرگە ماڭدىڭ؟ — مەن بازارغا ماڭدىم."
            ),
            "isToc": False,
        },
    ]

    client = MagicMock()
    client.base_url = "https://kitabim.ai/api"
    client.get_book.return_value = {"id": book_id, "title": "تېست", "totalPages": 2}
    client.get_book_pages.return_value = existing_pages
    client.download_book_pdf.side_effect = lambda bid, d: (
        d.write_bytes(pdf_src.read_bytes()),
        d,
    )[1]
    client.replace_book_ocr.return_value = {"pagesUpdated": 1, "pagesUnchanged": 1}

    lexicon = {
        "ئۇنىڭ",
        "مورىسى",
        "مۈرىسى",
        "ئاغرىپ",
        "تۇراتتى",
        "دەپ",
        "جاۋاب",
        "بەردى",
        "ئۇ",
        "سەن",
        "قەيەرگە",
        "ماڭدىڭ",
        "مەن",
        "بازارغا",
        "ماڭدىم",
    }

    class FakeDetector:
        def detect(self, img):
            return [
                (45, 80, 350, 108, 0.99),
                (190, 116, 350, 144, 0.99),
                (140, 152, 310, 180, 0.99),
                (130, 188, 310, 216, 0.99),
            ]

    class FakeRecognizer:
        def recognize_boxes(self, img, boxes):
            return [
                RecognizedLine(
                    text="ئۇنىڭ مۈرىسى ئاغرىپ تۇراتتى،",
                    char_confs=tuple([0.99] * 28),
                    bbox=(45, 80, 350, 108),
                ),
                RecognizedLine(
                    text="دەپ جاۋاب بەردى ئۇ.",
                    char_confs=tuple([0.99] * 19),
                    bbox=(190, 116, 350, 144),
                ),
                RecognizedLine(
                    text="— سەن قەيەرگە ماڭدىڭ؟",
                    char_confs=tuple([0.99] * 21),
                    bbox=(140, 152, 310, 180),
                ),
                RecognizedLine(
                    text="— مەن بازارغا ماڭدىم.",
                    char_confs=tuple([0.99] * 21),
                    bbox=(130, 188, 310, 216),
                ),
            ]

    with (
        patch("heal.get_rfdetr_detector", return_value=FakeDetector()),
        patch("heal.get_putuk_recognizer", return_value=FakeRecognizer()),
    ):
        audit = await heal_mod.heal_single_book(
            book_id,
            client,
            tmp_path / "work",
            valid_words=lexicon,
            llm_tiebreak=False,
            workers=1,
        )

    assert audit["structural_mismatches"] == 0
    assert audit["paragraph_splits"] == 2
    assert audit["total_word_heals"] == 2
    assert audit["pages_modified"] == 1

    submitted = client.replace_book_ocr.call_args.args[1]
    assert submitted[1].text == (
        "ئۇنىڭ مۈرىسى ئاغرىپ تۇراتتى، دەپ جاۋاب بەردى ئۇ.\n\n"
        "— سەن قەيەرگە ماڭدىڭ؟\n\n"
        "— مەن بازارغا ماڭدىم."
    )
