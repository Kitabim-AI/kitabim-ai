-- Migration: 134_create_chunk_bm25_sidecar.sql
-- Description: Move morphology-lemmatized BM25 text from `chunks.bm25_text` into a
--   dedicated 1:1 sidecar table `chunk_bm25 (chunk_id, book_id, bm25_text)` with
--   `ON DELETE CASCADE`. Avoids non-HOT updates and HNSW index bloat on the 5.7 GB
--   `chunks.embedding` index during backfills and root-word refreshes.

BEGIN;

CREATE TABLE IF NOT EXISTS public.chunk_bm25 (
    chunk_id INTEGER PRIMARY KEY REFERENCES public.chunks(id) ON DELETE CASCADE,
    book_id VARCHAR(64) NOT NULL,
    bm25_text TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chunk_bm25_book_id
    ON public.chunk_bm25 (book_id);

DROP INDEX IF EXISTS public.idx_chunks_bm25_text;

ALTER TABLE public.chunks
    DROP COLUMN IF EXISTS bm25_text;

UPDATE public.system_configs
SET description = 'When true (and idx_chunk_bm25_text exists), fuses pgvector cosine retrieval with pg_textsearch morphology-aware Uyghur BM25 over chunk_bm25.bm25_text via Reciprocal Rank Fusion (k=60).',
    updated_at = NOW()
WHERE key = 'rag_morphology_bm25_enabled';

COMMIT;
