from __future__ import annotations

import os
from typing import Literal

DEFAULT_OCR_ENGINE = "surya"
SUPPORTED_OCR_ENGINES = ("surya",)
OcrEngineName = Literal["surya"]
DEFAULT_OCR_CONCURRENCY = 4
MAX_SURYA_CONCURRENCY = 8
DEFAULT_OCR_PAGE_TIMEOUT: float = 120.0
DEFAULT_OCR_MAX_RETRIES: int = 2
DEFAULT_SURYA_MAX_TOKENS_FULL_PAGE: int = 4096
DEFAULT_OCR_PAGE_ZOOM_FACTOR: float = 3.0
DEFAULT_OCR_BLEED_THROUGH_SUPPRESSION: bool = True
DEFAULT_OCR_DOT_ENHANCEMENT: bool = True
DEFAULT_OCR_WAVE_BATCHING: bool = True
DEFAULT_PUTUK_FUSION_ENABLED: bool = True
DEFAULT_PUTUK_PARAGRAPH_RECOVERY: bool = True
DEFAULT_PUTUK_LINE_DETECTOR: str = "rfdetr"
DEFAULT_PUTUK_TIEBREAK_MODEL: str = "gemini-3.5-flash-lite"
DEFAULT_SURYA_INFERENCE_LOGPROBS: str = "false"
DEFAULT_SURYA_INFERENCE_PARALLEL: str = "8"
DEFAULT_SURYA_INFERENCE_CTX_PER_SLOT: str = "6144"
DEFAULT_LLAMA_CPP_EXTRA_ARGS: str = (
    "-fa on -b 4096 -ub 2048 --cache-ram 0 --no-cache-prompt -lv 1"
)


def get_configured_engine(default: str = DEFAULT_OCR_ENGINE) -> str:
    """Read configured OCR engine name from environment variables.

    Checks KITABIM_OCR_ENGINE first, then OCR_ENGINE.
    Returns normalized lowercase engine name ('surya').
    """
    engine = (
        (
            os.environ.get("KITABIM_OCR_ENGINE")
            or os.environ.get("OCR_ENGINE")
            or default
        )
        .strip()
        .lower()
    )

    if engine not in SUPPORTED_OCR_ENGINES:
        raise ValueError(
            f"Unsupported OCR engine '{engine}'. Supported engines: {', '.join(SUPPORTED_OCR_ENGINES)}"
        )
    return engine


def get_configured_concurrency(
    default: int = DEFAULT_OCR_CONCURRENCY,
    max_limit: int | None = None,
) -> int:
    """Read configured OCR concurrency from environment variables.

    Checks KITABIM_OCR_CONCURRENCY first, then OCR_CONCURRENCY.
    Returns an integer >= 1 (1 indicates concurrent processing is disabled).
    If max_limit is provided, clamps the return value to at most max_limit.
    """
    raw = os.environ.get("KITABIM_OCR_CONCURRENCY") or os.environ.get("OCR_CONCURRENCY")
    if raw is None or not str(raw).strip():
        val = default
    else:
        try:
            val = int(str(raw).strip())
        except ValueError:
            val = default
    val = max(1, val)
    if max_limit is not None:
        val = min(val, max(1, max_limit))
    return val


def resolve_concurrency(engine: str | None, requested: int | None = None) -> int:
    """Resolve the OCR concurrency to use for a given engine.

    An unset engine resolves to the configured default engine, matching
    get_recognition_predictor's own `engine or get_configured_engine()`
    resolution, so callers that don't know the active engine yet (e.g. the
    standalone preview server) clamp consistently with the rest of the app.

    If requested is None, reads the configured value from the environment.
    Clamps to MAX_SURYA_CONCURRENCY for the 'surya' engine; floors at 1
    otherwise.
    """
    resolved_engine = (engine or get_configured_engine()).strip().lower()
    max_limit = MAX_SURYA_CONCURRENCY if resolved_engine == "surya" else None
    if requested is None:
        return get_configured_concurrency(max_limit=max_limit)
    val = max(1, requested)
    if max_limit is not None:
        val = min(val, max_limit)
    return val


