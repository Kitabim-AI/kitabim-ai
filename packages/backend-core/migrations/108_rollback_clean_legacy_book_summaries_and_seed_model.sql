-- Migration Rollback: 108_rollback_clean_legacy_book_summaries_and_seed_model.sql
-- Description: Remove summary_gemini_model system_config; in-place legacy summary section
--              cleanup is a non-destructive text normalization with no-op data rollback.
-- Author: Kitabim.AI
-- Date: 2026-12-01

BEGIN;

DELETE FROM public.system_configs WHERE key IN ('summary_gemini_model', 'summary_max_chars');

COMMIT;
