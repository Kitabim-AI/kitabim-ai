import io
from pathlib import Path
from unittest.mock import MagicMock, patch

import engine.recognize as svc
import pytest
from engine.text_cleanup import clean_uyghur_text
from PIL import Image


@pytest.fixture(autouse=True)
def reset_singleton():
    svc._surya_predictor = None
    svc._toc_line_detector = None
    yield
    svc._surya_predictor = None
    svc._toc_line_detector = None


def _fake_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (10, 10)).save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.asyncio
async def test_get_recognition_predictor_surya_constructs_once_and_caches():
    with patch("surya.recognition.RecognitionPredictor") as mock_cls:
        mock_cls.return_value = "predictor-instance"
        p1 = await svc.get_recognition_predictor(engine="surya")
        p2 = await svc.get_recognition_predictor(engine="surya")
    assert p1 == "predictor-instance"
    assert p1 is p2
    mock_cls.assert_called_once_with()


@pytest.mark.asyncio
async def test_get_recognition_predictor_unknown_engine_raises_value_error():
    with pytest.raises(ValueError, match="Unknown OCR engine"):
        await svc.get_recognition_predictor(engine="nonexistent")


def test_recognize_page_calls_predictor_full_page_and_returns_first_result():
    mock_predictor = MagicMock()
    mock_result = MagicMock()
    mock_predictor.return_value = [mock_result]

    result = svc.recognize_page(mock_predictor, image="fake-image")

    mock_predictor.assert_called_once_with(["fake-image"], full_page=True)
    assert result is mock_result


def test_label_sets_are_disjoint():
    assert not (svc.FOOTNOTE_LABELS & svc.DISCARD_LABELS)


def test_is_page_blank_true_for_uniform_pixels():
    pix = MagicMock()
    pix.samples = bytes([200] * 3000)
    assert svc.is_page_blank(pix) is True


def test_is_page_blank_false_for_varied_pixels():
    pix = MagicMock()
    pix.samples = bytes([10, 250] * 1500)
    assert svc.is_page_blank(pix) is False


def _block(label, html, position=0, skipped=False, error=False, confidence=0.9):
    b = MagicMock()
    b.label = label
    b.html = html
    b.reading_order = position
    b.skipped = skipped
    b.error = error
    b.confidence = confidence
    return b


def test_process_page_sync_renders_each_block_type_and_appends_footnotes_last():
    img = Image.new("RGB", (200, 200))
    mock_predictor = MagicMock()
    mock_result = MagicMock()
    mock_result.blocks = [
        _block("SectionHeader", "<h1>چوڭ ماۋزۇ</h1>", position=0),
        _block("Text", "<p>بۇ ئادەتتىكى تېكىست.</p>", position=1),
        _block("TableOfContents", "<ol><li>3 ..... باب بىر</li></ol>", position=2),
        _block("Footnote", "<p>پايدىلانما 12</p>", position=3),
        _block("Picture", "", position=4, skipped=True),
    ]

    with patch("engine.recognize.recognize_page", return_value=mock_result):
        markdown, mean_conf = svc._process_page_sync(img, mock_predictor)

    blocks = markdown.split("\n\n")
    assert blocks[0] == "# چوڭ ماۋزۇ"
    assert blocks[1] == "بۇ ئادەتتىكى تېكىست."
    assert blocks[2] == "| باب بىر | 3 |"
    assert blocks[3] == "پايدىلانما 12"
    assert mean_conf == 0.9


def test_block_html_to_markdown_keeps_paragraphs_before_list_in_list_group():
    """Surya can return a whole page as one ListGroup block: prose paragraphs
    followed by a numbered list. The paragraphs must not be dropped, and the
    list items must stay as printed rather than become TOC table rows."""
    html = (
        "<p>بىرىنچى ئابزاس تېكىستى.</p>"
        "<p>ئىككىنچى ئابزاس تېكىستى.</p>"
        "<ol><li>1) بىرىنچى نۇقتا.</li><li>2) ئىككىنچى نۇقتا.</li></ol>"
    )

    md = svc._block_html_to_markdown(html, "ListGroup")

    assert md == (
        "بىرىنچى ئابزاس تېكىستى.\n\n"
        "ئىككىنچى ئابزاس تېكىستى.\n\n"
        "1) بىرىنچى نۇقتا.\n2) ئىككىنچى نۇقتا."
    )


def test_block_html_to_markdown_toc_keeps_title_and_formats_rows():
    html = "<p>مۇندەرىجە</p><ol><li>3 ..... باب بىر</li><li>9 ..... باب ئىككى</li></ol>"

    md = svc._block_html_to_markdown(html, "TableOfContents")

    assert md == "مۇندەرىجە\n\n| باب بىر | 3 |\n| باب ئىككى | 9 |"


def test_process_page_sync_keeps_list_group_paragraphs():
    img = Image.new("RGB", (200, 200))
    mock_result = MagicMock()
    mock_result.blocks = [
        _block(
            "ListGroup",
            "<p>ئابزاس تېكىستى.</p><ol><li>1) نۇقتا.</li></ol>",
            position=0,
        ),
    ]

    with patch("engine.recognize.recognize_page", return_value=mock_result):
        markdown, _ = svc._process_page_sync(img, MagicMock())

    assert markdown == "ئابزاس تېكىستى.\n\n1) نۇقتا."


def test_process_page_sync_skips_discarded_and_errored_blocks():
    img = Image.new("RGB", (200, 200))
    mock_predictor = MagicMock()
    mock_result = MagicMock()
    mock_result.blocks = [
        _block("PageHeader", "<p>running header</p>", position=0),
        _block("PageFooter", "<p>3</p>", position=1),
        _block("Text", "<p>real content</p>", position=2, error=True),
        _block("Text", "<p>good content</p>", position=3),
    ]

    with patch("engine.recognize.recognize_page", return_value=mock_result):
        markdown, _ = svc._process_page_sync(img, mock_predictor)

    assert markdown == "good content"


def test_process_page_sync_preserves_page_footer_with_text_content():
    img = Image.new("RGB", (200, 200))
    mock_predictor = MagicMock()
    mock_result = MagicMock()
    mock_result.blocks = [
        _block("Text", "<p>شېئىر مىسرالىرى</p>", position=0),
        _block("PageFooter", "<p>1983 - يىل 24 - فېۋرال، ئۈرۈمچى</p>", position=1),
    ]

    with patch("engine.recognize.recognize_page", return_value=mock_result):
        markdown, _ = svc._process_page_sync(img, mock_predictor)

    assert "شېئىر مىسرالىرى" in markdown
    assert "1983 - يىل 24 - فېۋرال، ئۈرۈمچى" in markdown


@pytest.mark.asyncio
async def test_ocr_page_happy_path():
    mock_page = MagicMock()
    mock_pix = MagicMock()
    mock_pix.samples = bytes([10, 250] * 1500)
    mock_pix.tobytes.return_value = _fake_png_bytes()
    mock_page.get_pixmap.return_value = mock_pix

    with (
        patch("engine.recognize._process_page_sync", return_value=("متن", 0.9)),
        patch("engine.recognize.clean_uyghur_text", side_effect=lambda t: t),
    ):
        result = await svc.ocr_page(mock_page, MagicMock(), min_confidence=0.3)

    assert result == "متن"


@pytest.mark.asyncio
async def test_ocr_page_blank_page_returns_empty_without_processing():
    mock_page = MagicMock()
    mock_pix = MagicMock()
    mock_pix.samples = bytes([128] * 3000)
    mock_page.get_pixmap.return_value = mock_pix

    with patch("engine.recognize._process_page_sync") as mock_process:
        result = await svc.ocr_page(mock_page, MagicMock())

    assert result == ""
    mock_process.assert_not_called()


@pytest.mark.asyncio
async def test_ocr_page_retries_on_low_confidence():
    mock_page = MagicMock()
    mock_pix = MagicMock()
    mock_pix.samples = bytes([10, 250] * 1500)
    mock_pix.tobytes.return_value = _fake_png_bytes()
    mock_page.get_pixmap.return_value = mock_pix

    with (
        patch(
            "engine.recognize._process_page_sync",
            return_value=("low conf text", 0.1),
        ),
        patch("engine.recognize.clean_uyghur_text", side_effect=lambda t: t),
        patch("engine.recognize.OCR_MAX_RETRIES", 2),
    ):
        with pytest.raises(svc.LowConfidenceOcrError):
            await svc.ocr_page(mock_page, MagicMock(), min_confidence=0.5)

    assert mock_page.get_pixmap.call_count == 2


@pytest.mark.asyncio
async def test_ocr_page_retries_on_degenerate_repetition_loop():
    mock_page = MagicMock()
    mock_pix = MagicMock()
    mock_pix.samples = bytes([10, 250] * 1500)
    mock_pix.tobytes.return_value = _fake_png_bytes()
    mock_page.get_pixmap.return_value = mock_pix

    degenerate_text = " ".join(["مۇزىكا"] * 300)

    with (
        patch(
            "engine.recognize._process_page_sync",
            return_value=(degenerate_text, 0.95),
        ),
        patch("engine.recognize.clean_uyghur_text", side_effect=lambda t: t),
        patch("engine.recognize.OCR_MAX_RETRIES", 2),
    ):
        with pytest.raises(svc.LowConfidenceOcrError):
            await svc.ocr_page(mock_page, MagicMock(), min_confidence=0.3)

    assert mock_page.get_pixmap.call_count == 2


@pytest.mark.asyncio
async def test_ocr_page_timeout_aborts_immediately_without_further_retries():
    mock_page = MagicMock()
    mock_pix = MagicMock()
    mock_pix.samples = bytes([10, 250] * 1500)
    mock_pix.tobytes.return_value = _fake_png_bytes()
    mock_page.get_pixmap.return_value = mock_pix

    with (
        patch("asyncio.wait_for", side_effect=TimeoutError("timed out")),
        patch("engine.recognize.OCR_MAX_RETRIES", 4),
    ):
        with pytest.raises(TimeoutError, match="OCR timed out after"):
            await svc.ocr_page(mock_page, MagicMock(), timeout=5.0)

    # Must abort immediately on timeout without trying zoom attempts 2, 3, 4
    assert mock_page.get_pixmap.call_count == 1


@pytest.mark.asyncio
async def test_ocr_page_respects_custom_max_retries():
    mock_page = MagicMock()
    mock_pix = MagicMock()
    mock_pix.samples = bytes([10, 250] * 1500)
    mock_pix.tobytes.return_value = _fake_png_bytes()
    mock_page.get_pixmap.return_value = mock_pix

    with (
        patch("engine.recognize._process_page_sync", return_value=("low conf", 0.1)),
        patch("engine.recognize.clean_uyghur_text", side_effect=lambda t: t),
        patch("engine.recognize.OCR_MAX_RETRIES", 4),
    ):
        with pytest.raises(svc.LowConfidenceOcrError):
            await svc.ocr_page(
                mock_page, MagicMock(), min_confidence=0.5, max_retries=1
            )

    # Explicit max_retries=1 means single attempt with zero retries
    assert mock_page.get_pixmap.call_count == 1


def test_get_executor_scales_and_reuses():
    svc._executor = None
    exec1 = svc._get_executor(2)
    assert exec1._max_workers == 2

    # Calling with the same worker count reuses the existing executor
    exec2 = svc._get_executor(2)
    assert exec2 is exec1

    # Calling with a larger worker count expands the executor
    exec3 = svc._get_executor(4)
    assert exec3._max_workers == 4
    assert exec3 is not exec1

    # Calling with a smaller worker count shrinks the executor back down
    exec4 = svc._get_executor(1)
    assert exec4._max_workers == 1
    assert exec4 is not exec3
    svc._executor = None


@pytest.mark.asyncio
async def test_ocr_page_passes_max_parallel_to_executor():
    mock_page = MagicMock()
    mock_pix = MagicMock()
    mock_pix.samples = bytes([10, 250] * 1500)
    mock_pix.tobytes.return_value = _fake_png_bytes()
    mock_page.get_pixmap.return_value = mock_pix

    with (
        patch("engine.recognize._process_page_sync", return_value=("متن", 0.9)),
        patch("engine.recognize.clean_uyghur_text", side_effect=lambda t: t),
    ):
        result = await svc.ocr_page(mock_page, MagicMock(), max_parallel_pages=4)

    assert result == "متن"
    assert svc._executor is not None
    assert svc._executor._max_workers == 4
    svc._executor = None


@pytest.mark.asyncio
async def test_ocr_page_caps_surya_concurrency_to_max_eight():
    mock_page = MagicMock()
    mock_pix = MagicMock()
    mock_pix.samples = bytes([10, 250] * 1500)
    mock_pix.tobytes.return_value = _fake_png_bytes()
    mock_page.get_pixmap.return_value = mock_pix

    with (
        patch("engine.recognize._process_page_sync", return_value=("متن", 0.9)),
        patch("engine.recognize.clean_uyghur_text", side_effect=lambda t: t),
    ):
        result = await svc.ocr_page(mock_page, MagicMock(), max_parallel_pages=16)

    assert result == "متن"
    assert svc._executor is not None
    assert svc._executor._max_workers == 8
    svc._executor = None


