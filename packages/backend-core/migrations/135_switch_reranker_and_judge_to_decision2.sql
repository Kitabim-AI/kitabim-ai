-- Migration: 135_switch_reranker_and_judge_to_decision2.sql
-- Description: Switch RAG chunk reranker (`rag_gemini_reranker_model`) and mandatory
--   RAG answer-quality judge (`rag_gemini_judge_model`) to `gemini-decision-2`,
--   remove retired selective follow-up sampling config (`rag_judge_followup_sample_rate`),
--   ensure `rag_judge_scoring_enabled = 'true'`, and add `gemini-decision-1` /
--   `gemini-decision-2` ($0.10 / 1M input tokens, $0.00 output) to `sys_llm_model_pricing`.
-- Author: Kitabim.AI
-- Date: 2026-12-16

BEGIN;

INSERT INTO public.system_configs (key, value, description, updated_at)
VALUES
    (
        'rag_gemini_reranker_model',
        'gemini-decision-2',
        'Gemini model used for LLM-based reranking of retrieved chunks (default: gemini-decision-2).',
        NOW()
    ),
    (
        'rag_gemini_judge_model',
        'gemini-decision-2',
        'Gemini model used for the RAG answer-quality judge (faithfulness/answer_relevance/context_precision scoring via Gemini Decisions API).',
        NOW()
    ),
    (
        'rag_judge_scoring_enabled',
        'true',
        'Globally enable/disable mandatory async LLM-judge scoring (faithfulness/answer_relevance/context_precision) of synthesized RAG chat turns.',
        NOW()
    )
ON CONFLICT (key) DO UPDATE
SET value = EXCLUDED.value,
    description = EXCLUDED.description,
    updated_at = NOW();

DELETE FROM public.system_configs
WHERE key = 'rag_judge_followup_sample_rate';

UPDATE public.system_configs
SET value = (
        value::jsonb
        || '{"gemini-decision-1": {"input": 0.10, "output": 0.0, "cached_input": 0.01}, "gemini-decision-2": {"input": 0.10, "output": 0.0, "cached_input": 0.01}}'::jsonb
    )::text,
    updated_at = NOW()
WHERE key = 'sys_llm_model_pricing';

COMMIT;
