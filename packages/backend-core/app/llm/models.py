from __future__ import annotations

import asyncio
import base64
import logging
import re
from typing import Any, AsyncIterator, List, Optional

from google import genai
from google.genai import types

from app.core.config import settings
from app.utils.circuit_breaker import (
    CircuitBreaker,
    CircuitBreakerConfig,
    CircuitBreakerOpen,
)
from app.utils.observability import log_json
from app.utils.rate_limiter import RedisRateLimiter

_logger = logging.getLogger("app.llm")

# Dedicated rate limiters for different purposes to prevent OCR from starving Chat/Text requests
_TEXT_LIMITER = RedisRateLimiter(
    "gemini_text", limit=settings.gemini_text_rpm, window=60
)
_OCR_LIMITER = RedisRateLimiter("gemini_ocr", limit=settings.gemini_ocr_rpm, window=60)
_EMBED_LIMITER = RedisRateLimiter(
    "gemini_embed", limit=settings.gemini_embed_rpm, window=60
)
_TTS_LIMITER = RedisRateLimiter("gemini_tts", limit=settings.gemini_tts_rpm, window=60)

_TEXT_BREAKER = CircuitBreaker(
    "llm_generate",
    CircuitBreakerConfig(
        failure_threshold=settings.llm_cb_failure_threshold,
        recovery_timeout=float(settings.llm_cb_recovery_seconds),
        half_open_max_calls=settings.llm_cb_half_open_max_calls,
        cooling_period=float(settings.llm_cb_cooling_period),
    ),
)
_DECISION_BREAKER = CircuitBreaker(
    "llm_decision",
    CircuitBreakerConfig(
        failure_threshold=settings.llm_cb_failure_threshold,
        recovery_timeout=float(settings.llm_cb_recovery_seconds),
        half_open_max_calls=settings.llm_cb_half_open_max_calls,
        cooling_period=float(settings.llm_cb_cooling_period),
    ),
)


class _DecisionClientError(RuntimeError):
    """Non-retryable client/schema error from the Gemini Decisions API (4xx/malformed payload)."""


_OCR_BREAKER = CircuitBreaker(
    "llm_ocr",
    CircuitBreakerConfig(
        failure_threshold=settings.llm_cb_failure_threshold,
        recovery_timeout=float(settings.llm_cb_recovery_seconds),
        half_open_max_calls=settings.llm_cb_half_open_max_calls,
        cooling_period=float(settings.llm_cb_cooling_period),
    ),
)


_EMBED_BREAKER = CircuitBreaker(
    "llm_embed",
    CircuitBreakerConfig(
        failure_threshold=settings.llm_cb_failure_threshold,
        recovery_timeout=float(settings.llm_cb_recovery_seconds),
        half_open_max_calls=settings.llm_cb_half_open_max_calls,
        cooling_period=float(settings.llm_cb_cooling_period),
    ),
)


_TTS_BREAKER = CircuitBreaker(
    "llm_tts",
    CircuitBreakerConfig(
        failure_threshold=settings.llm_cb_failure_threshold,
        recovery_timeout=float(settings.llm_cb_recovery_seconds),
        half_open_max_calls=settings.llm_cb_half_open_max_calls,
        cooling_period=float(settings.llm_cb_cooling_period),
    ),
)


async def is_llm_available() -> bool:
    """Check if the LLM circuit breakers are fully available (closed)."""
    text_st = (await _TEXT_BREAKER._get_state()).get("state")
    ocr_st = (await _OCR_BREAKER._get_state()).get("state")
    embed_st = (await _EMBED_BREAKER._get_state()).get("state")
    tts_st = (await _TTS_BREAKER._get_state()).get("state")
    return (
        text_st == "closed"
        and ocr_st == "closed"
        and embed_st == "closed"
        and tts_st == "closed"
    )


def update_breaker_config(
    failure_threshold: int | None = None, recovery_timeout: float | None = None
) -> None:
    """Update defaults for all circuit breakers."""
    for breaker in [_TEXT_BREAKER, _OCR_BREAKER, _EMBED_BREAKER, _TTS_BREAKER]:
        if failure_threshold is not None:
            breaker.config.failure_threshold = failure_threshold
        if recovery_timeout is not None:
            breaker.config.recovery_timeout = recovery_timeout


async def reset_circuit_breakers(name: Optional[str] = None) -> dict:
    """Manually reset (close) circuit breakers. Admin control."""
    breakers = [_TEXT_BREAKER, _OCR_BREAKER, _EMBED_BREAKER, _TTS_BREAKER]
    if name:
        breakers = [b for b in breakers if b.name == name]

    for breaker in breakers:
        await breaker.reset()

    return await get_circuit_breaker_status()


