"""Vendored/adapted from packages/backend-core/app/services/surya_service.py
(validated on the poc/easy-ocr-v2 branch of the main kitabim-ai repo, not
present on main). Two changes from the original: no app.core.config
dependency (two local constants instead), and no `correction_pairs`
parameter (that comes from a DB table this standalone client can't reach;
Kitabim's own auto_correct_scanner already applies the same corrections
post-ingestion regardless of OCR engine)."""

from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

import fitz
import numpy as np
from bs4 import BeautifulSoup
from PIL import Image, ImageFilter

from engine.config import (
    DEFAULT_OCR_CONCURRENCY,
    DEFAULT_OCR_MAX_RETRIES,
    DEFAULT_OCR_PAGE_ZOOM_FACTOR,
    MAX_SURYA_CONCURRENCY,
    apply_surya_inference_defaults,
    apply_surya_token_limits,
    get_configured_concurrency,
    get_configured_engine,
    get_configured_max_retries,
    get_configured_page_timeout,
    get_configured_zoom_factor,
    get_putuk_line_detector_mode,
    get_putuk_tiebreak_model,
    is_bleed_through_suppression_enabled,
    is_dot_enhancement_enabled,
    is_putuk_fusion_enabled,
    is_putuk_llm_tiebreak_enabled,
    is_putuk_paragraph_recovery_enabled,
)
from engine.line_ends import text_ends_with_hyphen
from engine.text_cleanup import (
    add_word_spans,
    clean_toc_pipe_row_leaders,
    clean_uyghur_text,
    extract_standalone_page_number,
    has_repeated_word_span,
    is_block_repetition_loop,
    is_degenerate_ocr_output,
    is_hallucinated_arabic_block,
    is_hallucinated_ghost_text,
    is_isolated_page_number,
    is_toc_page,
    normalize_uyghur_chars,
    strip_page_numbers_with_capture,
)

logger = logging.getLogger("kitabim_ocr_client.engine.recognize")

OCR_ENGINE_VERSION = "surya-2.5-v2"
PUTUK_FUSION_OCR_VERSION = f"{OCR_ENGINE_VERSION}+putuk-2.3"


def get_effective_ocr_version() -> str:
    """Return the active OCR version string reflecting inline Pütük fusion state."""
    if is_putuk_fusion_enabled():
        return PUTUK_FUSION_OCR_VERSION
    return OCR_ENGINE_VERSION


@dataclass
class PageOcrResult:
    text: str
    detected_page_number: int | None = None
    ended_with_hyphen: bool = False


_LAST_SYNC_META: dict[int, tuple[int | None, int | None]] = {}
_LAST_SYNC_REGIONS: dict[int, list[tuple[float, float, float, float]]] = {}
_LAST_IMAGE_REGIONS: dict[int, list[tuple[float, float, float, float]]] = {}
_LAST_PAGE_OCR_META: dict[int, PageOcrResult] = {}
_PUTUK_ALIGNER_LOCK = threading.Lock()
_PUTUK_ALIGNER_CACHE: tuple[int, int, Any] | None = None
_PUTUK_SURYA_LINE_ADAPTER: Any = None


def pop_last_page_ocr_meta(page: Any) -> PageOcrResult | None:
    """Return and clear the ``PageOcrResult`` captured by the most recent ``ocr_page(page, ...)`` call."""
    return _LAST_PAGE_OCR_META.pop(id(page), None)


# Apply sane ceiling for Surya token generation if not overridden in env
apply_surya_token_limits()

# Local equivalents of packages/backend-core's OCR_MAX_RETRIES /
# OCR_PAGE_ZOOM_FACTOR env-configured settings (poc/easy-ocr-v2 only -
# these don't exist on main). 2.5 matches the zoom bump that shipped
# alongside the EasyOCR->Surya recognition swap there (mean confidence
# ~0.75-0.78 -> ~0.97-0.98 on the same real pages, model+zoom verified
# together).
OCR_MAX_RETRIES = get_configured_max_retries(DEFAULT_OCR_MAX_RETRIES)
OCR_PAGE_ZOOM_FACTOR = get_configured_zoom_factor(DEFAULT_OCR_PAGE_ZOOM_FACTOR)

FOOTNOTE_LABELS = frozenset({"Footnote"})
DISCARD_LABELS = frozenset({"PageHeader"})
_PHANTOM_CHECK_LABELS = frozenset(
    {"Text", "PageFooter", "SectionHeader", "Title", "Caption", "Footnote", "List-item"}
)
_ROW_FORMAT_LABELS = frozenset({"TableOfContents", "Table"})
# A neighbour of a looping block is only swapped for its block-mode re-read
# when that re-read recovers this much more text (i.e. the full-page pass
# truncated it, typically because the looping block swallowed its content).
_REOCR_NEIGHBOUR_MIN_GROWTH = 1.2


class LowConfidenceOcrError(Exception):
    """Raised when the recognizer's mean confidence falls below the
    configured threshold on a non-blank page - triggers the varied-input
    retry, same handling path as an exception from the recognizer itself."""


def enhance_dots_and_contrast(image: Image.Image) -> Image.Image:
    """Enhance fine dot clarity and text contrast for Arabic/Uyghur script.

    Uses an unsharp mask filter to sharpen small diacritical dots (e.g. peh/beh,
    feh/qaf) without introducing heavy thresholding artifacts or noise amplification.
    """
    if image.mode != "RGB":
        image = image.convert("RGB")
    return image.filter(ImageFilter.UnsharpMask(radius=1.5, percent=150, threshold=3))


def get_adaptive_page_zoom(
    page: fitz.Page,
    base_zoom: float = DEFAULT_OCR_PAGE_ZOOM_FACTOR,
    min_target_width_px: float = 1500.0,
) -> float:
    """Calculate adaptive rendering zoom based on PDF page dimensions.

    Smaller books (e.g. pocketbooks < 500pt / ~147mm wide) suffer from blurry
    dots at standard 2.0-2.5x zooms because pixel density is too low for Surya
    to reliably distinguish 1 dot from 3 dots. This adapts the zoom so the page
    width reaches at least `min_target_width_px`, clamped to [2.0, 4.0].
    """
    try:
        rect = page.rect
        width = float(rect.width)
        if width > 0 and width < 500.0:
            target_zoom = min_target_width_px / width
            return max(base_zoom, min(4.0, target_zoom))
    except Exception:
        pass
    return base_zoom


_surya_predictor: Any = None
_predictor_lock = asyncio.Lock()
_toc_line_detector: Any = None
_toc_detector_lock = threading.Lock()
_executor: ThreadPoolExecutor | None = None
_preprocess_executor: ThreadPoolExecutor | None = None
_putuk_fusion_executor: ThreadPoolExecutor | None = None
_llamacpp_restart_lock = threading.Lock()
_last_llamacpp_restart_ts: float = 0.0
_llamacpp_hook_installed: bool = False
_LLAMACPP_RESTART_COOLDOWN_S: float = 15.0


def restart_llamacpp_server(
    reason: str = "inference error",
    client_to_update: Any = None,
) -> bool:
    """Kill a wedged local llama-server process, respawn a fresh one, and point active OpenAI clients to its new port."""
    global _last_llamacpp_restart_ts

    import time as _time

    with _llamacpp_restart_lock:
        try:
            from surya.inference import get_default_manager
            from surya.inference.backends.spawn import (
                _delete_sentinel,
                _read_sentinel,
                _stop_process,
            )
        except Exception as exc:
            logger.warning(
                "Could not import surya llamacpp helpers for restart: %s", exc
            )
            return False

        manager = get_default_manager()
        if getattr(manager, "method", None) != "llamacpp":
            return False

        now = _time.monotonic()
        if (
            _last_llamacpp_restart_ts > 0.0
            and (now - _last_llamacpp_restart_ts) < _LLAMACPP_RESTART_COOLDOWN_S
            and getattr(manager.backend, "handle", None) is not None
        ):
            new_base_url = manager.backend.handle.base_url
            if client_to_update is not None and hasattr(client_to_update, "base_url"):
                client_to_update.base_url = new_base_url
            return True

        sentinel = _read_sentinel("llamacpp")
        old_pid = sentinel.get("pid") if isinstance(sentinel, dict) else None
        old_port = sentinel.get("port") if isinstance(sentinel, dict) else None
        logger.warning(
            "Restarting wedged llama-server (pid=%s, port=%s) due to: %s",
            old_pid,
            old_port,
            reason,
        )

        if old_pid:
            try:
                _stop_process(int(old_pid), "llamacpp")
            except Exception as exc:
                logger.warning(
                    "Failed stopping old llama-server pid=%s: %s", old_pid, exc
                )
        _delete_sentinel("llamacpp")

        try:
            manager.backend.stop()
            new_handle = manager.backend.start()
            _last_llamacpp_restart_ts = _time.monotonic()
            if client_to_update is not None and hasattr(client_to_update, "base_url"):
                client_to_update.base_url = new_handle.base_url
            logger.info(
                "Successfully restarted llama-server at %s",
                new_handle.base_url,
            )
            return True
        except Exception as exc:
            logger.error("Failed to restart llama-server: %s", exc)
            return False


def _install_llamacpp_auto_restart_hook() -> None:
    """Wrap surya's openai_client._generate_one so a wedged llama-server (HTTP 500 / mtmd failure) is auto-restarted."""
    global _llamacpp_hook_installed
    if _llamacpp_hook_installed:
        return
    try:
        from surya.inference.backends import openai_client

        orig_generate_one = openai_client._generate_one
        if getattr(orig_generate_one, "_kitabim_wrapped", False):
            _llamacpp_hook_installed = True
            return

        def _wrapped_generate_one(item, client, *args, **kwargs):
            res = orig_generate_one(item, client, *args, **kwargs)
            if getattr(res, "error", False):
                restart_llamacpp_server(
                    reason="llama-server chat completion returned error=True",
                    client_to_update=client,
                )
            return res

        _wrapped_generate_one._kitabim_wrapped = True  # type: ignore[attr-defined]
        openai_client._generate_one = _wrapped_generate_one
        _llamacpp_hook_installed = True
    except Exception as exc:
        logger.warning("Failed to install llamacpp auto-restart hook: %s", exc)


async def get_recognition_predictor(engine: str | None = None) -> Any:
    """Return the initialized OCR predictor for the requested or configured engine.

    Supported engines: 'surya' (default).
    """
    global _surya_predictor

    target_engine = (engine or get_configured_engine()).strip().lower()

    if target_engine == "surya":
        apply_surya_inference_defaults()
        _install_llamacpp_auto_restart_hook()
        if _surya_predictor is not None:
            return _surya_predictor
        async with _predictor_lock:
            if _surya_predictor is None:
                from surya.recognition import RecognitionPredictor

                loop = asyncio.get_running_loop()
                _surya_predictor = await loop.run_in_executor(
                    None, RecognitionPredictor
                )
        return _surya_predictor

    raise ValueError(f"Unknown OCR engine '{target_engine}'. Expected 'surya'.")


def recognize_page(predictor: Any, image: Image.Image) -> Any:
    return predictor([image], full_page=True)[0]


DEFAULT_MAX_PARALLEL_PAGES = DEFAULT_OCR_CONCURRENCY
MAX_SURYA_PARALLEL_PAGES = MAX_SURYA_CONCURRENCY


def _get_executor(max_workers: int | None = None) -> ThreadPoolExecutor:
    global _executor
    workers = (
        max_workers
        if max_workers is not None
        else get_configured_concurrency(max_limit=MAX_SURYA_PARALLEL_PAGES)
    )
    target_workers = min(max(1, workers), MAX_SURYA_PARALLEL_PAGES)
    if _executor is None or getattr(_executor, "_max_workers", 0) != target_workers:
        if _executor is not None:
            _executor.shutdown(wait=False)
        _executor = ThreadPoolExecutor(
            max_workers=target_workers, thread_name_prefix="ocr"
        )
    return _executor


def _reset_executor(max_workers: int | None = None) -> ThreadPoolExecutor:
    global _executor
    if _executor is not None:
        _executor.shutdown(wait=False)
        _executor = None
    return _get_executor(max_workers)


def _get_preprocess_executor(max_workers: int | None = None) -> ThreadPoolExecutor:
    global _preprocess_executor
    workers = (
        max_workers
        if max_workers is not None
        else get_configured_concurrency(max_limit=MAX_SURYA_PARALLEL_PAGES)
    )
    target_workers = min(max(1, workers), MAX_SURYA_PARALLEL_PAGES)
    if (
        _preprocess_executor is None
        or getattr(_preprocess_executor, "_max_workers", 0) != target_workers
    ):
        if _preprocess_executor is not None:
            _preprocess_executor.shutdown(wait=False)
        _preprocess_executor = ThreadPoolExecutor(
            max_workers=target_workers, thread_name_prefix="ocr-prep"
        )
    return _preprocess_executor