@pytest.mark.asyncio
async def test_ocr_page_executes_concurrently_in_parallel():
    import asyncio
    import time

    svc._executor = None

    def _slow_sync_process(img, predictor):
        time.sleep(0.08)
        return "متن", 0.95

    mock_page = MagicMock()
    mock_pix = MagicMock()
    mock_pix.samples = bytes([10, 250] * 1500)
    mock_pix.tobytes.return_value = _fake_png_bytes()
    mock_page.get_pixmap.return_value = mock_pix

    with (
        patch("engine.recognize._process_page_sync", side_effect=_slow_sync_process),
        patch("engine.recognize.clean_uyghur_text", side_effect=lambda t: t),
    ):
        start = time.perf_counter()
        tasks = [
            svc.ocr_page(mock_page, MagicMock(), max_parallel_pages=4) for _ in range(4)
        ]
        results = await asyncio.gather(*tasks)
        elapsed = time.perf_counter() - start

    assert len(results) == 4
    assert elapsed < 0.28, f"Expected parallel execution (<0.28s), got {elapsed:.3f}s"
    svc._executor = None


def test_suppress_bleed_through_cleans_faint_pixels():
    import numpy as np

    # Create an image with:
    # - Paper background: 240
    # - Real text strokes: 30
    # - Faint bleed-through text: 215
    arr = np.full((100, 100), 240, dtype=np.uint8)
    arr[10:20, 10:20] = 30  # Real text
    arr[50:60, 50:60] = 215  # Faint bleed-through
    img = Image.fromarray(arr, mode="L")

    cleaned = svc.suppress_bleed_through(img)
    clean_arr = np.array(cleaned)

    # Real text remains dark
    assert np.mean(clean_arr[10:20, 10:20]) < 50
    # Bleed-through is washed out to 255
    assert np.all(clean_arr[50:60, 50:60] == 255)


def test_suppress_bleed_through_bypasses_dark_pages():
    import numpy as np

    # Dark background (e.g. 50)
    arr = np.full((100, 100), 50, dtype=np.uint8)
    img = Image.fromarray(arr, mode="L")
    cleaned = svc.suppress_bleed_through(img)
    assert np.array_equal(np.array(cleaned), arr)


def test_is_phantom_bleed_through_block():
    import numpy as np

    gray_arr = np.full((100, 100), 240, dtype=np.uint8)
    gray_arr[10:20, 10:20] = 30  # Real text area
    # Bleed-through area has only faint pixels
    gray_arr[50:60, 50:60] = 210

    real_block = MagicMock()
    real_block.polygon = [[10, 10], [20, 10], [20, 20], [10, 20]]

    phantom_block = MagicMock()
    phantom_block.polygon = [[50, 50], [60, 50], [60, 60], [50, 60]]

    assert svc._is_phantom_bleed_through_block(real_block, gray_arr) is False
    assert svc._is_phantom_bleed_through_block(phantom_block, gray_arr) is True


def test_suppress_bleed_through_cleans_scanned_page_with_high_bg_val():
    import numpy as np

    # Scanned page where background is 254 (due to scanner level / margins)
    # but faint verso bleed-through is present at 215 across > 5% of the page
    arr = np.full((100, 100), 254, dtype=np.uint8)
    arr[10:30, 10:30] = 40  # Real text (400 pixels)
    arr[40:70, 40:70] = 215  # Faint bleed-through (900 pixels = 9%)
    img = Image.fromarray(arr, mode="L")

    cleaned = svc.suppress_bleed_through(img)
    clean_arr = np.array(cleaned)

    # Real text remains dark
    assert np.mean(clean_arr[10:30, 10:30]) < 60
    # Bleed-through is eliminated to 255
    assert np.all(clean_arr[40:70, 40:70] == 255)


def test_suppress_bleed_through_strips_speckled_contours_and_keeps_solid_dots():
    import numpy as np

    arr = np.full((100, 100), 255, dtype=np.uint8)
    # Solid 4x4 diacritical dot (real front-side ink)
    arr[15:19, 15:19] = 10
    # Faint background bleed-through region (> 3% of page in [160, 243])
    arr[40:70, 40:70] = 210
    # Isolated 1-pixel dark bleed-through speckles (luminance 90) surrounded by paper
    arr[80, 80] = 90
    arr[85, 85] = 85
    arr[90, 90] = 95
    img = Image.fromarray(arr, mode="L")

    cleaned = svc.suppress_bleed_through(img)
    clean_arr = np.array(cleaned)

    # Solid 4x4 dot remains dark
    assert np.mean(clean_arr[15:19, 15:19]) < 20
    # Isolated 1px bleed-through speckles are washed out to 255
    assert clean_arr[80, 80] == 255
    assert clean_arr[85, 85] == 255
    assert clean_arr[90, 90] == 255


def test_is_phantom_bleed_through_block_ignores_border_overlap_with_neighbor():
    import numpy as np

    # Page background 254, real ink contrast ref ~ 180
    gray_arr = np.full((200, 200), 254, dtype=np.uint8)
    # Real text starts at y=100, and a few character tips graze y=98
    gray_arr[100:130, 40:160] = 40
    gray_arr[98:100, 50:55] = 50

    # Phantom block bbox is [20, 20] to [180, 100], touching the character tips at the bottom edge
    phantom_block = MagicMock()
    phantom_block.polygon = [[20, 20], [180, 20], [180, 100], [20, 100]]
    phantom_block.label = "SectionHeader"

    # With edge inset, the border overlap does not contaminate the block's contrast
    assert (
        svc._is_phantom_bleed_through_block(
            phantom_block, gray_arr, ink_contrast_reference=180.0
        )
        is True
    )


def test_page_ink_contrast_reference_resists_majority_phantom_blocks_on_sparse_page():
    import numpy as np

    # Sparse page (e.g. chapter end) with 1 real block (contrast ~214) and 2 phantom blocks (contrast ~34)
    gray_arr = np.full((200, 200), 254, dtype=np.uint8)
    gray_arr[10:40, 20:180] = 40  # 1 real block
    gray_arr[70:100, 20:180] = 220  # phantom block 1
    gray_arr[130:160, 20:180] = 220  # phantom block 2

    b_real = MagicMock(polygon=[[20, 10], [180, 10], [180, 40], [20, 40]], label="Text")
    b_ph1 = MagicMock(
        polygon=[[20, 70], [180, 70], [180, 100], [20, 100]], label="SectionHeader"
    )
    b_ph2 = MagicMock(
        polygon=[[20, 130], [180, 130], [180, 160], [20, 160]], label="Footnote"
    )

    paper = svc._page_paper_level(gray_arr)
    ref = svc._page_ink_contrast_reference([b_real, b_ph1, b_ph2], gray_arr, paper)

    assert svc._is_phantom_bleed_through_block(b_real, gray_arr, ref) is False
    assert svc._is_phantom_bleed_through_block(b_ph1, gray_arr, ref) is True
    assert svc._is_phantom_bleed_through_block(b_ph2, gray_arr, ref) is True


def _light_print_block(order: int, y: int, html: str) -> MagicMock:
    block = MagicMock()
    block.reading_order = order
    block.label = "Text"
    block.confidence = 0.95
    block.skipped = False
    block.error = False
    block.polygon = [[10, y], [190, y], [190, y + 30], [10, y + 30]]
    block.html = html
    return block


def test_process_page_sync_keeps_all_blocks_on_light_print_page():
    """Light/faded print (ink ~180 on white paper) must not be mistaken for
    bleed-through: phantom detection is relative to the page's own ink level,
    not a fixed absolute luminance."""
    import numpy as np

    img_arr = np.full((200, 200), 255, dtype=np.uint8)
    ys = (10, 60, 110, 160)
    for y in ys:
        img_arr[y + 5 : y + 25, 20:180] = 180  # faint but real ink strokes
    img = Image.fromarray(img_arr, mode="L")

    texts = [
        "بىرىنچى مىسرا تېكىستى",
        "ئىككىنچى مىسرا تېكىستى",
        "ئۈچىنچى مىسرا تېكىستى",
        "تۆتىنچى مىسرا تېكىستى",
    ]
    blocks = [
        _light_print_block(i, y, f"<p>{t}</p>")
        for i, (y, t) in enumerate(zip(ys, texts))
    ]
    mock_result = MagicMock()
    mock_result.blocks = blocks
    mock_predictor = MagicMock(return_value=[mock_result])

    markdown, _ = svc._process_page_sync(img, mock_predictor)

    for t in texts:
        assert t in markdown


def test_process_page_sync_drops_ghost_block_among_dark_print():
    import numpy as np

    img_arr = np.full((200, 200), 245, dtype=np.uint8)
    for y in (10, 60, 110):
        img_arr[y + 5 : y + 25, 20:180] = 30  # real dark ink
    img_arr[165:185, 20:180] = 200  # faint show-through from the verso
    img = Image.fromarray(img_arr, mode="L")

    blocks = [
        _light_print_block(0, 10, "<p>ھەقىقىي بىرىنچى قۇر</p>"),
        _light_print_block(1, 60, "<p>ھەقىقىي ئىككىنچى قۇر</p>"),
        _light_print_block(2, 110, "<p>ھەقىقىي ئۈچىنچى قۇر</p>"),
        _light_print_block(3, 160, "<p>ئارقا بەتتىن كۆرۈنگەن خىيالىي قۇر</p>"),
    ]
    mock_result = MagicMock()
    mock_result.blocks = blocks
    mock_predictor = MagicMock(return_value=[mock_result])

    markdown, _ = svc._process_page_sync(img, mock_predictor)

    assert "ھەقىقىي ئۈچىنچى قۇر" in markdown
    assert "خىيالىي قۇر" not in markdown


def test_process_page_sync_discards_phantom_and_hallucinated_blocks():
    import numpy as np

    img_arr = np.full((200, 200), 240, dtype=np.uint8)
    img_arr[10:30, 10:30] = 20  # Real text area
    img = Image.fromarray(img_arr, mode="L")

    # Real block
    b0 = MagicMock()
    b0.reading_order = 0
    b0.label = "Text"
    b0.confidence = 0.95
    b0.skipped = False
    b0.error = False
    b0.polygon = [[10, 10], [30, 10], [30, 30], [10, 30]]
    b0.html = "<p>بۇ ھەقىقىي ئۇيغۇرچە تېكىست ماقالىسىدۇر.</p>"

    # Phantom block (no dark ink)
    b1 = MagicMock()
    b1.reading_order = 1
    b1.label = "Text"
    b1.confidence = 0.80
    b1.skipped = False
    b1.error = False
    b1.polygon = [[100, 100], [150, 100], [150, 150], [100, 150]]
    b1.html = "<p>ھەممە نەرسە قۇرۇق ئورۇن.</p>"

    # Repetition loop block
    b2 = MagicMock()
    b2.reading_order = 2
    b2.label = "Text"
    b2.confidence = 0.80
    b2.skipped = False
    b2.error = False
    b2.polygon = [[10, 10], [30, 10], [30, 30], [10, 30]]
    b2.html = "<p>" + ("تەكرار تەكرار تەكرار سۆز ") * 8 + "</p>"

    # Hallucinated Arabic block
    b3 = MagicMock()
    b3.reading_order = 3
    b3.label = "Text"
    b3.confidence = 0.80
    b3.skipped = False
    b3.error = False
    b3.polygon = [[10, 10], [30, 10], [30, 30], [10, 30]]
    b3.html = "<p>في المثال رفاعه وعنايه ولسسنه ؟ فمستولهم من القنبله ولا وعلا عليه للـهلمه ولقلا بـوا فرعه</p>"

    mock_result = MagicMock()
    mock_result.blocks = [b0, b1, b2, b3]

    mock_predictor = MagicMock()
    mock_predictor.return_value = [mock_result]

    markdown, confidence = svc._process_page_sync(img, mock_predictor)

    assert "بۇ ھەقىقىي ئۇيغۇرچە تېكىست ماقالىسىدۇر." in markdown
    assert "ھەممە نەرسە قۇرۇق ئورۇن." not in markdown
    assert "تەكرار تەكرار" not in markdown
    assert "في المثال" not in markdown


def test_process_page_sync_preserves_dialogue_with_repeated_onomatopoeia():
    """Regression test: literary dialogue containing repeated sobbing/laughing
    interjections ('ھۈ - ھۈ - ھۈ ...') must not be dropped as a repetition loop
    or ghost-text hallucination."""
    import numpy as np

    img_arr = np.full((300, 300), 245, dtype=np.uint8)
    img_arr[10:250, 20:280] = 25
    img = Image.fromarray(img_arr, mode="L")

    b0 = _boxed_block("Text", "<p>بۈگۈن بۇ ئايالنىڭمۇ ئاغزى ئېچىلغان:</p>", 0, 20, 60)
    b1 = _boxed_block(
        "Text",
        "<p>— ئون مېتىر ئورۇس تىرىكىسى، ئۈچ مېتىر مەخمەل، يېپىپڭى چەكمەن، مەسكاپ ئۆتۈك، "
        "ھۈ - ھۈ - ھۈ ... ئىلاھىم قولىغا كۆيدۈرگۈ چىقار، سىل بولۇپ ئۆلەر ... ھۈ - ھۈ - ھۈ ...</p>",
        1,
        80,
        160,
    )
    b2 = _boxed_block(
        "Text",
        "<p>ئۇلۇغئاخۇن ئىسىملىك ئۆي ئىگىسى يەردە زوڭزىيىپ ئولتۇرۇۋېلىپ نالە قىلماقتا ئىدى:</p>",
        2,
        180,
        240,
    )

    mock_result = MagicMock()
    mock_result.blocks = [b0, b1, b2]
    mock_predictor = MagicMock(return_value=[mock_result])

    markdown, _ = svc._process_page_sync(img, mock_predictor)
    paragraphs = markdown.split("\n\n")
    assert len(paragraphs) == 3
    assert "ئون مېتىر ئورۇس تىرىكىسى" in paragraphs[1]
    assert "ھۈ - ھۈ - ھۈ" in paragraphs[1]


