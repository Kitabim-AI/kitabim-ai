"""Unit tests for LLM pricing and cost estimation module."""

import json
import pytest
from unittest.mock import AsyncMock, MagicMock

from app.llm.pricing import (
    ModelPrice,
    DEFAULT_MODEL_PRICING,
    _FALLBACK_PRICE,
    parse_model_pricing,
    get_model_price,
    estimate_cost_usd,
    get_model_pricing_from_repo,
)
from app.llm.cost_tracker import CostTracker


def test_default_pricing_table_contains_expected_models():
    assert DEFAULT_MODEL_PRICING["gemini-3.1-flash-lite"] == ModelPrice(
        0.25, 1.50, 0.025
    )
    assert DEFAULT_MODEL_PRICING["gemini-3.5-flash-lite"] == ModelPrice(
        0.30, 2.50, 0.03
    )
    assert DEFAULT_MODEL_PRICING["gemini-3.7-flash"] == ModelPrice(0.75, 3.75, 0.075)
    assert DEFAULT_MODEL_PRICING["gemini-3.8-flash"] == ModelPrice(0.75, 3.75, 0.075)
    assert DEFAULT_MODEL_PRICING["gemini-3.8-flash-tts"] == ModelPrice(0.50, 9.00)
    assert DEFAULT_MODEL_PRICING["gemini-3.8-flash-lite-tts"] == ModelPrice(0.50, 6.00)
    assert DEFAULT_MODEL_PRICING["gemini-4-hydrogen"] == ModelPrice(1.50, 7.50, 0.075)
    assert DEFAULT_MODEL_PRICING["gemini-4-neon"] == ModelPrice(3.00, 15.00, 0.15)
    assert DEFAULT_MODEL_PRICING["gemini-4-argon"] == ModelPrice(4.00, 20.00, 0.20)
    assert DEFAULT_MODEL_PRICING["gemini-4-carbon"] == ModelPrice(4.00, 20.00, 0.20)
    assert DEFAULT_MODEL_PRICING["gemini-embedding-001"] == ModelPrice(0.15, 0.0)
    assert DEFAULT_MODEL_PRICING["gemini-embedding-2"] == ModelPrice(0.20, 0.0)


def test_parse_model_pricing_empty_or_none():
    pricing, fallback = parse_model_pricing(None)
    assert pricing == DEFAULT_MODEL_PRICING
    assert fallback == _FALLBACK_PRICE

    pricing, fallback = parse_model_pricing("")
    assert pricing == DEFAULT_MODEL_PRICING
    assert fallback == _FALLBACK_PRICE


def test_parse_model_pricing_valid_json():
    raw = json.dumps(
        {
            "gemini-custom": {"input": 0.50, "output": 1.50},
            "gemini-long": {"input_per_million": 2.0, "output_per_million": 5.0},
            "_fallback": {"input": 0.20, "output": 0.80},
        }
    )
    pricing, fallback = parse_model_pricing(raw)
    assert pricing["gemini-custom"] == ModelPrice(0.50, 1.50)
    assert pricing["gemini-long"] == ModelPrice(2.0, 5.0)
    assert fallback == ModelPrice(0.20, 0.80)
    # Merges on top of defaults
    assert "gemini-3.1-flash-lite" in pricing


def test_parse_model_pricing_invalid_json():
    pricing, fallback = parse_model_pricing("not valid json")
    assert pricing == DEFAULT_MODEL_PRICING
    assert fallback == _FALLBACK_PRICE


def test_get_model_price_with_and_without_custom_map():
    # Without custom map (defaults)
    price = get_model_price("gemini-3.1-flash-lite")
    assert price == DEFAULT_MODEL_PRICING["gemini-3.1-flash-lite"]

    # Strips models/ prefix
    price_prefixed = get_model_price("models/gemini-3.1-flash-lite")
    assert price_prefixed == price

    # Unknown model with default fallback
    unknown = get_model_price("unknown-model")
    assert unknown == _FALLBACK_PRICE

    # With custom map and custom fallback
    custom_map = {"custom-model": ModelPrice(0.05, 0.15)}
    custom_fallback = ModelPrice(1.0, 2.0)

    assert get_model_price("custom-model", custom_map) == ModelPrice(0.05, 0.15)
    assert (
        get_model_price("unknown", custom_map, fallback_price=custom_fallback)
        == custom_fallback
    )


def test_estimate_cost_usd():
    # 1M input + 1M output on gemini-3.1-flash-lite ($0.25 in / $1.50 out) = $1.75
    cost = estimate_cost_usd("gemini-3.1-flash-lite", 1_000_000, 1_000_000)
    assert round(cost, 4) == 1.75

    # With custom pricing map
    custom_map = {"gemini-3.1-flash-lite": ModelPrice(0.20, 0.80)}
    cost_custom = estimate_cost_usd(
        "gemini-3.1-flash-lite", 1_000_000, 1_000_000, pricing_map=custom_map
    )
    assert round(cost_custom, 4) == 1.00


