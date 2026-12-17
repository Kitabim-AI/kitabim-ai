-- Rollback: 110_rollback_add_chat_cost_optimization_configs.sql
-- Description: Revert 110_add_chat_cost_optimization_configs.sql

BEGIN;

DELETE FROM public.system_configs
WHERE key IN (
    'rag_answer_max_chunks',
    'rag_verified_cache_enabled',
    'rag_judge_followup_sample_rate',
    'rag_tiered_answer_model_enabled',
    'rag_gemini_fast_chat_model'
);

UPDATE public.system_configs
SET value = '50',
    updated_at = NOW()
WHERE key = 'rag_agent_session_recent_events' AND value = '6';

UPDATE public.system_configs
SET value = '12',
    updated_at = NOW()
WHERE key = 'rag_answer_session_recent_events' AND value = '4';

COMMIT;
