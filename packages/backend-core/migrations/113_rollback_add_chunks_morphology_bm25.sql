-- Rollback: 113_rollback_add_chunks_morphology_bm25.sql
-- Description: Drop `idx_chunks_bm25_text`, remove `chunks.bm25_text`, and delete
--   `rag_morphology_bm25_*` system_configs rows.

BEGIN;

DROP INDEX IF EXISTS public.idx_chunks_bm25_text;

ALTER TABLE public.chunks
    DROP COLUMN IF EXISTS bm25_text;

DELETE FROM public.system_configs
WHERE key IN ('rag_morphology_bm25_enabled', 'rag_morphology_bm25_top_k');

COMMIT;
