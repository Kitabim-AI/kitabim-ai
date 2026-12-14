-- Rollback: 134_rollback_create_chunk_bm25_sidecar.sql
-- Description: Drop `chunk_bm25` sidecar table and restore nullable `chunks.bm25_text`.

BEGIN;

DROP TABLE IF EXISTS public.chunk_bm25;

ALTER TABLE public.chunks
    ADD COLUMN IF NOT EXISTS bm25_text TEXT;

COMMIT;
