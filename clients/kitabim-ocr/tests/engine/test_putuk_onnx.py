from __future__ import annotations

import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import fitz
from PIL import Image
import pytest

from engine import config as cfg
from engine import recognize as rec_svc
from engine.putuk_onnx import (
    OpticalWitnessAligner,
    RecognizedLine,
    assign_lines_to_regions,
)


def _make_line(
    text: str,
    conf: float = 0.99,
    bbox: tuple[int, int, int, int] = (50, 50, 450, 80),
) -> RecognizedLine:
    return RecognizedLine(
        text=text,
        char_confs=tuple([conf] * len(text)),
        bbox=bbox,
        det_score=0.95,
    )


def _surya_block(
    label: str,
    html: str,
    reading_order: int,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    confidence: float = 0.96,
):
    return SimpleNamespace(
        label=label,
        html=html,
        reading_order=reading_order,
        polygon=[[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
        bbox=[x0, y0, x1, y1],
        confidence=confidence,
        skipped=False,
        error=False,
    )


def test_assign_lines_to_regions_prevents_2page_spread_interleaving_and_orders_footnotes():
    # Simulated 2-column / 2-page RTL spread:
    # Region 0: Right page body (x: 520..950, y: 80..700)
    # Region 1: Left page body  (x: 50..480,  y: 80..700)
    # Region 2: Footnote on right page (x: 520..950, y: 740..820)
    regions = [
        (520.0, 80.0, 950.0, 700.0),
        (50.0, 80.0, 480.0, 700.0),
        (520.0, 740.0, 950.0, 820.0),
    ]

    raw_detected_lines = [
        (530, 20, 940, 48, 0.95),  # Running header outside all regions -> dropped
        (60, 100, 470, 132, 0.98),  # Left col line 1
        (530, 102, 940, 134, 0.99),  # Right col line 1
        (60, 150, 470, 182, 0.97),  # Left col line 2
        (530, 152, 940, 184, 0.99),  # Right col line 2
        (530, 755, 930, 785, 0.96),  # Right footnote line
        (
            480,
            860,
            520,
            890,
            0.90,
        ),  # Isolated footer page number outside regions -> dropped
    ]

    assigned = assign_lines_to_regions(raw_detected_lines, regions)
    # Expected order:
    # 1. All lines of Region 0 (right column: y=102, then y=152)
    # 2. All lines of Region 1 (left column: y=100, then y=150)
    # 3. All lines of Region 2 (footnote: y=755)
    assert [(b[0], b[1], b[5]) for b in assigned] == [
        (530, 102, 0),
        (530, 152, 0),
        (60, 100, 1),
        (60, 150, 1),
        (530, 755, 2),
    ]


def test_putuk_config_env_toggles(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("KITABIM_OCR_PUTUK_FUSION", raising=False)
    monkeypatch.delenv("OCR_PUTUK_FUSION", raising=False)
    assert cfg.is_putuk_fusion_enabled() is True

    monkeypatch.setenv("KITABIM_OCR_PUTUK_FUSION", "false")
    assert cfg.is_putuk_fusion_enabled() is False

    monkeypatch.setenv("KITABIM_OCR_PUTUK_LINE_DETECTOR", "surya")
    assert cfg.get_putuk_line_detector_mode() == "surya"
    monkeypatch.setenv("KITABIM_OCR_PUTUK_LINE_DETECTOR", "invalid")
    assert cfg.get_putuk_line_detector_mode() == "rfdetr"

    monkeypatch.delenv("KITABIM_OCR_PUTUK_LLM_TIEBREAK", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "")
    assert cfg.is_putuk_llm_tiebreak_enabled() is False
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    assert cfg.is_putuk_llm_tiebreak_enabled() is True
    monkeypatch.setenv("KITABIM_OCR_PUTUK_LLM_TIEBREAK", "0")
    assert cfg.is_putuk_llm_tiebreak_enabled() is False


def test_should_run_putuk_fusion_predictor_detection(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("KITABIM_OCR_PUTUK_FUSION", raising=False)
    monkeypatch.delenv("OCR_PUTUK_FUSION", raising=False)

    # Plain mock / lambda predictor in unit tests -> skipped automatically
    assert rec_svc._should_run_putuk_fusion(lambda imgs, full_page=True: []) is False
    assert rec_svc._should_run_putuk_fusion(MagicMock()) is False

    # Fake class pretending to come from `surya.recognition` -> enabled automatically
    FakeSuryaCls = type("RecognitionPredictor", (), {"__module__": "surya.recognition"})
    assert rec_svc._should_run_putuk_fusion(FakeSuryaCls()) is True

    # Explicit env override forces fusion on or off regardless of predictor type
    monkeypatch.setenv("KITABIM_OCR_PUTUK_FUSION", "true")
    assert rec_svc._should_run_putuk_fusion(MagicMock()) is True
    monkeypatch.setenv("KITABIM_OCR_PUTUK_FUSION", "0")
    assert rec_svc._should_run_putuk_fusion(FakeSuryaCls()) is False


@pytest.mark.asyncio
async def test_ocr_page_with_meta_block_scoped_putuk_fusion_and_raw_image(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("KITABIM_OCR_PUTUK_FUSION", "true")
    monkeypatch.setenv("KITABIM_OCR_PUTUK_LLM_TIEBREAK", "true")

    doc = fitz.open()
    page = doc.new_page(width=400, height=550)
    page.draw_rect(fitz.Rect(40, 60, 360, 420), fill=(0, 0, 0))

    # Surya returns:
    # - discarded PageHeader at y=10..40
    # - SectionHeader `# بىرىنچى باب` at y=60..100
    # - Text with OOV `مۇرىسى` + valid-word dispute `ئىمنىغا` + `پارلىق` at y=120..260
    # - Footnote `① ئىزاھات` at y=440..490
    def _fake_surya(images, full_page=True):
        blocks = [
            _surya_block("PageHeader", "<p>15</p>", 0, 180, 10, 220, 40),
            _surya_block("SectionHeader", "<h2>بىرىنچى باب</h2>", 1, 80, 60, 320, 100),
            _surya_block(
                "Text",
                "<p>ئۇنىك مۇرىسى ئاغرىپ، ئىمنىغا يازغان پارلىق شادلىقىم.</p>",
                2,
                40,
                120,
                360,
                260,
            ),
            _surya_block("Footnote", "<p>① ئىزاھات</p>", 3, 40, 440, 300, 490),
        ]
        return [SimpleNamespace(blocks=blocks)]

    lexicon = {
        "بىرىنچى",
        "باب",
        "ئۇنىڭ",
        "مورىسى",
        "مۈرىسى",
        "ئاغرىپ",
        "ئىمنىغا",
        "ئىمىنغا",
        "يازغان",
        "پارلىق",
        "يارلىق",
        "بارلىق",
        "شادلىقىم",
        "ئىزاھات",
    }

    captured_images: list[Image.Image] = []
    captured_boxes: list[list] = []

    class FakeDetector:
        def detect(self, img: Image.Image):
            captured_images.append(img)
            return [
                (
                    180,
                    12,
                    220,
                    38,
                    0.92,
                ),  # Header box outside valid_blocks -> must be filtered out!
                (85, 65, 315, 95, 0.99),  # Heading line inside SectionHeader
                (45, 135, 355, 175, 0.98),  # Body line inside Text
                (45, 445, 295, 480, 0.97),  # Footnote line inside Footnote
            ]

    class FakeRecognizer:
        def recognize_boxes(self, img: Image.Image, boxes):
            captured_boxes.append(list(boxes))
            return [
                _make_line("بىرىنچى باب", 0.99, (85, 65, 315, 95)),
                _make_line(
                    "ئۇنىڭ مۈرىسى ئاغرىپ، ئىمىنغا يازغان يارلىق شادلىقىم.",
                    0.97,
                    (45, 135, 355, 175),
                ),
                _make_line("① ئىزاھات", 0.99, (45, 445, 295, 480)),
            ]

    class FakeTieBreaker:
        def __init__(self, model_name: str = "gemini-3.5-flash-lite"):
            self.model_name = model_name

        def resolve_slots(self, slots):
            out = {}
            for s in slots:
                if s.base_norm == "ئىمنىغا":
                    out[s.slot_id] = "ئىمىنغا"
                elif s.base_norm == "پارلىق":
                    assert "بارلىق" in s.candidates
                    out[s.slot_id] = "بارلىق"
            return out

    # Sentinel marker on preprocessed image to prove Pütük receives `raw_image`, NOT `preprocessed`
    orig_prep = rec_svc._preprocess_rendered_image

    def _marked_prep(img: Image.Image) -> Image.Image:
        out = orig_prep(img)
        out.info["preprocessed_for_surya"] = True
        return out

    with (
        patch("engine.recognize._is_phantom_bleed_through_block", return_value=False),
        patch("engine.recognize._preprocess_rendered_image", side_effect=_marked_prep),
        patch("engine.putuk_onnx.get_rfdetr_detector", return_value=FakeDetector()),
        patch("engine.putuk_onnx.get_putuk_recognizer", return_value=FakeRecognizer()),
        patch("engine.putuk_onnx.GeminiSlotTieBreaker", FakeTieBreaker),
    ):
        res = await rec_svc.ocr_page_with_meta(
            page,
            _fake_surya,
            valid_words=lexicon,
        )
    doc.close()

    # 1. Verify raw unpreprocessed image was passed to Pütük ONNX
    assert len(captured_images) == 1
    assert captured_images[0].info.get("preprocessed_for_surya") is None

    # 2. Verify discarded PageHeader line box (180, 12, 220, 38) was excluded by assign_lines_to_regions
    assert len(captured_boxes) == 1
    assert len(captured_boxes[0]) == 3

    # 3. Verify structure + Tier-1 OOV heals + Tier-3 tie-breaks (including 3rd sibling `بارلىق`)
    assert res.detected_page_number == 15
    assert res.text == (
        "## بىرىنچى باب\n\n"
        "ئۇنىڭ مۈرىسى ئاغرىپ، ئىمىنغا يازغان بارلىق شادلىقىم.\n\n"
        "① ئىزاھات"
    )


@pytest.mark.asyncio
async def test_ocr_prepared_wave_batches_disputes_and_survives_tiebreaker_error(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("KITABIM_OCR_PUTUK_FUSION", "true")
    monkeypatch.setenv("KITABIM_OCR_PUTUK_LLM_TIEBREAK", "true")

    doc = fitz.open()
    for _ in range(2):
        p = doc.new_page(width=400, height=500)
        p.draw_rect(fitz.Rect(40, 60, 360, 360), fill=(0, 0, 0))
    doc_lock = threading.Lock()

    prepared = await rec_svc.prepare_page_wave_async(
        doc, [1, 2], doc_lock, max_parallel_pages=2
    )
    assert all(it.raw_image is not None for it in prepared)

    def _fake_wave_surya(images, full_page=True):
        return [
            SimpleNamespace(
                blocks=[
                    _surya_block(
                        "Text",
                        "<p>بۇ بولايدىغان قول ئىدى.</p>",
                        0,
                        40,
                        60,
                        360,
                        180,
                    )
                ]
            ),
            SimpleNamespace(
                blocks=[
                    _surya_block(
                        "Text",
                        "<p>ئۇنىك باش ئاغرىدى-</p>",
                        0,
                        40,
                        240,
                        360,
                        380,
                    )
                ]
            ),
        ]

    lexicon = {
        "بۇ",
        "بولالايدىغان",
        "قول",
        "قۇل",
        "ئىدى",
        "ئۇنىڭ",
        "باش",
        "ياش",
        "ئاغرىدى",
    }

    class FakeDetector:
        def detect(self, img: Image.Image):
            return [
                (45, 70, 355, 120, 0.99),
                (45, 250, 355, 300, 0.99),
            ]

    class FakeRecognizer:
        def recognize_boxes(self, img: Image.Image, boxes):
            # Page 1 scopes to y=60..180 -> box y1=70; Page 2 scopes to y=240..380 -> box y1=250
            assert len(boxes) == 1
            if boxes[0][1] < 200:
                return [
                    _make_line("بۇ بولالايدىغان قۇل ئىدى.", 0.98, (45, 70, 355, 120))
                ]
            return [_make_line("ئۇنىڭ ياش ئاغرىدى-", 0.98, (45, 250, 355, 300))]

    tiebreak_batches: list[int] = []

    class FailingTieBreaker:
        def __init__(self, model_name: str = "gemini-3.5-flash-lite"):
            pass

        def resolve_slots(self, slots):
            # Both pages' disputes (`قول/قۇل` and `باش/ياش`) arrive in a single batched call
            tiebreak_batches.append(len(slots))
            raise RuntimeError("Simulated transient Gemini API 503")

    with (
        patch("engine.recognize._is_phantom_bleed_through_block", return_value=False),
        patch("engine.putuk_onnx.get_rfdetr_detector", return_value=FakeDetector()),
        patch("engine.putuk_onnx.get_putuk_recognizer", return_value=FakeRecognizer()),
        patch("engine.putuk_onnx.GeminiSlotTieBreaker", FailingTieBreaker),
    ):
        outcomes = await rec_svc.ocr_prepared_wave_with_meta(
            doc,
            prepared,
            _fake_wave_surya,
            doc_lock=doc_lock,
            valid_words=lexicon,
        )
    doc.close()

    # Single batched call received 2 slots across the 2-page wave
    assert tiebreak_batches == [2]
    # Despite Gemini 503, wave succeeded cleanly and preserved Tier-1 optical OOV heals + trailing hyphen!
    assert outcomes[1].text == "بۇ بولالايدىغان قول ئىدى."
    assert outcomes[2].text == "ئۇنىڭ باش ئاغرىدى-"
    assert outcomes[2].ended_with_hyphen is True


def test_v2_1_orthography_space_split_and_unverified_oov_dispute_guards():
    from engine.putuk_onnx import _has_plausible_uyghur_orthography

    # 1. Orthography guard blocks smudge artifacts while allowing valid loanwords/names
    assert (
        _has_plausible_uyghur_orthography("ئاشلىانىدى") is False
    )  # invalid `ىا` hiatus
    assert (
        _has_plausible_uyghur_orthography("قارىشتپ") is False
    )  # 3-consonant final cluster `شتپ`
    assert (
        _has_plausible_uyghur_orthography("سەۋەنلېك") is False
    )  # invalid `-لېك` suffix
    assert (
        _has_plausible_uyghur_orthography("خۇاڭتيەندىن") is True
    )  # valid `ۇا` pinyin diphthong
    assert _has_plausible_uyghur_orthography("چەنتۇ") is True

    lexicon = {
        "مەكتۇپتا",
        "مۇنداق",
        "يېزىلغانىدى",
        "مازارگاھ",
        "سانجاق",
        "بولۇپ",
        "تىل",
        "تىغىنى",
        "چەكسە",
    }
    aligner = OpticalWitnessAligner(lexicon)

    # 2. Cross-line faded hyphen (`يېزىلغانى` + `دى`) heals via `hyphen_join` (`يېزىلغانىدى`), NEVER `space_split`;
    #    bound suffix `مازارگاھلار` is NOT split into `مازار گاھلار`;
    #    same-line valid words `سانجاقبولۇپ` ARE split into `سانجاق بولۇپ`;
    #    unverified OOV `تىغىشى` vs `تىغىخى` is deferred to Tier-3 with 1-edit valid sibling `تىغىنى`!
    base_text = "مەكتۇپتا مۇنداق يېزىلغاندى، مازارگاھلار سانجاقبولۇپ تىل تىغىشى چەكسە."
    putuk_lines = [
        _make_line("مەكتۇپتا مۇنداق يېزىلغانى"),
        _make_line("دى، مازار گاھلار سانجاق بولۇپ تىل تىغىخى چەكسە."),
    ]

    t1_text, t1_recs, disputes = aligner.align_and_heal_page_with_disputes(
        base_text,
        putuk_lines,
        defer_unverified_oov_to_disputes=True,
    )
    assert "يېزىلغانىدى" in t1_text
    assert "مازارگاھلار" in t1_text
    assert "سانجاق بولۇپ" in t1_text
    assert "تىغىشى" in t1_text  # deferred to Tier-3!
    assert {r.rule_label for r in t1_recs} == {
        "optical_hyphen_join",
        "optical_space_split",
    }

    oov_slot = next(s for s in disputes if s.base_norm == "تىغىشى")
    assert "تىغىنى" in oov_slot.candidates
    final_text, t3_recs = aligner.apply_resolved_disputes(
        t1_text, disputes, {oov_slot.slot_id: "تىغىنى"}
    )
    assert final_text == (
        "مەكتۇپتا مۇنداق يېزىلغانىدى، مازارگاھلار سانجاق بولۇپ تىل تىغىنى چەكسە."
    )
    assert t3_recs[0].rule_label == "optical_family_tiebreak"


def test_recover_rtl_paragraphs_splits_dialogue_and_narrative_with_skew_and_guards():
    from engine.putuk_onnx import detect_paragraph_start_lines, recover_rtl_paragraphs

    # Simulate a 1.5-degree skewed scan (`+0.025 * y` horizontal drift) where Surya
    # collapsed 5 paragraphs (both `—` dialogues and un-dashed narrative paragraphs,
    # plus a mid-paragraph `، —` attribution continuation and a 2-box split row) into 1 block!
    raw_spec = [
        # Row 0: flush-right continuation from previous page
        (55, 100, 314, 118, "ئۇنىڭدىن كېيىن ئۆزەمگە يېڭى ئېلىپبەدىن بىرنى ئالىمەن،"),
        # Row 1: flush-right end of para 1 (short left)
        (176, 126, 314, 144, "دەپ جاۋاب بەردى ياغاچ قوچاق."),
        # Row 2: indented 1-line dialogue para 2
        (154, 152, 286, 170, "— ئېلىپبەنى ئۆزەڭگە ئالامسەن؟"),
        # Row 3: consecutive indented 1-line dialogue para 3
        (195, 178, 285, 196, "— بۇ نېمە دېگىنىڭ؟"),
        # Row 4: indented narrative para 4 (NO dash!), split across TWO boxes on same baseline!
        (210, 204, 286, 222, "قاغا گېپىنى تۈگىتىپ"),
        (54, 205, 198, 222, "تۇراتتى، مۈشۈك ئۇنى تۇتۇۋالدى."),
        # Row 5: indented dialogue para 5 whose continuation on Row 6 has a mid-sentence `، —`!
        (54, 230, 284, 248, "— بىچارە قاغا، — دېدى پىنوككىئو ۋە مۈشۈككە قاراپ"),
        # Row 6: flush-right continuation with mid-sentence `—` -> MUST NOT split!
        (55, 256, 313, 274, "داۋام قىلدى، — سەن نېمانچە ئۇنىڭغا ۋەھشىيلىك قىلىسەن؟"),
    ]
    skew_slope = 0.025
    skewed_lines = [
        _make_line(
            txt,
            0.98,
            (
                int(round(x1 + skew_slope * (0.5 * (y1 + y2)))),
                y1,
                int(round(x2 + skew_slope * (0.5 * (y1 + y2)))),
                y2,
            ),
        )
        for x1, y1, x2, y2, txt in raw_spec
    ]

    starts = detect_paragraph_start_lines(skewed_lines)
    # Expected paragraph-start line indices: 2, 3, 4 (rightmost box of Row 4, NOT 5!), and 6
    assert starts == {2, 3, 4, 6}

    merged_page = (
        "## بىرىنچى باب\n\n"
        "ئۇنىڭدىن كېيىن ئۆزەمگە يېڭى ئېلىپبەدىن بىرنى ئالىمەن، دەپ جاۋاب بەردى ياغاچ قوچاق. "
        "— ئېلىپبەنى ئۆزەڭگە ئالامسەن؟ — بۇ نېمە دېگىنىڭ؟ "
        "قاغا گېپىنى تۈگىتىپ تۇراتتى، مۈشۈك ئۇنى تۇتۇۋالدى. "
        "— بىچارە قاغا، — دېدى پىنوككىئو ۋە مۈشۈككە قاراپ داۋام قىلدى، — سەن نېمانچە ئۇنىڭغا ۋەھشىيلىك قىلىسەن؟\n\n"
        "زىنداننىڭ ئىچىدەك قاراڭغۇ كېچە،\n"
        "ھۇۋىلايدۇ ئىزغىرىن قۇترىغان بوران.\n"
        "ئېگىلىپ دەرەخلەر، سۇنىدۇ شاخلار،\n"
        "ئۇچىدۇ سارغايغان ياپراقلار ھەر يان.\n\n"
        "① ئىزاھات مەزمۇنى."
    )

    recovered, num_splits = recover_rtl_paragraphs(merged_page, skewed_lines)
    assert num_splits == 4
    blocks = recovered.split("\n\n")
    assert blocks == [
        "## بىرىنچى باب",
        "ئۇنىڭدىن كېيىن ئۆزەمگە يېڭى ئېلىپبەدىن بىرنى ئالىمەن، دەپ جاۋاب بەردى ياغاچ قوچاق.",
        "— ئېلىپبەنى ئۆزەڭگە ئالامسەن؟",
        "— بۇ نېمە دېگىنىڭ؟",
        "قاغا گېپىنى تۈگىتىپ تۇراتتى، مۈشۈك ئۇنى تۇتۇۋالدى.",
        "— بىچارە قاغا، — دېدى پىنوككىئو ۋە مۈشۈككە قاراپ داۋام قىلدى، — سەن نېمانچە ئۇنىڭغا ۋەھشىيلىك قىلىسەن؟",
        (
            "زىنداننىڭ ئىچىدەك قاراڭغۇ كېچە،\n"
            "ھۇۋىلايدۇ ئىزغىرىن قۇترىغان بوران.\n"
            "ئېگىلىپ دەرەخلەر، سۇنىدۇ شاخلار،\n"
            "ئۇچىدۇ سارغايغان ياپراقلار ھەر يان."
        ),
        "① ئىزاھات مەزمۇنى.",
    ]


def test_recover_rtl_paragraphs_handles_hanging_indent_play_script():
    from engine.putuk_onnx import detect_paragraph_start_lines, recover_rtl_paragraphs

    # Geometry modeled directly after ئاماننىساخان p72 (printed p68):
    # body continuation margin x2≈663, outdented speaker labels x2≈710 (~47px right).
    raw_spec = [
        (85, 76, 662, 113, "ئىدى، ئەلۋەتتە. ئۇنىڭ خاتالىغى ئۇچۇن تەنبىھ بېرىش لازىم"),
        (87, 115, 662, 157, "ۋە بۇيرۇقتىكى خاتاسىنى تۇزىتىش لازىم. ئەمما، مىرزا ھەي-"),
        (97, 155, 663, 195, "دەر يامان ئادەم ئەمەس، ئۇنىڭ ئەسلى نىيىتى يامان ئەمەس."),
        (418, 193, 662, 231, "ئۇنى ئەپۇ قىلىش كېرەك."),
        (
            91,
            229,
            709,
            269,
            "ئىشان: ئەپۇ قىلىش؟ ياق-ياق سۇلتان، ئۇنى خۇدا ئەپۇ قىلمايدۇ،",
        ),
        (
            107,
            269,
            662,
            312,
            "رەسۇلىللا ئەپۇ قىلمايدۇ، مۇسۇلمان بەندىلەر ئەپۇ قىلمايدۇ.",
        ),
        (
            92,
            302,
            709,
            347,
            "ئابدۇرىشىتخان: بىز ئەپۇ قىلساق، ئۇ توۋە قىلسا، خۇدا گۇنا-",
        ),
        (501, 349, 661, 380, "يىدىن ئوتەر......"),
        (
            89,
            379,
            711,
            418,
            "ئىشان: (قىزىپ سوزلەيدۇ) جانابى سۇلتان! ھازىر خاندانلىقنىڭ",
        ),
        (
            92,
            420,
            662,
            466,
            "تەقدىرى ئېغىر لەرزىگە دۇچ كەلمەكتە. ئەگەردە تېزدىن تەدبىر",
        ),
        (93, 458, 663, 507, "قوللىنىپ مىرزا ھەيدەرنى ئۇنىڭ بۇيرۇغى بىلەن تەڭلا ئىنكار"),
        (
            92,
            794,
            709,
            840,
            "ئابدۇرىشىتخان: ھەزرىتىم، ئاخۇنلۇرۇم، ئولتۇرايلى، مەسلىھەت",
        ),
        (
            93,
            834,
            665,
            871,
            "بىلەن ئىش قىلىلى. (ئىشان، قازى، ئەلەملەر ئولتۇرمايدۇ، يەنە",
        ),
        (409, 909, 664, 948, "قويماس ئىدىم، لېكىن......"),
        (
            94,
            946,
            712,
            988,
            "ئىشان: لېكىن، بىر مىرزا ھەيدەر ھەممىدىن ئەلا بولسا كېرەك......",
        ),
    ]
    # Normalize vertical spacing so assertions test margin logic rather than v_gap.
    compact_lines = [
        _make_line(txt, 0.98, (x1, 76 + i * 38, x2, 112 + i * 38))
        for i, (x1, _, x2, _, txt) in enumerate(raw_spec)
    ]
    starts = detect_paragraph_start_lines(compact_lines)
    assert starts == {4, 6, 8, 11, 14}

    merged = " ".join(txt for *_, txt in raw_spec)
    recovered, num_splits = recover_rtl_paragraphs(merged, compact_lines)
    assert num_splits == 5
    blocks = recovered.split("\n\n")
    assert len(blocks) == 6
    assert blocks[1].startswith("ئىشان: ئەپۇ قىلىش؟")
    assert "رەسۇلىللا ئەپۇ قىلمايدۇ" in blocks[1]
    assert blocks[2].startswith("ئابدۇرىشىتخان: بىز ئەپۇ قىلساق")
    assert blocks[3].startswith("ئىشان: (قىزىپ سوزلەيدۇ)")
    assert "تەقدىرى ئېغىر لەرزىگە" in blocks[3]
    assert blocks[4].startswith("ئابدۇرىشىتخان: ھەزرىتىم")
    assert "بىلەن ئىش قىلىلى" in blocks[4]
    assert blocks[5].startswith("ئىشان: لېكىن")


def test_detect_paragraph_starts_handles_dense_hanging_indent_over_50_percent():
    from engine.putuk_onnx import detect_paragraph_start_lines

    # Speaker lines outnumber continuation lines (6 of 10 rows), modeled after p100.
    raw_spec = [
        (88, 83, 712, 119, "ياساۋۇل: دورىدىن توشقانغا بىر يۇتۇم ئىچكۇزگەن ئىدۇق،"),
        (465, 129, 661, 158, "ئوتمەي جېنى چىقتى."),
        (215, 161, 710, 196, "ئاماننىساخان: خوش، بۇۋى، ئەمدى نىمە دەيسىز؟!"),
        (88, 204, 710, 236, "بۇۋى: (باش ئىگىدۇ) بىر قوشۇق قېنىمنى تىلەيمەن، خېنىم"),
        (389, 237, 663, 267, "ئاماننىساخاننىڭ ئالدىغا يېقىلىدۇ)."),
        (90, 271, 709, 310, "سەردار: ساڭا تاپشۇرۇق بەرگەن كىم؟ راستىڭنى ئېيتساڭ"),
        (482, 311, 660, 347, "كەچۇرۇش مۇمكىن."),
        (216, 348, 708, 383, "بۇۋى: (بېشىنى كوتەرمەي) قورقىمەن، تىلىم كويىدۇ..."),
        (331, 386, 709, 422, "ئاماننىساخان: قورقما ئېيتىۋەر، بىز بار."),
        (192, 425, 661, 462, "باشقىلار پات-پاراق بولىدۇ."),
    ]
    lines = [
        _make_line(txt, 0.98, (x1, y1, x2, y2)) for x1, y1, x2, y2, txt in raw_spec
    ]
    assert detect_paragraph_start_lines(lines) == {2, 3, 5, 7, 8}


def test_detect_paragraph_starts_handles_unlabelled_hanging_indent():
    from engine.putuk_onnx import detect_paragraph_start_lines

    # Minority outdented rows without `Name:` colons; inner body margin is tightly aligned (6/8 rows).
    raw_spec = [
        (
            80,
            100,
            660,
            130,
            "بىرىنچى ئابزاسنىڭ داۋامى بۇ يەردە نورمال داۋاملىشىپ ماڭىدۇ ۋە",
        ),
        (320, 140, 661, 170, "ئىككىنچى قۇردا تاماملىنىدۇ."),
        (
            80,
            180,
            710,
            210,
            "يېڭى ماددا بۇ يەردىن باشلىنىپ ئوڭ تەرەپتىن سىرتقا چىقىپ تۇرغان",
        ),
        (
            80,
            220,
            660,
            250,
            "ھالدا ئىچكى قۇرغا ئۇلىنىپ، ماددا ئىچىدىكى بارلىق چۈشەندۈرۈشلەرنى",
        ),
        (290, 260, 662, 290, "تەپسىلىي بايان قىلىدۇ."),
        (
            80,
            300,
            711,
            330,
            "كېيىنكى ماددا يەنە ئوڭ چەكتىن سىرتقا چىقىپ، ئالدىنقىسى بىلەن",
        ),
        (
            80,
            340,
            661,
            370,
            "ئوخشاش ئۇسلۇبتا داۋام قىلىپ ئىچكى چەكتىن تەرتىپلىك ئورۇنلىشىپ",
        ),
        (350, 380, 660, 410, "ئاخىرىغا يېتىدۇ."),
    ]
    lines = [
        _make_line(txt, 0.98, (x1, y1, x2, y2)) for x1, y1, x2, y2, txt in raw_spec
    ]
    assert detect_paragraph_start_lines(lines) == {2, 5}


def test_recover_rtl_paragraphs_keeps_numbered_list_markers_with_new_paragraph():
    from engine.putuk_onnx import recover_rtl_paragraphs

    # Modeled after ئاماننىساخان p4 (`5)`, `6)`) and p52 (`\n2. `):
    # extract_putuk_tokens skips digits, so the split must back up before the marker.
    raw_spec = [
        (
            85,
            75,
            702,
            111,
            "پىتنە-ئىغۋالىرىغا ئالدىنىپ، خەلقنى، ئىلغار كۇچلەرنى باسىدۇ،",
        ),
        (
            98,
            114,
            701,
            157,
            "كېيىن چۇشىنىپ پۇشايمان قىلىدۇ ۋە ئىلغار تەدبىرلەرنى كورىدۇ.",
        ),
        (
            82,
            153,
            669,
            195,
            "5) سەئىدىلەر دەۋرىدە ئىلغار مەرىپەتچىلىك بىرقەدەر تەرەققى",
        ),
        (
            91,
            190,
            702,
            232,
            "قىلغان: ئىنسانپەرۋەرلىك، ئەركىنلىك، ئادالەتلىك ۋە باشقىلار.",
        ),
        (413, 230, 703, 266, "توغرىسىدا جىق توختالمىدۇق."),
        (85, 267, 669, 310, "6) غەزەل تېكىستلىرىدىن بىرنەچچە غەزەل تارىخىي شەخسلەرنىڭ"),
        (82, 306, 701, 348, "ئەسلى يازغانلىرى بولۇپ، بۇلار قوش تىرناق ئىچىگە ئېلىندى."),
        (350, 345, 702, 385, "ئىسراپچىلىققا قارشى تۇرۇش."),
        (85, 384, 669, 424, "2. خەلق ئۈستىدىكى ئالۋاڭ-ياساقنى يېنىكلىتىش."),
    ]
    lines = [
        _make_line(txt, 0.98, (x1, y1, x2, y2)) for x1, y1, x2, y2, txt in raw_spec
    ]
    merged = (
        "پىتنە-ئىغۋالىرىغا ئالدىنىپ، خەلقنى، ئىلغار كۇچلەرنى باسىدۇ، "
        "كېيىن چۇشىنىپ پۇشايمان قىلىدۇ ۋە ئىلغار تەدبىرلەرنى كورىدۇ. "
        "5) سەئىدىلەر دەۋرىدە ئىلغار مەرىپەتچىلىك بىرقەدەر تەرەققى "
        "قىلغان: ئىنسانپەرۋەرلىك، ئەركىنلىك، ئادالەتلىك ۋە باشقىلار. "
        "توغرىسىدا جىق توختالمىدۇق. "
        "6) غەزەل تېكىستلىرىدىن بىرنەچچە غەزەل تارىخىي شەخسلەرنىڭ "
        "ئەسلى يازغانلىرى بولۇپ، بۇلار قوش تىرناق ئىچىگە ئېلىندى. "
        "ئىسراپچىلىققا قارشى تۇرۇش.\n"
        "2. خەلق ئۈستىدىكى ئالۋاڭ-ياساقنى يېنىكلىتىش."
    )

    recovered, num_splits = recover_rtl_paragraphs(merged, lines)
    assert num_splits == 3
    blocks = recovered.split("\n\n")
    assert blocks[0].endswith("كورىدۇ.")
    assert blocks[1].startswith("5) سەئىدىلەر")
    assert blocks[1].endswith("توختالمىدۇق.")
    assert blocks[2].startswith("6) غەزەل")
    assert blocks[2].endswith("تۇرۇش.")
    assert blocks[3].startswith("2. خەلق")


@pytest.mark.asyncio
async def test_ocr_page_with_meta_fuses_rtl_paragraphs_and_word_heals_together(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("KITABIM_OCR_PUTUK_FUSION", "true")
    monkeypatch.setenv("KITABIM_OCR_PUTUK_LLM_TIEBREAK", "true")
    monkeypatch.setenv("KITABIM_OCR_PUTUK_PARAGRAPH_RECOVERY", "true")

    doc = fitz.open()
    page = doc.new_page(width=400, height=550)
    page.draw_rect(fitz.Rect(40, 60, 360, 420), fill=(0, 0, 0))

    # Surya merges 3 paragraphs into 1 `<p>` block and contains both an OOV word (`مۇرىسى`)
    # and a Tier-3 valid-word dispute (`ئىمنىغا` vs `ئىمىنغا`) in the 3rd paragraph!
    def _fake_surya(images, full_page=True):
        return [
            SimpleNamespace(
                blocks=[
                    _surya_block(
                        "Text",
                        (
                            "<p>ئۇنىك مۇرىسى ئاغرىپ تۇراتتى، دەپ جاۋاب بەردى ئۇ. "
                            "— سەن قەيەرگە ماڭدىڭ؟ — مەن ئىمنىغا خەت يازغىلى ماڭدىم.</p>"
                        ),
                        0,
                        40,
                        80,
                        360,
                        320,
                    )
                ]
            )
        ]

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
        "ئىمنىغا",
        "ئىمىنغا",
        "خەت",
        "يازغىلى",
        "ماڭدىم",
    }

    class FakeDetector:
        def detect(self, img):
            return [
                (45, 90, 350, 118, 0.99),  # Row 0: flush-right
                (180, 126, 350, 154, 0.99),  # Row 1: flush-right end of para 1
                (140, 162, 310, 190, 0.99),  # Row 2: indented dialogue para 2
                (90, 198, 310, 226, 0.99),  # Row 3: indented dialogue para 3
            ]

    class FakeRecognizer:
        def recognize_boxes(self, img, boxes):
            return [
                _make_line("ئۇنىڭ مۈرىسى ئاغرىپ تۇراتتى،", 0.99, (45, 90, 350, 118)),
                _make_line("دەپ جاۋاب بەردى ئۇ.", 0.99, (180, 126, 350, 154)),
                _make_line("— سەن قەيەرگە ماڭدىڭ؟", 0.99, (140, 162, 310, 190)),
                _make_line(
                    "— مەن ئىمىنغا خەت يازغىلى ماڭدىم.", 0.98, (90, 198, 310, 226)
                ),
            ]

    class FakeTieBreaker:
        def __init__(self, model_name: str = "gemini-3.5-flash-lite"):
            self.model_name = model_name

        def resolve_slots(self, slots):
            return {s.slot_id: "ئىمىنغا" for s in slots if s.base_norm == "ئىمنىغا"}

    with (
        patch("engine.recognize._is_phantom_bleed_through_block", return_value=False),
        patch("engine.putuk_onnx.get_rfdetr_detector", return_value=FakeDetector()),
        patch("engine.putuk_onnx.get_putuk_recognizer", return_value=FakeRecognizer()),
        patch("engine.putuk_onnx.GeminiSlotTieBreaker", FakeTieBreaker),
    ):
        res = await rec_svc.ocr_page_with_meta(page, _fake_surya, valid_words=lexicon)
    doc.close()

    assert res.text == (
        "ئۇنىڭ مۈرىسى ئاغرىپ تۇراتتى، دەپ جاۋاب بەردى ئۇ.\n\n"
        "— سەن قەيەرگە ماڭدىڭ؟\n\n"
        "— مەن ئىمىنغا خەت يازغىلى ماڭدىم."
    )


@pytest.mark.asyncio
async def test_ocr_page_with_meta_heals_words_inside_toc_pipe_table_preserving_numbers(
    monkeypatch: pytest.MonkeyPatch,
):
    from engine.putuk_onnx import verify_markdown_invariants_preserved

    monkeypatch.setenv("KITABIM_OCR_PUTUK_FUSION", "true")
    monkeypatch.setenv("KITABIM_OCR_PUTUK_LLM_TIEBREAK", "true")
    monkeypatch.setenv("KITABIM_OCR_PUTUK_PARAGRAPH_RECOVERY", "true")

    doc = fitz.open()
    page = doc.new_page(width=400, height=550)
    page.draw_rect(fitz.Rect(40, 60, 360, 420), fill=(0, 0, 0))

    def _fake_toc_surya(images, full_page=True):
        return [
            SimpleNamespace(
                blocks=[
                    _surya_block(
                        "SectionHeader", "<h2>مۇندەرىجە</h2>", 0, 120, 50, 280, 90
                    ),
                    _surya_block(
                        "TableOfContents",
                        (
                            "<table>"
                            "<tr><td>بىرىنچى باب: ئۇنىك مۇرىسى</td><td>5</td></tr>"
                            "<tr><td>ئىككىنچى باب: ئىمنىغا خەت</td><td>18</td></tr>"
                            "</table>"
                        ),
                        1,
                        40,
                        110,
                        360,
                        260,
                    ),
                ]
            )
        ]

    lexicon = {
        "مۇندەرىجە",
        "بىرىنچى",
        "ئىككىنچى",
        "باب",
        "ئۇنىڭ",
        "مورىسى",
        "مۈرىسى",
        "ئىمنىغا",
        "ئىمىنغا",
        "خەت",
    }

    class FakeDetector:
        def detect(self, img):
            return [
                (125, 55, 275, 85, 0.99),
                (45, 120, 355, 155, 0.99),
                (45, 175, 355, 210, 0.99),
            ]

    class FakeRecognizer:
        def recognize_boxes(self, img, boxes):
            return [
                _make_line("مۇندەرىجە", 0.99, (125, 55, 275, 85)),
                _make_line(
                    "بىرىنچى باب ئۇنىڭ مۈرىسى .... 5", 0.99, (45, 120, 355, 155)
                ),
                _make_line(
                    "ئىككىنچى باب ئىمىنغا خەت .... 18", 0.98, (45, 175, 355, 210)
                ),
            ]

    class FakeTieBreaker:
        def __init__(self, model_name: str = "gemini-3.5-flash-lite"):
            self.model_name = model_name

        def resolve_slots(self, slots):
            assert any(
                "| ئىككىنچى باب: <<SLOT>> خەت | 18 |" in s.sentence_with_slot
                for s in slots
            )
            return {s.slot_id: "ئىمىنغا" for s in slots if s.base_norm == "ئىمنىغا"}

    with (
        patch("engine.recognize._is_phantom_bleed_through_block", return_value=False),
        patch("engine.putuk_onnx.get_rfdetr_detector", return_value=FakeDetector()),
        patch("engine.putuk_onnx.get_putuk_recognizer", return_value=FakeRecognizer()),
        patch("engine.putuk_onnx.GeminiSlotTieBreaker", FakeTieBreaker),
    ):
        res = await rec_svc.ocr_page_with_meta(
            page, _fake_toc_surya, valid_words=lexicon
        )
    doc.close()

    assert res.text == (
        "## مۇندەرىجە\n\n"
        "| بىرىنچى باب: ئۇنىڭ مۈرىسى | 5 |\n"
        "| ئىككىنچى باب: ئىمىنغا خەت | 18 |"
    )
    # Invariant guard rejects changed page numbers or broken pipe columns
    assert (
        verify_markdown_invariants_preserved(
            "| بىرىنچى باب: ئۇنىك | 5 |", "| بىرىنچى باب: ئۇنىڭ | 5 |"
        )
        is True
    )
    assert (
        verify_markdown_invariants_preserved(
            "| بىرىنچى باب: ئۇنىك | 5 |", "| بىرىنچى باب: ئۇنىڭ | 99 |"
        )
        is False
    )
    assert (
        verify_markdown_invariants_preserved(
            "| بىرىنچى باب: ئۇنىك | 5 |", "| بىرىنچى باب: ئۇنىڭ 5 |"
        )
        is False
    )


def test_inline_kashida_hyphen_rejoins_justified_putuk_word():
    # Lead-type justification bar inside `ئۈرۈمـچىگە` read by Pütük as `ئۈرۈم-چىگە`
    # while Surya hallucinated `ئىززۇمچىگە`; unspaced `ئاكا-ئۇكا` stays untouched.
    lexicon = {"ئاپتوموبىل", "بىلەن", "ئاقسۇدىن", "ئۈرۈمچىگە", "ئاكا", "ئۇكا", "ماڭدى"}
    aligner = OpticalWitnessAligner(lexicon)
    base_text = "ئاپتوموبىل بىلەن ئاقسۇدىن ئىززۇمچىگە ئاكا-ئۇكا ماڭدى."
    putuk_lines = [_make_line("ئاپتوموبىل بىلەن ئاقسۇدىن ئۈرۈم-چىگە ئاكا-ئۇكا ماڭدى.")]
    t1_txt, t1_recs, disputes = aligner.align_and_heal_page_with_disputes(
        base_text, putuk_lines, defer_unverified_oov_to_disputes=True
    )
    if disputes:
        t1_txt, _ = aligner.apply_resolved_disputes(
            t1_txt, disputes, {s.slot_id: s.putuk_norm for s in disputes}
        )
    assert t1_txt == "ئاپتوموبىل بىلەن ئاقسۇدىن ئۈرۈمچىگە ئاكا-ئۇكا ماڭدى."


def test_anchor_flanked_inflated_garbles_and_1985_vowel_variants_enter_disputes():
    # Models real `ئىز` p. 430 cases:
    # - `ھىنىلىتىسى` (OOV) vs Pütük `ھىلىقى` (1985 spelling) -> expands modern `ھېلىقى`!
    # - `چىۋىڭ` (static dict word) vs Pütük `چوڭ` (`sim=0.40`, anchor-flanked `چ...ڭ`)
    # - `ئاخىۋان` (OOV) vs Pütük `ئاخۇن` (`sim=0.57`, anchor-flanked `ئ...ن`)
    # - `ئافرېسسىغقا` vs same-page agreed foreign stem `ئافرېسسىف` -> `ئافرېسسىفقا`
    lexicon = {
        "كونسۇل",
        "باشلىق",
        "يېزىلغان",
        "ھېلىقى",
        "مەشھۇر",
        "كۈنى",
        "چىۋىڭ",
        "چوڭ",
        "سىياسى",
        "زىياۋۇدۇن",
        "ئاخۇن",
        "ئارقىلىق",
    }
    aligner = OpticalWitnessAligner(lexicon)
    base_text = "كونسۇل ئافرېسسىف باشلىق يېزىلغان ھىنىلىتىسى مەشھۇر كۈنى چىۋىڭ سىياسى زىياۋۇدۇن ئاخىۋان ئارقىلىق ئافرېسسىغقا"
    putuk_lines = [
        _make_line(
            "كونسۇل ئافرېسسىف باشلىق يېزىلغان ھىلىقى مەشھۇر كۈنى چوڭ سىياسى زىياۋۇدۇن ئاخۇن ئارقىلىق ئافرېسسىغقا",
            0.99,
        )
    ]
    t1_txt, _recs, disputes = aligner.align_and_heal_page_with_disputes(
        base_text, putuk_lines, defer_unverified_oov_to_disputes=True
    )
    by_base = {d.base_norm: d for d in disputes}
    assert "ھېلىقى" in by_base["ھىنىلىتىسى"].candidates
    assert "چوڭ" in by_base["چىۋىڭ"].candidates
    assert "ئاخۇن" in by_base["ئاخىۋان"].candidates
    assert "ئافرېسسىفقا" in by_base["ئافرېسسىغقا"].candidates

    decisions = {
        by_base["ھىنىلىتىسى"].slot_id: "ھېلىقى",
        by_base["چىۋىڭ"].slot_id: "چوڭ",
        by_base["ئاخىۋان"].slot_id: "ئاخۇن",
        by_base["ئافرېسسىغقا"].slot_id: "ئافرېسسىفقا",
    }
    final_txt, _ = aligner.apply_resolved_disputes(t1_txt, disputes, decisions)
    assert final_txt == (
        "كونسۇل ئافرېسسىف باشلىق يېزىلغان ھېلىقى مەشھۇر كۈنى چوڭ سىياسى زىياۋۇدۇن ئاخۇن ئارقىلىق ئافرېسسىفقا"
    )


def test_gemini_slot_tiebreaker_uses_v1beta_decisions_api_and_confidence_floor():
    from engine.putuk_onnx import (
        DECISION2_TIEBREAKER_RUBRIC,
        DEFAULT_TIEBREAK_MODEL,
        DisputedSlot,
        GeminiSlotTieBreaker,
    )

    assert DEFAULT_TIEBREAK_MODEL == "gemini-decision-2"

    slots = [
        DisputedSlot(
            slot_id=1,
            page_number=10,
            line_number=0,
            col_offset=0,
            char_offset=0,
            char_end=7,
            original_word="ئىمنىغا",
            base_norm="ئىمنىغا",
            putuk_norm="ئىمىنغا",
            candidates=("ئىمنىغا", "ئىمىنغا"),
            putuk_min_conf=0.95,
            putuk_diff_conf=0.98,
            sentence_with_slot="ئۇ <<SLOT>> خەت يازدى.",
        ),
        DisputedSlot(
            slot_id=2,
            page_number=10,
            line_number=1,
            col_offset=0,
            char_offset=20,
            char_end=28,
            original_word="توختىگۈل",
            base_norm="توختىگۈل",
            putuk_norm="توخنىگۈل",
            candidates=("توختىگۈل", "توخنىگۈل"),
            putuk_min_conf=0.72,
            putuk_diff_conf=0.74,
            sentence_with_slot="<<SLOT>> ئۆيگە كىردى.",
        ),
    ]

    fake_resp = SimpleNamespace(
        usage=SimpleNamespace(total_input_tokens=420, total_output_tokens=0),
        answers={
            "s_1": SimpleNamespace(choice="cand_1", confidence=0.91),
            "s_2": SimpleNamespace(choice="cand_1", confidence=0.52),
        },
    )
    mock_client = MagicMock()
    mock_client.decisions.create.return_value = fake_resp

    with patch("google.genai.Client", return_value=mock_client) as mock_client_cls:
        tb = GeminiSlotTieBreaker(api_key="test-key")
        resolved = tb.resolve_slots(slots)

    assert tb.model_name == "gemini-decision-2"
    init_kwargs = mock_client_cls.call_args.kwargs
    assert init_kwargs["api_key"] == "test-key"
    assert init_kwargs["http_options"].api_version == "v1beta"

    mock_client.decisions.create.assert_called_once()
    call_kwargs = mock_client.decisions.create.call_args.kwargs
    assert call_kwargs["model"] == "gemini-decision-2"
    assert call_kwargs["input"] == DECISION2_TIEBREAKER_RUBRIC
    assert set(call_kwargs["questions"].keys()) == {"s_1", "s_2"}
    assert call_kwargs["questions"]["s_1"]["type"] == "choice"
    assert "cand_0" in call_kwargs["questions"]["s_1"]["criteria"]
    assert "cand_1" in call_kwargs["questions"]["s_1"]["criteria"]

    # Slot 1 has 0.91 >= 0.60 -> overridden to `ئىمىنغا`; Slot 2 has 0.52 < 0.60 -> keeps `توختىگۈل`
    assert resolved == {1: "ئىمىنغا", 2: "توختىگۈل"}
    assert tb.total_calls == 1
    assert tb.total_input_tokens == 420
    assert tb.total_output_tokens == 0


def test_gemini_slot_tiebreaker_generative_override_uses_interactions_api():
    from engine.putuk_onnx import DisputedSlot, GeminiSlotTieBreaker

    slot = DisputedSlot(
        slot_id=7,
        page_number=2,
        line_number=0,
        col_offset=0,
        char_offset=0,
        char_end=5,
        original_word="چىۋىڭ",
        base_norm="چىۋىڭ",
        putuk_norm="چوڭ",
        candidates=("چىۋىڭ", "چوڭ"),
        putuk_min_conf=0.99,
        putuk_diff_conf=0.99,
        sentence_with_slot="بۇ <<SLOT>> ئىش بولدى.",
    )
    fake_interaction = SimpleNamespace(
        usage=SimpleNamespace(total_input_tokens=310, total_output_tokens=24),
        output_text='{"decisions": [{"id": 7, "chosen_word": "چوڭ"}]}',
    )
    mock_client = MagicMock()
    mock_client.interactions.create.return_value = fake_interaction

    with patch("google.genai.Client", return_value=mock_client) as mock_client_cls:
        tb = GeminiSlotTieBreaker(model_name="gemini-4-hydrogen", api_key="test-key")
        resolved = tb.resolve_slots([slot])

    assert mock_client_cls.call_args.kwargs["http_options"].api_version is None
    mock_client.interactions.create.assert_called_once()
    call_kwargs = mock_client.interactions.create.call_args.kwargs
    assert call_kwargs["model"] == "gemini-4-hydrogen"
    assert call_kwargs["generation_config"] == {"thinking_level": "low"}
    assert resolved == {7: "چوڭ"}
    assert tb.total_calls == 1
    assert tb.total_input_tokens == 310
    assert tb.total_output_tokens == 24
