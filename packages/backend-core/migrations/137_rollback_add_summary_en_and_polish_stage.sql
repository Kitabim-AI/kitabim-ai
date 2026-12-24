-- Rollback for 137_add_summary_en_and_polish_stage.sql

BEGIN;

DELETE FROM public.system_configs
WHERE key IN ('summary_editor_enabled', 'summary_editor_model');

ALTER TABLE public.batch_summary_jobs
    DROP CONSTRAINT IF EXISTS check_batch_summary_jobs_stage;

ALTER TABLE public.batch_summary_jobs
    DROP COLUMN IF EXISTS stage;

ALTER TABLE public.book_summaries
    DROP COLUMN IF EXISTS summary_en;

COMMIT;