async def force_open_circuit_breakers(name: Optional[str] = None) -> dict:
    """Manually open circuit breakers. Admin control."""
    breakers = [_TEXT_BREAKER, _OCR_BREAKER, _EMBED_BREAKER, _TTS_BREAKER]
    if name:
        breakers = [b for b in breakers if b.name == name]

    for breaker in breakers:
        await breaker.force_open()

    return await get_circuit_breaker_status()


async def get_circuit_breaker_status() -> dict:
    """Get current status of circuit breakers."""
    text_info = await _TEXT_BREAKER.get_info()
    ocr_info = await _OCR_BREAKER.get_info()
    embed_info = await _EMBED_BREAKER.get_info()
    tts_info = await _TTS_BREAKER.get_info()

    # Determine overall state
    states = [
        text_info["state"],
        ocr_info["state"],
        embed_info["state"],
        tts_info["state"],
    ]
    if "open" in states:
        overall_state = "open"
    elif "half_open" in states:
        overall_state = "half_open"
    else:
        overall_state = "closed"

    return {
        "text_breaker": text_info,
        "ocr_breaker": ocr_info,
        "embed_breaker": embed_info,
        "tts_breaker": tts_info,
        "overall_available": overall_state == "closed",
        "overall_state": overall_state,
    }


_text_client: genai.Client | None = None
_ocr_client: genai.Client | None = None
_tts_client: genai.Client | None = None


def _get_text_client() -> genai.Client:
    global _text_client
    if _text_client is None:
        _text_client = genai.Client(
            api_key=settings.gemini_api_key,
            http_options=types.HttpOptions(timeout=int(_INVOKE_TIMEOUT * 1000)),
        )
    return _text_client


def _get_ocr_client() -> genai.Client:
    global _ocr_client
    if _ocr_client is None:
        _ocr_client = genai.Client(
            api_key=settings.gemini_api_key,
            http_options=types.HttpOptions(timeout=int(_OCR_INVOKE_TIMEOUT * 1000)),
        )
    return _ocr_client


def _get_tts_client() -> genai.Client:
    global _tts_client
    if _tts_client is None:
        _tts_client = genai.Client(
            api_key=settings.gemini_api_key,
            http_options={"api_version": "v1beta"},
        )
    return _tts_client


def _record_usage(
    model: str,
    usage_metadata: Any,
    *,
    stage: str,
    estimated: bool = False,
    usage_out: dict | None = None,
) -> None:
    """Attribute token usage to the active turn's CostTracker (if any) and/or
    a caller-supplied usage_out dict — the latter is how code running outside
    a live chat turn's QueryContext (e.g. the worker's async judge scoring)
    still gets the usage back."""
    if usage_metadata is None:
        return
    from app.llm.cost_tracker import extract_genai_usage

    input_tokens, output_tokens, cached_tokens, thinking_tokens = extract_genai_usage(
        usage_metadata
    )
    if input_tokens <= 0 and output_tokens <= 0 and thinking_tokens <= 0:
        return

    from app.services.rag.context import get_current_query_context

    ctx = get_current_query_context()
    if ctx is not None:
        ctx.cost_tracker.add(
            stage=stage,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated=estimated,
            cached_input_tokens=cached_tokens,
            thinking_tokens=thinking_tokens,
        )
    if usage_out is not None:
        usage_out["input_tokens"] = usage_out.get("input_tokens", 0) + input_tokens
        usage_out["output_tokens"] = usage_out.get("output_tokens", 0) + output_tokens
        usage_out["cached_input_tokens"] = (
            usage_out.get("cached_input_tokens", 0) + cached_tokens
        )
        usage_out["thinking_tokens"] = (
            usage_out.get("thinking_tokens", 0) + thinking_tokens
        )


def _normalize_prompt_value(value: Any) -> str:
    if hasattr(value, "to_string"):
        try:
            return value.to_string()
        except Exception:
            pass
    return str(value)


_STREAM_FIRST_CHUNK_TIMEOUT = (
    60.0  # seconds to wait for the first chunk before treating as failure
)
_INVOKE_TIMEOUT = 60.0  # seconds to wait for a non-streaming ainvoke to complete
_OCR_INVOKE_TIMEOUT = (
    300.0  # seconds for OCR vision calls (image + prompt, much slower)
)