def test_block_html_to_markdown_preserves_lines_exactly():
    poem_html = (
        "<p>غېبى جانان، دېفى ھىجران تۇگەتتى ياش باھارمىنى،<br/>"
        "مېنى كىم كۆرسە پەرق ئەتمەس خازاندىن لالىزارمىنى .<br/>"
        "ئاقار سەل ئورنىدا ياشىم، غېرىب بولدى ئەزىز باشىم،<br/>"
        "ماڭا تار ئەيلىدى چۈنكى بۇ دەۋران ئۆز دىيارمىنى .</p>"
    )
    # Poem should keep newlines in block markdown and after clean_uyghur_text
    poem_md = svc._block_html_to_markdown(poem_html)
    assert poem_md.count("\n") == 3
    assert poem_md.split("\n")[0] == "غېبى جانان، دېفى ھىجران تۇگەتتى ياش باھارمىنى،"
    assert clean_uyghur_text(poem_md).count("\n") == 3

    prose_html = (
        "<p>خەيرىيەت، ئەمدى تاھارىتىڭنى ئال. مەن نامىزىمنى ئۆتۈۋېرەي، -<br/>"
        "دېدى شېرىكى كۈلۈمسىرەپ ئۇنىڭغا پىسەنت قىلماي.</p>"
    )
    # Block markdown preserves lines; clean_uyghur_text never merges them
    prose_md = svc._block_html_to_markdown(prose_html)
    assert prose_md.count("\n") == 1
    assert clean_uyghur_text(prose_md) == prose_md


def test_prose_dialogue_lines_preserved_during_cleanup():
    prose_dialogue = (
        "دىرەنزە، ھويلىلاردىن مارىشىپ، ھاسانشاھنى زاڭلىق قىلىشتى، قاقاقلاپ كۈلۈشتى:\n"
        "— ياغلىقلا تاڭسا چىرايلىق چوكان بولغۇدەك! - ھا - ھا - ھا!\n"
        "— پۆرمىلىك كۆينەك كىيسە ئېرىگىنى تارتىۋالامدو تېخى!\n"
        "— ۋاھ - ھا - ھا! ھېيى - ھېي!"
    )
    cleaned = clean_uyghur_text(prose_dialogue)
    assert cleaned.count("\n") == 3
    lines = cleaned.split("\n")
    assert lines[0].endswith("قاقاقلاپ كۈلۈشتى:")
    assert lines[1].startswith("— ياغلىقلا تاڭسا")
    assert lines[2].startswith("— پۆرمىلىك كۆينەك")
    assert lines[3].startswith("— ۋاھ - ھا - ھا!")


def test_enhance_dots_and_contrast():
    img = Image.new("RGB", (50, 50), color=(200, 200, 200))
    enhanced = svc.enhance_dots_and_contrast(img)
    assert enhanced.size == (50, 50)
    assert enhanced.mode == "RGB"

    # Also converts non-RGB mode
    gray_img = Image.new("L", (30, 30), color=128)
    enhanced_gray = svc.enhance_dots_and_contrast(gray_img)
    assert enhanced_gray.mode == "RGB"


def test_get_adaptive_page_zoom():
    mock_page = MagicMock()

    # Small pocketbook page (415 pt width) -> scales up to reach >= 1500 px
    mock_page.rect.width = 415.0
    zoom = svc.get_adaptive_page_zoom(
        mock_page, base_zoom=3.0, min_target_width_px=1500.0
    )
    assert zoom > 3.0
    assert 3.5 <= zoom <= 3.7

    # Large A4 page (595 pt width) -> keeps base_zoom
    mock_page.rect.width = 595.0
    assert svc.get_adaptive_page_zoom(mock_page, base_zoom=3.0) == 3.0

    # Exception during rect access safely falls back to base_zoom
    mock_page_err = MagicMock()
    mock_page_err.rect = None
    assert svc.get_adaptive_page_zoom(mock_page_err, base_zoom=3.0) == 3.0


def test_get_block_bbox():
    # Polygon with 4 points
    b1 = MagicMock()
    b1.polygon = [[10.0, 20.0], [50.0, 20.0], [50.0, 60.0], [10.0, 60.0]]
    b1.bbox = None
    assert svc._get_block_bbox(b1) == (10.0, 50.0, 20.0, 60.0)

    # Bbox fallback [x0, y0, x1, y1] -> (x0, x1, y0, y1)
    b2 = MagicMock()
    b2.polygon = None
    b2.bbox = [5.0, 15.0, 45.0, 55.0]
    assert svc._get_block_bbox(b2) == (5.0, 45.0, 15.0, 55.0)

    # Missing geometry
    b3 = MagicMock()
    b3.polygon = None
    b3.bbox = None
    assert svc._get_block_bbox(b3) is None


def test_process_page_sync_groups_verse_lines_into_couplets_and_separates_stanzas():
    """Verify single-line verse blocks with tight line spacing are grouped into stanzas,
    while wider stanza gaps result in distinct stanzas separated by empty lines."""
    img = Image.new("RGB", (1000, 1000))
    mock_predictor = MagicMock()
    mock_result = MagicMock()

    # Stanza 1: 4 lines, height=50 each, gap=2 px
    # Stanza 2: 4 lines, starting with gap=50 px from Stanza 1
    def make_verse_block(order, y0, y1, text):
        b = MagicMock()
        b.label = "Text"
        b.html = f"<p>{text}</p>"
        b.reading_order = order
        b.skipped = False
        b.error = False
        b.confidence = 0.95
        b.polygon = [
            [300.0, float(y0)],
            [800.0, float(y0)],
            [800.0, float(y1)],
            [300.0, float(y1)],
        ]
        b.bbox = None
        return b

    mock_result.blocks = [
        # Stanza 1
        make_verse_block(0, 100, 150, "زىنداننىڭ ئىچىدەك قاراڭغۇ كېچە..."),
        make_verse_block(1, 152, 202, "ھۇۋىلايدۇ ئىزغىرىن قۇترىغان بوران ."),
        make_verse_block(2, 204, 254, "ئېگىلىپ دەرەخلەر، سۇنىدۇ شاخلار،"),
        make_verse_block(3, 256, 306, "ئۇچىدۇ سارغايغان ياپراقلار ھەر يان ."),
        # Stanza 2 (gap = 356 - 306 = 50 px, line_height=50 -> gap/h = 1.0)
        make_verse_block(4, 356, 406, "گۈركىرەپ ماشىنا، دىرىلدىدى تام،"),
        make_verse_block(5, 408, 458, "ئاچقۇچە ئۈلگۈرمەي سۇندى دەرۋازا ."),
        make_verse_block(6, 460, 510, "كىرىشتى باستۇرۇپ بىر توپ «ئىسيانچى»،"),
        make_verse_block(7, 512, 562, "چىراغتا پارقىرار قالپاق ۋە نەيزە ."),
    ]

    with patch("engine.recognize.recognize_page", return_value=mock_result), patch(
        "engine.recognize._is_phantom_bleed_through_block", return_value=False
    ):
        markdown, mean_conf = svc._process_page_sync(img, mock_predictor)

    stanzas = markdown.split("\n\n")
    assert (
        len(stanzas) == 2
    ), f"Expected 2 stanzas separated by empty line, got {len(stanzas)}: {stanzas}"

    # Each stanza should contain exactly 4 lines separated by single newlines
    stanza1_lines = stanzas[0].split("\n")
    assert len(stanza1_lines) == 4
    assert stanza1_lines[0] == "زىنداننىڭ ئىچىدەك قاراڭغۇ كېچە..."
    assert stanza1_lines[3] == "ئۇچىدۇ سارغايغان ياپراقلار ھەر يان ."

    stanza2_lines = stanzas[1].split("\n")
    assert len(stanza2_lines) == 4
    assert stanza2_lines[0] == "گۈركىرەپ ماشىنا، دىرىلدىدى تام،"
    assert stanza2_lines[3] == "چىراغتا پارقىرار قالپاق ۋە نەيزە ."


def test_process_page_sync_groups_non_poem_lines_without_merging_or_separating():
    """When Surya over-segments a single prose paragraph into short per-line
    Text blocks (tight vertical spacing groups them as verse candidates), the
    lines must stay grouped as one block - not split into separate paragraphs
    by blank lines - but each line must be kept exactly as printed, never
    reflowed/merged into flowing prose with spaces."""
    img = Image.new("RGB", (1000, 1000))
    mock_predictor = MagicMock()
    mock_result = MagicMock()

    def make_line_block(order, y0, y1, text):
        b = MagicMock()
        b.label = "Text"
        b.html = f"<p>{text}</p>"
        b.reading_order = order
        b.skipped = False
        b.error = False
        b.confidence = 0.95
        b.polygon = [
            [300.0, float(y0)],
            [800.0, float(y0)],
            [800.0, float(y1)],
            [300.0, float(y1)],
        ]
        b.bbox = None
        return b

    mock_result.blocks = [
        make_line_block(0, 100, 150, "ئۇ ئۆيدىن چىقىپ كوچىغا قاراپ ماڭدى"),
        make_line_block(
            1, 152, 202, "يولدا كۆپ ئادەم بار ئىدى ئەمما ھېچكىم ئۇنى تونۇمايتتى"
        ),
        make_line_block(2, 204, 254, "ئاخىرى بازارغا يېتىپ باردى"),
    ]

    with patch("engine.recognize.recognize_page", return_value=mock_result), patch(
        "engine.recognize._is_phantom_bleed_through_block", return_value=False
    ):
        markdown, mean_conf = svc._process_page_sync(img, mock_predictor)

    assert "\n\n" not in markdown, (
        f"Expected the grouped non-poem lines to stay in one block, "
        f"got separate blocks: {markdown!r}"
    )
    assert (
        markdown == "ئۇ ئۆيدىن چىقىپ كوچىغا قاراپ ماڭدى\n"
        "يولدا كۆپ ئادەم بار ئىدى ئەمما ھېچكىم ئۇنى تونۇمايتتى\n"
        "ئاخىرى بازارغا يېتىپ باردى"
    )