def get_configured_page_timeout(
    default: float | None = DEFAULT_OCR_PAGE_TIMEOUT,
) -> float | None:
    """Read configured per-page OCR timeout in seconds from environment variables.

    Checks KITABIM_OCR_PAGE_TIMEOUT first, then OCR_PAGE_TIMEOUT.
    Returns a positive float in seconds, or None if disabled (e.g. '0', 'none', 'false').
    """
    raw = os.environ.get("KITABIM_OCR_PAGE_TIMEOUT") or os.environ.get(
        "OCR_PAGE_TIMEOUT"
    )
    if raw is None or not str(raw).strip():
        return default
    raw_str = str(raw).strip().lower()
    if raw_str in ("none", "null", "false", "0", "0.0", "-1"):
        return None
    try:
        val = float(raw_str)
        return val if val > 0 else None
    except ValueError:
        return default


def get_configured_max_retries(
    default: int = DEFAULT_OCR_MAX_RETRIES,
) -> int:
    """Read configured max OCR retry attempts per page from environment variables.

    Checks KITABIM_OCR_MAX_RETRIES first, then OCR_MAX_RETRIES.
    Returns an integer >= 1 (1 means single attempt with no retries).
    """
    raw = os.environ.get("KITABIM_OCR_MAX_RETRIES") or os.environ.get("OCR_MAX_RETRIES")
    if raw is None or not str(raw).strip():
        return default
    try:
        val = int(str(raw).strip())
        return max(1, val)
    except ValueError:
        return default


def apply_surya_token_limits(
    default_max_tokens: int = DEFAULT_SURYA_MAX_TOKENS_FULL_PAGE,
) -> None:
    """Ensure SURYA_MAX_TOKENS_FULL_PAGE is capped to a sane limit if not explicitly set."""
    if "SURYA_MAX_TOKENS_FULL_PAGE" not in os.environ:
        custom_limit = os.environ.get("KITABIM_OCR_MAX_TOKENS")
        if custom_limit and custom_limit.strip():
            os.environ["SURYA_MAX_TOKENS_FULL_PAGE"] = custom_limit.strip()
        else:
            os.environ["SURYA_MAX_TOKENS_FULL_PAGE"] = str(default_max_tokens)


def is_bleed_through_suppression_enabled(
    default: bool = DEFAULT_OCR_BLEED_THROUGH_SUPPRESSION,
) -> bool:
    """Read whether bleed-through suppression preprocessing is enabled from environment."""
    raw = os.environ.get("KITABIM_OCR_BLEED_THROUGH_SUPPRESSION") or os.environ.get(
        "OCR_BLEED_THROUGH_SUPPRESSION"
    )
    if raw is None or not str(raw).strip():
        return default
    val = str(raw).strip().lower()
    return val not in ("false", "0", "no", "off", "disable", "disabled")


def get_configured_zoom_factor(
    default: float = DEFAULT_OCR_PAGE_ZOOM_FACTOR,
) -> float:
    """Read configured base PDF rendering zoom factor from environment variables.

    Checks KITABIM_OCR_ZOOM_FACTOR first, then OCR_PAGE_ZOOM_FACTOR.
    Clamped to range [1.5, 5.0].
    """
    raw = os.environ.get("KITABIM_OCR_ZOOM_FACTOR") or os.environ.get(
        "OCR_PAGE_ZOOM_FACTOR"
    )
    if raw is None or not str(raw).strip():
        return default
    try:
        val = float(str(raw).strip())
        return max(1.5, min(5.0, val))
    except ValueError:
        return default


def is_dot_enhancement_enabled(
    default: bool = DEFAULT_OCR_DOT_ENHANCEMENT,
) -> bool:
    """Read whether unsharp dot/contrast enhancement is enabled from environment."""
    raw = os.environ.get("KITABIM_OCR_DOT_ENHANCEMENT") or os.environ.get(
        "OCR_DOT_ENHANCEMENT"
    )
    if raw is None or not str(raw).strip():
        return default
    val = str(raw).strip().lower()
    return val not in ("false", "0", "no", "off", "disable", "disabled")


