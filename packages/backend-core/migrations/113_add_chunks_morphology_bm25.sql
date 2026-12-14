-- Migration: 113_add_chunks_morphology_bm25.sql
-- Description: Add morphology-lemmatized `bm25_text` column to `chunks` for PostgreSQL 17
--   `pg_textsearch` BM25 Hybrid RRF retrieval, attempt `CREATE EXTENSION pg_textsearch`
--   when preloaded (`shared_preload_libraries = 'pg_textsearch'` / Cloud SQL
--   `enable_pg_textsearch=on`), and seed `rag_morphology_bm25_enabled` /
--   `rag_morphology_bm25_top_k` system configs.
-- Note: `idx_chunks_bm25_text` (`USING bm25 (bm25_text) WITH (text_config = 'simple')`)
--   is created by `scripts/backfill_chunks_bm25.py` after `bm25_text` is populated so
--   524K+ rows are bulk-indexed in ~20s without incremental per-row index overhead.

BEGIN;

ALTER TABLE public.chunks
    ADD COLUMN IF NOT EXISTS bm25_text TEXT;

DO $$
BEGIN
    CREATE EXTENSION IF NOT EXISTS pg_textsearch;
EXCEPTION
    WHEN OTHERS THEN
        RAISE NOTICE 'pg_textsearch extension not created during migration (%). Enable shared_preload_libraries = ''pg_textsearch'' (Cloud SQL flag enable_pg_textsearch=on) and run scripts/backfill_chunks_bm25.py.', SQLERRM;
END;
$$;

INSERT INTO public.system_configs (key, value, description, updated_at)
VALUES
    (
        'rag_morphology_bm25_enabled',
        'false',
        'When true (and idx_chunks_bm25_text exists), fuses pgvector cosine retrieval with pg_textsearch morphology-aware Uyghur BM25 over chunks.bm25_text via Reciprocal Rank Fusion (k=60).',
        NOW()
    ),
    (
        'rag_morphology_bm25_top_k',
        '25',
        'Maximum candidate chunks fetched from pg_textsearch morphology-aware Uyghur BM25 before Reciprocal Rank Fusion with pgvector.',
        NOW()
    )
ON CONFLICT (key) DO NOTHING;

COMMIT;