def _get_putuk_fusion_executor(max_workers: int = 4) -> ThreadPoolExecutor:
    global _putuk_fusion_executor
    cpu_budget = max(1, (os.cpu_count() or 2) // 2)
    target_workers = max(1, min(max_workers, cpu_budget, MAX_SURYA_PARALLEL_PAGES))
    if (
        _putuk_fusion_executor is None
        or getattr(_putuk_fusion_executor, "_max_workers", 0) != target_workers
    ):
        if _putuk_fusion_executor is not None:
            _putuk_fusion_executor.shutdown(wait=False)
        _putuk_fusion_executor = ThreadPoolExecutor(
            max_workers=target_workers, thread_name_prefix="ocr-putuk"
        )
    return _putuk_fusion_executor


_BLANK_PAGE_VARIANCE_THRESHOLD = 25.0


def is_page_blank(pix: fitz.Pixmap) -> bool:
    arr = np.frombuffer(pix.samples, dtype=np.uint8)
    if arr.size == 0:
        return True
    return float(np.var(arr)) < _BLANK_PAGE_VARIANCE_THRESHOLD


def _pixmap_to_pil_rgb(pix: fitz.Pixmap) -> Image.Image:
    """Convert a PyMuPDF Pixmap directly to an RGB PIL Image without PNG re-encoding.

    Falls back to ``pix.tobytes("png")`` only when ``pix`` is a test mock without
    concrete integer dimensions matching ``pix.samples``.
    """
    w = getattr(pix, "width", None)
    h = getattr(pix, "height", None)
    samples = getattr(pix, "samples", None)
    if (
        isinstance(w, int)
        and isinstance(h, int)
        and w > 0
        and h > 0
        and isinstance(samples, (bytes, bytearray, memoryview))
    ):
        n = getattr(pix, "n", 3)
        raw = bytes(samples) if not isinstance(samples, bytes) else samples
        if n == 3 and len(raw) == w * h * 3:
            return Image.frombytes("RGB", (w, h), raw)
        if n == 4 and len(raw) == w * h * 4:
            return Image.frombytes("RGBA", (w, h), raw).convert("RGB")
        if n == 1 and len(raw) == w * h:
            return Image.frombytes("L", (w, h), raw).convert("RGB")
    return Image.open(io.BytesIO(pix.tobytes("png")))


def _try_render_page_with_pdfium(
    pdf_path: str | None, page_index: int, zoom: float
) -> Image.Image | None:
    """Attempt to render a single 0-indexed PDF page via ``pypdfium2`` when MuPDF fails.

    PDFium uses an independent JBIG2/JPX/CCITT decoder that can recover non-conformant
    scanner streams rejected by MuPDF's ``jbig2dec``. Crucially, when a JBIG2 stream is
    genuinely corrupted at the binary level, PDFium silently skips the broken XObject
    and returns a solid white canvas (variance 0.0) instead of raising. We therefore
    only accept the fallback image when its pixel variance meets
    ``_BLANK_PAGE_VARIANCE_THRESHOLD``, ensuring truly unrecoverable streams remain
    flagged as failed pages rather than misclassified as blank pages.
    """
    if not pdf_path or page_index < 0:
        return None
    try:
        path_obj = Path(pdf_path)
        if not path_obj.is_file():
            return None
        import pypdfium2 as pdfium

        pdf_doc = pdfium.PdfDocument(str(path_obj))
        try:
            if page_index >= len(pdf_doc):
                return None
            bitmap = pdf_doc[page_index].render(scale=zoom)
            pil_img = bitmap.to_pil().convert("RGB")
        finally:
            pdf_doc.close()

        arr = np.asarray(pil_img, dtype=np.uint8)
        if arr.size == 0 or float(np.var(arr)) < _BLANK_PAGE_VARIANCE_THRESHOLD:
            return None
        logger.info(
            "Recovered PDF page=%s via pypdfium2 fallback after MuPDF error",
            page_index + 1,
        )
        return pil_img
    except Exception as exc:
        logger.debug(
            "pypdfium2 fallback could not recover PDF page=%s: %s",
            page_index + 1,
            exc,
        )
        return None


def _preprocess_rendered_image(image: Image.Image) -> Image.Image:
    """Apply lossless bleed-through suppression and dot sharpening to a rendered page."""
    if is_bleed_through_suppression_enabled():
        image = suppress_bleed_through(image)
    if is_dot_enhancement_enabled():
        image = enhance_dots_and_contrast(image)
    return image


def _page_has_detected_text_lines(image: Image.Image, min_box_dim: float = 8.0) -> bool:
    """Confirm whether an image with empty OCR output actually contains text lines.

    Fast-exits scanned blank pages (where only outer scanner-edge shadows push
    full-page variance above 25) and full-page photo/illustration plates so they
    don't trigger wasteful zoom+0.5 retries or false ``failed`` page statuses.
    Conservatively returns ``True`` if the detector itself is unavailable.
    """
    w, h = image.size
    if w >= 200 and h >= 200:
        mx = max(1, int(w * 0.04))
        my = max(1, int(h * 0.04))
        gray = np.array(image.convert("L"))
        interior = gray[my : h - my, mx : w - mx]
        if interior.size > 0 and (int(np.max(interior)) - int(np.min(interior))) < 20:
            return False

    try:
        detector = _get_toc_line_detector()
        det_res = detector([image])
        det_boxes = det_res[0].bboxes if det_res else []
    except Exception as exc:
        logger.debug("Text-line check unavailable on empty OCR output: %s", exc)
        return True

    for db in det_boxes or []:
        bbox = getattr(db, "bbox", None)
        if bbox and len(bbox) >= 4:
            bw = float(bbox[2]) - float(bbox[0])
            bh = float(bbox[3]) - float(bbox[1])
            if bw >= min_box_dim and bh >= min_box_dim:
                return True
    return False


_SURYA_COMPACT_TOKEN_RE = re.compile(r"<\|(?:\d{1,4}|box|[A-Za-z-]+)\|>")
_DOT_LEADER_RE = re.compile(r"[.·•∙⋅․﹒｡\-—–_]{2,}|…{2,}")
_ROW_NUMBER_RE = re.compile(r"[0-9\u0660-\u0669\u06F0-\u06F9]{1,4}")
_TOC_BRACKET_PAT = r"[\(\)\[\]\{\}（）［］]"
_TOC_BRACKET_FAMILIES = ("()", "[]", "{}", "（）", "［］")
_ALL_TOC_BRACKETS = "()[]{}（）［］"
_TOC_PAGE_NUM_GROUP_PAT = rf"(?:{_TOC_BRACKET_PAT}+\s*)?([0-9\u0660-\u0669\u06F0-\u06F9]{{1,4}})(?:\s*{_TOC_BRACKET_PAT}+)?"
_TOC_PAGE_NUM_NONCAP_PAT = rf"(?:{_TOC_BRACKET_PAT}+\s*)?[0-9\u0660-\u0669\u06F0-\u06F9]{{1,4}}(?:\s*{_TOC_BRACKET_PAT}+)?"
_LEADING_DOT_LEADER_RE = re.compile(r"^\s*(?:[.·•∙⋅․﹒｡\-—–_]{2,}|…{2,})")
_TRAILING_DOT_LEADER_RE = re.compile(
    r"(?:[.·•∙⋅․﹒｡\-—–_]{2,}|…{2,})\s*(?:[^.·•∙⋅․﹒｡…|\n]{0,45}?)\s*$"
)
_TOC_DOT_RUN_RE = re.compile(r"[.·•∙⋅․﹒｡]{3,}|…{2,}")
_TOC_DOT_TARGET_OR_TOKEN_RE = re.compile(
    r"(?:[.·•∙⋅․﹒｡]{3,}|[_\-—–]{4,}|…{2,})\s*"
    r"(?:<\|(?:\d{1,4}|box|[A-Za-z-]+)\|>[\s.]*)*"
    r"(?:[^.·•∙⋅․﹒｡…\n]{0,45}?\s*)?"
    rf"(?:{_TOC_PAGE_NUM_NONCAP_PAT}|<\|\d{{1,4}}\|>)"
    rf"|(?:^|\n)\s*{_TOC_PAGE_NUM_NONCAP_PAT}\s*"
    r"(?:[.·•∙⋅․﹒｡]{3,}|[_\-—–]{4,}|…{2,})"
)
_TOC_LINE_HAS_TARGET_RE = re.compile(
    r"(?:[.·•∙⋅․﹒｡\-—–_]{2,}|…+)\s*"
    r"(?:<\|(?:\d{1,4}|box|[A-Za-z-]+)\|>[\s.]*)*"
    r"(?:[^.·•∙⋅․﹒｡…\n]{0,45}?\s*)?"
    rf"{_TOC_PAGE_NUM_NONCAP_PAT}\s*$"
    rf"|^\s*{_TOC_PAGE_NUM_NONCAP_PAT}\s*(?:[.·•∙⋅․﹒｡\-—–_]{{2,}}|…+)"
)
_TOC_INLINE_SPLIT_RE = re.compile(
    r"((?:[.·•∙⋅․﹒｡]{3,}|…{2,})\s*(?:<\|(?:\d{1,4}|box|[A-Za-z-]+)\|>[\s.]*)*"
    rf"(?:[^.·•∙⋅․﹒｡…\n]{{0,45}}?\s*)?{_TOC_PAGE_NUM_NONCAP_PAT})"
    rf"(?![0-9\u0660-\u0669\u06F0-\u06F9]|\s*{_TOC_BRACKET_PAT}+\s*$)"
    rf"\s+(?=[\w\u0600-\u06FF«\"“'‘]|{_TOC_BRACKET_PAT}\s*[\w\u0600-\u06FF])"
)
_TOC_TRAILING_PAGE_NUM_RE = re.compile(
    r"((?:[.·•∙⋅․﹒｡…\-—–_]{2,})\s*)"
    r"([^.·•∙⋅․﹒｡…\n]{0,45}?)\s*"
    rf"{_TOC_PAGE_NUM_GROUP_PAT}\s*$"
)
_TOC_LEADING_PAGE_NUM_RE = re.compile(
    rf"^\s*{_TOC_PAGE_NUM_GROUP_PAT}\s*(?:[.·•∙⋅․﹒｡…\-—–_]{{2,}})"
)
_TOC_PIPE_ROW_RE = re.compile(rf"^\|\s*[^|]+?\s*\|\s*{_TOC_PAGE_NUM_NONCAP_PAT}\s*\|?$")
_NEW_TOC_ITEM_START_RE = re.compile(
    r"^(?:[0-9\u0660-\u0669\u06F0-\u06F9]{1,3}\s*[.)،\-]|\([0-9\u0660-\u0669\u06F0-\u06F9]{1,3}\)"
    r"|(?:بىرىنچى|ئىككىنچى|ئۈچىنچى|تۆتىنچى|بەشىنچى|ئالتىنچى|يەتتىنچى|سەككىزىنچى|توققۇزىنچى|ئونىنچى)\s+(?:باب|قىسىم|بۆلەك))"
)
_PAGE_NUM_DIGIT_MAP = str.maketrans(
    {
        "O": "0",
        "o": "0",
        "I": "1",
        "l": "1",
        "|": "1",
        "Z": "2",
        "z": "2",
        "S": "5",
        "s": "5",
        "B": "8",
        "٠": "0",
        "١": "1",
        "٢": "2",
        "٣": "3",
        "٤": "4",
        "٥": "5",
        "٦": "6",
        "٧": "7",
        "٨": "8",
        "٩": "9",
        "۰": "0",
        "۱": "1",
        "۲": "2",
        "۳": "3",
        "۴": "4",
        "۵": "5",
        "۶": "6",
        "۷": "7",
        "۸": "8",
        "۹": "9",
    }
)


def _html_to_text(html: str) -> str:
    return BeautifulSoup(html, "html.parser").get_text(separator=" ", strip=True)


def _strip_enclosing_page_brackets(text: str, start: int, end: int) -> tuple[int, int]:
    """Expand [start, end) to include enclosing page-number brackets.

    Strips standard pairs ``( 15 )``, RTL-mirrored pairs ``) 15 (``, doubled OCR
    brackets ``((15))``, and single orphan brackets on the outer margin or
    immediately adjacent to a dot leader (e.g. ``باب ..... ( 15``) while leaving
    balanced parentheticals inside the title (e.g. ``باب (1945) 15``) intact.
    """
    l_idx = start - 1
    while l_idx >= 0 and text[l_idx].isspace():
        l_idx -= 1
    r_idx = end
    while r_idx < len(text) and text[r_idx].isspace():
        r_idx += 1

    while (
        l_idx >= 0
        and r_idx < len(text)
        and any(
            text[l_idx] in fam and text[r_idx] in fam for fam in _TOC_BRACKET_FAMILIES
        )
    ):
        start = l_idx
        end = r_idx + 1
        l_idx = start - 1
        while l_idx >= 0 and text[l_idx].isspace():
            l_idx -= 1
        r_idx = end
        while r_idx < len(text) and text[r_idx].isspace():
            r_idx += 1

    if (
        r_idx < len(text)
        and text[r_idx] in _ALL_TOC_BRACKETS
        and not text[r_idx + 1 :].strip()
    ):
        end = r_idx + 1
    if l_idx >= 0 and text[l_idx] in _ALL_TOC_BRACKETS and not text[:l_idx].strip():
        start = l_idx

    l_idx = start - 1
    while l_idx >= 0 and text[l_idx].isspace():
        l_idx -= 1
    if (
        l_idx >= 0
        and text[l_idx] in _ALL_TOC_BRACKETS
        and re.search(r"[.·•∙⋅․﹒｡…\-—–_]{2,}\s*$", text[:l_idx])
    ):
        start = l_idx

    r_idx = end
    while r_idx < len(text) and text[r_idx].isspace():
        r_idx += 1
    if (
        r_idx < len(text)
        and text[r_idx] in _ALL_TOC_BRACKETS
        and _LEADING_DOT_LEADER_RE.match(text[r_idx + 1 :])
    ):
        end = r_idx + 1

    return start, end


def _format_table_row(item_text: str) -> str:
    item_text = _SURYA_COMPACT_TOKEN_RE.sub(" ", item_text)
    matches = list(_ROW_NUMBER_RE.finditer(item_text))
    if not matches:
        return item_text.strip()
    if len(matches) == 1:
        number_match = matches[0]
    else:
        first, last = matches[0], matches[-1]
        edge_strip = " .·•-|()[]{}（［）］"
        at_trailing_edge = not item_text[last.end() :].strip(edge_strip)
        at_leading_edge = not item_text[: first.start()].strip(edge_strip)
        if at_trailing_edge and _TRAILING_DOT_LEADER_RE.search(
            item_text[: last.start()]
        ):
            number_match = last
        elif at_leading_edge and _LEADING_DOT_LEADER_RE.search(
            item_text[first.end() :]
        ):
            number_match = first
        elif at_trailing_edge:
            number_match = last
        else:
            number_match = first
    value = number_match.group()
    span_start, span_end = _strip_enclosing_page_brackets(
        item_text, number_match.start(), number_match.end()
    )
    title = item_text[:span_start] + " " + item_text[span_end:]
    title = _DOT_LEADER_RE.sub(" ", title)
    title = " ".join(title.split())
    title = re.sub(r"^[.·•∙⋅․﹒｡…_\s]+|[.·•∙⋅․﹒｡…_\s]+$", "", title)
    if not title:
        return item_text.strip()
    return f"| {title} | {value} |"


def _join_toc_wrapped_lines(parts: list[str]) -> str:
    joined = ""
    for raw in parts:
        part = raw.strip()
        if not part:
            continue
        if not joined:
            joined = part
        elif re.search(r"[\u0600-\u06FF][-\u2010\u2011_]$", joined):
            joined = joined[:-1] + part
        else:
            joined = f"{joined} {part}"
    return joined


def _split_inline_toc_entries(line: str) -> list[str]:
    marked = _TOC_INLINE_SPLIT_RE.sub(r"\1\n", line)
    return [seg.strip() for seg in marked.split("\n") if seg.strip()]


def _is_munderije_heading_line(line: str) -> bool:
    stripped = re.sub(r"^[#\s\-—–:«»\"'()]+|[\s\-—–:«»\"'().]+$", "", line)
    return "مۇندەرىجە" in stripped and len(stripped) <= 35


def _format_toc_lines_to_markdown(
    lines: list[str], *, promote_munderije_heading: bool = False
) -> str:
    expanded: list[str] = []
    for raw_line in lines:
        cleaned = _SURYA_COMPACT_TOKEN_RE.sub(" ", raw_line).strip()
        if not cleaned:
            continue
        expanded.extend(_split_inline_toc_entries(cleaned))

    sections: list[str] = []
    table_rows: list[str] = []
    pending: list[str] = []

    def flush_table() -> None:
        if table_rows:
            sections.append("\n".join(table_rows))
            table_rows.clear()

    def flush_pending() -> None:
        if pending:
            flush_table()
            sections.append(_join_toc_wrapped_lines(pending))
            pending.clear()

    for line in expanded:
        if line.startswith("#") or (
            _is_munderije_heading_line(line)
            and not _TOC_LINE_HAS_TARGET_RE.search(line)
        ):
            flush_pending()
            flush_table()
            if line.startswith("#") or not promote_munderije_heading:
                sections.append(line)
            else:
                sections.append(f"## {line}")
            continue

        if _TOC_PIPE_ROW_RE.match(line):
            flush_pending()
            table_rows.append(clean_toc_pipe_row_leaders(line))
            continue

        if _TOC_LINE_HAS_TARGET_RE.search(line):
            if (
                len(pending) == 1
                and len(pending[0]) <= 35
                and _NEW_TOC_ITEM_START_RE.match(line)
            ):
                flush_pending()
            full_entry = _join_toc_wrapped_lines([*pending, line])
            pending.clear()
            table_rows.append(_format_table_row(full_entry))
        else:
            if pending and (
                _TOC_DOT_RUN_RE.search(pending[-1])
                or (
                    len(pending) == 1
                    and len(pending[0]) <= 35
                    and _NEW_TOC_ITEM_START_RE.match(line)
                )
            ):
                flush_pending()
            pending.append(line)

    flush_table()
    if pending:
        sections.append(_join_toc_wrapped_lines(pending))

    return "\n\n".join(s for s in sections if s.strip())


def _html_rows_to_markdown(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    items = soup.find_all(["tr", "li"])
    if not items:
        text = soup.get_text(separator=" ", strip=True)
        return _format_table_row(text) if text else ""
    rows = [
        _format_table_row(item_text)
        for item in items
        if (item_text := item.get_text(separator=" ", strip=True))
    ]
    return "\n".join(rows)


def _list_html_to_lines(html: str) -> str:
    """Render list items / table rows one per line, text kept as printed."""
    soup = BeautifulSoup(html, "html.parser")
    items = soup.find_all(["tr", "li"])
    if not items:
        return soup.get_text(separator=" ", strip=True)
    return "\n".join(
        item_text
        for item in items
        if (item_text := item.get_text(separator=" ", strip=True))
    )


def _mixed_list_html_to_markdown(html: str, format_rows: bool) -> str:
    """Render a block containing headings/lists/tables, keeping paragraphs around them.

    Surya can return a whole page or section as one block (e.g. prose paragraphs
    followed by a numbered list, or a heading followed by body paragraphs), so
    each top-level element is rendered in order instead of collapsing them.
    """
    soup = BeautifulSoup(html, "html.parser")
    parts: list[str] = []
    for node in soup.children:
        if isinstance(node, str):
            text = node.strip()
        elif node.name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = min(int(node.name[1]), 6)
            heading_text = _html_to_text(str(node))
            text = f"{'#' * level} {heading_text}" if heading_text else ""
        elif node.name in ("ol", "ul", "table") or node.find(["li", "tr"]):
            text = (
                _html_rows_to_markdown(str(node))
                if format_rows
                else _list_html_to_lines(str(node))
            )
        else:
            for br in node.find_all("br"):
                br.replace_with("\n")
            node_lines = [
                line.strip() for line in node.get_text().split("\n") if line.strip()
            ]
            if format_rows and any(
                _TOC_LINE_HAS_TARGET_RE.search(line) for line in node_lines
            ):
                text = _format_toc_lines_to_markdown(
                    node_lines, promote_munderije_heading=False
                )
            else:
                text = "\n".join(node_lines)
        if text:
            parts.append(text)
    return "\n\n".join(parts)


def _block_html_to_markdown(html: str, label: str | None = None) -> str:
    stripped = html.strip()
    if not stripped:
        return ""

    soup = BeautifulSoup(stripped, "html.parser")
    root: Any = soup
    top_tags = [n for n in root.children if getattr(n, "name", None) is not None]
    top_texts = [n.strip() for n in root.children if isinstance(n, str) and n.strip()]
    if len(top_tags) == 1 and not top_texts and top_tags[0].name == "div":
        root = top_tags[0]
        top_tags = [n for n in root.children if getattr(n, "name", None) is not None]
        top_texts = [
            n.strip() for n in root.children if isinstance(n, str) and n.strip()
        ]

    if (
        len(top_tags) == 1
        and not top_texts
        and top_tags[0].name in ("h1", "h2", "h3", "h4", "h5", "h6")
    ):
        level = min(int(top_tags[0].name[1]), 6)
        heading_text = _html_to_text(str(top_tags[0]))
        return f"{'#' * level} {heading_text}" if heading_text else ""

    if (
        "<li" in stripped
        or "<tr" in stripped
        or any(t.name in ("h1", "h2", "h3", "h4", "h5", "h6") for t in top_tags)
    ):
        # TOC-style "| title | page |" rows only for TOC/table blocks; plain
        # lists keep their items as printed.
        format_rows = label is None or label in _ROW_FORMAT_LABELS
        inner_html = (
            "".join(str(c) for c in root.children) if root is not soup else stripped
        )
        return _mixed_list_html_to_markdown(inner_html, format_rows)

    p_tags = root.find_all("p")
    if len(p_tags) > 1:
        paras = []
        all_p_lines: list[str] = []
        for p in p_tags:
            for br in p.find_all("br"):
                br.replace_with("\n")
            p_lines = [
                line.strip() for line in p.get_text().split("\n") if line.strip()
            ]
            if p_lines:
                paras.append("\n".join(p_lines))
                all_p_lines.extend(p_lines)
        if paras:
            if label == "TableOfContents":
                return _format_toc_lines_to_markdown(
                    all_p_lines, promote_munderije_heading=False
                )
            return "\n\n".join(paras)

    for br in soup.find_all("br"):
        br.replace_with("\n")
    raw_text = soup.get_text()
    lines = [line.strip() for line in raw_text.split("\n") if line.strip()]
    if not lines:
        return ""
    if label == "TableOfContents":
        return _format_toc_lines_to_markdown(lines, promote_munderije_heading=False)
    if label in ("Title", "SectionHeader") and len(p_tags) <= 1:
        heading_text = " ".join(lines).strip()
        if (
            heading_text
            and not heading_text.startswith("#")
            and not is_isolated_page_number(heading_text)
            and not _TOC_PIPE_ROW_RE.match(heading_text)
        ):
            prefix = "# " if label == "Title" else "## "
            return f"{prefix}{heading_text}"
    if len(lines) == 1:
        return lines[0]

    return "\n".join(lines)


def suppress_bleed_through(img: Image.Image) -> Image.Image:
    """Auto-detect page scan profile and adaptively suppress bleed-through or enhance faded ink.

    Detects three scan regimes from the page's background level (`bg_val`) and the
    10th-percentile luminance of foreground ink pixels (`ink_p10`):
    1. Clean digital/white page (`bg_val >= 248`, `faint_bleed_fraction < 0.014`,
       `ink_p10 < 70`): returned untouched.
    2. Light / faded scan (`ink_p10 >= 70`): foreground ink itself is mid-gray
       (e.g. 90-215 luminance) while verso show-through sits near the paper level
       (>= 226). Avoids speckle-mask erosion that would erase real light strokes,
       clips only faint near-paper show-through, and stretches faded ink to dark contrast.
    3. Dark-ink scan with bleed-through (`ink_p10 < 70`): front-side ink has a solid
       dark core while reverse-side bleed-through appears as lighter markings/speckles;
       applies speckle-mask filtering and background clipping to remove verso text.
    """
    if img.mode not in ("L", "RGB", "RGBA"):
        img = img.convert("RGB")

    arr = np.array(img)
    if arr.size == 0:
        return img

    if arr.ndim == 3:
        gray = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    else:
        gray = arr.astype(np.float32)

    bg_val = float(np.percentile(gray, 90))
    if bg_val < 140.0:
        return img

    # Measure foreground ink darkness from pixels in the foreground ink range (< 160),
    # excluding background-adjacent verso bleed-through (>= 160).
    ink_pixels = gray[gray < 160.0]
    ink_p10 = float(np.percentile(ink_pixels, 10)) if ink_pixels.size > 0 else 0.0

    # Light / faded scan regime: foreground ink core is mid-gray (>= 70) rather than black.
    # Stretch faded strokes toward black and clip only very faint near-paper show-through
    # without eroding thin gray letter loops/dots via speckle_mask.
    if ink_p10 >= 70.0:
        white_point = max(ink_p10 + 60.0, min(226.0, bg_val - 26.0))
        black_point = max(35.0, min(95.0, ink_p10 - 20.0))
        scale = 255.0 / max(1.0, white_point - black_point)
        if arr.ndim == 3 and arr.shape[2] == 4:
            rgb = arr[:, :, :3].astype(np.float32)
            adjusted_rgb = np.clip((rgb - black_point) * scale, 0, 255).astype(np.uint8)
            return Image.fromarray(np.dstack((adjusted_rgb, arr[:, :, 3])))
        return Image.fromarray(
            np.clip((arr.astype(np.float32) - black_point) * scale, 0, 255).astype(
                np.uint8
            )
        )

    # Check for faint bleed-through / show-through in the background-adjacent range.
    # On clean digital/white pages, almost all pixels are pure background with only a tiny
    # border of anti-aliased edge pixels (< 1.2%). Scanned pages with verso show-through have
    # a larger pixel population in this faint range (typically 1.8%-6% depending on margin width).
    faint_bleed_fraction = float(
        np.mean((gray >= 160.0) & (gray <= max(160.0, bg_val - 12.0)))
    )
    if bg_val >= 248.0 and faint_bleed_fraction < 0.014:
        return img

    ink_shift = max(0.0, ink_p10 - 30.0)
    white_point = max(
        175.0,
        min(200.0 + ink_shift * 0.6, bg_val - max(28.0, 50.0 - ink_shift * 0.5)),
    )
    black_point = 40.0

    # Scanned bleed-through often contains thin 1-pixel contour speckles with dark
    # raw values (70-190) surrounded by white paper, whereas real front-side strokes
    # and diacritical dots have a solid dark core (min_blur < speckle_threshold).
    # Scale blur radius with image width so 1500px+ PDF renders match 1000px crops.
    blur_radius = max(1.0, min(2.0, gray.shape[1] / 1000.0))
    gray_u8 = Image.fromarray(np.clip(gray, 0, 255).astype(np.uint8))
    b3_img = gray_u8.filter(ImageFilter.BoxBlur(blur_radius))
    blur3 = np.array(b3_img, dtype=np.float32)
    min_blur3 = np.array(b3_img.filter(ImageFilter.MinFilter(3)), dtype=np.float32)
    speckle_threshold = max(115.0, ink_p10 + 75.0)
    speckle_mask = min_blur3 >= speckle_threshold

    scale = 255.0 / (white_point - black_point)
    if arr.ndim == 3 and arr.shape[2] == 4:
        rgb = arr[:, :, :3].astype(np.float32)
        effective_rgb = np.where(
            speckle_mask[:, :, None], np.maximum(rgb, blur3[:, :, None]), rgb
        )
        adjusted_rgb = np.clip((effective_rgb - black_point) * scale, 0, 255).astype(
            np.uint8
        )
        adjusted = np.dstack((adjusted_rgb, arr[:, :, 3]))
    elif arr.ndim == 3:
        rgb = arr.astype(np.float32)
        effective_rgb = np.where(
            speckle_mask[:, :, None], np.maximum(rgb, blur3[:, :, None]), rgb
        )
        adjusted = np.clip((effective_rgb - black_point) * scale, 0, 255).astype(
            np.uint8
        )
    else:
        effective_gray = np.where(
            speckle_mask,
            np.maximum(arr.astype(np.float32), blur3),
            arr.astype(np.float32),
        )
        adjusted = np.clip((effective_gray - black_point) * scale, 0, 255).astype(
            np.uint8
        )

    return Image.fromarray(adjusted)


# A block is phantom bleed-through when its darkest strokes reach less than
# this fraction of the page's typical ink contrast against the paper.
_PHANTOM_RELATIVE_CONTRAST = 0.45
# Blocks whose darkest strokes are within this many luminance levels of the
# paper are treated as blank regardless of the page's ink level.
_PHANTOM_MIN_CONTRAST = 25.0


def _block_ink_contrast(
    block: Any, image_gray: np.ndarray, paper_level: float
) -> float | None:
    """Return paper_level minus the block's lowest-percentile luminance (how dark its
    darkest strokes are against the paper), or None if the block has no usable crop."""
    box = _get_block_bbox(block)
    if not box:
        return None
    try:
        bx0, bx1, by0, by1 = box
        h, w = image_gray.shape[:2]
        x0 = max(0, min(w - 1, int(bx0)))
        x1 = max(0, min(w, int(bx1)))
        y0 = max(0, min(h - 1, int(by0)))
        y1 = max(0, min(h, int(by1)))

        if x1 <= x0 or y1 <= y0:
            return None

        crop = image_gray[y0:y1, x0:x1]
        if crop.size < 50:
            return None

        # Inset crop boundaries slightly to avoid sampling stray dark ink from
        # adjacent text blocks whose ascenders/descenders graze the bounding box edges.
        bh, bw = crop.shape[:2]
        pad_y = min(6, int(bh * 0.05)) if bh >= 20 else 0
        pad_x = min(6, int(bw * 0.03)) if bw >= 30 else 0
        inner_crop = (
            crop[pad_y : bh - pad_y, pad_x : bw - pad_x]
            if (bh > 2 * pad_y and bw > 2 * pad_x)
            else crop
        )

        percentile_level = min(1.0, max(0.5, 50.0 / inner_crop.size))
        return paper_level - float(np.percentile(inner_crop, percentile_level))
    except Exception:
        return None


def _page_paper_level(image_gray: np.ndarray) -> float:
    return float(np.percentile(image_gray, 90))


def _page_ink_contrast_reference(
    blocks: list[Any], image_gray: np.ndarray, paper_level: float
) -> float:
    """Typical ink contrast on this page: the 75th-percentile block contrast, so a
    light (faded) print run is judged against its own ink while sparse pages with
    multiple bleed-through blocks still anchor to real front-side ink."""
    contrasts = [
        c
        for b in blocks
        if (c := _block_ink_contrast(b, image_gray, paper_level)) is not None
    ]
    if contrasts:
        return float(np.percentile(contrasts, 75))
    return paper_level - float(np.percentile(image_gray, 0.5))


def _is_phantom_bleed_through_block(
    block: Any,
    image_gray: np.ndarray,
    ink_contrast_reference: float | None = None,
) -> bool:
    """Return True if the block's ink is far fainter than the page's real ink.

    Thresholds adapt to the page: a heavily printed page drops faint show-through
    from the verso, while a lightly printed page keeps its (uniformly light) text.
    """
    paper_level = _page_paper_level(image_gray)
    contrast = _block_ink_contrast(block, image_gray, paper_level)
    if contrast is None:
        return False
    if ink_contrast_reference is None:
        ink_contrast_reference = paper_level - float(np.percentile(image_gray, 0.5))
    threshold = max(
        _PHANTOM_MIN_CONTRAST, _PHANTOM_RELATIVE_CONTRAST * ink_contrast_reference
    )
    return contrast < threshold


def _get_block_bbox(block: Any) -> tuple[float, float, float, float] | None:
    """Return (x0, x1, y0, y1) bounding box for block polygon or bbox attribute."""
    polygon = getattr(block, "polygon", None)
    if polygon and len(polygon) >= 2:
        try:
            xs = [p[0] for p in polygon]
            ys = [p[1] for p in polygon]
            return float(min(xs)), float(max(xs)), float(min(ys)), float(max(ys))
        except Exception:
            pass
    bbox = getattr(block, "bbox", None)
    if bbox and len(bbox) >= 4:
        try:
            return float(bbox[0]), float(bbox[2]), float(bbox[1]), float(bbox[3])
        except Exception:
            pass
    return None


def _is_vertical_marginalia_block(block: Any, img_w: float, img_h: float) -> bool:
    """Return True if block is a vertical marginalia / running side header.

    In published books, running headers (book or chapter titles, e.g. 'قۇتادغۇ بىلىك')
    are often printed vertically along the outer side margins. Because Uyghur is a
    horizontal script, text in the outer margin that spans multiple stacked characters
    (height >= 2.5 * width and >= 8% of page height) represents running side marginalia,
    whereas a single short horizontal RTL word on a wide right margin is only one print
    line tall (~2%-4% of page height) and must be preserved.
    """
    box = _get_block_bbox(block)
    if not box or img_w <= 0 or img_h <= 0:
        return False
    x0, x1, y0, y1 = box
    w = x1 - x0
    h = y1 - y0
    if w <= 0 or h <= 0:
        return False

    if h < 2.5 * w or (h / img_h) < 0.08:
        return False

    is_left_margin = (x1 / img_w) <= 0.15
    is_right_margin = (x0 / img_w) >= 0.85
    return is_left_margin or is_right_margin


def _is_single_line_verse_block(block: Any) -> bool:
    """Return True if block contains exactly one physical print line, making it
    a grouping candidate for a vertically-adjacent block (whether the group
    then turns out to be a poem stanza or a print-wrapped prose fragment).

    Only excludes blocks that are structurally NOT a single physical line:
    multi-line/list/table HTML, or a block whose text is long enough that it
    must already be a whole paragraph recognized without internal <br> (e.g.
    Surya's own reflowed output), rather than a single printed line - see
    test_process_page_sync_preserves_prose_paragraphs_as_separate_blocks.
    A grouped run of single-line blocks is always joined one-line-per-line
    (never reflowed into flowing prose) regardless of whether it turns out
    to be a poem stanza or consecutive print-wrapped prose lines - so this
    only needs to gate whether blocks are even candidates for grouping,
    not what kind of content they'll turn out to be.
    """
    html = (getattr(block, "html", "") or "").strip()
    if not html:
        return False
    if "<br" in html or "<li" in html or "<tr" in html or "<table" in html:
        return False
    soup = BeautifulSoup(html, "html.parser")
    if len(soup.find_all("p")) > 1:
        return False
    raw = soup.get_text().strip()
    lines = [line.strip() for line in raw.split("\n") if line.strip()]
    if len(lines) != 1:
        return False

    # Verse lines (and ordinary print lines) in Uyghur books are typically
    # under 85 characters; a "single line" well past that is almost always a
    # whole paragraph Surya already reflowed internally, not one print line.
    return len(lines[0]) <= 85


def _reocr_looping_blocks(
    predictor: Any, image: Image.Image, blocks: list[Any]
) -> list[Any]:
    """Re-recognize a page in Surya block mode when a full-page block loops.

    Surya's full-page pass decodes the whole page in one autoregressive run;
    on a block whose last printed sentence runs on to the next page it can
    re-emit that line and then drift into the following block's text (e.g. a
    footnote), which then comes back truncated. It can also lose visual
    grounding at the page bottom and echo a verse or sentence already recognized
    earlier on the page into the last block or a phantom footer block.

    Surya's own fallback only fires on page-length repetition loops, so it
    never sees these shorter loops. Block mode OCRs each region's crop on its
    own and can't bleed between blocks or access text from other regions, so we
    re-read the page's existing block boxes that way and take the re-read for
    every looping block, plus any block whose re-read recovered clearly more
    text. If an echoed block was a phantom box with no real ink, block mode
    re-OCR returns empty/error and its text is dropped.
    """
    seen_page_spans: set[tuple[str, ...]] = set()
    looping: set[int] = set()
    intra_looping: set[int] = set()

    for b in sorted(blocks, key=lambda x: getattr(x, "reading_order", 0)):
        if b.skipped or b.error or not b.html:
            continue
        text = _html_to_text(b.html)
        if not text.strip():
            continue
        if has_repeated_word_span(text, min_words=8):
            looping.add(id(b))
            intra_looping.add(id(b))
        elif has_repeated_word_span(text, min_words=8, seen_spans=seen_page_spans):
            looping.add(id(b))
        else:
            add_word_spans(text, seen_page_spans, min_words=8)

    if not looping:
        return blocks

    from surya.layout.schema import LayoutBox, LayoutResult

    redo_targets: list[Any] = []
    layout_boxes: list[LayoutBox] = []
    for b in blocks:
        box = _get_block_bbox(b)
        if b.skipped or b.error or not b.html or box is None:
            continue
        x0, x1, y0, y1 = box
        redo_targets.append(b)
        layout_boxes.append(
            LayoutBox(
                polygon=[x0, y0, x1, y1],
                label=b.label,
                raw_label=b.label,
                position=b.reading_order,
                count=max(400, 2 * len(b.html)),
            )
        )
    if not layout_boxes:
        return blocks

    logger.info(
        "Re-OCRing page in block mode: %s looping block(s) in full-page output",
        len(looping),
    )
    w, h = image.size
    layout = LayoutResult(bboxes=layout_boxes, image_bbox=[0, 0, float(w), float(h)])
    redone = predictor([image], [layout], full_page=False)[0].blocks

    replacements: dict[int, Any] = {}
    for old, new in zip(redo_targets, redone):
        if id(old) in looping:
            # If crop-mode failed with an internal error on a block that is NOT a
            # genuine tandem/collapsed repetition loop (e.g. a real repeated chorus
            # stanza or a dynastic-history list repeating an 8-word template clause),
            # preserve the original recognition rather than wiping real content.
            old_text = _html_to_text(getattr(old, "html", "") or "")
            if getattr(new, "error", False) and (
                id(old) not in intra_looping or not is_block_repetition_loop(old_text)
            ):
                continue
            new_text = (
                _html_to_text(getattr(new, "html", "") or "")
                if not getattr(new, "error", False)
                else ""
            )
            if new_text.strip():
                replacements[id(old)] = new
            else:
                try:
                    new.html = ""
                except Exception:
                    pass
                replacements[id(old)] = new
        elif not getattr(new, "error", False) and getattr(new, "html", None):
            if len(_html_to_text(new.html)) >= (
                _REOCR_NEIGHBOUR_MIN_GROWTH * len(_html_to_text(old.html))
            ):
                replacements[id(old)] = new
    return [replacements.get(id(b), b) for b in blocks]


def _get_toc_line_detector() -> Any:
    global _toc_line_detector
    with _toc_detector_lock:
        if _toc_line_detector is None:
            from surya.detection import DetectionPredictor

            try:
                _toc_line_detector = DetectionPredictor()
            except Exception:
                _toc_line_detector = DetectionPredictor.local()
    return _toc_line_detector


def _extract_block_lines(html: str) -> list[str]:
    # Protect Surya compact tokens (<|635|>) before BeautifulSoup parses HTML,
    # otherwise html.parser strips '<|...|>' as an unknown HTML tag.
    safe_html = _SURYA_COMPACT_TOKEN_RE.sub(" __SURYA_TOK__ ", html or "")
    soup = BeautifulSoup(safe_html, "html.parser")
    for br in soup.find_all("br"):
        br.replace_with("\n")
    return [
        line.replace("__SURYA_TOK__", "<|0|>").strip()
        for line in soup.get_text().split("\n")
        if line.strip()
    ]


def _extract_page_num_from_crop_text(txt: str) -> str | None:
    cleaned = re.sub(r"[\s.·•∙⋅․﹒｡…\-—–_()\[\]{}:]+", "", txt.strip())
    if not cleaned:
        return None
    mapped = cleaned.translate(_PAGE_NUM_DIGIT_MAP)
    if re.fullmatch(r"\d{1,4}", mapped):
        return mapped
    match = re.search(r"\d{1,4}", txt.translate(_PAGE_NUM_DIGIT_MAP))
    return match.group(0) if match else None


def _tall_ink_mask_1d(crop_gray: np.ndarray, ink_thresh: float) -> np.ndarray:
    h, w = crop_gray.shape
    if h < 6 or w < 2:
        return np.zeros(w, dtype=bool)
    ink = crop_gray < ink_thresh
    ink3 = ink.copy()
    if w >= 3:
        ink3[:, 1:-1] = ink[:, :-2] | ink[:, 1:-1] | ink[:, 2:]
    min_span = max(8, int(round(0.30 * h)))
    min_pixels = max(3, int(round(0.14 * h)))
    tall = np.zeros(w, dtype=bool)
    for x in range(w):
        ys = np.flatnonzero(ink3[:, x])
        if ys.size >= min_pixels and (int(ys[-1]) - int(ys[0]) + 1) >= min_span:
            tall[x] = True
    return tall


def _is_unformatted_toc_page(content_blocks: list[Any]) -> bool:
    if not content_blocks:
        return False
    all_lines: list[str] = []
    has_unformatted_block = False
    for b in content_blocks:
        html = (b.html or "").strip()
        if not html:
            continue
        if b.label in _ROW_FORMAT_LABELS and ("<li" in html or "<tr" in html):
            if _SURYA_COMPACT_TOKEN_RE.search(html):
                has_unformatted_block = True
        else:
            has_unformatted_block = True
        all_lines.extend(_extract_block_lines(html))

    if not all_lines or not has_unformatted_block:
        return False

    joined = "\n".join(all_lines)
    dot_targets = len(_TOC_DOT_TARGET_OR_TOKEN_RE.findall(joined))
    long_dot_lines = sum(
        1 for line in all_lines if re.search(r"[.·•∙⋅․﹒｡]{4,}|…{2,}", line)
    )
    has_munderije = any(_is_munderije_heading_line(line) for line in all_lines)
    if has_munderije and (dot_targets >= 1 or long_dot_lines >= 1):
        return True
    return dot_targets >= 3 or (dot_targets >= 1 and long_dot_lines >= 3)


def _needs_toc_line_reocr(blocks: list[Any]) -> bool:
    if not _is_unformatted_toc_page(blocks):
        return False
    for b in blocks:
        html = (b.html or "").strip()
        if not html or getattr(b, "skipped", False) or getattr(b, "error", False):
            continue
        if _SURYA_COMPACT_TOKEN_RE.search(html):
            return True
        for line in _extract_block_lines(html):
            if len(_TOC_DOT_RUN_RE.findall(line)) >= 2:
                return True
            # Dot leader with no recognized page number means full-page decoding
            # dropped or truncated the margin page number after the leader run.
            if re.search(
                r"[.·•∙⋅․﹒｡]{4,}|…{2,}", line
            ) and not _TOC_LINE_HAS_TARGET_RE.search(line):
                return True
    return False


def _format_toc_blocks_to_markdown(content_blocks: list[Any]) -> str:
    lines: list[str] = []
    for b in content_blocks:
        rendered = _block_html_to_markdown(b.html, b.label)
        if not rendered.strip():
            continue
        for line in rendered.split("\n"):
            if line.strip():
                lines.append(line.strip())
    return _format_toc_lines_to_markdown(lines, promote_munderije_heading=True)


def _reocr_toc_page_lines(
    image: Image.Image,
    recognition_predictor: Any,
    all_page_blocks: list[Any],
    valid_blocks: list[Any],
    gray_arr: np.ndarray,
) -> str | None:
    try:
        from surya.layout.schema import LayoutBox, LayoutResult

        detector = _get_toc_line_detector()
        det_res = detector([image])
        det_boxes = det_res[0].bboxes if det_res else []
    except Exception as exc:
        logger.warning(
            "Line-level ToC detection unavailable, using text fallback: %s", exc
        )
        return None

    if not det_boxes or len(det_boxes) < 2:
        return None

    w, h = image.size
    paper = float(np.percentile(gray_arr, 90))
    ink_pixels = gray_arr[gray_arr < max(40.0, paper - 35.0)]
    ink_ref = paper - float(np.percentile(ink_pixels, 20)) if ink_pixels.size else 80.0
    ink_thresh = paper - max(30.0, 0.25 * ink_ref)

    valid_ids = {id(b) for b in valid_blocks}
    valid_bboxes: list[tuple[float, float, float, float]] = []
    discard_bboxes: list[tuple[float, float, float, float]] = []
    for b in all_page_blocks:
        bb = _get_block_bbox(b)
        if not bb:
            continue
        bx0, bx1, by0, by1 = bb
        if id(b) in valid_ids and b.label not in FOOTNOTE_LABELS:
            valid_bboxes.append((bx0, by0, bx1, by1))
        else:
            discard_bboxes.append((bx0, by0, bx1, by1))

    min_valid_y = min((b[1] for b in valid_bboxes), default=0.0)
    max_valid_y = max((b[3] for b in valid_bboxes), default=float(h))

    filtered: list[list[float]] = []
    for db in det_boxes:
        x0, y0, x1, y1 = [float(v) for v in db.bbox]
        bw, bh = x1 - x0, y1 - y0
        if bw < 8 or bh < 8:
            continue
        cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
        if any(
            dx0 - 10 <= cx <= dx1 + 10 and dy0 - 10 <= cy <= dy1 + 10
            for dx0, dy0, dx1, dy1 in discard_bboxes
        ):
            continue
        if valid_bboxes and (
            y0 > max_valid_y + 2.0 * bh or y1 < min_valid_y - 2.0 * bh
        ):
            continue
        filtered.append([x0, y0, x1, y1])

    if len(filtered) < 2:
        return None

    filtered.sort(key=lambda b: (0.5 * (b[1] + b[3]), b[0]))
    rows: list[list[list[float]]] = []
    for box in filtered:
        if not rows:
            rows.append([box])
            continue
        prev_row = rows[-1]
        ry0 = min(b[1] for b in prev_row)
        ry1 = max(b[3] for b in prev_row)
        ov = min(ry1, box[3]) - max(ry0, box[1])
        min_h = min(ry1 - ry0, box[3] - box[1])
        rcy = 0.5 * (ry0 + ry1)
        bcy = 0.5 * (box[1] + box[3])
        if min_h > 0 and (ov / min_h >= 0.40 or abs(bcy - rcy) <= 0.45 * min_h):
            prev_row.append(box)
        else:
            rows.append([box])

    if len(rows) >= 3:
        last_row, prev_row = rows[-1], rows[-2]
        last_w = max(b[2] for b in last_row) - min(b[0] for b in last_row)
        last_h = max(b[3] for b in last_row) - min(b[1] for b in last_row)
        gap_y = min(b[1] for b in last_row) - max(b[3] for b in prev_row)
        if last_w < 0.08 * w and gap_y > 2.2 * last_h:
            rows.pop()

    wide_rows = [
        (min(b[0] for b in r), max(b[2] for b in r))
        for r in rows
        if (max(b[2] for b in r) - min(b[0] for b in r)) >= 0.35 * w
    ]
    col_left = min((x0 for x0, _ in wide_rows), default=0.1 * w)
    col_right = max((x1 for _, x1 in wide_rows), default=0.9 * w)
    col_w = max(1.0, col_right - col_left)
    max_num_col_x1 = col_left + max(70.0, 0.085 * w)

    layout_boxes: list[Any] = []
    row_specs: list[tuple[int | None, int | None, list[float] | None]] = []
    pad_x = max(8.0, round(0.008 * w))
    title_pad_x = max(14.0, round(0.012 * w))
    pad_y = max(6.0, round(0.003 * h))

    for r in rows:
        r_sorted = sorted(r, key=lambda b: b[0])
        ry0 = float(max(0, round(min(b[1] for b in r_sorted) - pad_y)))
        ry1 = float(min(h, round(max(b[3] for b in r_sorted) + pad_y)))
        raw_y0 = int(max(0, round(min(b[1] for b in r_sorted))))
        raw_y1 = int(min(h, round(max(b[3] for b in r_sorted))))

        num_bbox: list[float] | None = None
        title_bbox: list[float] | None = None

        if (
            len(r_sorted) >= 2
            and r_sorted[0][2] <= max_num_col_x1 + 25
            and (r_sorted[0][2] - r_sorted[0][0]) <= 0.12 * w
        ):
            nb = r_sorted[0]
            num_bbox = [
                max(0.0, nb[0] - pad_x),
                ry0,
                min(float(w), nb[2] + pad_x),
                ry1,
            ]
            tb_x0 = min(b[0] for b in r_sorted[1:])
            tb_x1 = max(b[2] for b in r_sorted[1:])
            title_bbox = [
                max(float(nb[2] + 4.0), tb_x0 - title_pad_x),
                ry0,
                min(float(w), tb_x1 + title_pad_x),
                ry1,
            ]
        else:
            rx0 = min(b[0] for b in r_sorted)
            rx1 = max(b[2] for b in r_sorted)
            split_done = False
            if (rx1 - rx0) >= 0.40 * w and rx0 <= max_num_col_x1:
                rcrop = gray_arr[raw_y0:raw_y1, int(rx0) : int(rx1)]
                tall = _tall_ink_mask_1d(rcrop, ink_thresh)
                tall_idx = np.flatnonzero(tall)
                if tall_idx.size >= 4:
                    diffs = np.diff(tall_idx)
                    min_gap = max(85, int(0.08 * w))
                    gap_positions = np.flatnonzero(diffs >= min_gap)
                    if gap_positions.size > 0:
                        g = int(gap_positions[0])
                        left_end_rel = int(tall_idx[g])
                        right_start_rel = int(tall_idx[g + 1])
                        if rx0 + left_end_rel <= max_num_col_x1 + 30:
                            num_bbox = [
                                max(0.0, rx0 + int(tall_idx[0]) - pad_x),
                                ry0,
                                min(float(w), rx0 + left_end_rel + pad_x),
                                ry1,
                            ]
                            safe_title_x0 = max(
                                rx0 + left_end_rel + 12.0,
                                rx0 + right_start_rel - max(36.0, 2.5 * title_pad_x),
                            )
                            title_bbox = [
                                max(0.0, safe_title_x0),
                                ry0,
                                min(float(w), rx1 + title_pad_x),
                                ry1,
                            ]
                            split_done = True

            if not split_done:
                title_bbox = [
                    max(0.0, rx0 - title_pad_x),
                    ry0,
                    min(float(w), rx1 + title_pad_x),
                    ry1,
                ]
                search_x0 = int(max(0, round(col_left - 18)))
                search_x1 = int(min(round(rx0 - 4), round(max_num_col_x1)))
                if search_x1 - search_x0 >= 10:
                    lcrop = gray_arr[raw_y0:raw_y1, search_x0:search_x1]
                    ltall = _tall_ink_mask_1d(lcrop, ink_thresh)
                    ltall_idx = np.flatnonzero(ltall)
                    if ltall_idx.size >= 2:
                        num_bbox = [
                            max(0.0, float(search_x0 + int(ltall_idx[0])) - pad_x),
                            ry0,
                            min(
                                float(w),
                                float(search_x0 + int(ltall_idx[-1]) + 1) + pad_x,
                            ),
                            ry1,
                        ]

        t_idx: int | None = None
        n_idx: int | None = None
        if title_bbox is not None:
            t_idx = len(layout_boxes)
            layout_boxes.append(
                LayoutBox(
                    polygon=title_bbox,
                    label="Text",
                    raw_label="Text",
                    position=t_idx,
                    count=220,
                )
            )
        if num_bbox is not None:
            n_idx = len(layout_boxes)
            layout_boxes.append(
                LayoutBox(
                    polygon=num_bbox,
                    label="Text",
                    raw_label="Text",
                    position=n_idx,
                    count=24,
                )
            )
        row_specs.append((t_idx, n_idx, title_bbox))

    if not layout_boxes:
        return None

    logger.info(
        "Re-OCRing ToC page line-by-line (%s physical rows, %s crops)",
        len(row_specs),
        len(layout_boxes),
    )
    layout = LayoutResult(
        bboxes=layout_boxes, image_bbox=[0.0, 0.0, float(w), float(h)]
    )
    rec_blocks = recognition_predictor([image], [layout], full_page=False)[0].blocks

    out_sections: list[str] = []
    table_rows: list[str] = []
    pending_title_lines: list[str] = []

    def flush_table() -> None:
        if table_rows:
            out_sections.append("\n".join(table_rows))
            table_rows.clear()

    def flush_pending() -> None:
        if pending_title_lines:
            flush_table()
            out_sections.append(_join_toc_wrapped_lines(pending_title_lines))
            pending_title_lines.clear()

    for t_idx, n_idx, t_bb in row_specs:
        t_txt = ""
        if t_idx is not None and not getattr(rec_blocks[t_idx], "error", False):
            t_txt = _html_to_text(rec_blocks[t_idx].html or "")
        t_txt = _SURYA_COMPACT_TOKEN_RE.sub(" ", t_txt)
        t_txt = " ".join(t_txt.split())

        n_val: str | None = None
        if n_idx is not None and not getattr(rec_blocks[n_idx], "error", False):
            n_raw = _html_to_text(rec_blocks[n_idx].html or "")
            n_val = _extract_page_num_from_crop_text(n_raw)

        if n_val is None and t_txt:
            m_trail = _TOC_TRAILING_PAGE_NUM_RE.search(t_txt)
            if m_trail:
                n_val = m_trail.group(3)
                after_dots = m_trail.group(2).strip(" \t.·•∙⋅․﹒｡…-—–_()[]{}（）［］")
                prefix = t_txt[: m_trail.start()].strip()
                t_txt = f"{prefix} {after_dots}".strip() if after_dots else prefix
            else:
                m_lead = _TOC_LEADING_PAGE_NUM_RE.match(t_txt)
                if m_lead:
                    n_val = m_lead.group(1)
                    t_txt = t_txt[m_lead.end() :].strip()

        t_txt = re.sub(
            r"^(?:[\s\(\)\[\]\{\}（）［］]*[.·•∙⋅․﹒｡…_]{2,}\s*)"
            r"|(?:\s*[.·•∙⋅․﹒｡…_]{2,}[\s\(\)\[\]\{\}（）［］]*)$",
            "",
            t_txt,
        ).strip()

        if not t_txt and not n_val:
            continue

        if n_val is None and t_bb is not None:
            tw = t_bb[2] - t_bb[0]
            left_margin = t_bb[0] - col_left
            right_margin = col_right - t_bb[2]
            is_centered = (
                tw < 0.55 * col_w
                and left_margin > 0.14 * col_w
                and right_margin > 0.14 * col_w
            )
            if _is_munderije_heading_line(t_txt):
                flush_pending()
                flush_table()
                out_sections.append(f"## {t_txt.lstrip('#').strip()}")
                continue
            if is_centered and not pending_title_lines:
                flush_table()
                out_sections.append(f"### {t_txt.lstrip('#').strip()}")
                continue

        if n_val is not None:
            if (
                len(pending_title_lines) == 1
                and len(pending_title_lines[0]) <= 35
                and _NEW_TOC_ITEM_START_RE.match(t_txt)
            ):
                flush_pending()
            full_title = _join_toc_wrapped_lines(
                [*pending_title_lines, *([t_txt] if t_txt else [])]
            )
            pending_title_lines.clear()
            if full_title:
                table_rows.append(_format_table_row(f"{full_title} ..... {n_val}"))
        else:
            if pending_title_lines and (
                _TOC_DOT_RUN_RE.search(pending_title_lines[-1])
                or (
                    len(pending_title_lines) == 1
                    and len(pending_title_lines[0]) <= 35
                    and _NEW_TOC_ITEM_START_RE.match(t_txt)
                )
            ):
                flush_pending()
            pending_title_lines.append(t_txt)

    flush_table()
    if pending_title_lines:
        out_sections.append(_join_toc_wrapped_lines(pending_title_lines))

    formatted = "\n\n".join(s for s in out_sections if s.strip())
    return formatted if formatted.strip() else None


def _retry_capped_blocks(
    predictor: Any, image: Image.Image, blocks: list[Any]
) -> list[Any]:
    """Retry blocks flagged ``error=True`` with non-empty HTML (token-cap truncation).

    Surya sets ``BlockOCRResult.error = True`` when ``finish_reason == "length"``
    while keeping the partial ``html``. Retrying those boxes with a larger token
    budget recovers dense Uyghur paragraphs that outgrew ``LayoutPredictor``'s
    initial ``count`` estimate instead of silently dropping them.
    """
    retry_targets: list[Any] = []
    layout_boxes: list[Any] = []

    for b in blocks:
        if getattr(b, "skipped", False) or not getattr(b, "error", False):
            continue
        html = (getattr(b, "html", None) or "").strip()
        if not html:
            continue
        if getattr(b, "label", "") not in _PHANTOM_CHECK_LABELS:
            continue
        box = _get_block_bbox(b)
        if box is None:
            continue
        retry_targets.append((b, box, len(html)))

    if not retry_targets:
        return blocks

    from surya.layout.schema import LayoutBox, LayoutResult

    for b, (x0, x1, y0, y1), html_len in retry_targets:
        layout_boxes.append(
            LayoutBox(
                polygon=[x0, y0, x1, y1],
                label=b.label,
                raw_label=b.label,
                position=getattr(b, "reading_order", 0),
                count=max(4096, 2 * html_len),
            )
        )

    logger.info(
        "Retrying %s token-capped block(s) with expanded token budget",
        len(retry_targets),
    )
    w, h = image.size
    layout = LayoutResult(bboxes=layout_boxes, image_bbox=[0, 0, float(w), float(h)])
    try:
        retried = predictor([image], [layout], full_page=False)[0].blocks
    except Exception as exc:
        logger.warning(
            "Failed retrying %s token-capped block(s): %s", len(retry_targets), exc
        )
        return blocks

    replacements: dict[int, Any] = {}
    for (old, box, html_len), new in zip(retry_targets, retried):
        new_html = (getattr(new, "html", None) or "").strip()
        if not getattr(new, "error", False) and new_html:
            replacements[id(old)] = new
            logger.info(
                "Recovered token-capped block %s (%s, %s chars -> %s chars)",
                getattr(old, "reading_order", 0),
                getattr(old, "label", ""),
                html_len,
                len(new_html),
            )
        else:
            logger.warning(
                "Token-capped block %s (%s, bbox=%s, partial_len=%s) still errored after retry and will be dropped",
                getattr(old, "reading_order", 0),
                getattr(old, "label", ""),
                [round(v, 1) for v in box],
                html_len,
            )

    if not replacements:
        return blocks
    return [replacements.get(id(b), b) for b in blocks]


def _process_page_from_result_sync(
    image: Image.Image,
    recognition_predictor: Any,
    result: Any,
) -> tuple[str, float]:
    img_w, img_h = image.size
    non_marginalia_blocks = [
        b for b in result.blocks if not _is_vertical_marginalia_block(b, img_w, img_h)
    ]
    page_blocks = (
        non_marginalia_blocks
        if _needs_toc_line_reocr(non_marginalia_blocks)
        else _reocr_looping_blocks(recognition_predictor, image, non_marginalia_blocks)
    )
    if not _needs_toc_line_reocr(page_blocks):
        page_blocks = _retry_capped_blocks(recognition_predictor, image, page_blocks)

    footnotes: list[str] = []
    confidences: list[float] = []
    gray_arr = np.array(image.convert("L"))

    valid_blocks: list[Any] = []
    footer_page_num: int | None = None
    header_page_num: int | None = None

    phantom_candidates = [
        b
        for b in page_blocks
        if not (
            b.skipped or b.error or b.label in DISCARD_LABELS or b.label == "PageFooter"
        )
        and b.label in _PHANTOM_CHECK_LABELS
    ]
    ink_contrast_reference = _page_ink_contrast_reference(
        phantom_candidates, gray_arr, _page_paper_level(gray_arr)
    )

    for block in sorted(page_blocks, key=lambda b: b.reading_order):
        if (
            block.skipped
            or block.error
            or _is_vertical_marginalia_block(block, img_w, img_h)
        ):
            continue

        html = (block.html or "").strip()
        if not html:
            continue

        # Filter phantom bleed-through text blocks ahead of PageHeader/PageFooter discard
        if block.label in _PHANTOM_CHECK_LABELS or block.label in DISCARD_LABELS:
            if _is_phantom_bleed_through_block(block, gray_arr, ink_contrast_reference):
                logger.info(
                    "Discarding phantom bleed-through block %s (no dark ink)",
                    getattr(block, "reading_order", 0),
                )
                continue

        if block.label in DISCARD_LABELS:
            header_text = _html_to_text(html)
            if header_text and is_isolated_page_number(header_text):
                cand = extract_standalone_page_number(header_text)
                if header_page_num is None and cand is not None:
                    header_page_num = cand
            continue

        if block.confidence is not None:
            confidences.append(block.confidence)

        # PageFooter blocks containing only isolated page numbers or blank text are discarded;
        # footers with actual text content (dates, locations, signatures, notes) are preserved.
        if block.label == "PageFooter":
            footer_text = _html_to_text(html)
            if not footer_text or is_isolated_page_number(footer_text):
                if footer_text:
                    cand = extract_standalone_page_number(footer_text)
                    if cand is not None:
                        footer_page_num = cand
                continue

        valid_blocks.append(block)

    content_blocks = [b for b in valid_blocks if b.label not in FOOTNOTE_LABELS]
    if _is_unformatted_toc_page(content_blocks):
        toc_markdown: str | None = None
        used_toc_line_reocr = False
        if _needs_toc_line_reocr(content_blocks):
            toc_markdown = _reocr_toc_page_lines(
                image,
                recognition_predictor,
                result.blocks,
                valid_blocks,
                gray_arr,
            )
            used_toc_line_reocr = bool(toc_markdown)
        if not toc_markdown:
            toc_markdown = _format_toc_blocks_to_markdown(content_blocks)
        toc_fn_regions: list[tuple[float, float, float, float]] = []
        for block in valid_blocks:
            if block.label in FOOTNOTE_LABELS:
                ft = _block_html_to_markdown(block.html, block.label)
                if (
                    ft.strip()
                    and not is_block_repetition_loop(ft)
                    and not is_hallucinated_arabic_block(ft)
                    and not is_hallucinated_ghost_text(ft)
                ):
                    footnotes.append(ft)
                    bb = _get_block_bbox(block)
                    if bb is not None:
                        toc_fn_regions.append((bb[0], bb[2], bb[1], bb[3]))
        toc_content_regions: list[tuple[float, float, float, float]] = []
        for cb in content_blocks:
            bb = _get_block_bbox(cb)
            if bb is not None:
                toc_content_regions.append((bb[0], bb[2], bb[1], bb[3]))
        if used_toc_line_reocr and toc_content_regions:
            toc_regions = [
                (
                    min(r[0] for r in toc_content_regions),
                    min(r[1] for r in toc_content_regions),
                    max(r[2] for r in toc_content_regions),
                    max(r[3] for r in toc_content_regions),
                ),
                *toc_fn_regions,
            ]
        else:
            toc_regions = [*toc_content_regions, *toc_fn_regions]
        toc_parts = [p for p in (toc_markdown, *footnotes) if p and p.strip()]
        mean_confidence = sum(confidences) / len(confidences) if confidences else 0.0
        tid = threading.get_ident()
        _LAST_SYNC_META[tid] = (footer_page_num, header_page_num)
        _LAST_SYNC_REGIONS[tid] = toc_regions
        if len(_LAST_IMAGE_REGIONS) > 128:
            _LAST_IMAGE_REGIONS.clear()
        _LAST_IMAGE_REGIONS[id(image)] = toc_regions
        return "\n\n".join(toc_parts), mean_confidence

    # Group vertically adjacent Text blocks that belong to the same poem stanza.
    # Surya frequently segments each verse line of a poem as an independent Text block.
    # Lines within the same stanza have tight line spacing (gap <= 0.45 * line_height),
    # while stanza breaks (couplet separators) have larger vertical gaps (> 0.45 * line_height).
    # Prose paragraphs must never be grouped together.
    blocks: list[str] = []
    current_group: list[Any] = []
    kept_content_bboxes: list[tuple[float, float, float, float]] = []
    kept_footnote_bboxes: list[tuple[float, float, float, float]] = []

    def _append_block_xyxy(
        target: list[tuple[float, float, float, float]], blk: Any
    ) -> None:
        bb = _get_block_bbox(blk)
        if bb is not None:
            bx0, bx1, by0, by1 = bb
            target.append((bx0, by0, bx1, by1))

    def flush_group() -> None:
        nonlocal current_group
        if not current_group:
            return

        if len(current_group) == 1:
            b = current_group[0]
            txt = _block_html_to_markdown(b.html, b.label)
            if (
                txt.strip()
                and not is_block_repetition_loop(txt)
                and not is_hallucinated_arabic_block(txt)
                and not is_hallucinated_ghost_text(txt)
            ):
                blocks.append(txt)
                _append_block_xyxy(kept_content_bboxes, b)
        else:
            lines: list[str] = []
            for b in current_group:
                soup = BeautifulSoup(b.html, "html.parser")
                for br in soup.find_all("br"):
                    br.replace_with("\n")
                raw = soup.get_text()
                for line in raw.split("\n"):
                    line_str = line.strip()
                    if line_str:
                        lines.append(line_str)

            if lines:
                # Consolidate the group into one block, each source line kept
                # on its own line exactly as printed - never reflowed into
                # flowing prose and never split apart into separate
                # paragraphs. This keeps a poem's scattered verse-line blocks
                # together as one stanza, and equally keeps consecutive
                # print-wrapped prose lines together without a spurious
                # blank-line gap between them.
                txt = "\n".join(lines)

                if (
                    txt.strip()
                    and not is_block_repetition_loop(txt)
                    and not is_hallucinated_arabic_block(txt)
                    and not is_hallucinated_ghost_text(txt)
                ):
                    blocks.append(txt)
                    for b in current_group:
                        _append_block_xyxy(kept_content_bboxes, b)

        current_group = []

    text_entries: list[tuple[int, float, float]] = []
    for blk in valid_blocks:
        if getattr(blk, "label", "") != "Text":
            continue
        bb = _get_block_bbox(blk)
        if bb is not None and bb[1] > bb[0] and bb[3] > bb[2]:
            text_entries.append((id(blk), bb[0], bb[1]))

    col_margins_by_id: dict[int, tuple[float, float]] = {}
    if len(text_entries) >= 2:
        col_clusters: list[tuple[float, float, list[tuple[int, float, float]]]] = [
            (x0, x1, [(bid, x0, x1)]) for bid, x0, x1 in text_entries
        ]
        merged_cols = True
        while merged_cols and len(col_clusters) > 1:
            merged_cols = False
            ci = 0
            while ci < len(col_clusters):
                ax0, ax1, a_list = col_clusters[ci]
                aw = max(1.0, ax1 - ax0)
                cj = ci + 1
                while cj < len(col_clusters):
                    bx0, bx1, b_list = col_clusters[cj]
                    bw = max(1.0, bx1 - bx0)
                    inter = min(ax1, bx1) - max(ax0, bx0)
                    n_mid = 0.5 * (ax0 + ax1) if aw <= bw else 0.5 * (bx0 + bx1)
                    w_x0, w_x1 = (bx0, bx1) if aw <= bw else (ax0, ax1)
                    if inter >= 0.30 * min(aw, bw) or (w_x0 <= n_mid <= w_x1):
                        ax0 = min(ax0, bx0)
                        ax1 = max(ax1, bx1)
                        aw = max(1.0, ax1 - ax0)
                        a_list.extend(b_list)
                        col_clusters[ci] = (ax0, ax1, a_list)
                        col_clusters.pop(cj)
                        merged_cols = True
                    else:
                        cj += 1
                ci += 1
        for _cx0, _cx1, items in col_clusters:
            if len(items) >= 2:
                c_left = float(np.percentile([it[1] for it in items], 10))
                c_right = float(np.percentile([it[2] for it in items], 90))
                for bid, _, _ in items:
                    col_margins_by_id[bid] = (c_left, c_right)

    _surya_dialogue_lead_re = re.compile(r"^\s*(?:[—–―\-]+|\u0640+)\s*")
    _surya_sentence_end_re = re.compile(r"[.؟?!:：…»”\"\)\]][\s»”\"\)\]]*$")
    _surya_attr_words = frozenset(
        {"دەپ", "دېدى", "دىدى", "دەيدۇ", "دەپتۇ", "دەپتىكەن", "سورىدى", "سورايدۇ"}
    )

    for block in valid_blocks:
        if block.label in FOOTNOTE_LABELS:
            flush_group()
            txt = _block_html_to_markdown(block.html, block.label)
            if (
                txt.strip()
                and not is_block_repetition_loop(txt)
                and not is_hallucinated_arabic_block(txt)
                and not is_hallucinated_ghost_text(txt)
            ):
                footnotes.append(txt)
                _append_block_xyxy(kept_footnote_bboxes, block)
            continue

        if getattr(block, "label", "") != "Text":
            flush_group()
            txt = _block_html_to_markdown(block.html, block.label)
            is_table_like = block.label in _ROW_FORMAT_LABELS
            if (
                txt.strip()
                and not is_block_repetition_loop(txt)
                and not is_hallucinated_arabic_block(txt)
                and (is_table_like or not is_hallucinated_ghost_text(txt))
            ):
                blocks.append(txt)
                if not is_table_like:
                    _append_block_xyxy(kept_content_bboxes, block)
            continue

        box = _get_block_bbox(block)
        is_curr_verse = _is_single_line_verse_block(block)

        if not box or not current_group or not is_curr_verse:
            flush_group()
            current_group.append(block)
            continue

        prev_block = current_group[-1]
        prev_box = _get_block_bbox(prev_block)
        is_prev_verse = _is_single_line_verse_block(prev_block)

        if not prev_box or not is_prev_verse:
            flush_group()
            current_group.append(block)
            continue

        prev_x0, prev_x1, prev_y0, prev_y1 = prev_box
        curr_x0, curr_x1, curr_y0, curr_y1 = box

        overlap_x0 = max(prev_x0, curr_x0)
        overlap_x1 = min(prev_x1, curr_x1)
        overlap_w = max(0.0, overlap_x1 - overlap_x0)
        min_w = min(prev_x1 - prev_x0, curr_x1 - curr_x0)
        has_h_overlap = min_w > 0 and (overlap_w / min_w) >= 0.5

        prev_line_h = prev_y1 - prev_y0
        curr_line_h = curr_y1 - curr_y0
        est_line_h = (prev_line_h + curr_line_h) / 2.0

        gap = curr_y0 - prev_y1

        col_left, col_right = col_margins_by_id.get(
            id(block), (min(prev_x0, curr_x0), max(prev_x1, curr_x1))
        )
        col_w = max(1.0, col_right - col_left)
        indent_thresh = max(0.038 * col_w, 0.55 * est_line_h)
        prev_right_indent = col_right - prev_x1
        curr_right_indent = col_right - curr_x1
        curr_left_gap = curr_x0 - col_left

        curr_txt = _html_to_text(block.html or "")
        prev_txt = _html_to_text(prev_block.html or "")
        curr_starts_dialogue = False
        if _surya_dialogue_lead_re.match(curr_txt):
            after_d = _surya_dialogue_lead_re.sub("", curr_txt).split()
            first_w = (
                normalize_uyghur_chars(after_d[0]).strip(".,،؛:!؟?«»\"'()")
                if after_d
                else ""
            )
            curr_starts_dialogue = first_w not in _surya_attr_words
        prev_ended_sentence = bool(_surya_sentence_end_re.search(prev_txt))

        is_centered_verse = (
            (curr_x1 - curr_x0) < 0.72 * col_w
            and curr_right_indent >= 0.10 * col_w
            and curr_left_gap >= 0.10 * col_w
            and abs(curr_right_indent - curr_left_gap)
            <= max(0.06 * col_w, 0.85 * est_line_h)
            and not curr_starts_dialogue
        )

        starts_new_rtl_para = False
        if indent_thresh <= curr_right_indent <= 0.45 * col_w:
            if prev_right_indent < indent_thresh:
                if not (is_centered_verse and not prev_ended_sentence):
                    starts_new_rtl_para = True
            elif curr_starts_dialogue or (
                prev_ended_sentence and not is_centered_verse
            ):
                starts_new_rtl_para = True

        # A vertical gap within [-0.5 * h, 0.45 * h] without an RTL paragraph indent
        # indicates lines in the same stanza or wrapped prose paragraph
        if (
            has_h_overlap
            and curr_y0 >= prev_y0
            and (-0.5 * est_line_h <= gap <= 0.45 * est_line_h)
            and not starts_new_rtl_para
        ):
            current_group.append(block)
        else:
            flush_group()
            current_group.append(block)

    flush_group()
    blocks.extend(footnotes)
    markdown = "\n\n".join(blocks)
    mean_confidence = sum(confidences) / len(confidences) if confidences else 0.0
    tid = threading.get_ident()
    _LAST_SYNC_META[tid] = (footer_page_num, header_page_num)
    ordered_regions = [*kept_content_bboxes, *kept_footnote_bboxes]
    _LAST_SYNC_REGIONS[tid] = ordered_regions
    if len(_LAST_IMAGE_REGIONS) > 128:
        _LAST_IMAGE_REGIONS.clear()
    _LAST_IMAGE_REGIONS[id(image)] = ordered_regions
    return markdown, mean_confidence


def _process_page_sync(
    image: Image.Image,
    recognition_predictor: Any,
) -> tuple[str, float]:
    result = recognize_page(recognition_predictor, image)
    return _process_page_from_result_sync(image, recognition_predictor, result)


def _run_process_page_from_result_sync(
    image: Image.Image,
    recognition_predictor: Any,
    result: Any,
) -> tuple[str, float, int | None, int | None]:
    tid = threading.get_ident()
    _LAST_SYNC_META.pop(tid, None)
    markdown, mean_confidence = _process_page_from_result_sync(
        image, recognition_predictor, result
    )
    footer_num, header_num = _LAST_SYNC_META.pop(tid, (None, None))
    return markdown, mean_confidence, footer_num, header_num


def _run_process_page_sync(
    image: Image.Image,
    recognition_predictor: Any,
) -> tuple[str, float, int | None, int | None]:
    tid = threading.get_ident()
    _LAST_SYNC_META.pop(tid, None)
    markdown, mean_confidence = _process_page_sync(image, recognition_predictor)
    footer_num, header_num = _LAST_SYNC_META.pop(tid, (None, None))
    return markdown, mean_confidence, footer_num, header_num


def _validate_and_build_page_result_sync(
    markdown: str,
    mean_confidence: float,
    footer_num: int | None,
    header_num: int | None,
    image: Image.Image,
    *,
    min_confidence: float,
    attempt: int,
) -> PageOcrResult:
    if not markdown.strip():
        if not _page_has_detected_text_lines(image):
            logger.info(
                "No text recognized and line detector found 0 text regions; treating page as blank/illustration"
            )
            return PageOcrResult(
                text="",
                detected_page_number=(
                    footer_num if footer_num is not None else header_num
                ),
                ended_with_hyphen=False,
            )
        raise LowConfidenceOcrError(
            f"No text recognized on a non-blank page (attempt {attempt + 1})"
        )

    if mean_confidence < min_confidence:
        raise LowConfidenceOcrError(
            f"Mean OCR confidence {mean_confidence:.2f} below "
            f"threshold {min_confidence} (attempt {attempt + 1})"
        )

    _, edge_page_num = strip_page_numbers_with_capture(markdown)
    cleaned = clean_uyghur_text(markdown)
    if is_degenerate_ocr_output(cleaned):
        raise LowConfidenceOcrError(
            f"OCR output looks like a runaway repetition/reasoning-leak "
            f"loop ({len(cleaned)} chars, attempt {attempt + 1})"
        )
    detected_page_number = (
        footer_num
        if footer_num is not None
        else (edge_page_num if edge_page_num is not None else header_num)
    )
    return PageOcrResult(
        text=cleaned,
        detected_page_number=detected_page_number,
        ended_with_hyphen=text_ends_with_hyphen(cleaned),
    )


@dataclass
class PreparedPageWaveItem:
    page_number: int
    is_blank: bool
    image: Image.Image | None
    adaptive_zoom: float
    render_error: Exception | None = None
    raw_image: Image.Image | None = None


def _is_real_surya_predictor(predictor: Any) -> bool:
    mod = getattr(type(predictor), "__module__", "") or ""
    return mod.startswith("surya")


def _should_run_putuk_fusion(
    recognition_predictor: Any,
    explicit: bool | None = None,
) -> bool:
    if explicit is not None:
        return bool(explicit)
    if "KITABIM_OCR_PUTUK_FUSION" in os.environ or "OCR_PUTUK_FUSION" in os.environ:
        return is_putuk_fusion_enabled()
    return is_putuk_fusion_enabled() and _is_real_surya_predictor(recognition_predictor)


def _get_putuk_fusion_aligner(valid_words: set[str] | None = None) -> Any | None:
    global _PUTUK_ALIGNER_CACHE

    words_src = valid_words
    if words_src is None:
        from engine.dictionary import get_valid_words

        words_src = get_valid_words()
    if not words_src:
        return None

    cache_key = (id(words_src), len(words_src))
    with _PUTUK_ALIGNER_LOCK:
        if (
            _PUTUK_ALIGNER_CACHE is not None
            and (_PUTUK_ALIGNER_CACHE[0], _PUTUK_ALIGNER_CACHE[1]) == cache_key
        ):
            return _PUTUK_ALIGNER_CACHE[2]

        from engine.dictionary import load_cached_protected_words
        from engine.putuk_onnx import OpticalWitnessAligner

        norm_words = {
            normalize_uyghur_chars(w.strip()) for w in words_src if w and w.strip()
        }
        protected_raw = load_cached_protected_words()
        norm_protected = {
            normalize_uyghur_chars(p.strip()) for p in protected_raw if p and p.strip()
        }
        aligner = OpticalWitnessAligner(
            norm_words,
            protected_words=norm_protected,
            allow_visual_swaps=False,
        )
        _PUTUK_ALIGNER_CACHE = (cache_key[0], cache_key[1], aligner)
        return aligner


def _fuse_page_putuk_tier1_sync(
    page_number: int,
    page_text: str,
    raw_image: Image.Image,
    region_bboxes: list[tuple[float, float, float, float]],
    aligner: Any,
    defer_unverified_oov_to_disputes: bool = False,
) -> tuple[str, list[Any], list[Any]]:
    """Run block-scoped Pütük ONNX line recognition + Tier-1 optical alignment on one page."""
    global _PUTUK_SURYA_LINE_ADAPTER

    if not page_text or not page_text.strip():
        return page_text, [], []

    from engine.putuk_onnx import (
        SuryaLineDetector,
        assign_lines_to_regions,
        get_putuk_recognizer,
        get_rfdetr_detector,
    )

    det_mode = get_putuk_line_detector_mode()
    if det_mode == "surya":
        if _PUTUK_SURYA_LINE_ADAPTER is None:
            _PUTUK_SURYA_LINE_ADAPTER = SuryaLineDetector(
                detector=_get_toc_line_detector()
            )
        raw_boxes = _PUTUK_SURYA_LINE_ADAPTER.detect(raw_image)
    else:
        raw_boxes = get_rfdetr_detector().detect(raw_image)

    if not raw_boxes:
        return page_text, [], []

    target_boxes: list[Any]
    if region_bboxes:
        scoped = assign_lines_to_regions(raw_boxes, region_bboxes)
        target_boxes = scoped if scoped else raw_boxes
    else:
        target_boxes = raw_boxes

    putuk_lines = get_putuk_recognizer().recognize_boxes(raw_image, target_boxes)
    if not putuk_lines:
        return page_text, [], []

    return aligner.align_and_heal_page_with_disputes(
        page_text,
        putuk_lines,
        page_number=page_number,
        next_slot_id=1,
        is_toc=is_toc_page(page_text),
        defer_unverified_oov_to_disputes=defer_unverified_oov_to_disputes,
        recover_paragraphs=is_putuk_paragraph_recovery_enabled(),
    )


async def _apply_putuk_fusion_batch_async(
    settled_pages: list[
        tuple[int, PageOcrResult, Image.Image, list[tuple[float, float, float, float]]]
    ],
    executor: ThreadPoolExecutor,
    *,
    valid_words: set[str] | None = None,
) -> None:
    """Apply block-scoped Tier-1 Pütük optical fusion + optional batched Tier-3 tie-break."""
    candidates = [
        (pno, res, raw_img, regs)
        for pno, res, raw_img, regs in settled_pages
        if res.text and res.text.strip()
    ]
    if not candidates:
        return

    loop = asyncio.get_running_loop()
    try:
        aligner = await loop.run_in_executor(
            executor, _get_putuk_fusion_aligner, valid_words
        )
    except Exception as exc:
        logger.warning("Skipping Pütük optical fusion (lexicon init failed): %s", exc)
        return
    if aligner is None:
        return

    from dataclasses import replace as dc_replace
    from engine.putuk_onnx import (
        GeminiSlotTieBreaker,
        resolve_gemini_api_key,
        verify_markdown_invariants_preserved,
    )

    use_tiebreak = is_putuk_llm_tiebreak_enabled(default=bool(resolve_gemini_api_key()))

    async def _run_t1(
        pno: int,
        res: PageOcrResult,
        raw_img: Image.Image,
        regs: list[tuple[float, float, float, float]],
    ) -> tuple[int, PageOcrResult, str, list[Any], list[Any]]:
        try:
            t1_text, t1_recs, p_disputes = await loop.run_in_executor(
                executor,
                _fuse_page_putuk_tier1_sync,
                pno,
                res.text,
                raw_img,
                regs,
                aligner,
                use_tiebreak,
            )
            return pno, res, t1_text, t1_recs, p_disputes
        except Exception as exc:
            logger.warning(
                "Pütük Tier-1 optical fusion skipped on page=%s: %s", pno, exc
            )
            return pno, res, res.text, [], []

    t1_outcomes = await asyncio.gather(*(_run_t1(*c) for c in candidates))

    # Re-index disputed slots across the wave for a single batched Gemini tie-break call
    wave_disputes: list[Any] = []
    reindexed_by_page: dict[int, list[Any]] = {}
    next_id = 1
    for pno, _res, _t1_txt, _t1_recs, p_disputes in t1_outcomes:
        if not p_disputes:
            continue
        page_reindexed = []
        for slot in p_disputes:
            re_slot = dc_replace(slot, slot_id=next_id)
            page_reindexed.append(re_slot)
            wave_disputes.append(re_slot)
            next_id += 1
        reindexed_by_page[pno] = page_reindexed

    llm_decisions: dict[int, str] = {}
    if wave_disputes and use_tiebreak:
        try:

            def _resolve_sync() -> dict[int, str]:
                tb = GeminiSlotTieBreaker(model_name=get_putuk_tiebreak_model())
                return tb.resolve_slots(wave_disputes)

            llm_decisions = await loop.run_in_executor(executor, _resolve_sync)
        except Exception as llm_exc:
            logger.warning(
                "Pütük Tier-3 Gemini tie-breaker skipped (%d slot(s), keeping Tier-1 text): %s",
                len(wave_disputes),
                llm_exc,
            )

    for pno, res, t1_text, t1_recs, _orig_disputes in t1_outcomes:
        p_reindexed = reindexed_by_page.get(pno, [])
        if p_reindexed and llm_decisions:
            final_text, t3_recs = aligner.apply_resolved_disputes(
                t1_text, p_reindexed, llm_decisions
            )
            total_heals = len(t1_recs) + len(t3_recs)
        else:
            final_text = t1_text
            total_heals = len(t1_recs)

        if final_text != res.text:
            if len(final_text.split("\n")) == len(
                t1_text.split("\n")
            ) and verify_markdown_invariants_preserved(res.text, final_text):
                orig_paras = len(
                    [b for b in re.split(r"\n\s*\n", res.text) if b.strip()]
                )
                new_paras = len(
                    [b for b in re.split(r"\n\s*\n", final_text) if b.strip()]
                )
                para_delta = max(0, new_paras - orig_paras)
                res.text = final_text
                res.ended_with_hyphen = text_ends_with_hyphen(final_text)
                logger.info(
                    "Pütük optical fusion healed %d word(s) and %d paragraph break(s) on page=%s",
                    total_heals,
                    para_delta,
                    pno,
                )


async def apply_putuk_fusion_wave_async(
    fusion_targets: list[
        tuple[int, PageOcrResult, Image.Image, list[tuple[float, float, float, float]]]
    ],
    *,
    valid_words: set[str] | None = None,
    max_workers: int = 4,
) -> None:
    """Run Pütük ONNX + batched Gemini tie-breaking on a wave using a dedicated thread pool."""
    if not fusion_targets:
        return
    fusion_exec = _get_putuk_fusion_executor(max_workers)
    await _apply_putuk_fusion_batch_async(
        fusion_targets, fusion_exec, valid_words=valid_words
    )


def _rasterize_wave_raw_sync(
    doc: fitz.Document,
    page_numbers: list[int],
    doc_lock: threading.Lock,
    base_zoom: float,
) -> list[tuple[int, bool, Image.Image | None, float, Exception | None]]:
    """Sequentially rasterize a wave of PDF pages under ``doc_lock`` without PNG compression.

    Isolates per-page MuPDF load/decode errors (e.g. ``cannot decode jbig2 globals``)
    so a single malformed PDF page stream never aborts the wave or the book.
    """
    raw_entries: list[
        tuple[int, bool, Image.Image | None, float, Exception | None]
    ] = []
    pdf_path = getattr(doc, "name", None)
    with doc_lock:
        for pno in page_numbers:
            adaptive_zoom = base_zoom
            try:
                page = doc.load_page(pno - 1)
                adaptive_zoom = get_adaptive_page_zoom(page, base_zoom)
                pix = page.get_pixmap(matrix=fitz.Matrix(adaptive_zoom, adaptive_zoom))
                if is_page_blank(pix):
                    raw_entries.append((pno, True, None, adaptive_zoom, None))
                else:
                    raw_entries.append(
                        (pno, False, _pixmap_to_pil_rgb(pix), adaptive_zoom, None)
                    )
            except Exception as exc:
                raw_entries.append((pno, False, None, adaptive_zoom, exc))

    out: list[tuple[int, bool, Image.Image | None, float, Exception | None]] = []
    for pno, blank, raw_img, azoom, fitz_exc in raw_entries:
        if fitz_exc is not None:
            fallback_img = _try_render_page_with_pdfium(pdf_path, pno - 1, azoom)
            if fallback_img is not None:
                out.append((pno, False, fallback_img, azoom, None))
            else:
                logger.warning(
                    "Failed to rasterize PDF page=%s during wave prep: %s",
                    pno,
                    fitz_exc,
                )
                out.append((pno, False, None, azoom, fitz_exc))
        else:
            out.append((pno, blank, raw_img, azoom, None))
    return out


async def prepare_page_wave_async(
    doc: fitz.Document,
    page_numbers: list[int],
    doc_lock: threading.Lock,
    *,
    max_parallel_pages: int = DEFAULT_MAX_PARALLEL_PAGES,
) -> list[PreparedPageWaveItem]:
    """Pre-render and filter a wave of pages on background CPU threads (double-buffer safe)."""
    if not page_numbers:
        return []
    workers = min(max(1, max_parallel_pages), MAX_SURYA_PARALLEL_PAGES)
    prep_exec = _get_preprocess_executor(workers)
    loop = asyncio.get_running_loop()
    base_zoom = OCR_PAGE_ZOOM_FACTOR

    raw_items = await loop.run_in_executor(
        prep_exec, _rasterize_wave_raw_sync, doc, page_numbers, doc_lock, base_zoom
    )

    async def _prep_one(
        pno: int,
        blank: bool,
        raw_img: Image.Image | None,
        azoom: float,
        render_err: Exception | None,
    ) -> PreparedPageWaveItem:
        if render_err is not None:
            return PreparedPageWaveItem(
                page_number=pno,
                is_blank=False,
                image=None,
                adaptive_zoom=azoom,
                render_error=render_err,
            )
        if blank or raw_img is None:
            return PreparedPageWaveItem(
                page_number=pno, is_blank=True, image=None, adaptive_zoom=azoom
            )
        try:
            proc_img = await loop.run_in_executor(
                prep_exec, _preprocess_rendered_image, raw_img
            )
        except Exception as prep_exc:
            logger.warning(
                "Failed to preprocess rendered PDF page=%s during wave prep: %s",
                pno,
                prep_exc,
            )
            return PreparedPageWaveItem(
                page_number=pno,
                is_blank=False,
                image=None,
                adaptive_zoom=azoom,
                render_error=prep_exc,
            )
        return PreparedPageWaveItem(
            page_number=pno,
            is_blank=False,
            image=proc_img,
            adaptive_zoom=azoom,
            raw_image=raw_img,
        )

    return list(await asyncio.gather(*(_prep_one(*item) for item in raw_items)))


async def _retry_single_page_from_doc_async(
    doc: fitz.Document,
    page_number: int,
    adaptive_zoom: float,
    recognition_predictor: Any,
    *,
    doc_lock: threading.Lock,
    start_attempt: int,
    total_attempts: int,
    effective_timeout: float | None,
    workers: int,
    min_confidence: float,
    prepared_image: Image.Image | None = None,
    prepared_raw_image: Image.Image | None = None,
) -> tuple[PageOcrResult, Image.Image | None, list[tuple[float, float, float, float]]]:
    """Retry a single failed page from a wave starting at ``start_attempt``."""
    loop = asyncio.get_running_loop()
    last_exc: Exception | None = None

    def _render_at_zoom(zoom_val: float) -> tuple[bool, Image.Image | None]:
        with doc_lock:
            try:
                page = doc.load_page(page_number - 1)
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom_val, zoom_val))
                if is_page_blank(pix):
                    return True, None
                return False, _pixmap_to_pil_rgb(pix)
            except Exception as fitz_exc:
                pdf_path = getattr(doc, "name", None)
                err = fitz_exc
        fallback_img = _try_render_page_with_pdfium(pdf_path, page_number - 1, zoom_val)
        if fallback_img is not None:
            return False, fallback_img
        raise err

    for attempt in range(start_attempt, total_attempts):
        executor = _get_executor(workers)
        zoom = adaptive_zoom + (attempt * 0.5)
        try:
            if attempt == 0 and prepared_image is not None:
                image = prepared_image
                raw_img_used = (
                    prepared_raw_image
                    if prepared_raw_image is not None
                    else prepared_image
                )
            else:
                blank, raw_img = await loop.run_in_executor(
                    executor, _render_at_zoom, zoom
                )
                if blank or raw_img is None:
                    return (
                        PageOcrResult(
                            text="", detected_page_number=None, ended_with_hyphen=False
                        ),
                        None,
                        [],
                    )
                raw_img_used = raw_img
                image = await loop.run_in_executor(
                    executor, _preprocess_rendered_image, raw_img
                )
            coro = loop.run_in_executor(
                executor, _run_process_page_sync, image, recognition_predictor
            )
            try:
                markdown, mean_confidence, footer_num, header_num = await (
                    asyncio.wait_for(coro, timeout=effective_timeout)
                    if effective_timeout
                    else coro
                )
            except (TimeoutError, asyncio.TimeoutError) as err:
                _LAST_IMAGE_REGIONS.pop(id(image), None)
                _reset_executor(workers)
                raise TimeoutError(
                    f"OCR timed out after {effective_timeout:.0f}s (attempt {attempt + 1})"
                ) from err

            regions = _LAST_IMAGE_REGIONS.pop(id(image), [])
            res = await loop.run_in_executor(
                executor,
                partial(
                    _validate_and_build_page_result_sync,
                    markdown,
                    mean_confidence,
                    footer_num,
                    header_num,
                    image,
                    min_confidence=min_confidence,
                    attempt=attempt,
                ),
            )
            return res, raw_img_used, regions
        except Exception as exc:
            last_exc = exc
            if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
                raise
            if attempt < total_attempts - 1:
                logger.warning(
                    "Wave retry failed on page=%s, retrying: attempt=%s/%s error=%s",
                    page_number,
                    attempt + 1,
                    total_attempts,
                    exc,
                )
                continue
            raise
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("OCR retry failed with no attempts")  # pragma: no cover


