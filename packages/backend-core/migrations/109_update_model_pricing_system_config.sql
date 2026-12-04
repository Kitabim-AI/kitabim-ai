-- Migration: 109_update_model_pricing_system_config.sql
-- Description: Update sys_llm_model_pricing in system_configs to current December 2026
--              Gemini Developer API Paid Tier Standard rates (per 1M tokens in USD).
-- Author: Kitabim.AI
-- Date: 2026-12-03

BEGIN;

INSERT INTO public.system_configs (key, value, description, updated_at)
VALUES (
    'sys_llm_model_pricing',
    '{"gemini-2.5-flash": {"input": 0.30, "output": 2.50, "cached_input": 0.03}, "gemini-2.5-flash-lite": {"input": 0.10, "output": 0.40, "cached_input": 0.01}, "gemini-2.5-pro": {"input": 0.75, "output": 3.75, "cached_input": 0.075}, "gemini-3.1-flash-lite": {"input": 0.25, "output": 1.50, "cached_input": 0.025}, "gemini-3.5-flash-lite": {"input": 0.30, "output": 2.50, "cached_input": 0.03}, "gemini-3.6-flash": {"input": 0.75, "output": 3.75, "cached_input": 0.075}, "gemini-3.7-flash": {"input": 0.75, "output": 3.75, "cached_input": 0.075}, "gemini-3.8-flash": {"input": 0.75, "output": 3.75, "cached_input": 0.075}, "gemini-3.8-flash-tts": {"input": 0.50, "output": 9.00}, "gemini-3.8-flash-lite-tts": {"input": 0.50, "output": 6.00}, "gemini-4-hydrogen": {"input": 1.50, "output": 7.50, "cached_input": 0.075}, "gemini-4-neon": {"input": 3.00, "output": 15.00, "cached_input": 0.15}, "gemini-4-argon": {"input": 4.00, "output": 20.00, "cached_input": 0.20}, "gemini-4-carbon": {"input": 4.00, "output": 20.00, "cached_input": 0.20}, "gemini-embedding-001": {"input": 0.15, "output": 0.0}, "gemini-embedding-2": {"input": 0.20, "output": 0.0}, "_fallback": {"input": 0.30, "output": 2.50}}',
    'JSON dictionary of Gemini model pricing (USD per 1M tokens) for input, cached_input, and output tokens.',
    NOW()
)
ON CONFLICT (key) DO UPDATE
SET value = EXCLUDED.value,
    updated_at = NOW();

COMMIT;