@pytest.mark.asyncio
async def test_get_model_pricing_from_repo():
    mock_repo = MagicMock()
    mock_repo.get_value = AsyncMock(
        return_value=json.dumps(
            {
                "gemini-future": {"input": 0.12, "output": 0.45},
                "_fallback": {"input": 0.25, "output": 1.00},
            }
        )
    )

    pricing, fallback = await get_model_pricing_from_repo(mock_repo)
    assert pricing["gemini-future"] == ModelPrice(0.12, 0.45)
    assert fallback == ModelPrice(0.25, 1.00)
    mock_repo.get_value.assert_called_once_with("sys_llm_model_pricing")


def test_cost_tracker_dynamic_pricing():
    tracker = CostTracker()
    tracker.add("chat", "gemini-3.1-flash-lite", 1_000_000, 1_000_000)

    # Default cost: 0.25 + 1.50 = 1.75
    assert tracker.as_dict()["cost_usd"] == 1.75

    # Custom pricing map passed to as_dict
    custom_map = {"gemini-3.1-flash-lite": ModelPrice(0.20, 0.80)}
    assert tracker.as_dict(pricing_map=custom_map)["cost_usd"] == 1.00

    # Or set directly on tracker
    tracker.set_pricing(custom_map)
    assert tracker.as_dict()["cost_usd"] == 1.00


@pytest.mark.asyncio
async def test_seeds_pricing_matches_default_pricing():
    from app.db.seeds import seed_system_configs

    created_items: dict[str, str] = {}
    mock_repo = MagicMock()
    mock_repo.get = AsyncMock(return_value=None)

    async def fake_create(**kwargs):
        created_items[kwargs["key"]] = kwargs["value"]

    mock_repo.create = AsyncMock(side_effect=fake_create)
    mock_session = MagicMock()
    mock_session.commit = AsyncMock()

    from unittest.mock import patch

    with patch("app.db.seeds.SystemConfigsRepository", return_value=mock_repo):
        await seed_system_configs(mock_session)

    assert "sys_llm_model_pricing" in created_items
    seeded_pricing, seeded_fallback = parse_model_pricing(
        created_items["sys_llm_model_pricing"]
    )
    assert seeded_pricing == DEFAULT_MODEL_PRICING
    assert seeded_fallback == _FALLBACK_PRICE


def test_estimate_cost_usd_cached_input_and_thinking_tokens():
    # gemini-3.1-flash-lite: $0.25 in, $0.025 cached_in, $1.50 out
    # 1M total input with 600K cached => 400K * 0.25 ($0.10) + 600K * 0.025 ($0.015) = $0.115
    # 100K candidate output + 100K thinking => 200K * 1.50 = $0.30
    cost = estimate_cost_usd(
        "gemini-3.1-flash-lite",
        1_000_000,
        100_000,
        cached_input_tokens=600_000,
        thinking_tokens=100_000,
    )
    assert round(cost, 6) == 0.415

    # Gemini 4 Hydrogen: $1.50 in, $0.075 cached_in (95% discount), $7.50 out
    # Legacy JSON config omitting cached_input still applies 95% discount via resolve_cached_input_rate
    legacy_map = {"gemini-4-hydrogen": ModelPrice(1.50, 7.50)}
    cost_h = estimate_cost_usd(
        "gemini-4-hydrogen",
        1_000_000,
        0,
        pricing_map=legacy_map,
        cached_input_tokens=1_000_000,
    )
    assert round(cost_h, 6) == 0.075


def test_cost_tracker_tracks_cached_and_thinking_tokens():
    from app.llm.cost_tracker import extract_genai_usage

    usage = MagicMock()
    usage.prompt_token_count = 10_000
    usage.candidates_token_count = 500
    usage.cached_content_token_count = 6_000
    usage.thoughts_token_count = 300

    inp, out, cached, thinking = extract_genai_usage(usage)
    assert (inp, out, cached, thinking) == (10_000, 500, 6_000, 300)

    # Unset MagicMock attributes safely coerce to 0
    bare_usage = MagicMock()
    bare_usage.prompt_token_count = 4_000
    bare_usage.candidates_token_count = 200
    assert extract_genai_usage(bare_usage) == (4_000, 200, 0, 0)

    tracker = CostTracker()
    tracker.add(
        "retrieval_agent",
        "gemini-3.1-flash-lite",
        inp,
        out,
        cached_input_tokens=cached,
        thinking_tokens=thinking,
    )
    summary = tracker.as_dict()
    assert summary["input_tokens"] == 10_000
    # Output tokens include billed thinking tokens (500 + 300)
    assert summary["output_tokens"] == 800
    # 4K * 0.25/1M ($0.001) + 6K * 0.025/1M ($0.00015) + 800 * 1.50/1M ($0.0012) = $0.00235
    assert summary["cost_usd"] == 0.00235