class DegenerateOcrOutputError(Exception):
    """Raised when an OCR call returns output that looks like a runaway
    repetition/reasoning-leak loop rather than a real page. Treated as
    retryable, same as a transient API error.
    """


def is_transient_error(exc: Exception) -> bool:
    """Check if the exception represents a transient API error (429, 503, 504, overloaded)."""
    err_msg = str(exc)
    return any(
        x in err_msg or x in err_msg.lower()
        for x in [
            "429",
            "503",
            "504",
            "overloaded",
            "resource_exhausted",
            "deadline_exceeded",
            "deadline expired",
            "gateway timeout",
        ]
    )


async def _call_with_breaker(
    breaker: CircuitBreaker,
    fn,
    *args,
    timeout: float | None = None,
    ignore_on_failure=None,
    **kwargs,
):
    # Apply rate limiting based on the breaker before attempting the call
    if breaker.name == "llm_ocr":
        await _OCR_LIMITER.wait()
    elif breaker.name == "llm_embed":
        await _EMBED_LIMITER.wait()
    elif breaker.name == "llm_tts":
        await _TTS_LIMITER.wait()
    else:
        await _TEXT_LIMITER.wait()
    effective_timeout = timeout or _INVOKE_TIMEOUT

    async def _fn_with_timeout():
        try:
            return await asyncio.wait_for(
                fn(*args, **kwargs), timeout=effective_timeout
            )
        except asyncio.TimeoutError:
            log_json(
                _logger,
                logging.WARNING,
                "LLM invoke timed out",
                timeout=effective_timeout,
                breaker=breaker.name,
            )
            raise TimeoutError(f"LLM did not respond within {effective_timeout}s")

    try:
        return await breaker.call(
            _fn_with_timeout,
            ignore_on_failure=ignore_on_failure or is_transient_error,
        )
    except CircuitBreakerOpen as exc:
        log_json(_logger, logging.ERROR, "LLM circuit open", error=str(exc))
        raise
    except Exception as exc:
        log_level = logging.WARNING if is_transient_error(exc) else logging.ERROR
        log_json(
            _logger,
            log_level,
            "LLM call failed",
            error=str(exc),
            breaker=breaker.name,
        )
        raise


async def _stream_with_breaker(breaker: CircuitBreaker, fn, *args, **kwargs):
    allowed, state = await breaker._allow_call()
    if not allowed:
        if state == "half_open":
            raise CircuitBreakerOpen(
                f"Circuit breaker '{breaker.name}' is half-open (recovering but at capacity)"
            )
        raise CircuitBreakerOpen(f"Circuit breaker '{breaker.name}' is open")

    try:
        if asyncio.iscoroutinefunction(fn):
            it = await fn(*args, **kwargs)
        else:
            it = fn(*args, **kwargs)
            if asyncio.iscoroutine(it):
                it = await it
        aiter = it.__aiter__()
        first = True
        while True:
            try:
                if first:
                    # Timeout only on the first chunk — if the model connects but never responds
                    chunk = await asyncio.wait_for(
                        aiter.__anext__(), timeout=_STREAM_FIRST_CHUNK_TIMEOUT
                    )
                    await breaker._on_success()
                    first = False
                else:
                    chunk = await aiter.__anext__()
            except asyncio.TimeoutError:
                await breaker._on_failure()
                log_json(
                    _logger,
                    logging.ERROR,
                    "LLM stream timed out waiting for first chunk",
                    timeout=_STREAM_FIRST_CHUNK_TIMEOUT,
                    breaker=breaker.name,
                )
                raise TimeoutError(
                    f"LLM did not respond within {_STREAM_FIRST_CHUNK_TIMEOUT}s"
                )
            except StopAsyncIteration:
                break
            yield chunk
    except (TimeoutError, asyncio.TimeoutError):
        raise
    except Exception as exc:
        if not is_transient_error(exc):
            await breaker._on_failure()
        log_level = logging.WARNING if is_transient_error(exc) else logging.ERROR
        log_json(
            _logger,
            log_level,
            "LLM stream failed",
            error=str(exc),
            breaker=breaker.name,
        )
        raise


async def generate_text(prompt: str, model_name: str) -> str:
    client = _get_text_client()
    model = (
        model_name.replace("models/", "", 1)
        if model_name.startswith("models/")
        else model_name
    )

    async def _call():
        response = await client.aio.models.generate_content(
            model=model,
            contents=prompt,
        )
        return response.text or ""

    text = await _call_with_breaker(_TEXT_BREAKER, _call)
    log_json(
        _logger,
        logging.INFO,
        "LLM response received",
        text_length=len(text) if text else 0,
    )
    return text


