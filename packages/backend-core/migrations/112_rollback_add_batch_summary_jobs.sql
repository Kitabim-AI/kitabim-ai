-- Migration 112 Rollback: Remove batch_summary_jobs table, books.summary_retry_count, and summary batch system configs

BEGIN;

DROP TABLE IF EXISTS batch_summary_jobs CASCADE;

ALTER TABLE books
    DROP COLUMN IF EXISTS summary_retry_count;

DELETE FROM public.system_configs
WHERE key IN (
    'summary_batch_enabled',
    'summary_batch_timeout_hours',
    'summary_batch_max_retry_count'
);

COMMIT;