def test_process_page_sync_groups_dense_prose_page_without_merging_lines():
    """Regression test from a real book page: Surya segmented one continuous
    prose paragraph (narration interleaved with em-dash dialogue) into 24
    separate single-line Text blocks. _is_single_line_verse_block's
    width-ratio and dash-start checks - meant to exclude non-poem content -
    also blocked ordinary full-width prose lines and dialogue-attribution
    lines from ever being considered for grouping at all, so each printed
    line ended up rendered as its own paragraph. Those checks were dropped so
    these lines are recognized as grouping candidates and stay together as
    one block - but each source line is kept exactly as printed, with no
    reflow/merge into flowing prose."""
    img = Image.new("RGB", (1500, 2270))
    mock_predictor = MagicMock()
    mock_result = MagicMock()

    def make_line_block(order, label, box, html):
        b = MagicMock()
        b.label = label
        b.html = html
        b.reading_order = order
        b.skipped = False
        b.error = False
        b.confidence = 0.95
        x0, x1, y0, y1 = box
        b.polygon = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
        b.bbox = None
        return b

    # Captured verbatim from Surya's real recognition output on the failing page.
    real_blocks = [
        (
            0,
            "Text",
            (205.5, 1360.5, 297.37, 542.53),
            "<p>ئالدىراش كېتىشۋاتاتتى. ئۇلارنىڭ ئارىسىدا ئۇچىسىغا جۈببەئى سىنجاپ يېپىنچاقلىۋالغان، ئۈستىگە يېشىل يېپەكتىن جۈببەۋە داستار كىيگەن، يېشى ئاتمىشلاردا بار بىر مويسىپىت كىشى ھەممىنىڭ ئالدىدا كېتىپ باراتتى.</p>",
        ),
        (
            1,
            "Text",
            (205.5, 1260.0, 540.26, 612.9),
            "<p>— مەنزىلگە يەنە قانچىلىك قالدۇق؟ — دەپ سورىدى ئۇ</p>",
        ),
        (
            2,
            "Text",
            (780.0, 1356.0, 603.82, 662.84),
            "<p>كەينىدىن كېلىۋاتقان بىرىدىن.</p>",
        ),
        (
            3,
            "Text",
            (205.5, 1260.0, 660.57, 726.4),
            "<p>— ئاز قالدۇق، نېمەتلىك پىرىم، ئەنە ئاۋۇ كۆرۈنگەن</p>",
        ),
        (
            4,
            "Text",
            (205.5, 1363.5, 719.59, 851.25),
            "<p>تۆپىلىكتىن ئاشساقلا ھەزرىتى سۇلتان مازىرىنىڭ ئالتۇن قۇببىلىرى كۆرۈنىدۇ! — دەپ جاۋاب بەردى ھېلىقى كىشى.</p>",
        ),
        (
            5,
            "Text",
            (205.5, 1260.0, 842.17, 908.0),
            "<p>— ھۆرمەتلىك مەككە خوجا، — دېدى بۇ چاغدا ئاتلىق</p>",
        ),
        (
            6,
            "Text",
            (205.5, 1363.5, 901.19, 964.75),
            "<p>كېتىۋاتقانلارنىڭ ئارىسىدىكى ياش بىرى، — سىلىنىڭ: «مانا</p>",
        ),
        (
            7,
            "Text",
            (205.5, 1363.5, 960.21, 1021.5),
            "<p>ئاز قالدۇق!» دېگەن سۆزلىرىنى بۈگۈن ئونىنچى قېتىم</p>",
        ),
        (
            8,
            "Text",
            (205.5, 1363.5, 1016.96, 1082.79),
            "<p>ئاڭلاۋاتىمىز! بىراق، قاق سەھەردىن باشلاپ ماڭغىلى</p>",
        ),
        (
            9,
            "Text",
            (205.5, 1363.5, 1078.25, 1144.08),
            "<p>تۇرىۋىدۇق، ئەلھال، ناماز ئەسىر ۋاقتىمۇ بولاي دەپ قالدى،</p>",
        ),
        (
            10,
            "Text",
            (205.5, 1363.5, 1139.54, 1205.37),
            "<p>قېنى ئۇ سىلى دېگەن ھەزرىتى سۇلتان مازىرىنىڭ ئالتۇن</p>",
        ),
        (
            11,
            "Text",
            (790.5, 1363.5, 1200.83, 1264.39),
            "<p>قۇببىسى؟ ھېچ كۆرۈنمەيدىغۇ؟</p>",
        ),
        (
            12,
            "Text",
            (205.5, 1260.0, 1264.39, 1327.95),
            "<p>— ئىنەللاھا مەئەسسابىرىن، سەۋر قىل ئى پەرزەنت</p>",
        ),
        (
            13,
            "Text",
            (205.5, 1363.5, 1323.41, 1389.24),
            "<p>مۇھەممەتئىمىن ئىشان! ئاللا بەندىلىرىگە سەۋر قىلىڭلار! دەپ</p>",
        ),
        (
            14,
            "Text",
            (205.5, 1363.5, 1382.43, 1448.26),
            "<p>ئۆگەتكەن، — دېدى ھېلىقى مويسىپىت كىشى بوش ئاۋاز بىلەن.</p>",
        ),
        (
            15,
            "Text",
            (205.5, 1260.0, 1443.72, 1507.28),
            "<p>— ئىنشائاللا، نېمەتلىك ئۇلۇغ پىرىم، ئەپۇ قىلغايسىز،</p>",
        ),
        (
            16,
            "Text",
            (205.5, 1363.5, 1502.74, 1566.3),
            "<p>مەن خېلىدىن بېرى ساياھەتكە چىقمىغانىدىم، — دېدى ئاتلىق</p>",
        ),
        (
            17,
            "Text",
            (205.5, 1363.5, 1561.76, 1627.59),
            "<p>ئادەملەرنىڭ ئارىسىدىكى مۇھەممەتئىمىن ئىشان دەپ ئاتالغان</p>",
        ),
        (
            18,
            "Text",
            (205.5, 1363.5, 1623.05, 1688.88),
            "<p>ھېلىقى يىگىت خۇشخۇيلۇق بىلەن كۈلۈپ تۇرۇپ، —</p>",
        ),
        (
            19,
            "Text",
            (205.5, 1363.5, 1684.34, 1750.17),
            "<p>ئۆسمۈرلۈك چاغلىرىمىزدا بىر نەچچە قېتىم پەدەرىمگە ئەگىشىپ</p>",
        ),
        (
            20,
            "Text",
            (205.5, 1363.5, 1745.63, 1811.46),
            "<p>ئەنجان، مەرغىلانغا سەپەر قىلغاننى ھېسابقا ئالمىغاندا، بۇنداق</p>",
        ),
        (
            21,
            "Text",
            (205.5, 1363.5, 1806.92, 1872.75),
            "<p>نەچچە كۈنلەپ ئۇزاق يول مېڭىپ باقمىغانىكەنمەن! بۇ ھەقىقەتەن</p>",
        ),
        (
            22,
            "Text",
            (562.5, 1363.5, 1865.94, 1929.5),
            "<p>ھاياتىمدىكى ئەڭ كۆڭۈللۈك سەپەر بولدى.</p>",
        ),
        (
            23,
            "Text",
            (205.5, 1260.0, 1924.96, 1990.79),
            "<p>— ئى پەرزەنت، ئاشۇ كۆڭۈلسىز پەرغانىنى تىلغا</p>",
        ),
        (24, "PageFooter", (1288.5, 1320.0, 2008.95, 2045.27), "<p>2</p>"),
    ]
    mock_result.blocks = [make_line_block(*data) for data in real_blocks]

    with patch("engine.recognize.recognize_page", return_value=mock_result), patch(
        "engine.recognize._is_phantom_bleed_through_block", return_value=False
    ):
        markdown, mean_conf = svc._process_page_sync(img, mock_predictor)

    paragraphs = markdown.split("\n\n")
    assert len(paragraphs) == 8, (
        f"Expected RTL-indented dialogue turns (x1=1260.0) to split cleanly while keeping "
        f"flush-right continuations (x1=1356..1363.5) grouped: got {len(paragraphs)}: {paragraphs}"
    )
    # The opening (already internally-merged by Surya) paragraph is untouched.
    assert paragraphs[0] == (
        "ئالدىراش كېتىشۋاتاتتى. ئۇلارنىڭ ئارىسىدا ئۇچىسىغا جۈببەئى سىنجاپ "
        "يېپىنچاقلىۋالغان، ئۈستىگە يېشىل يېپەكتىن جۈببەۋە داستار كىيگەن، يېشى "
        "ئاتمىشلاردا بار بىر مويسىپىت كىشى ھەممىنىڭ ئالدىدا كېتىپ باراتتى."
    )
    # Speaker 1's indented dialogue line (x1=1260.0) stays grouped with its flush-right continuation (x1=1356.0).
    assert paragraphs[1] == (
        "— مەنزىلگە يەنە قانچىلىك قالدۇق؟ — دەپ سورىدى ئۇ\n"
        "كەينىدىن كېلىۋاتقان بىرىدىن."
    )
    # Speaker 2's indented dialogue start (x1=1260.0) starts a new paragraph instead of merging into Speaker 1.
    assert paragraphs[2] == "— ئاز قالدۇق، نېمەتلىك پىرىم، ئەنە ئاۋۇ كۆرۈنگەن"
    assert paragraphs[3] == (
        "تۆپىلىكتىن ئاشساقلا ھەزرىتى سۇلتان مازىرىنىڭ ئالتۇن قۇببىلىرى "
        "كۆرۈنىدۇ! — دەپ جاۋاب بەردى ھېلىقى كىشى."
    )
    # Orders 5-23 split cleanly into 4 speaker paragraphs at each RTL right-margin indent (x1=1260.0),
    # while keeping all flush-right continuation lines attached inside each speaker's paragraph.
    assert len(paragraphs[4].split("\n")) == 7
    assert paragraphs[4].startswith("— ھۆرمەتلىك مەككە خوجا،")
    assert paragraphs[4].endswith("قۇببىسى؟ ھېچ كۆرۈنمەيدىغۇ؟")
    assert len(paragraphs[5].split("\n")) == 3
    assert paragraphs[5].startswith("— ئىنەللاھا مەئەسسابىرىن،")
    assert len(paragraphs[6].split("\n")) == 8
    assert paragraphs[6].startswith("— ئىنشائاللا، نېمەتلىك ئۇلۇغ پىرىم،")
    assert paragraphs[7] == "— ئى پەرزەنت، ئاشۇ كۆڭۈلسىز پەرغانىنى تىلغا"


def test_process_page_sync_preserves_prose_paragraphs_as_separate_blocks():
    """Verify that multi-line prose paragraphs detected by Surya are preserved as separate
    blocks separated by empty lines (\n\n) and not merged together as a single block."""
    img = Image.new("RGB", (859, 1200))
    mock_predictor = MagicMock()
    mock_result = MagicMock()

    def make_prose_block(order, bbox, text):
        b = MagicMock()
        b.label = "Text"
        b.html = f'<div data-label="Text"><p>{text}</p></div>'
        b.reading_order = order
        b.skipped = False
        b.error = False
        b.confidence = 0.98
        b.bbox = bbox
        b.polygon = None
        return b

    mock_result.blocks = [
        make_prose_block(
            0,
            (57.0, 132.0, 802.0, 261.0),
            "كەلتۈرگەن، شۇنداقلا ئۇيغۇر ھازىرقى زامان شېئىرىيىتىنىڭ ئالدىنقى قاراتارىدىكى ۋەكىللىرىنىڭ بىرىگە ئايلانغان. ئۇنىڭ «تاڭ شاماللىرى»، «ياخشى»، «مەن ئاق بايراق ئەمەس» قاتارلىق شېئىرلىرى، «ئۇلۇغ ئانا ھەققىدە چۆچەك»، «قەشقەر كېچىسى» قاتارلىق داستانلىرى ھازىرقى زامان ئۇيغۇر شېئىرىيىتىدە ئالاھىدە ئورۇن تۇتىدۇ.",
        ),
        make_prose_block(
            1,
            (57.0, 257.0, 802.0, 363.0),
            "ئابدۇرېھىم ئۆتكۈز 1980 - يىللاردىن تارتىپ بەدىئىي جەھەتتىكى تالانتىنى تارىخىي رومان ئىجادىيىتىگە قارىتىپ «ئىز»، «ئويغانغان زېمىن» رومانلىرىنى يازغان. بۇ رومانلار ئۇيغۇر رومانچىلىقىنىڭ شەكىللىك ئىشىگە ئاساس سالغان رومانلار بولۇپ ھېسابلىنىدۇ.",
        ),
        make_prose_block(
            2,
            (57.0, 358.0, 802.0, 435.0),
            "ئابدۇرېھىم ئۆتكۈز يەنە «تۈركىي تىللار دىۋانى»، «قۇتادغۇ بىدىلىك» قاتارلىق نادىر كلاسسىك ئەسەرلەرنى ھازىرقى زامان ئۇيغۇر تىلىدا نەشرگە تەييارلاش ئىشىدا ئالاھىدە تۆھپە قوشقان تەتقىقاتچى.",
        ),
        make_prose_block(
            3,
            (57.0, 432.0, 802.0, 687.0),
            "ھازىرغا قەدەر ئابدۇرېھىم ئۆتكۈزىنىڭ «يۈرەك مۇڭلىرى» (1946 - يىلى، لەنجۇ)، «تارىم بويلىرى» (1948 - يىلى، تيانشان نەشرىياتى) ناملىق شېئىرلار توپلىمى، «قەشقەر كېچىسى» (1980 - يىلى، شىنجاڭ خەلق نەشرىياتى) ناملىق داستانى، «ئۇمۇر مەنزىللىرى» (1985 - يىلى، شىنجاڭ ياشلار - ئۆسمۈرلەر نەشرىياتى) ناملىق شېئىرلار توپلىمى، «ئىز» (1985 - يىلى، شىنجاڭ خەلق نەشرىياتى)، «ئويغانغان زېمىن» (ئىككى قىسىم، 1988 -، 1994 - يىللىرى، شىنجاڭ خەلق نەشرىياتى) ناملىق رومانلىرى، «خەزىنىلەر بوسۇغىسىدا» (1996 - يىلى، شىنجاڭ خەلق نەشرىياتى) ناملىق ئىلمىي ماقالىلەر توپلىمى نەشر قىلىنغان.",
        ),
        make_prose_block(
            4,
            (57.0, 686.0, 802.0, 737.0),
            "بۇ توپلامغا شائىر ئابدۇرېھىم ئۆتكۈزىنىڭ ۋەكىللىك خاراكتېرىگە ئىگە لىرىك شېئىرلىرى كىرگۈزۈلدى.",
        ),
    ]

    with patch("engine.recognize.recognize_page", return_value=mock_result), patch(
        "engine.recognize._is_phantom_bleed_through_block", return_value=False
    ):
        markdown, mean_conf = svc._process_page_sync(img, mock_predictor)

    paragraphs = markdown.split("\n\n")
    assert (
        len(paragraphs) == 5
    ), f"Expected 5 paragraphs, got {len(paragraphs)}: {paragraphs}"
    cleaned = clean_uyghur_text(markdown)
    cleaned_paras = cleaned.split("\n\n")
    assert (
        len(cleaned_paras) == 5
    ), f"Expected 5 cleaned paragraphs, got {len(cleaned_paras)}"
    assert cleaned_paras[0].startswith("كەلتۈرگەن، شۇنداقلا")
    assert cleaned_paras[1].startswith("ئابدۇرېھىم ئۆتكۈز 1980")
    assert cleaned_paras[4].startswith("بۇ توپلامغا شائىر")