_BREAKER_TIMEOUT_CONFIGS = {
    "llm_ocr": ("ocr_gemini_timeout", 300.0),
    "llm_generate": ("rag_gemini_chat_timeout", 60.0),
    "llm_embed": ("embed_gemini_timeout", 45.0),
    "llm_tts": ("tts_gemini_timeout", 90.0),
}


async def get_system_config_timeout(key: str, default_val: float) -> float:
    try:
        from app.db import session as db_session
        from app.db.repositories.system_configs_repository import (
            SystemConfigsRepository,
        )

        async with db_session.async_session_factory() as session:
            repo = SystemConfigsRepository(session)
            val_str = await repo.get_value(key)
            if val_str:
                return float(val_str)
    except Exception as e:
        _logger.warning("Failed to fetch system config for %s: %s", key, e)
    return default_val


_MODEL_MAJOR_VERSION_RE = re.compile(r"gemini-(\d+)")


def disabled_thinking_config(model_name: str) -> dict:
    """
    Configure thinking settings for OCR based on model capabilities.
    gemini-3.7-flash performs best with thinking_level='MEDIUM' (matching AI Studio),
    which avoids upstream BlockedReason.OTHER safety misclassifications on Uyghur texts.
    Older thinking-capable models (like 3.1 or 3.6) use 'LOW', while others use budget=0.
    """
    if "3.7" in model_name:
        return {"thinking_level": "MEDIUM"}
    if (
        "3.1" in model_name
        or "3.6" in model_name
        or "3.8" in model_name
        or "gemini-4" in model_name
    ):
        return {"thinking_level": "LOW"}
    return {"thinking_budget": 0}


def chat_plumbing_thinking_config(model_name: str) -> dict:
    """Minimal/low thinking configuration for structured routing, tool selection,
    reranking, and judge stages where deep hidden reasoning wastes output tokens.

    - Flash-Lite (3.1/3.5) and 3.6-flash support 'MINIMAL' (near-off).
    - 3.7/3.8-flash, 3.1-pro, and Gemini 4 models reject 'MINIMAL' and support 'LOW'.
    - Gemini 2.0/2.5 models use thinking_budget=0.
    - Unrecognized model names return {} so custom/mocked models don't fail validation.
    """
    clean = (
        model_name.replace("models/", "", 1)
        if model_name.startswith("models/")
        else model_name
    )
    if "3.1-flash-lite" in clean or "3.5-flash-lite" in clean or "3.6-flash" in clean:
        return {"thinking_level": "MINIMAL"}
    if (
        "3.7" in clean
        or "3.8" in clean
        or "gemini-4" in clean
        or "3.1-pro" in clean
        or "3-pro" in clean
    ):
        return {"thinking_level": "LOW"}
    if "gemini-2." in clean:
        return {"thinking_budget": 0}
    return {}


def chat_answer_thinking_config(
    model_name: str,
    *,
    complex_synthesis: bool = False,
    minimal_lookup: bool = False,
) -> dict:
    """Adaptive thinking configuration for `KitabimAnswerAgent`.

    Avoids Gemini's default dynamic/`HIGH` thinking (billed at output rates) on
    straightforward RAG synthesis while keeping extra reasoning headroom for
    multi-hop `relationship` and `is_composite` turns:
    - `minimal_lookup=True` (dictionary, Quran, current_page): uses `MINIMAL`/`LOW`.
    - `complex_synthesis=True` (relationship, composite): uses `MEDIUM`.
    - Default (single-topic passage, summary, identity): uses `LOW`.
    """
    if minimal_lookup and not complex_synthesis:
        return chat_plumbing_thinking_config(model_name)

    clean = (
        model_name.replace("models/", "", 1)
        if model_name.startswith("models/")
        else model_name
    )
    is_gemini_3_or_4 = any(
        tag in clean
        for tag in (
            "3.1",
            "3.5",
            "3.6",
            "3.7",
            "3.8",
            "gemini-4",
            "3-pro",
        )
    )
    if is_gemini_3_or_4:
        return {"thinking_level": "MEDIUM" if complex_synthesis else "LOW"}
    if "gemini-2.5-flash-lite" in clean or "gemini-2.0" in clean:
        return {"thinking_budget": 0}
    if "gemini-2.5" in clean:
        return {"thinking_budget": 1024 if complex_synthesis else 256}
    return {}


