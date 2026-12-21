"""Gemini pricing table and dynamic loader for LLM cost estimation.

Prices are $ per 1M tokens, sourced from https://ai.google.dev/gemini-api/docs/pricing
at authoring time. Real-time rates can be configured dynamically via the
'sys_llm_model_pricing' system_configs key without requiring code redeployments.

DEFAULT_MODEL_PRICING and _FALLBACK_PRICE act as the baseline fallback if
database or Redis configurations are unavailable.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from app.db.repositories.system_configs_repository import SystemConfigsRepository

logger = logging.getLogger("app.llm.pricing")


@dataclass(frozen=True)
class ModelPrice:
    input_per_million: float
    output_per_million: float
    cached_input_per_million: Optional[float] = None


DEFAULT_MODEL_PRICING: dict[str, ModelPrice] = {
    "gemini-2.5-flash": ModelPrice(
        input_per_million=0.30,
        output_per_million=2.50,
        cached_input_per_million=0.03,
    ),
    "gemini-2.5-flash-lite": ModelPrice(
        input_per_million=0.10,
        output_per_million=0.40,
        cached_input_per_million=0.01,
    ),
    # Deprecated Dec 1, 2026: auto-routes to gemini-3.8-flash and bills at 3.8-flash rates
    "gemini-2.5-pro": ModelPrice(
        input_per_million=0.75,
        output_per_million=3.75,
        cached_input_per_million=0.075,
    ),
    "gemini-3.1-flash-lite": ModelPrice(
        input_per_million=0.25,
        output_per_million=1.50,
        cached_input_per_million=0.025,
    ),
    "gemini-3.5-flash-lite": ModelPrice(
        input_per_million=0.30,
        output_per_million=2.50,
        cached_input_per_million=0.03,
    ),
    # Introductory pricing through Dec 31, 2026 ($1.50 / $7.50 starting Jan 1, 2027)
    "gemini-3.6-flash": ModelPrice(
        input_per_million=0.75,
        output_per_million=3.75,
        cached_input_per_million=0.075,
    ),
    # Deprecated: auto-routes to gemini-3.8-flash and bills at 3.8-flash rates
    "gemini-3.7-flash": ModelPrice(
        input_per_million=0.75,
        output_per_million=3.75,
        cached_input_per_million=0.075,
    ),
    # Introductory pricing through Dec 31, 2026 ($1.50 / $7.50 starting Jan 1, 2027)
    "gemini-3.8-flash": ModelPrice(
        input_per_million=0.75,
        output_per_million=3.75,
        cached_input_per_million=0.075,
    ),
    # Introductory pricing through Dec 31, 2026 ($1.00 / $18.00 starting Jan 1, 2027)
    "gemini-3.8-flash-tts": ModelPrice(input_per_million=0.50, output_per_million=9.00),
    # Introductory pricing through Dec 31, 2026 ($1.00 / $12.00 starting Jan 1, 2027)
    "gemini-3.8-flash-lite-tts": ModelPrice(
        input_per_million=0.50, output_per_million=6.00
    ),
    "gemini-4-hydrogen": ModelPrice(
        input_per_million=1.50,
        output_per_million=7.50,
        cached_input_per_million=0.075,
    ),
    "gemini-4-neon": ModelPrice(
        input_per_million=3.00,
        output_per_million=15.00,
        cached_input_per_million=0.15,
    ),
    # Standard pricing effective Dec 1, 2026 (intro $2.00 / $10.00 ended Nov 30, 2026)
    "gemini-4-argon": ModelPrice(
        input_per_million=4.00,
        output_per_million=20.00,
        cached_input_per_million=0.20,
    ),
    "gemini-4-carbon": ModelPrice(
        input_per_million=4.00,
        output_per_million=20.00,
        cached_input_per_million=0.20,
    ),
    "gemini-embedding-001": ModelPrice(input_per_million=0.15, output_per_million=0.0),
    "gemini-embedding-2": ModelPrice(input_per_million=0.20, output_per_million=0.0),
    "gemini-decision-1": ModelPrice(
        input_per_million=0.10,
        output_per_million=0.0,
        cached_input_per_million=0.01,
    ),
    "gemini-decision-2": ModelPrice(
        input_per_million=0.10,
        output_per_million=0.0,
        cached_input_per_million=0.01,
    ),
}

# Used when a model name isn't recognized.
# Priced at the current default chat model's rate so an unrecognized model
# doesn't silently show as free.
_FALLBACK_PRICE = ModelPrice(input_per_million=0.30, output_per_million=2.50)


def parse_model_pricing(
    raw: Any,
) -> tuple[dict[str, ModelPrice], ModelPrice]:
    """Parse JSON or dict into a model pricing map and fallback price.

    Merges on top of DEFAULT_MODEL_PRICING so any unspecified model still
    has a reasonable rate. If parsing fails, cleanly falls back to
    (DEFAULT_MODEL_PRICING, _FALLBACK_PRICE).
    """
    if not raw:
        return DEFAULT_MODEL_PRICING, _FALLBACK_PRICE

    parsed: dict = {}
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except Exception as err:
            logger.warning("Failed to parse sys_llm_model_pricing JSON: %s", err)
            return DEFAULT_MODEL_PRICING, _FALLBACK_PRICE
    elif isinstance(raw, dict):
        parsed = raw

    if not isinstance(parsed, dict):
        return DEFAULT_MODEL_PRICING, _FALLBACK_PRICE

    pricing_map = dict(DEFAULT_MODEL_PRICING)
    fallback_price = _FALLBACK_PRICE

    for key, val in parsed.items():
        if not isinstance(val, dict):
            continue

        model_name = key.replace("models/", "", 1) if key.startswith("models/") else key
        inp = val.get("input") if "input" in val else val.get("input_per_million", 0.0)
        out = (
            val.get("output") if "output" in val else val.get("output_per_million", 0.0)
        )
        cached_raw = (
            val.get("cached_input")
            if "cached_input" in val
            else val.get("cached_input_per_million")
        )

        try:
            cached_val = float(cached_raw) if cached_raw is not None else None
            price = ModelPrice(
                input_per_million=float(inp),
                output_per_million=float(out),
                cached_input_per_million=cached_val,
            )
        except (ValueError, TypeError):
            continue

        if model_name in ("_fallback", "fallback"):
            fallback_price = price
        else:
            pricing_map[model_name] = price

    return pricing_map, fallback_price


async def get_model_pricing_from_repo(
    repo: SystemConfigsRepository,
) -> tuple[dict[str, ModelPrice], ModelPrice]:
    """Fetch model pricing configuration from system_configs (cached via Redis)."""
    try:
        raw_config = await repo.get_value("sys_llm_model_pricing")
        return parse_model_pricing(raw_config)
    except Exception as err:
        logger.warning(
            "Failed to fetch sys_llm_model_pricing from repository: %s. Using defaults.",
            err,
        )
        return DEFAULT_MODEL_PRICING, _FALLBACK_PRICE


def get_model_price(
    model: str,
    pricing_map: Optional[dict[str, ModelPrice]] = None,
    fallback_price: Optional[ModelPrice] = None,
) -> ModelPrice:
    """Resolve ModelPrice for a model name, stripping 'models/' prefix."""
    model = model.replace("models/", "", 1) if model.startswith("models/") else model
    active_map = pricing_map if pricing_map is not None else DEFAULT_MODEL_PRICING
    active_fallback = fallback_price if fallback_price is not None else _FALLBACK_PRICE
    return active_map.get(model, active_fallback)


def resolve_cached_input_rate(model: str, price: ModelPrice) -> float:
    """Resolve the cached-input USD/1M rate for a model.

    Uses `price.cached_input_per_million` when explicitly configured; otherwise
    applies Gemini's documented implicit-cache discount (95% off on Gemini 4,
    90% off on Gemini 2.5/3.x text models) so existing DB JSON configs that
    omit `cached_input` still reflect actual cached-token billing.
    """
    if price.cached_input_per_million is not None:
        return price.cached_input_per_million
    clean = model.replace("models/", "", 1) if model.startswith("models/") else model
    if "tts" in clean or "embedding" in clean:
        return price.input_per_million
    if clean.startswith("gemini-4"):
        return round(price.input_per_million * 0.05, 6)
    if clean.startswith("gemini-2.5") or clean.startswith("gemini-3"):
        return round(price.input_per_million * 0.10, 6)
    return price.input_per_million


def estimate_cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    pricing_map: Optional[dict[str, ModelPrice]] = None,
    fallback_price: Optional[ModelPrice] = None,
    *,
    cached_input_tokens: int = 0,
    thinking_tokens: int = 0,
) -> float:
    """Calculate USD cost for input, cached-input, output, and thinking tokens.

    `cached_input_tokens` is a subset of `input_tokens` (matching Gemini's
    `prompt_token_count` / `cached_content_token_count` semantics), while
    `thinking_tokens` is additive to `output_tokens` and billed at the output rate.
    """
    price = get_model_price(
        model, pricing_map=pricing_map, fallback_price=fallback_price
    )
    total_inp = max(0, input_tokens)
    cached_inp = max(0, min(cached_input_tokens, total_inp))
    uncached_inp = total_inp - cached_inp
    total_out = max(0, output_tokens) + max(0, thinking_tokens)
    cached_rate = resolve_cached_input_rate(model, price)

    return (
        (uncached_inp / 1_000_000) * price.input_per_million
        + (cached_inp / 1_000_000) * cached_rate
        + (total_out / 1_000_000) * price.output_per_million
    )