def _boxed_block(label, html, position, y0, y1, confidence=0.97):
    b = _block(label, html, position=position, confidence=confidence)
    b.polygon = [[10.0, y0], [190.0, y0], [190.0, y1], [10.0, y1]]
    return b


_LOOPED_HTML = (
    "<p>ھەممىدىن تولۇق نۇسخا بولۇپ، بۇ نۇسخىنى تۇنجى قېتىم تاتار ئالىمى زەكى "
    "ۋەلىدىي 1914 - يىلى پەرغانىدا تولۇق نۇسخىسى بولۇپ، بۇ نۇسخىنى تۇنجى قېتىم "
    "تاتار ئالىمى زەكى ۋەلىدىي 1914 - يىلى پەرغانىدا تولۇق نۇسخىسى بولۇپ، "
    "مەھمۇد كاشى</p>"
)


def test_process_page_sync_reocrs_looping_block_in_block_mode():
    img = Image.new("RGB", (200, 200))
    full_page = MagicMock()
    full_page.blocks = [
        _boxed_block("Text", "<p>بىرىنچى ئابزاس.</p>", 0, 10, 50),
        _boxed_block("Text", _LOOPED_HTML, 1, 60, 100),
        # Footnote truncated because the looping block "stole" its text.
        _boxed_block("Footnote", "<p>1. ھاجىپ - ئارىچى</p>", 2, 110, 150),
    ]
    block_mode = MagicMock()
    block_mode.blocks = [
        _boxed_block("Text", "<p>بىرىنچى ئابزاس!</p>", 0, 10, 50),
        _boxed_block(
            "Text",
            "<p>ھەممىدىن تولۇق نۇسخا بولۇپ، بۇ نۇسخىنى تاتار ئالىمى زەكى ۋەلىدىي 1914 - يىلى پەرغانىدا</p>",
            1,
            60,
            100,
        ),
        _boxed_block(
            "Footnote",
            "<p>1. ھاجىپ - ئارىچى، ۋاكالەتدار، خاننىڭ ئەڭ يېقىن مەسلىھەتچىسى</p>",
            2,
            110,
            150,
        ),
    ]
    predictor = MagicMock(return_value=[block_mode])

    with (
        patch("engine.recognize.recognize_page", return_value=full_page),
        patch("engine.recognize._is_phantom_bleed_through_block", return_value=False),
    ):
        markdown, _ = svc._process_page_sync(img, predictor)

    args, kwargs = predictor.call_args
    assert kwargs == {"full_page": False}
    layout = args[1][0]
    assert [b.label for b in layout.bboxes] == ["Text", "Text", "Footnote"]
    assert layout.bboxes[1].bbox == [10.0, 60.0, 190.0, 100.0]

    blocks = markdown.split("\n\n")
    # Untouched block keeps the (more accurate) full-page text.
    assert blocks[0] == "بىرىنچى ئابزاس."
    # Looping block replaced by its block-mode re-read.
    assert blocks[1].endswith("پەرغانىدا")
    assert blocks[1].count("زەكى") == 1
    # Truncated neighbour replaced because block mode recovered more text.
    assert blocks[2] == "1. ھاجىپ - ئارىچى، ۋاكالەتدار، خاننىڭ ئەڭ يېقىن مەسلىھەتچىسى"


def test_process_page_sync_does_not_reocr_clean_page():
    img = Image.new("RGB", (200, 200))
    full_page = MagicMock()
    full_page.blocks = [_boxed_block("Text", "<p>ئادەتتىكى تېكىست.</p>", 0, 10, 50)]
    predictor = MagicMock()

    with (
        patch("engine.recognize.recognize_page", return_value=full_page),
        patch("engine.recognize._is_phantom_bleed_through_block", return_value=False),
    ):
        markdown, _ = svc._process_page_sync(img, predictor)

    predictor.assert_not_called()
    assert markdown == "ئادەتتىكى تېكىست."


def test_process_page_sync_reocrs_cross_block_echo_and_drops_empty_phantom_block():
    img = Image.new("RGB", (200, 200))
    top_html = (
        "<p>(ئەلىگە سەن تېۋىپقا ئوخشارسەن بۇ كۈن،<br>"
        "ساڭا موھتاج ئېرۇر ئاغرىق — خەلق پۈتۈن).</p>"
    )
    mid_html = "<p>ئۆز دەۋرىدىكى رېئاللىققا قارىتا، يۈسۈپ خاس ھاجىپ ئۆزى ياراتقان غايىۋى پېرسوناژلار</p>"
    echo_html = (
        "<p>ئەلىگە سەن تېۋىپقا ئوخشارسەن بۇ كۈن،<br>"
        "ساڭا موھتاج ئېرۇر ئاغرىق — خەلق پۈتۈن</p>"
    )
    full_page = MagicMock()
    full_page.blocks = [
        _boxed_block("Text", top_html, 0, 10, 50),
        _boxed_block("Text", mid_html, 1, 60, 120),
        _boxed_block("Text", echo_html, 2, 130, 170),
    ]

    block_mode = MagicMock()
    block_mode.blocks = [
        _boxed_block("Text", top_html, 0, 10, 50),
        _boxed_block("Text", mid_html, 1, 60, 120),
        # In block mode, the empty margin crop yields empty html
        _boxed_block("Text", "", 2, 130, 170),
    ]
    predictor = MagicMock(return_value=[block_mode])

    with (
        patch("engine.recognize.recognize_page", return_value=full_page),
        patch("engine.recognize._is_phantom_bleed_through_block", return_value=False),
    ):
        markdown, _ = svc._process_page_sync(img, predictor)

    predictor.assert_called_once()
    _, kwargs = predictor.call_args
    assert kwargs == {"full_page": False}

    blocks = markdown.split("\n\n")
    # Top block is kept
    assert "(ئەلىگە سەن تېۋىپقا" in blocks[0]
    # Middle block is kept
    assert "يۈسۈپ خاس ھاجىپ" in blocks[1]
    # Echo block was dropped (not in output)
    assert len(blocks) == 2


def test_process_page_sync_reocrs_cross_block_echo_in_combined_block():
    img = Image.new("RGB", (200, 200))
    top_html = (
        "<p>(ئەلىگە سەن تېۋىپقا ئوخشارسەن بۇ كۈن،<br>"
        "ساڭا موھتاج ئېرۇر ئاغرىق — خەلق پۈتۈن).</p>"
    )
    combined_html = (
        "<p>ئۆز دەۋرىدىكى رېئاللىققا قارىتا، يۈسۈپ خاس ھاجىپ ئۆزى ياراتقان غايىۋى پېرسوناژلار<br>"
        "ئەلىگە سەن تېۋىپقا ئوخشارسەن بۇ كۈن،<br>"
        "ساڭا موھتاج ئېرۇر ئاغرىق — خەلق پۈتۈن</p>"
    )
    clean_last_html = "<p>ئۆز دەۋرىدىكى رېئاللىققا قارىتا، يۈسۈپ خاس ھاجىپ ئۆزى ياراتقان غايىۋى پېرسوناژلار</p>"

    full_page = MagicMock()
    full_page.blocks = [
        _boxed_block("Text", top_html, 0, 10, 50),
        _boxed_block("Text", combined_html, 1, 60, 120),
    ]

    block_mode = MagicMock()
    block_mode.blocks = [
        _boxed_block("Text", top_html, 0, 10, 50),
        _boxed_block("Text", clean_last_html, 1, 60, 120),
    ]
    predictor = MagicMock(return_value=[block_mode])

    with (
        patch("engine.recognize.recognize_page", return_value=full_page),
        patch("engine.recognize._is_phantom_bleed_through_block", return_value=False),
    ):
        markdown, _ = svc._process_page_sync(img, predictor)

    predictor.assert_called_once()
    blocks = markdown.split("\n\n")
    assert len(blocks) == 2
    assert "(ئەلىگە سەن تېۋىپقا" in blocks[0]
    assert (
        blocks[1]
        == "ئۆز دەۋرىدىكى رېئاللىققا قارىتا، يۈسۈپ خاس ھاجىپ ئۆزى ياراتقان غايىۋى پېرسوناژلار"
    )


def test_is_vertical_marginalia_block():
    img_w, img_h = 1000.0, 1400.0
    # Left margin vertical running header (e.g. x: 50..80, y: 400..600 -> h=200, w=30)
    left_marginalia = MagicMock()
    left_marginalia.polygon = [
        [50.0, 400.0],
        [80.0, 400.0],
        [80.0, 600.0],
        [50.0, 600.0],
    ]
    assert svc._is_vertical_marginalia_block(left_marginalia, img_w, img_h) is True

    # Right margin vertical running header
    right_marginalia = MagicMock()
    right_marginalia.polygon = [
        [930.0, 400.0],
        [960.0, 400.0],
        [960.0, 600.0],
        [930.0, 600.0],
    ]
    assert svc._is_vertical_marginalia_block(right_marginalia, img_w, img_h) is True

    # Normal horizontal body line (w=600, h=40)
    body_block = MagicMock()
    body_block.polygon = [
        [200.0, 400.0],
        [800.0, 400.0],
        [800.0, 440.0],
        [200.0, 440.0],
    ]
    assert svc._is_vertical_marginalia_block(body_block, img_w, img_h) is False

    # Centered tall element (not in side margin)
    centered = MagicMock()
    centered.polygon = [[450.0, 200.0], [550.0, 200.0], [550.0, 700.0], [450.0, 700.0]]
    assert svc._is_vertical_marginalia_block(centered, img_w, img_h) is False


def test_process_page_sync_discards_vertical_marginalia_block():
    img = Image.new("RGB", (1000, 1400))
    body_html = "<p>ئاساسىي تېكىست.</p>"
    marginalia_html = "<p>قۇتادغۇ بىلىك</p>"

    body = _boxed_block("Text", body_html, 0, 100, 200)
    body.polygon = [[200.0, 100.0], [800.0, 100.0], [800.0, 200.0], [200.0, 200.0]]

    marginalia = _boxed_block("PageFooter", marginalia_html, 1, 400, 600)
    marginalia.polygon = [[50.0, 400.0], [80.0, 400.0], [80.0, 600.0], [50.0, 600.0]]

    full_page = MagicMock()
    full_page.blocks = [body, marginalia]
    predictor = MagicMock()

    with (
        patch("engine.recognize.recognize_page", return_value=full_page),
        patch("engine.recognize._is_phantom_bleed_through_block", return_value=False),
    ):
        markdown, _ = svc._process_page_sync(img, predictor)

    assert "قۇتادغۇ بىلىك" not in markdown
    assert markdown == "ئاساسىي تېكىست."


def test_suppress_bleed_through_preserves_clean_white_pages():
    import numpy as np

    # Page with clean white background (all pixels 250) and black text (0)
    arr = np.full((100, 100, 3), 250, dtype=np.uint8)
    arr[10:15, 10:15] = 0
    img = Image.fromarray(arr)

    processed = svc.suppress_bleed_through(img)
    # On clean white pages (bg_val >= 248), the original image should be returned untouched
    assert processed is img


def test_suppress_bleed_through_enhances_light_faded_scan_without_eroding_strokes():
    import numpy as np

    # Light-printed scan: paper=254, darkest ink strokes=110, thin letter loops=175,
    # faint reverse-side show-through=238
    arr = np.full((200, 200, 3), 254, dtype=np.uint8)
    arr[30:50, 30:120] = 110  # main faded ink core (ink_p10 = 110 >= 70)
    arr[60:62, 40:100] = 175  # thin 2px letter loop / connecting stroke
    arr[120:140, 40:140] = 238  # faint reverse-side show-through

    processed = svc.suppress_bleed_through(Image.fromarray(arr))
    out = np.array(processed)

    # Faded main ink (110) is darkened significantly toward black (< 40)
    assert float(out[40, 60, 0]) < 40.0
    # Thin letter loop (175) is preserved and darkened (< 160), NOT erased to 255
    assert float(out[60, 70, 0]) < 160.0
    # Faint reverse-side show-through (238) is clipped to pure white (255)
    assert int(out[130, 80, 0]) == 255


def test_suppress_bleed_through_removes_verso_on_dark_ink_scan():
    import numpy as np

    # Dark-ink scan with heavy verso bleed-through: paper=252, front ink=10,
    # verso bleed-through=205, and 1px dark speckle=125
    arr = np.full((200, 200, 3), 252, dtype=np.uint8)
    arr[30:50, 30:120] = 10  # solid dark front-side ink (ink_p10 = 10 < 70)
    arr[100:130, 40:150] = 205  # reverse-side bleed-through band
    arr[160, 160] = 125  # isolated 1px bleed-through speckle

    processed = svc.suppress_bleed_through(Image.fromarray(arr))
    out = np.array(processed)

    # Dark front-side ink stays pure black (0)
    assert int(out[40, 60, 0]) == 0
    # Reverse-side bleed-through (205) and 1px speckle (125) are suppressed to clean white (255)
    assert int(out[115, 80, 0]) == 255
    assert int(out[160, 160, 0]) == 255


