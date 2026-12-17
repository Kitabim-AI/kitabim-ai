-- Rollback Migration: 135_rollback_switch_reranker_and_judge_to_decision2.sql
-- Description: Revert `rag_gemini_reranker_model` and `rag_gemini_judge_model` to
--   `gemini-3.1-flash-lite`, restore `rag_judge_followup_sample_rate` (`0.15`), and
--   remove `gemini-decision-1` / `gemini-decision-2` from `sys_llm_model_pricing`.
-- Author: Kitabim.AI
-- Date: 2026-12-16

BEGIN;

UPDATE public.system_configs
SET value = 'gemini-3.1-flash-lite',
    description = 'Gemini model used for LLM-based reranking of retrieved chunks.',
    updated_at = NOW()
WHERE key = 'rag_gemini_reranker_model' AND value = 'gemini-decision-2';

UPDATE public.system_configs
SET value = 'gemini-3.1-flash-lite',
    description = 'Gemini model used for the RAG answer-quality judge (faithfulness/answer_relevance/context_precision scoring).',
    updated_at = NOW()
WHERE key = 'rag_gemini_judge_model' AND value = 'gemini-decision-2';

INSERT INTO public.system_configs (key, value, description, updated_at)
VALUES (
    'rag_judge_followup_sample_rate',
    '0.15',
    'Fraction (0.0 to 1.0) of follow-up chat turns scored asynchronously by rag_eval_job when rag_judge_scoring_enabled=true. First-turn answers are always scored so they can qualify for verified caching and showcase.',
    NOW()
)
ON CONFLICT (key) DO NOTHING;

UPDATE public.system_configs
SET value = ((value::jsonb - 'gemini-decision-1') - 'gemini-decision-2')::text,
    updated_at = NOW()
WHERE key = 'sys_llm_model_pricing';

COMMIT;
