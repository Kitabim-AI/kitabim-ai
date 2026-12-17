-- Rollback: 126_rollback_create_uyghur_english_dictionary.sql
-- Description: Drop uyghur_english_dictionary table
-- Date: 2026-12-13

BEGIN;

DROP TABLE IF EXISTS public.uyghur_english_dictionary;

COMMIT;