def test_suppress_bleed_through_real_fixtures():
    from pathlib import Path
    import numpy as np

    repo_root = Path(__file__).resolve().parents[4]
    bleed_path = repo_root / "tests" / "fixtures" / "bleed_through_page.png"
    light_path = repo_root / "tests" / "fixtures" / "light_page.png"
    if not (bleed_path.exists() and light_path.exists()):
        pytest.skip("Real scan fixtures not present")

    # 1. bleed_through_page.png: top bleed-through margin (y=30..180) is washed out toward white
    bleed_img = Image.open(bleed_path)
    bleed_out = np.array(svc.suppress_bleed_through(bleed_img).convert("L"))
    assert float(np.mean(bleed_out[30:180, 100:900] >= 250)) > 0.97

    # 2. light_page.png: faded ink strokes are darkened (not erased) while blank gap stays clean white
    light_img = Image.open(light_path)
    light_raw = np.array(light_img.convert("L"))
    light_out = np.array(svc.suppress_bleed_through(light_img).convert("L"))
    # Faded foreground ink pixels (originally 100..150, mean ~128) are darkened significantly (< 75)
    faded_ink_mask = (light_raw >= 100) & (light_raw <= 150)
    assert float(np.mean(light_out[faded_ink_mask])) < 75.0
    # Faint show-through in the middle gap (y=1500..1850) is clipped to clean white
    assert float(np.mean(light_out[1500:1850, 200:1400] >= 250)) > 0.99


def test_block_ink_contrast_sparse_text_block():
    import numpy as np

    # A large block (e.g. 200x500 = 100,000 pixels) where only 500 pixels (~0.5%) are dark text
    img_gray = np.full((300, 600), 250.0, dtype=np.float32)
    # Dark text strokes (value 30.0)
    img_gray[50:52, 50:300] = 30.0  # 2 x 250 = 500 pixels

    block = MagicMock()
    block.polygon = [[40.0, 40.0], [550.0, 40.0], [550.0, 240.0], [40.0, 240.0]]

    contrast = svc._block_ink_contrast(block, img_gray, paper_level=250.0)
    assert contrast is not None
    # Contrast should be close to 250 - 30 = 220, NOT dropped to ~0 because of 5th percentile
    assert contrast > 180.0


def _ocr_mock_page():
    page = MagicMock()
    pix = MagicMock()
    pix.samples = bytes([10, 250] * 1500)
    pix.tobytes.return_value = _fake_png_bytes()
    page.get_pixmap.return_value = pix
    return page


def test_is_vertical_marginalia_preserves_short_horizontal_word_at_right_margin():
    img_w, img_h = 1500.0, 2270.0
    # Single short RTL word at the right edge of a wide text column (w=30, h=58 -> 2.5% of page height)
    short_rtl_word = MagicMock()
    short_rtl_word.polygon = [
        [1280.0, 600.0],
        [1310.0, 600.0],
        [1310.0, 658.0],
        [1280.0, 658.0],
    ]
    assert svc._is_vertical_marginalia_block(short_rtl_word, img_w, img_h) is False


def test_format_table_row_preserves_numbered_chapter_titles():
    assert (
        svc._format_table_row("1 - باب. مۇقەددىمە ..... 15")
        == "| 1 - باب. مۇقەددىمە | 15 |"
    )
    assert (
        svc._format_table_row("1945 - يىلقى ۋەقەلەر ..... 82")
        == "| 1945 - يىلقى ۋەقەلەر | 82 |"
    )
    assert (
        svc._format_table_row("15 ..... 1 - باب. مۇقەددىمە")
        == "| 1 - باب. مۇقەددىمە | 15 |"
    )
    assert svc._format_table_row("3 ..... باب بىر") == "| باب بىر | 3 |"


def test_block_html_to_markdown_separates_heading_from_following_paragraphs():
    mixed_html = (
        '<div data-label="SectionHeader">'
        "<h2>بىرىنچى باب</h2>"
        "<p>بۇ بىرىنچى ئابزاس تېكىستى.<br/>ئىككىنچى قۇر.</p>"
        "</div>"
    )
    assert (
        svc._block_html_to_markdown(mixed_html, "SectionHeader")
        == "## بىرىنچى باب\n\nبۇ بىرىنچى ئابزاس تېكىستى.\nئىككىنچى قۇر."
    )


def test_reocr_looping_blocks_preserves_cross_block_refrain_on_crop_error():
    img = Image.new("RGB", (200, 200))
    chorus_html = (
        "<p>ئەلىگە سەن تېۋىپقا ئوخشارسەن بۇ كۈن،<br>"
        "ساڭا موھتاج ئېرۇر ئاغرىق — خەلق پۈتۈن.</p>"
    )
    mid_html = "<p>ئىككىنچى كۇپلېت مىسرالىرى بۇ يەردە داۋام قىلىدۇ.</p>"

    full_page = MagicMock()
    full_page.blocks = [
        _boxed_block("Text", chorus_html, 0, 10, 50),
        _boxed_block("Text", mid_html, 1, 60, 110),
        _boxed_block("Text", chorus_html, 2, 120, 170),
    ]

    errored_crop = _boxed_block("Text", "", 2, 120, 170)
    errored_crop.error = True
    block_mode = MagicMock()
    block_mode.blocks = [
        _boxed_block("Text", chorus_html, 0, 10, 50),
        _boxed_block("Text", mid_html, 1, 60, 110),
        errored_crop,
    ]
    predictor = MagicMock(return_value=[block_mode])

    with (
        patch("engine.recognize.recognize_page", return_value=full_page),
        patch("engine.recognize._is_phantom_bleed_through_block", return_value=False),
    ):
        markdown, _ = svc._process_page_sync(img, predictor)

    blocks = markdown.split("\n\n")
    assert len(blocks) == 3
    assert "ئەلىگە سەن تېۋىپقا" in blocks[0]
    assert "ئەلىگە سەن تېۋىپقا" in blocks[2]


def test_reocr_looping_blocks_preserves_non_loop_bibliography_on_crop_error():
    img = Image.new("RGB", (200, 200))
    bib_html = (
        "<p>«سۇڭ سۇلالىسى تارىخى» (يۈەن سۇلالىسى دەۋرىدە ئۆتكەن توغتو قاتارلىقلار يازغان)، "
        "«لياۋ سۇلالىسى تارىخى» (يۈەن سۇلالىسى دەۋرىدە ئۆتكەن توغتو قاتارلىقلار يازغان)، "
        "«جىن سۇلالىسى تارىخى» (يۈەن سۇلالىسى دەۋرىدە ئۆتكەن توغتو قاتارلىقلار يازغان).</p>"
    )
    body_html = "<p>«24 تارىخ» جەمئىي 3249 جىلد، تەخمىنەن 40 مىليون خەت.</p>"

    full_page = MagicMock()
    full_page.blocks = [
        _boxed_block("Text", bib_html, 0, 10, 80),
        _boxed_block("Text", body_html, 1, 90, 140),
    ]

    errored_crop = _boxed_block("Text", "", 0, 10, 80)
    errored_crop.error = True
    block_mode = MagicMock()
    block_mode.blocks = [errored_crop, _boxed_block("Text", body_html, 1, 90, 140)]
    predictor = MagicMock(return_value=[block_mode])

    with (
        patch("engine.recognize.recognize_page", return_value=full_page),
        patch("engine.recognize._is_phantom_bleed_through_block", return_value=False),
    ):
        markdown, _ = svc._process_page_sync(img, predictor)

    blocks = markdown.split("\n\n")
    assert len(blocks) == 2
    assert "سۇڭ سۇلالىسى تارىخى" in blocks[0]
    assert "3249" in blocks[1]


def test_retry_capped_blocks_recovers_length_truncated_paragraph():
    img = Image.new("RGB", (200, 300))
    ok_block = _boxed_block("Text", "<p>بىرىنچى قىسقا ئابزاس.</p>", 0, 10, 50)
    capped_block = _boxed_block(
        "Text", "<p>ئۇزۇن ئابزاسنىڭ يېرىمى كېسىلىپ قالدى</p>", 1, 60, 260
    )
    capped_block.error = True
    full_page = MagicMock()
    full_page.blocks = [ok_block, capped_block]

    recovered_block = _boxed_block(
        "Text",
        "<p>ئۇزۇن ئابزاس تولۇق قايتا تونۇلدى ۋە ئاخىرىغىچە چىقتى.</p>",
        1,
        60,
        260,
    )
    retry_result = MagicMock()
    retry_result.blocks = [recovered_block]
    predictor = MagicMock(return_value=[retry_result])

    with (
        patch("engine.recognize.recognize_page", return_value=full_page),
        patch("engine.recognize._is_phantom_bleed_through_block", return_value=False),
    ):
        markdown, _ = svc._process_page_sync(img, predictor)

    args, kwargs = predictor.call_args
    assert kwargs == {"full_page": False}
    layout = args[1][0]
    assert len(layout.bboxes) == 1
    assert layout.bboxes[0].count >= 4096

    assert "بىرىنچى قىسقا ئابزاس." in markdown
    assert "تولۇق قايتا تونۇلدى" in markdown
    assert "يېرىمى كېسىلىپ قالدى" not in markdown


def test_block_html_to_markdown_formats_paragraph_toc_entries():
    html = (
        '<div data-label="TableOfContents">'
        "<p>مۇندەرىجە</p>"
        "<p>كىرىش سۆز ..... 1<br/>بىرىنچى باب ..... 15</p>"
        "</div>"
    )
    assert (
        svc._block_html_to_markdown(html, "TableOfContents")
        == "مۇندەرىجە\n\n| كىرىش سۆز | 1 |\n| بىرىنچى باب | 15 |"
    )


def test_process_page_sync_formats_multiline_dot_leader_toc_text_blocks():
    img = Image.new("RGB", (800, 1200))
    full_page = MagicMock()
    full_page.blocks = [
        _boxed_block("SectionHeader", "<h2>مۇندەرىجە</h2>", 0, 50, 90),
        _boxed_block("Text", "<p>مۇقەددىمە ..... 1</p>", 1, 120, 160),
        _boxed_block(
            "Text",
            "<p>بەشىنچى باب « قۇتادغۇبىلىك » ۋە قاراخانىلارنىڭ<br/>"
            "ئەلنى قانۇن بىلەن ئىدارە قىلغان دەۋر-<br/>"
            "لىرى ..... 232</p>",
            2,
            170,
            260,
        ),
        _boxed_block(
            "Text",
            "<p>يەتتىنچى باب « قۇتادغۇبىلىك » تە بۈگۈن ئۈچۈن<br/>"
            "ئەينەك قىلىشقا تېگىشلىك ئالتە مەسىلە .. 322</p>",
            3,
            270,
            340,
        ),
    ]
    predictor = MagicMock()

    with (
        patch("engine.recognize.recognize_page", return_value=full_page),
        patch("engine.recognize._is_phantom_bleed_through_block", return_value=False),
    ):
        markdown, _ = svc._process_page_sync(img, predictor)

    predictor.assert_not_called()
    assert markdown == (
        "## مۇندەرىجە\n\n"
        "| مۇقەددىمە | 1 |\n"
        "| بەشىنچى باب « قۇتادغۇبىلىك » ۋە قاراخانىلارنىڭ ئەلنى قانۇن بىلەن ئىدارە قىلغان دەۋرلىرى | 232 |\n"
        "| يەتتىنچى باب « قۇتادغۇبىلىك » تە بۈگۈن ئۈچۈن ئەينەك قىلىشقا تېگىشلىك ئالتە مەسىلە | 322 |"
    )