async def generate_text_with_image(
    prompt: str, image_bytes: bytes, model_name: str, timeout: float | None = None
) -> str:
    client = _get_ocr_client()
    model = (
        model_name.replace("models/", "", 1)
        if model_name.startswith("models/")
        else model_name
    )
    image_part = types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg")
    config = types.GenerateContentConfig(
        temperature=0.0,
        thinking_config=types.ThinkingConfig(**disabled_thinking_config(model)),
        max_output_tokens=settings.ocr_max_output_tokens,
        safety_settings=[
            types.SafetySetting(
                category=types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
                threshold=types.HarmBlockThreshold.BLOCK_NONE,
            ),
            types.SafetySetting(
                category=types.HarmCategory.HARM_CATEGORY_HARASSMENT,
                threshold=types.HarmBlockThreshold.BLOCK_NONE,
            ),
            types.SafetySetting(
                category=types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
                threshold=types.HarmBlockThreshold.BLOCK_NONE,
            ),
            types.SafetySetting(
                category=types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
                threshold=types.HarmBlockThreshold.BLOCK_NONE,
            ),
            types.SafetySetting(
                category=types.HarmCategory.HARM_CATEGORY_CIVIC_INTEGRITY,
                threshold=types.HarmBlockThreshold.BLOCK_NONE,
            ),
        ],
    )
    effective_timeout = timeout or await get_system_config_timeout(
        "ocr_gemini_timeout", _OCR_INVOKE_TIMEOUT
    )
    if effective_timeout is not None:
        config.http_options = types.HttpOptions(timeout=int(effective_timeout * 1000))

    async def _call():
        response = await client.aio.models.generate_content(
            model=model,
            contents=[image_part, prompt],
            config=config,
        )
        return response.text or ""

    text = await _call_with_breaker(_OCR_BREAKER, _call, timeout=effective_timeout)
    log_json(
        _logger,
        logging.INFO,
        "LLM response received",
        text_length=len(text) if text else 0,
    )
    return text


class ProtectedLLM:
    """
    A protected LLM wrapper that adds circuit breaker protection
    for both non-streaming (ainvoke) and streaming (astream) calls.
    """

    def __init__(self, model_name: str, breaker: CircuitBreaker):
        self.model_name = model_name
        self.breaker = breaker

    async def ainvoke(
        self, input: Any, config: Any | None = None, **kwargs: Any
    ) -> str:
        client = _get_text_client()
        prompt = _normalize_prompt_value(input)
        model = (
            self.model_name.replace("models/", "", 1)
            if self.model_name.startswith("models/")
            else self.model_name
        )

        stage = kwargs.pop("stage", "llm")
        usage_out = kwargs.pop("usage_out", None)
        timeout = kwargs.pop("timeout", None)
        timeout_config_key = kwargs.pop("timeout_config_key", None)
        if timeout is None:
            if timeout_config_key:
                default_val = (
                    300.0
                    if "summary" in timeout_config_key or "ocr" in timeout_config_key
                    else 30.0
                )
                timeout = await get_system_config_timeout(
                    timeout_config_key, default_val
                )
            else:
                config_key, default_val = _BREAKER_TIMEOUT_CONFIGS.get(
                    self.breaker.name, (None, _INVOKE_TIMEOUT)
                )
                if config_key:
                    timeout = await get_system_config_timeout(config_key, default_val)
                else:
                    timeout = default_val

        if timeout is not None:
            if config is None:
                config = types.GenerateContentConfig(
                    http_options=types.HttpOptions(timeout=int(timeout * 1000))
                )
            elif isinstance(config, dict):
                config = config.copy()
                config["http_options"] = types.HttpOptions(timeout=int(timeout * 1000))
            elif isinstance(config, types.GenerateContentConfig):
                config.http_options = types.HttpOptions(timeout=int(timeout * 1000))

        usage_metadata = None

        async def _call():
            nonlocal usage_metadata
            response = await client.aio.models.generate_content(
                model=model, contents=prompt, config=config, **kwargs
            )
            usage_metadata = response.usage_metadata
            return response.text or ""

        text = await _call_with_breaker(self.breaker, _call, timeout=timeout)
        _record_usage(model, usage_metadata, stage=stage, usage_out=usage_out)
        log_json(
            _logger,
            logging.INFO,
            "ProtectedLLM response received",
            text_length=len(text) if text else 0,
        )
        return text

    async def astream(
        self, input: Any, config: Any | None = None, **kwargs: Any
    ) -> AsyncIterator[str]:
        client = _get_text_client()
        prompt = _normalize_prompt_value(input)
        model = (
            self.model_name.replace("models/", "", 1)
            if self.model_name.startswith("models/")
            else self.model_name
        )
        log_json(_logger, logging.INFO, "ProtectedLLM stream started", model=model)

        stage = kwargs.pop("stage", "llm")
        usage_out = kwargs.pop("usage_out", None)
        timeout = kwargs.pop("timeout", None)
        timeout_config_key = kwargs.pop("timeout_config_key", None)
        if timeout is None:
            if timeout_config_key:
                default_val = (
                    300.0
                    if "summary" in timeout_config_key or "ocr" in timeout_config_key
                    else 30.0
                )
                timeout = await get_system_config_timeout(
                    timeout_config_key, default_val
                )
            else:
                config_key, default_val = _BREAKER_TIMEOUT_CONFIGS.get(
                    self.breaker.name, (None, _INVOKE_TIMEOUT)
                )
                if config_key:
                    timeout = await get_system_config_timeout(config_key, default_val)
                else:
                    timeout = default_val

        if timeout is not None:
            if config is None:
                config = types.GenerateContentConfig(
                    http_options=types.HttpOptions(timeout=int(timeout * 1000))
                )
            elif isinstance(config, dict):
                config = config.copy()
                config["http_options"] = types.HttpOptions(timeout=int(timeout * 1000))
            elif isinstance(config, types.GenerateContentConfig):
                config.http_options = types.HttpOptions(timeout=int(timeout * 1000))

        async def _get_stream():
            return await client.aio.models.generate_content_stream(
                model=model, contents=prompt, config=config, **kwargs
            )

        chunk_count = 0
        last_usage_metadata = None
        async for chunk in _stream_with_breaker(self.breaker, _get_stream):
            if getattr(chunk, "usage_metadata", None) is not None:
                last_usage_metadata = chunk.usage_metadata
            text_chunk = chunk.text
            if text_chunk:
                chunk_count += 1
                yield text_chunk
        _record_usage(model, last_usage_metadata, stage=stage, usage_out=usage_out)
        log_json(
            _logger, logging.INFO, "ProtectedLLM stream completed", chunks=chunk_count
        )

    def invoke(self, input: Any, config: Any | None = None, **kwargs: Any) -> str:
        return _run_sync(self.ainvoke(input, config, **kwargs))