async def ocr_prepared_wave_with_meta(
    doc: fitz.Document,
    prepared_items: list[PreparedPageWaveItem],
    recognition_predictor: Any,
    *,
    doc_lock: threading.Lock,
    timeout: float | None = None,
    max_parallel_pages: int = DEFAULT_MAX_PARALLEL_PAGES,
    min_confidence: float = 0.3,
    max_retries: int | None = None,
    valid_words: set[str] | None = None,
    putuk_fusion: bool | None = None,
    defer_putuk_fusion_out: list[
        tuple[int, PageOcrResult, Image.Image, list[tuple[float, float, float, float]]]
    ]
    | None = None,
) -> dict[int, PageOcrResult | Exception]:
    """Run synchronized full-page VLM batch inference on a pre-rendered wave of pages."""
    results: dict[int, PageOcrResult | Exception] = {}
    if not prepared_items:
        return results

    workers = min(max(1, max_parallel_pages), MAX_SURYA_PARALLEL_PAGES)
    executor = _get_executor(workers)
    loop = asyncio.get_running_loop()
    effective_timeout = (
        timeout if timeout is not None else get_configured_page_timeout()
    )
    total_attempts = max(1, max_retries) if max_retries is not None else OCR_MAX_RETRIES

    active_items: list[PreparedPageWaveItem] = []
    for item in prepared_items:
        if item.render_error is not None:
            results[item.page_number] = item.render_error
        elif item.is_blank or item.image is None:
            results[item.page_number] = PageOcrResult(
                text="", detected_page_number=None, ended_with_hyphen=False
            )
        else:
            active_items.append(item)

    if not active_items:
        return results

    wave_images = [it.image for it in active_items if it.image is not None]
    batch_call = partial(recognition_predictor, wave_images, full_page=True)
    batch_coro = loop.run_in_executor(executor, batch_call)
    wave_timeout = (
        effective_timeout * max(1, len(wave_images)) if effective_timeout else None
    )

    raw_batch_results: list[Any] | None = None
    batch_exc: Exception | None = None
    try:
        raw_batch_results = await (
            asyncio.wait_for(batch_coro, timeout=wave_timeout)
            if wave_timeout
            else batch_coro
        )
    except Exception as exc:
        batch_exc = exc
        if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
            executor = _reset_executor(workers)
        logger.warning(
            "Batch full-page VLM call failed on wave of %d page(s), falling back per-page: %s",
            len(active_items),
            exc,
        )

    retry_sem = asyncio.Semaphore(workers)

    async def _postprocess_or_retry(
        idx: int, item: PreparedPageWaveItem
    ) -> tuple[
        int,
        PageOcrResult | Exception,
        Image.Image | None,
        list[tuple[float, float, float, float]],
    ]:
        assert item.image is not None
        first_exc: Exception | None = batch_exc
        if raw_batch_results is not None and idx < len(raw_batch_results):
            try:
                post_fn = partial(
                    _run_process_page_from_result_sync,
                    item.image,
                    recognition_predictor,
                    raw_batch_results[idx],
                )
                (
                    markdown,
                    mean_conf,
                    footer_num,
                    header_num,
                ) = await loop.run_in_executor(executor, post_fn)
                regions = _LAST_IMAGE_REGIONS.pop(id(item.image), [])
                res = await loop.run_in_executor(
                    executor,
                    partial(
                        _validate_and_build_page_result_sync,
                        markdown,
                        mean_conf,
                        footer_num,
                        header_num,
                        item.image,
                        min_confidence=min_confidence,
                        attempt=0,
                    ),
                )
                return (
                    item.page_number,
                    res,
                    item.raw_image if item.raw_image is not None else item.image,
                    regions,
                )
            except Exception as exc:
                _LAST_IMAGE_REGIONS.pop(id(item.image), None)
                first_exc = exc
                if total_attempts > 1:
                    logger.warning(
                        "Wave attempt 1 failed on page=%s, retrying at adjusted zoom: %s",
                        item.page_number,
                        exc,
                    )

        start_att = 0 if raw_batch_results is None else 1
        if start_att < total_attempts and (
            raw_batch_results is None
            or not isinstance(first_exc, (TimeoutError, asyncio.TimeoutError))
        ):
            try:
                async with retry_sem:
                    (
                        retried,
                        retried_raw,
                        retried_regs,
                    ) = await _retry_single_page_from_doc_async(
                        doc,
                        item.page_number,
                        item.adaptive_zoom,
                        recognition_predictor,
                        doc_lock=doc_lock,
                        start_attempt=start_att,
                        total_attempts=total_attempts,
                        effective_timeout=effective_timeout,
                        workers=workers,
                        min_confidence=min_confidence,
                        prepared_image=item.image,
                        prepared_raw_image=item.raw_image,
                    )
                return item.page_number, retried, retried_raw, retried_regs
            except Exception as retry_exc:
                return item.page_number, retry_exc, None, []

        return (
            item.page_number,
            first_exc if first_exc is not None else RuntimeError("Wave OCR failed"),
            None,
            [],
        )

    settled = await asyncio.gather(
        *(_postprocess_or_retry(i, it) for i, it in enumerate(active_items))
    )
    fusion_targets: list[
        tuple[int, PageOcrResult, Image.Image, list[tuple[float, float, float, float]]]
    ] = []
    for pno, outcome, raw_img_used, regs in settled:
        results[pno] = outcome
        if isinstance(outcome, PageOcrResult) and raw_img_used is not None:
            fusion_targets.append((pno, outcome, raw_img_used, regs))

    if fusion_targets and _should_run_putuk_fusion(recognition_predictor, putuk_fusion):
        if defer_putuk_fusion_out is not None:
            defer_putuk_fusion_out.extend(fusion_targets)
        else:
            await apply_putuk_fusion_wave_async(fusion_targets, valid_words=valid_words)
    return results


