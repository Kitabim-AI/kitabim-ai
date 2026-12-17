-- Rollback Migration: 109_rollback_update_model_pricing_system_config.sql
-- Description: Restore prior sys_llm_model_pricing seed values before December 2026 pricing update.
-- Author: Kitabim.AI
-- Date: 2026-12-03

BEGIN;

UPDATE public.system_configs
SET value = '{"gemini-2.5-flash": {"input": 0.30, "output": 2.50}, "gemini-2.5-flash-lite": {"input": 0.10, "output": 0.40}, "gemini-2.5-pro": {"input": 1.25, "output": 10.00}, "gemini-3.1-flash-lite": {"input": 0.10, "output": 0.40}, "gemini-3.5-flash-lite": {"input": 0.10, "output": 0.40}, "gemini-3.6-flash": {"input": 0.30, "output": 2.50}, "gemini-3.7-flash": {"input": 0.30, "output": 2.50}, "gemini-3.8-flash": {"input": 0.30, "output": 2.50}, "gemini-3.8-flash-tts": {"input": 0.50, "output": 9.00}, "gemini-4-hydrogen": {"input": 0.25, "output": 1.50}, "gemini-4-argon": {"input": 0.50, "output": 3.00}, "gemini-4-carbon": {"input": 2.00, "output": 12.00}, "gemini-embedding-2": {"input": 0.15, "output": 0.0}, "_fallback": {"input": 0.30, "output": 2.50}}',
    updated_at = NOW()
WHERE key = 'sys_llm_model_pricing';

COMMIT;