def test_process_page_sync_reocrs_corrupted_toc_page_line_by_line():
    import numpy as np
    from types import SimpleNamespace

    img_arr = np.full((600, 1000, 3), 250, dtype=np.uint8)
    # Draw tall dark ink for missed left-margin digit '1' on row y=160..195 at x=120..128
    img_arr[165:190, 120:128] = 20
    img = Image.fromarray(img_arr)

    full_page = MagicMock()
    corrupted = _boxed_block(
        "Text",
        "<p>بىرىنچى باب تارىخىي سەۋەب ..........<|635|> 1 . "
        "شەخسىي ھاكىممۇتلەقلىق ..........<|325|></p>",
        1,
        110,
        360,
    )
    corrupted.polygon = [[110.0, 110.0], [900.0, 110.0], [900.0, 360.0], [110.0, 360.0]]
    footer = _boxed_block("PageFooter", "<p>1</p>", 2, 540, 575)
    footer.polygon = [[120.0, 540.0], [140.0, 540.0], [140.0, 575.0], [120.0, 575.0]]
    heading = _boxed_block("SectionHeader", "<h2>مۇندەرىجە</h2>", 0, 40, 80)
    heading.polygon = [[420.0, 40.0], [580.0, 40.0], [580.0, 80.0], [420.0, 80.0]]
    full_page.blocks = [heading, corrupted, footer]

    det_boxes = [
        SimpleNamespace(bbox=[420.0, 40.0, 580.0, 80.0]),  # مۇندەرىجە
        SimpleNamespace(bbox=[180.0, 110.0, 880.0, 150.0]),  # wrapped line 1
        SimpleNamespace(
            bbox=[350.0, 160.0, 880.0, 195.0]
        ),  # wrapped line 2 (missed '1' at x=120..128)
        SimpleNamespace(bbox=[180.0, 220.0, 880.0, 260.0]),  # entry 2 title
        SimpleNamespace(
            bbox=[115.0, 225.0, 160.0, 255.0]
        ),  # entry 2 page num ('S59' -> '559')
        SimpleNamespace(bbox=[120.0, 540.0, 140.0, 575.0]),  # discarded footer '1'
    ]
    mock_detector = MagicMock(return_value=[SimpleNamespace(bboxes=det_boxes)])

    crop_blocks = [
        SimpleNamespace(html="<h2>مۇندەرىجە</h2>", error=False),
        SimpleNamespace(html="<p>بىرىنچى باب تارىخىي ئارقا كۆرۈنۈشى</p>", error=False),
        SimpleNamespace(html="<p>ۋە قوزغىلىشىدىكى سەۋەب ........</p>", error=False),
        SimpleNamespace(html="<p>1</p>", error=False),  # synthesized left-margin crop!
        SimpleNamespace(
            html="<p>2 . مەڭگۈ ئۇنتۇلمايدىغان ساۋاق .....</p>", error=False
        ),
        SimpleNamespace(html="<h3>S59</h3>", error=False),
    ]
    predictor = MagicMock(return_value=[SimpleNamespace(blocks=crop_blocks)])

    with (
        patch("engine.recognize.recognize_page", return_value=full_page),
        patch("engine.recognize._get_toc_line_detector", return_value=mock_detector),
        patch("engine.recognize._is_phantom_bleed_through_block", return_value=False),
    ):
        markdown, _ = svc._process_page_sync(img, predictor)

    predictor.assert_called_once()
    assert predictor.call_args.kwargs == {"full_page": False}
    assert markdown == (
        "## مۇندەرىجە\n\n"
        "| بىرىنچى باب تارىخىي ئارقا كۆرۈنۈشى ۋە قوزغىلىشىدىكى سەۋەب | 1 |\n"
        "| 2 . مەڭگۈ ئۇنتۇلمايدىغان ساۋاق | 559 |"
    )


def test_process_page_sync_collapsed_toc_falls_back_to_text_split_without_detector():
    img = Image.new("RGB", (400, 600))
    full_page = MagicMock()
    full_page.blocks = [
        _boxed_block(
            "Text",
            "<p>1. بىرىنچى تېما .......... 234 "
            "2. ئىككىنچى تېما .......... 273 "
            "3. ئۈچىنچى تېما .......... 301</p>",
            0,
            50,
            300,
        )
    ]
    mock_detector = MagicMock(return_value=[])
    predictor = MagicMock()

    with (
        patch("engine.recognize.recognize_page", return_value=full_page),
        patch("engine.recognize._get_toc_line_detector", return_value=mock_detector),
        patch("engine.recognize._is_phantom_bleed_through_block", return_value=False),
    ):
        markdown, _ = svc._process_page_sync(img, predictor)

    assert markdown == (
        "| 1. بىرىنچى تېما | 234 |\n"
        "| 2. ئىككىنچى تېما | 273 |\n"
        "| 3. ئۈچىنچى تېما | 301 |"
    )


def test_needs_toc_line_reocr_triggers_on_orphaned_dot_leaders_missing_page_numbers():
    blocks = [
        _boxed_block("Text", "<p>1 . بىرىنچى تېما .......... 485</p>", 0, 50, 90),
        _boxed_block(
            "Text", "<p>2 . ئىككىنچى تېما ....................</p>", 1, 100, 140
        ),
        _boxed_block(
            "Text", "<p>3 . ئۈچىنچى تېما ....................</p>", 2, 150, 190
        ),
        _boxed_block(
            "Text", "<p>4 . تۆتىنچى تېما ....................</p>", 3, 200, 240
        ),
    ]
    assert svc._is_unformatted_toc_page(blocks) is True
    assert svc._needs_toc_line_reocr(blocks) is True


def test_block_html_to_markdown_prefixes_title_and_section_header_wrapped_in_p():
    assert svc._block_html_to_markdown("<p>بىرىنچى باب</p>", "Title") == "# بىرىنچى باب"
    assert (
        svc._block_html_to_markdown("<p>كىرىش سۆز</p>", "SectionHeader")
        == "## كىرىش سۆز"
    )
    # Multi-line SectionHeader wrapped in <p> with <br> joins onto a single heading line
    assert (
        svc._block_html_to_markdown(
            "<p>بىرىنچى باب<br/>تارىخىي ئارقا كۆرۈنۈشى</p>", "SectionHeader"
        )
        == "## بىرىنچى باب تارىخىي ئارقا كۆرۈنۈشى"
    )
    # Already prefixed or h1-h6 stays intact
    assert (
        svc._block_html_to_markdown("<h1>چوڭ ماۋزۇ</h1>", "SectionHeader")
        == "# چوڭ ماۋزۇ"
    )


def test_process_page_sync_captures_detected_page_number_preferring_footer_and_rejecting_phantom():
    import numpy as np

    # Page background 245, real ink at 30, phantom bleed-through header at 220
    img_arr = np.full((300, 200), 245, dtype=np.uint8)
    img_arr[10:30, 20:180] = 220  # Phantom PageHeader ("99")
    img_arr[60:150, 20:180] = 30  # Real Text block
    img_arr[250:280, 20:180] = 30  # Real PageFooter ("24")
    img = Image.fromarray(img_arr, mode="L")

    b_header = _boxed_block("PageHeader", "<p>99</p>", 0, 10, 30)
    b_text = _boxed_block("Text", "<p>بۇ ھەقىقىي تېكىست.</p>", 1, 60, 150)
    b_footer = _boxed_block("PageFooter", "<p>— 24 —</p>", 2, 250, 280)

    mock_result = MagicMock()
    mock_result.blocks = [b_header, b_text, b_footer]
    mock_predictor = MagicMock(return_value=[mock_result])

    markdown, _, footer_num, header_num = svc._run_process_page_sync(
        img, mock_predictor
    )
    assert markdown == "بۇ ھەقىقىي تېكىست."
    assert footer_num == 24
    assert header_num is None


def test_toc_tablizes_anthology_entries_with_authors_and_parenthesized_page_numbers():
    from types import SimpleNamespace
    import numpy as np

    collapsed_anthology = (
        "تۇل خوتۇن ..... ئۆمەرجان ساۋۇت ( 1 ) "
        "بۇ چۈش ئەمەس..... مەمتىمىن ھوشۇر ( 12 ) "
        "مۆڭگۈز ..... توختى ئايۇپ ( 47 ) "
        "قارىغايسۇ جىلغىسىدىكى كۆلكە ۋە كۆز يېشى.... زوردۇن سابىر ( 93 ) "
        "سادا ..... زۇلپىقار (121) "
        "ئىمامنىڭ خوتۇنى ..... ئاتاۋۇللا تۇرسۇنتوختى (143) "
        "يېڭى قوشنا ..... نۇرمەھەممەت توختى (166) "
        "ھاڭگىرت كۆلى ..... خالىدە ئىسرايىل (210) "
        "قۇتلۇق كېچە ..... تۇردىھاجى ئابدۇغوپۇر (250) "
        "ئايالىمنىڭ كۈندىلىك خاتىرىسى ..... ئەنۋەر غوپۇر (286) "
        "گۈزەل قىرغاق ..... ماخمۇت مەھەممەت (315) "
        "سىزنى سۆيەتتىم ..... ياسىن نىياز (335) "
        "ھالاكەت ..... پەرھات تۇرسۇن (369)"
    )
    expected_table = (
        "## مۇندەرىجە\n\n"
        "| تۇل خوتۇن ئۆمەرجان ساۋۇت | 1 |\n"
        "| بۇ چۈش ئەمەس مەمتىمىن ھوشۇر | 12 |\n"
        "| مۆڭگۈز توختى ئايۇپ | 47 |\n"
        "| قارىغايسۇ جىلغىسىدىكى كۆلكە ۋە كۆز يېشى زوردۇن سابىر | 93 |\n"
        "| سادا زۇلپىقار | 121 |\n"
        "| ئىمامنىڭ خوتۇنى ئاتاۋۇللا تۇرسۇنتوختى | 143 |\n"
        "| يېڭى قوشنا نۇرمەھەممەت توختى | 166 |\n"
        "| ھاڭگىرت كۆلى خالىدە ئىسرايىل | 210 |\n"
        "| قۇتلۇق كېچە تۇردىھاجى ئابدۇغوپۇر | 250 |\n"
        "| ئايالىمنىڭ كۈندىلىك خاتىرىسى ئەنۋەر غوپۇر | 286 |\n"
        "| گۈزەل قىرغاق ماخمۇت مەھەممەت | 315 |\n"
        "| سىزنى سۆيەتتىم ياسىن نىياز | 335 |\n"
        "| ھالاكەت پەرھات تۇرسۇن | 369 |"
    )

    # 1. Text fallback when full-page OCR collapsed all entries onto one paragraph
    blocks = [
        _boxed_block("SectionHeader", "<h2>مۇندەرىجە</h2>", 0, 40, 80),
        _boxed_block("Text", f"<p>{collapsed_anthology}</p>", 1, 100, 500),
    ]
    assert svc._is_unformatted_toc_page(blocks) is True
    assert svc._needs_toc_line_reocr(blocks) is True
    assert svc._format_toc_blocks_to_markdown(blocks) == expected_table

    # 2. Line-by-line re-OCR path where each row is recognized as one wide title crop
    img = Image.fromarray(np.full((600, 1000, 3), 250, dtype=np.uint8))
    full_page = MagicMock()
    full_page.blocks = blocks
    row_lines = [
        "تۇل خوتۇن ..... ئۆمەرجان ساۋۇت ( 1 )",
        "بۇ چۈش ئەمەس..... مەمتىمىن ھوشۇر ( 12 )",
        "مۆڭگۈز ..... توختى ئايۇپ ( 47 )",
        "قارىغايسۇ جىلغىسىدىكى كۆلكە ۋە كۆز يېشى.... زوردۇن سابىر ( 93 )",
        "سادا ..... زۇلپىقار (121)",
        "ئىمامنىڭ خوتۇنى ..... ئاتاۋۇللا تۇرسۇنتوختى (143)",
        "يېڭى قوشنا ..... نۇرمەھەممەت توختى (166)",
        "ھاڭگىرت كۆلى ..... خالىدە ئىسرايىل (210)",
        "قۇتلۇق كېچە ..... تۇردىھاجى ئابدۇغوپۇر (250)",
        "ئايالىمنىڭ كۈندىلىك خاتىرىسى ..... ئەنۋەر غوپۇر (286)",
        "گۈزەل قىرغاق ..... ماخمۇت مەھەممەت (315)",
        "سىزنى سۆيەتتىم ..... ياسىن نىياز (335)",
        "ھالاكەت ..... پەرھات تۇرسۇن (369)",
    ]
    det_boxes = [SimpleNamespace(bbox=[420.0, 40.0, 580.0, 70.0])]
    crop_blocks = [SimpleNamespace(html="<h2>مۇندەرىجە</h2>", error=False)]
    for idx, r_line in enumerate(row_lines):
        y0 = 100.0 + idx * 30.0
        det_boxes.append(SimpleNamespace(bbox=[180.0, y0, 880.0, y0 + 22.0]))
        crop_blocks.append(SimpleNamespace(html=f"<p>{r_line}</p>", error=False))

    mock_detector = MagicMock(return_value=[SimpleNamespace(bboxes=det_boxes)])
    predictor = MagicMock(return_value=[SimpleNamespace(blocks=crop_blocks)])
    with (
        patch("engine.recognize.recognize_page", return_value=full_page),
        patch("engine.recognize._get_toc_line_detector", return_value=mock_detector),
        patch("engine.recognize._is_phantom_bleed_through_block", return_value=False),
    ):
        markdown, _ = svc._process_page_sync(img, predictor)

    assert markdown == expected_table


def test_pixmap_to_pil_rgb_zero_copy_matches_samples():
    import fitz
    import numpy as np

    doc = fitz.open()
    page = doc.new_page(width=100, height=80)
    page.insert_text((20, 40), "Test", fontsize=14)
    pix = page.get_pixmap()
    doc.close()

    with patch.object(
        pix, "tobytes", side_effect=AssertionError("Must not PNG-encode")
    ):
        pil_img = svc._pixmap_to_pil_rgb(pix)

    assert pil_img.mode == "RGB"
    assert pil_img.size == (pix.width, pix.height)
    expected = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
        pix.height, pix.width, 3
    )
    assert np.array_equal(np.array(pil_img), expected)