async def ocr_page_with_meta(
    page: fitz.Page,
    recognition_predictor: Any,
    timeout: float | None = None,
    *,
    max_parallel_pages: int = DEFAULT_MAX_PARALLEL_PAGES,
    min_confidence: float = 0.3,
    max_retries: int | None = None,
    valid_words: set[str] | None = None,
    putuk_fusion: bool | None = None,
) -> PageOcrResult:
    workers = min(max(1, max_parallel_pages), MAX_SURYA_PARALLEL_PAGES)
    executor = _get_executor(workers)
    loop = asyncio.get_running_loop()

    effective_timeout = (
        timeout if timeout is not None else get_configured_page_timeout()
    )
    total_attempts = max(1, max_retries) if max_retries is not None else OCR_MAX_RETRIES
    base_zoom = OCR_PAGE_ZOOM_FACTOR
    adaptive_zoom = get_adaptive_page_zoom(page, base_zoom)

    last_exc: Exception | None = None
    for attempt in range(total_attempts):
        zoom = adaptive_zoom + (attempt * 0.5)
        try:
            try:
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom))
                if is_page_blank(pix):
                    return PageOcrResult(
                        text="", detected_page_number=None, ended_with_hyphen=False
                    )
                raw_image = _pixmap_to_pil_rgb(pix)
            except Exception as fitz_exc:
                parent_doc = getattr(page, "parent", None)
                pdf_path = getattr(parent_doc, "name", None) if parent_doc else None
                page_idx = getattr(page, "number", -1)
                fallback_img = (
                    await loop.run_in_executor(
                        executor,
                        _try_render_page_with_pdfium,
                        pdf_path,
                        int(page_idx),
                        zoom,
                    )
                    if isinstance(page_idx, int) and page_idx >= 0
                    else None
                )
                if fallback_img is None:
                    raise fitz_exc
                raw_image = fallback_img

            image = await loop.run_in_executor(
                executor, _preprocess_rendered_image, raw_image
            )

            process_fn = partial(_run_process_page_sync, image, recognition_predictor)
            coro = loop.run_in_executor(executor, process_fn)
            try:
                markdown, mean_confidence, footer_num, header_num = await (
                    asyncio.wait_for(coro, timeout=effective_timeout)
                    if effective_timeout
                    else coro
                )
            except (TimeoutError, asyncio.TimeoutError) as err:
                _LAST_IMAGE_REGIONS.pop(id(image), None)
                logger.warning(
                    "OCR attempt timed out after %ss (attempt %s/%s)",
                    effective_timeout,
                    attempt + 1,
                    total_attempts,
                )
                raise TimeoutError(
                    f"OCR timed out after {effective_timeout:.0f}s (attempt {attempt + 1})"
                ) from err

            regions = _LAST_IMAGE_REGIONS.pop(id(image), [])
            res = await loop.run_in_executor(
                executor,
                partial(
                    _validate_and_build_page_result_sync,
                    markdown,
                    mean_confidence,
                    footer_num,
                    header_num,
                    image,
                    min_confidence=min_confidence,
                    attempt=attempt,
                ),
            )
            if _should_run_putuk_fusion(recognition_predictor, putuk_fusion):
                pno = (
                    (int(getattr(page, "number", 0)) + 1)
                    if hasattr(page, "number")
                    else 1
                )
                await _apply_putuk_fusion_batch_async(
                    [(pno, res, raw_image, regions)],
                    executor,
                    valid_words=valid_words,
                )
            return res

        except Exception as exc:
            last_exc = exc
            if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
                raise
            if attempt < total_attempts - 1:
                logger.warning(
                    "OCR attempt failed, retrying with adjusted render: attempt=%s/%s error=%s",
                    attempt + 1,
                    total_attempts,
                    exc,
                )
                continue
            raise
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("OCR failed with no attempts")  # pragma: no cover


async def ocr_page(
    page: fitz.Page,
    recognition_predictor: Any,
    timeout: float | None = None,
    *,
    max_parallel_pages: int = DEFAULT_MAX_PARALLEL_PAGES,
    min_confidence: float = 0.3,
    max_retries: int | None = None,
    valid_words: set[str] | None = None,
) -> str:
    res = await ocr_page_with_meta(
        page,
        recognition_predictor,
        timeout=timeout,
        max_parallel_pages=max_parallel_pages,
        min_confidence=min_confidence,
        max_retries=max_retries,
        valid_words=valid_words,
    )
    _LAST_PAGE_OCR_META[id(page)] = res
    return res.text
