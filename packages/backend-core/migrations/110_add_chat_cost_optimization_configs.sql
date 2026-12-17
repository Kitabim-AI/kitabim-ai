-- Migration: 110_add_chat_cost_optimization_configs.sql
-- Description: Seed and tighten RAG chat cost-optimization system_configs:
--   - Lower rag_agent_session_recent_events (50 -> 6) & rag_answer_session_recent_events (12 -> 4)
--   - Add rag_answer_max_chunks (10), rag_verified_cache_enabled (true),
--     rag_judge_followup_sample_rate (0.15), rag_tiered_answer_model_enabled (true),
--     and rag_gemini_fast_chat_model (gemini-3.1-flash-lite).
-- Author: Kitabim.AI
-- Date: 2026-12-03

BEGIN;

UPDATE public.system_configs
SET value = '6',
    description = 'Caps how many recent events from the retrieval agent''s persistent per-conversation ADK session are replayed into each new LLM call. Kept tight (6) because Stage 1.5 already resolves coreference into standalone queries and passes prior book IDs explicitly.',
    updated_at = NOW()
WHERE key = 'rag_agent_session_recent_events' AND value = '50';

UPDATE public.system_configs
SET value = '4',
    description = 'Caps how many recent events are fetched for the answer agent''s ADK session (AnswerAgent uses include_contents=''none'' and receives bounded recent_chat_history directly).',
    updated_at = NOW()
WHERE key = 'rag_answer_session_recent_events' AND value = '12';

INSERT INTO public.system_configs (key, value, description, updated_at)
VALUES
    (
        'rag_answer_max_chunks',
        '10',
        'Maximum number of top reranked/graded passages fed into KitabimAnswerAgent per turn (decoupled from rag_vector_top_k=25 so vector retrieval maintains broad recall while answer synthesis reads a focused, cost-bounded context).',
        NOW()
    ),
    (
        'rag_verified_cache_enabled',
        'true',
        'When true, reuses verified first-turn rag_evaluations answers (all judge scores >= 0.85, no negative feedback, matching scope/categories) at $0 LLM cost.',
        NOW()
    ),
    (
        'rag_judge_followup_sample_rate',
        '0.15',
        'Fraction (0.0 to 1.0) of follow-up chat turns scored asynchronously by rag_eval_job when rag_judge_scoring_enabled=true. First-turn answers are always scored so they can qualify for verified caching and showcase.',
        NOW()
    ),
    (
        'rag_tiered_answer_model_enabled',
        'true',
        'When true, routes structured single-source answers (dictionary, Quran, book summary, catalog, current page) to rag_gemini_fast_chat_model while keeping multi-chunk passage/identity/relationship/composite synthesis on rag_gemini_chat_model.',
        NOW()
    ),
    (
        'rag_gemini_fast_chat_model',
        'gemini-3.1-flash-lite',
        'Fast/low-cost Gemini model used by KitabimAnswerAgent for structured single-source answers when rag_tiered_answer_model_enabled=true.',
        NOW()
    )
ON CONFLICT (key) DO NOTHING;

COMMIT;