@pytest.mark.asyncio
async def test_ocr_page_fast_exits_border_shadow_blank_or_photo_page_without_retry():
    import numpy as np
    from types import SimpleNamespace

    # White 300x400 scan with a dark outer scanner-edge shadow (pushes full-page var > 25)
    arr = np.full((400, 300, 3), 255, dtype=np.uint8)
    arr[:4, :, :] = 0
    mock_page = MagicMock()
    mock_pix = SimpleNamespace(width=300, height=400, n=3, samples=arr.tobytes())
    mock_page.get_pixmap.return_value = mock_pix
    mock_page.rect.width = 500.0

    with (
        patch("engine.recognize._process_page_sync", return_value=("", 0.0)),
        patch("engine.recognize.OCR_MAX_RETRIES", 3),
    ):
        res = await svc.ocr_page_with_meta(mock_page, MagicMock())

    assert res.text == ""
    # Fast-exited on Attempt 1 without triggering zoom+0.5 retries
    assert mock_page.get_pixmap.call_count == 1


@pytest.mark.asyncio
async def test_ocr_prepared_wave_batches_pages_and_isolates_single_page_retry():
    import fitz
    import threading
    from types import SimpleNamespace

    doc = fitz.open()
    for i in range(3):
        p = doc.new_page(width=300, height=400)
        p.draw_rect(fitz.Rect(30, 40 + i * 20, 260, 180 + i * 20), fill=(0, 0, 0))
    doc_lock = threading.Lock()

    prepared = await svc.prepare_page_wave_async(
        doc, [1, 2, 3], doc_lock, max_parallel_pages=3
    )
    assert [it.page_number for it in prepared] == [1, 2, 3]
    assert all(not it.is_blank and it.image is not None for it in prepared)

    batch_calls: list[int] = []

    def _fake_predictor(images, full_page=True):
        batch_calls.append(len(images))
        if len(images) == 3:
            b1 = _boxed_block("Text", "<p>بىرىنچى بەت تېكىستى.</p>", 0, 40, 180)
            # Page 2 loops/degenerates on Attempt 1 -> triggers single-page retry
            loop_txt = " ".join(["مۇزىكا"] * 300)
            b2 = _boxed_block("Text", f"<p>{loop_txt}</p>", 0, 60, 200)
            b3 = _boxed_block("Text", "<p>ئۈچىنچى بەت تېكىستى-</p>", 0, 80, 220)
            return [
                SimpleNamespace(blocks=[b1]),
                SimpleNamespace(blocks=[b2]),
                SimpleNamespace(blocks=[b3]),
            ]
        # Single-page retry for page 2 succeeds
        b2_fixed = _boxed_block("Text", "<p>ئىككىنچى بەت تۈزىتىلدى.</p>", 0, 60, 200)
        return [SimpleNamespace(blocks=[b2_fixed])]

    with patch("engine.recognize._is_phantom_bleed_through_block", return_value=False):
        outcomes = await svc.ocr_prepared_wave_with_meta(
            doc,
            prepared,
            _fake_predictor,
            doc_lock=doc_lock,
            max_parallel_pages=3,
            max_retries=2,
        )
    doc.close()

    # Attempt 1 ran as ONE synchronized 3-page batch, followed by ONE single-page retry for page 2
    assert batch_calls == [3, 1]
    assert outcomes[1].text == "بىرىنچى بەت تېكىستى."
    assert outcomes[2].text == "ئىككىنچى بەت تۈزىتىلدى."
    assert outcomes[3].text == "ئۈچىنچى بەت تېكىستى-"
    assert outcomes[3].ended_with_hyphen is True


@pytest.mark.asyncio
async def test_ocr_prepared_wave_timeout_falls_back_per_page_and_fails_only_slow_page():
    import fitz
    import threading
    import time
    from types import SimpleNamespace

    doc = fitz.open()
    for i in range(3):
        p = doc.new_page(width=300, height=400)
        p.draw_rect(fitz.Rect(30, 40 + i * 20, 260, 180 + i * 20), fill=(0, 0, 0))
    doc_lock = threading.Lock()

    prepared = await svc.prepare_page_wave_async(
        doc, [1, 2, 3], doc_lock, max_parallel_pages=3
    )

    call_Counter = {"single": 0}

    def _fake_predictor(images, full_page=True):
        if len(images) > 1:
            # Simulate wave batch hanging past wave_timeout
            time.sleep(0.25)
            return []
        call_Counter["single"] += 1
        idx = call_Counter["single"]
        if idx == 2:
            # Only the 2nd single-page call is slow and times out
            time.sleep(0.25)
        blk = _boxed_block("Text", f"<p>بەت تېكىستى {idx}.</p>", 0, 40, 180)
        return [SimpleNamespace(blocks=[blk])]

    with patch("engine.recognize._is_phantom_bleed_through_block", return_value=False):
        outcomes = await svc.ocr_prepared_wave_with_meta(
            doc,
            prepared,
            _fake_predictor,
            doc_lock=doc_lock,
            timeout=0.05,
            max_parallel_pages=1,
            max_retries=2,
        )
    doc.close()

    assert isinstance(outcomes[1], svc.PageOcrResult)
    assert isinstance(outcomes[2], TimeoutError)
    assert isinstance(outcomes[3], svc.PageOcrResult)
    # Slow page timed out once and did not zoom-retry
    assert call_Counter["single"] == 3


@pytest.mark.asyncio
async def test_prepare_page_wave_isolates_jbig2_rasterize_error_and_rejects_blank_pdfium_fallback(
    tmp_path: Path,
):
    import fitz
    import threading
    from PIL import Image
    from types import SimpleNamespace

    pdf_file = tmp_path / "corrupt_jbig2.pdf"
    src_doc = fitz.open()
    for i in range(3):
        p = src_doc.new_page(width=300, height=400)
        p.draw_rect(fitz.Rect(30, 40 + i * 20, 260, 180 + i * 20), fill=(0, 0, 0))
    src_doc.save(pdf_file)
    src_doc.close()

    doc = fitz.open(pdf_file)
    doc_lock = threading.Lock()
    orig_load_page = doc.load_page

    def _load_with_corrupt_p2(idx: int):
        real_page = orig_load_page(idx)
        if idx == 1:
            bad_page = MagicMock(wraps=real_page)
            bad_page.rect = real_page.rect
            bad_page.get_pixmap.side_effect = RuntimeError(
                "code=3: cannot decode jbig2 globals"
            )
            return bad_page
        return real_page

    # Simulate PDFium silently rendering all-white on unrecoverable JBIG2 stream:
    # _try_render_page_with_pdfium must reject variance == 0.0 and keep render_error.
    mock_pdfium_page = MagicMock()
    mock_pdfium_page.render.return_value.to_pil.return_value = Image.new(
        "RGB", (600, 800), color=(255, 255, 255)
    )
    mock_pdfium_doc = MagicMock()
    mock_pdfium_doc.__len__.return_value = 3
    mock_pdfium_doc.__getitem__.return_value = mock_pdfium_page

    with (
        patch.object(doc, "load_page", side_effect=_load_with_corrupt_p2),
        patch("pypdfium2.PdfDocument", return_value=mock_pdfium_doc),
    ):
        prepared = await svc.prepare_page_wave_async(
            doc, [1, 2, 3], doc_lock, max_parallel_pages=3
        )

    assert [it.page_number for it in prepared] == [1, 2, 3]
    assert prepared[0].render_error is None and prepared[0].image is not None
    assert prepared[1].render_error is not None
    assert "cannot decode jbig2 globals" in str(prepared[1].render_error)
    assert prepared[1].is_blank is False
    assert prepared[2].render_error is None and prepared[2].image is not None

    def _fake_predictor(images, full_page=True):
        assert len(images) == 2
        b1 = _boxed_block("Text", "<p>بىرىنچى بەت.</p>", 0, 40, 180)
        b3 = _boxed_block("Text", "<p>ئۈچىنچى بەت.</p>", 0, 80, 220)
        return [SimpleNamespace(blocks=[b1]), SimpleNamespace(blocks=[b3])]

    with patch("engine.recognize._is_phantom_bleed_through_block", return_value=False):
        outcomes = await svc.ocr_prepared_wave_with_meta(
            doc,
            prepared,
            _fake_predictor,
            doc_lock=doc_lock,
            max_parallel_pages=3,
        )
    doc.close()

    assert outcomes[1].text == "بىرىنچى بەت."
    assert isinstance(outcomes[2], RuntimeError)
    assert "cannot decode jbig2 globals" in str(outcomes[2])
    assert outcomes[3].text == "ئۈچىنچى بەت."


@pytest.mark.asyncio
async def test_prepare_page_wave_recovers_page_via_pdfium_when_non_blank(
    tmp_path: Path,
):
    import fitz
    import threading
    from PIL import Image, ImageDraw

    pdf_file = tmp_path / "recoverable_jbig2.pdf"
    src_doc = fitz.open()
    src_doc.new_page(width=300, height=400)
    src_doc.save(pdf_file)
    src_doc.close()

    doc = fitz.open(pdf_file)
    doc_lock = threading.Lock()

    bad_page = MagicMock()
    bad_page.rect = fitz.Rect(0, 0, 300, 400)
    bad_page.get_pixmap.side_effect = RuntimeError(
        "code=3: cannot decode jbig2 globals"
    )

    recovered_img = Image.new("RGB", (600, 800), color=(255, 255, 255))
    ImageDraw.Draw(recovered_img).rectangle([(50, 80), (520, 360)], fill=(0, 0, 0))
    mock_pdfium_page = MagicMock()
    mock_pdfium_page.render.return_value.to_pil.return_value = recovered_img
    mock_pdfium_doc = MagicMock()
    mock_pdfium_doc.__len__.return_value = 1
    mock_pdfium_doc.__getitem__.return_value = mock_pdfium_page

    with (
        patch.object(doc, "load_page", return_value=bad_page),
        patch("pypdfium2.PdfDocument", return_value=mock_pdfium_doc),
    ):
        prepared = await svc.prepare_page_wave_async(
            doc, [1], doc_lock, max_parallel_pages=1
        )
    doc.close()

    assert len(prepared) == 1
    assert prepared[0].render_error is None
    assert prepared[0].is_blank is False
    assert prepared[0].image is not None


def test_toc_parenthesized_page_numbers_strip_cleanly_without_orphan_parens():
    lines = [
        "## مۇندەرىجە",
        "### بىرىنچى قىسىم توپىلاڭ",
        "قۇۋا. قىل ئۈستىدە تۇرغان تەقدىرلەر .......................... ( 1 )",
        "ئاخسى. ئەجەلگە داۋا يوق ....................................... ( 29 )",
        "ئوش. نىجاتلىق نەدە؟ .......................................... (108)",
        "تاشكەنت. ئۆرە تۆپە. ئىسپەرە. كۆچكۈن باسقان بۇلاق...",
        "............................................................... ( 357 )",
        "### ئىككىنچى قىسىم پەلەكنىڭ گەردىشى",
        "ھىرات. تولغان پەيمانىلەر ...................................... ( 414 )",
        "خاتىمە ........................................................ ( 775 )",
    ]
    formatted = svc._format_toc_lines_to_markdown(lines)
    assert formatted == (
        "## مۇندەرىجە\n\n"
        "### بىرىنچى قىسىم توپىلاڭ\n\n"
        "| قۇۋا. قىل ئۈستىدە تۇرغان تەقدىرلەر | 1 |\n"
        "| ئاخسى. ئەجەلگە داۋا يوق | 29 |\n"
        "| ئوش. نىجاتلىق نەدە؟ | 108 |\n"
        "| تاشكەنت. ئۆرە تۆپە. ئىسپەرە. كۆچكۈن باسقان بۇلاق | 357 |\n\n"
        "### ئىككىنچى قىسىم پەلەكنىڭ گەردىشى\n\n"
        "| ھىرات. تولغان پەيمانىلەر | 414 |\n"
        "| خاتىمە | 775 |"
    )

    # Inline collapsed ToC entries with normal `( N )` and RTL-reversed `) N (`
    assert (
        svc._format_toc_lines_to_markdown(["قۇۋا ....... ( 1 ) ئاخسى ....... ( 29 )"])
        == "| قۇۋا | 1 |\n| ئاخسى | 29 |"
    )
    assert (
        svc._format_toc_lines_to_markdown(["قۇۋا ....... ) 1 ( ئاخسى ....... ) 29 ("])
        == "| قۇۋا | 1 |\n| ئاخسى | 29 |"
    )

    # Preserve legitimate parentheticals inside chapter titles while stripping orphan page brackets
    assert (
        svc._format_table_row("بىرىنچى باب (مۇقەددىمە) ....... ( 15 )")
        == "| بىرىنچى باب (مۇقەددىمە) | 15 |"
    )
    assert (
        svc._format_table_row("بىرىنچى باب (1945) 15") == "| بىرىنچى باب (1945) | 15 |"
    )
    assert (
        svc._format_table_row("(1) بىرىنچى باب ....... ( 15 )")
        == "| (1) بىرىنچى باب | 15 |"
    )
    assert svc._format_table_row("قۇۋا ....... ( 15") == "| قۇۋا | 15 |"
    assert svc._format_table_row("قۇۋا ....... 15 )") == "| قۇۋا | 15 |"