def build_text_llm(model_name: str) -> ProtectedLLM:
    """Build a protected LLM instance."""
    return ProtectedLLM(model_name, _TEXT_BREAKER)


DEFAULT_DECISION_MODEL = "gemini-decision-2"


def is_decision_model(model_name: str | None) -> bool:
    """Return True when `model_name` targets the Gemini Decisions API (`gemini-decision-*`)."""
    if not model_name:
        return False
    clean = (
        model_name.replace("models/", "", 1)
        if model_name.startswith("models/")
        else model_name
    ).strip()
    return clean.startswith("gemini-decision")


async def create_decision(
    input_content: Any,
    questions: dict[str, Any],
    *,
    model_name: str = DEFAULT_DECISION_MODEL,
    stage: str = "decision",
    timeout: float | None = None,
    usage_out: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Evaluate 1..1000 typed questions against `input_content` via the Gemini Decisions API
    (`POST /v1beta/decisions`) with zero output tokens.

    Protected by `_DECISION_BREAKER` (isolated from `_TEXT_BREAKER` so 4xx/malformed
    Decisions responses cannot open the live chat circuit) and attributes token usage
    automatically to the active `QueryContext.cost_tracker` and/or `usage_out`.
    """
    import aiohttp
    from app.core.config import settings

    if not questions:
        return {
            "answers": {},
            "usage": {"total_input_tokens": 0, "total_output_tokens": 0},
        }

    model = (
        model_name.replace("models/", "", 1)
        if model_name.startswith("models/")
        else model_name
    ).strip() or DEFAULT_DECISION_MODEL

    effective_timeout = timeout or await get_system_config_timeout(
        "rag_gemini_chat_timeout", _INVOKE_TIMEOUT
    )

    async def _call() -> dict[str, Any]:
        url = "https://generativelanguage.googleapis.com/v1beta/decisions"
        headers = {
            "x-goog-api-key": settings.gemini_api_key or "",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "input": input_content,
            "questions": questions,
        }
        session = _get_embed_http_session()
        async with session.post(
            url,
            json=payload,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=effective_timeout),
        ) as resp:
            if resp.status >= 400:
                err_body = (await resp.text())[:500]
                msg = f"Gemini Decisions API HTTP {resp.status} for model={model}: {err_body}"
                if resp.status in (400, 404, 422):
                    raise _DecisionClientError(msg)
                raise RuntimeError(msg)
            data = await resp.json()
            if not isinstance(data, dict) or not isinstance(data.get("answers"), dict):
                raise _DecisionClientError(
                    f"Malformed Gemini Decisions API response: {data!r}"
                )
            return data

    data = await _call_with_breaker(
        _DECISION_BREAKER,
        _call,
        timeout=effective_timeout,
        ignore_on_failure=lambda e: is_transient_error(e)
        or isinstance(e, _DecisionClientError),
    )
    inp, out = _extract_interaction_usage(data.get("usage"))
    if inp > 0 or out > 0:
        from app.services.rag.context import get_current_query_context

        ctx = get_current_query_context()
        if ctx is not None:
            ctx.cost_tracker.add(
                stage=stage,
                model=model,
                input_tokens=inp,
                output_tokens=out,
            )
        if usage_out is not None:
            usage_out["input_tokens"] = usage_out.get("input_tokens", 0) + inp
            usage_out["output_tokens"] = usage_out.get("output_tokens", 0) + out
            usage_out.setdefault("cached_input_tokens", 0)
            usage_out.setdefault("thinking_tokens", 0)

    log_json(
        _logger,
        logging.INFO,
        "Gemini Decisions API call completed",
        model=model,
        stage=stage,
        question_count=len(questions),
        input_tokens=inp,
        output_tokens=out,
    )
    return data


def _extract_interaction_usage(usage_obj: Any) -> tuple[int, int]:
    """Extract (input_tokens, output_tokens) from an Interactions API usage object."""
    if usage_obj is None:
        return 0, 0

    def _get(obj: Any, *names: str) -> int:
        for name in names:
            val = obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)
            if val is not None:
                try:
                    return int(val)
                except (ValueError, TypeError):
                    pass
        return 0

    inp = _get(
        usage_obj,
        "total_input_tokens",
        "input_tokens",
        "prompt_token_count",
    )
    out = _get(
        usage_obj,
        "total_output_tokens",
        "output_tokens",
        "candidates_token_count",
    )
    return inp, out


async def stream_tts_pcm(
    text: str,
    *,
    model_name: str,
    voice: str,
    style: str = "",
    sample_rate: int = 24000,
    timeout: float | None = None,
    usage_out: dict[str, int] | None = None,
) -> AsyncIterator[bytes]:
    """Stream raw 16-bit signed little-endian mono PCM chunks from Gemini TTS.

    Protected by `_TTS_LIMITER` and `_TTS_BREAKER`. Uses the Gemini Interactions API
    (v1beta) with `store=False` and `stream=True` so playback can start in ~1-2s.
    """
    client = _get_tts_client()
    model = (
        model_name.replace("models/", "", 1)
        if model_name.startswith("models/")
        else model_name
    )
    effective_timeout = timeout or await get_system_config_timeout(
        "tts_gemini_timeout", 90.0
    )

    content_item: dict[str, Any] = {"type": "text", "text": text}
    if style:
        content_item["annotations"] = [{"type": "speech_metadata", "style": style}]

    await _TTS_LIMITER.wait()

    async def _get_stream():
        return await client.aio.interactions.create(
            api_version="v1beta",
            model=model,
            store=False,
            input=[{"type": "user_input", "content": [content_item]}],
            response_format={
                "type": "audio",
                "mime_type": "audio/l16",
                "sample_rate": sample_rate,
            },
            generation_config={"speech_config": [{"voice": voice}]},
            stream=True,
            timeout=effective_timeout,
        )

    chunk_count = 0
    total_bytes = 0
    async for event in _stream_with_breaker(_TTS_BREAKER, _get_stream):
        event_type = getattr(event, "event_type", None)
        if event_type == "step.delta":
            delta = getattr(event, "delta", None)
            if delta is not None and getattr(delta, "type", None) == "audio":
                b64_data = getattr(delta, "data", None)
                if b64_data:
                    raw = base64.b64decode(b64_data)
                    if raw:
                        chunk_count += 1
                        total_bytes += len(raw)
                        yield raw
        elif event_type == "interaction.completed":
            interaction = getattr(event, "interaction", None)
            usage = getattr(interaction, "usage", None) if interaction else None
            inp, out = _extract_interaction_usage(usage)
            if usage_out is not None:
                usage_out["input_tokens"] = usage_out.get("input_tokens", 0) + inp
                usage_out["output_tokens"] = usage_out.get("output_tokens", 0) + out

    log_json(
        _logger,
        logging.INFO,
        "Gemini TTS stream completed",
        model=model,
        voice=voice,
        chunks=chunk_count,
        pcm_bytes=total_bytes,
    )


_embed_http_sessions: dict[int, tuple[Any, Any]] = {}


def _get_embed_http_session():
    """Return a reusable aiohttp.ClientSession bound to the current event loop."""
    import aiohttp

    loop = asyncio.get_running_loop()
    loop_id = id(loop)
    entry = _embed_http_sessions.get(loop_id)
    if entry is not None:
        cached_loop, session = entry
        if cached_loop is loop and not getattr(session, "closed", False):
            return session
    session = aiohttp.ClientSession()
    _embed_http_sessions[loop_id] = (loop, session)
    return session


class GeminiEmbeddings:
    def __init__(self, model_name: str | None = None) -> None:
        if not model_name:
            raise ValueError("model_name is required for GeminiEmbeddings")
        self.model_name = (
            model_name.replace("models/", "", 1)
            if model_name.startswith("models/")
            else model_name
        )

    async def aembed_documents(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []

        import aiohttp
        from app.core.config import settings

        model_name = self.model_name
        dimensions = 3072 if "gemini-embedding-2" in model_name else 768
        timeout = await get_system_config_timeout("embed_gemini_batch_timeout", 45.0)
        sub_batch_size = 64

        all_vectors: List[List[float]] = []
        for idx in range(0, len(texts), sub_batch_size):
            batch_texts = texts[idx : idx + sub_batch_size]

            async def _call(slice_texts: List[str] = batch_texts):
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:batchEmbedContents"
                headers = {"x-goog-api-key": settings.gemini_api_key or ""}
                requests = []
                for t in slice_texts:
                    req = {
                        "model": f"models/{model_name}",
                        "content": {"parts": [{"text": t}]},
                    }
                    if dimensions:
                        req["outputDimensionality"] = dimensions
                    requests.append(req)

                session = _get_embed_http_session()
                async with session.post(
                    url,
                    json={"requests": requests},
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=timeout),
                ) as resp:
                    resp.raise_for_status()
                    data = await resp.json()
                    if "embeddings" not in data:
                        raise ValueError(f"No embeddings returned from API: {data}")
                    return [e["values"] for e in data["embeddings"]]

            vectors = await _call_with_breaker(_EMBED_BREAKER, _call, timeout=timeout)
            all_vectors.extend(vectors)

        return all_vectors

    async def aembed_query(self, text: str) -> List[float]:
        if not text:
            return []

        import aiohttp
        from app.core.config import settings

        model_name = self.model_name
        is_embed_v2 = "gemini-embedding-2" in model_name
        dimensions = 3072 if is_embed_v2 else 768
        timeout = await get_system_config_timeout("embed_gemini_timeout", 15.0)

        stripped_text = text.strip()
        if is_embed_v2 and not stripped_text.lower().startswith("task:"):
            formatted_query = f"task: question answering | query: {stripped_text}"
        else:
            formatted_query = text

        async def _call():
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:embedContent"
            headers = {"x-goog-api-key": settings.gemini_api_key or ""}
            req: dict[str, Any] = {
                "model": f"models/{model_name}",
                "content": {"parts": [{"text": formatted_query}]},
            }
            if dimensions:
                req["outputDimensionality"] = dimensions
            if not is_embed_v2:
                req["taskType"] = "RETRIEVAL_QUERY"

            session = _get_embed_http_session()
            async with session.post(
                url,
                json=req,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                resp.raise_for_status()
                data = await resp.json()
                if "embedding" not in data:
                    raise ValueError(f"No embedding returned from API: {data}")
                return data["embedding"]["values"]

        values = await _call_with_breaker(_EMBED_BREAKER, _call, timeout=timeout)
        # Gemini's embedContent response carries no usage_metadata — estimate
        # from input length (~4 chars/token) rather than leave it uncounted.
        from app.services.rag.context import get_current_query_context

        ctx = get_current_query_context()
        if ctx is not None:
            ctx.cost_tracker.add(
                stage="embedding",
                model=model_name,
                input_tokens=max(1, len(text) // 4),
                output_tokens=0,
                estimated=True,
            )
        return values

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        return _run_sync(self.aembed_documents(texts))

    def embed_query(self, text: str) -> List[float]:
        return _run_sync(self.aembed_query(text))


def _run_sync(awaitable):
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop and loop.is_running():
        return asyncio.run_coroutine_threadsafe(awaitable, loop).result()
    return asyncio.run(awaitable)