def is_wave_batching_enabled(
    default: bool = DEFAULT_OCR_WAVE_BATCHING,
) -> bool:
    """Read whether synchronized wave batching + CPU double-buffering is enabled."""
    raw = os.environ.get("KITABIM_OCR_WAVE_BATCHING") or os.environ.get(
        "OCR_WAVE_BATCHING"
    )
    if raw is None or not str(raw).strip():
        return default
    val = str(raw).strip().lower()
    return val not in ("false", "0", "no", "off", "disable", "disabled")


def apply_surya_inference_defaults() -> None:
    """Apply lossless Surya 2.5 / llama-server runtime throughput defaults if unset."""
    os.environ.setdefault("SURYA_INFERENCE_LOGPROBS", DEFAULT_SURYA_INFERENCE_LOGPROBS)
    os.environ.setdefault("SURYA_INFERENCE_PARALLEL", DEFAULT_SURYA_INFERENCE_PARALLEL)
    os.environ.setdefault(
        "SURYA_INFERENCE_CTX_PER_SLOT", DEFAULT_SURYA_INFERENCE_CTX_PER_SLOT
    )
    os.environ.setdefault("LLAMA_CPP_EXTRA_ARGS", DEFAULT_LLAMA_CPP_EXTRA_ARGS)


def is_putuk_fusion_enabled(
    default: bool = DEFAULT_PUTUK_FUSION_ENABLED,
) -> bool:
    """Read whether block-scoped Pütük ONNX optical word fusion is enabled."""
    raw = os.environ.get("KITABIM_OCR_PUTUK_FUSION") or os.environ.get(
        "OCR_PUTUK_FUSION"
    )
    if raw is None or not str(raw).strip():
        return default
    val = str(raw).strip().lower()
    return val not in ("false", "0", "no", "off", "disable", "disabled")


def is_putuk_paragraph_recovery_enabled(
    default: bool = DEFAULT_PUTUK_PARAGRAPH_RECOVERY,
) -> bool:
    """Read whether optical RTL paragraph boundary recovery is enabled during Pütük fusion."""
    raw = os.environ.get("KITABIM_OCR_PUTUK_PARAGRAPH_RECOVERY") or os.environ.get(
        "OCR_PUTUK_PARAGRAPH_RECOVERY"
    )
    if raw is None or not str(raw).strip():
        return default
    val = str(raw).strip().lower()
    return val not in ("false", "0", "no", "off", "disable", "disabled")


def get_putuk_line_detector_mode(
    default: str = DEFAULT_PUTUK_LINE_DETECTOR,
) -> str:
    """Read configured line detector for Pütük optical fusion ('rfdetr' or 'surya')."""
    raw = os.environ.get("KITABIM_OCR_PUTUK_LINE_DETECTOR") or os.environ.get(
        "OCR_PUTUK_LINE_DETECTOR"
    )
    if raw is None or not str(raw).strip():
        return default
    val = str(raw).strip().lower()
    return val if val in ("rfdetr", "surya") else default


def is_putuk_llm_tiebreak_enabled(
    default: bool | None = None,
) -> bool:
    """Read whether Tier-3 constrained Gemini tie-breaking is enabled for disputed real words."""
    raw = os.environ.get("KITABIM_OCR_PUTUK_LLM_TIEBREAK") or os.environ.get(
        "OCR_PUTUK_LLM_TIEBREAK"
    )
    if raw is not None and str(raw).strip():
        val = str(raw).strip().lower()
        return val not in ("false", "0", "no", "off", "disable", "disabled")
    if default is not None:
        return default
    return bool(os.environ.get("GEMINI_API_KEY", "").strip())


def get_putuk_tiebreak_model(
    default: str = DEFAULT_PUTUK_TIEBREAK_MODEL,
) -> str:
    """Read configured Gemini model name for Tier-3 Pütük real-word tie-breaking."""
    raw = os.environ.get("KITABIM_OCR_PUTUK_TIEBREAK_MODEL") or os.environ.get(
        "OCR_PUTUK_TIEBREAK_MODEL"
    )
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip()
