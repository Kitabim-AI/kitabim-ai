-- Migration: 137_add_summary_en_and_polish_stage.sql
-- Description: Add nullable English translation column `summary_en` to `book_summaries`,
--              add `stage` ('draft' | 'polish') to `batch_summary_jobs` for 2-pass
--              summary generation (Draft -> Uyghur Copy-Edit + English Translation),
--              and seed `summary_editor_model` ('gemini-4-carbon') + `summary_editor_enabled`.
-- Author: Kitabim.AI
-- Date: 2026-12-23

BEGIN;

ALTER TABLE public.book_summaries
    ADD COLUMN IF NOT EXISTS summary_en TEXT;

ALTER TABLE public.batch_summary_jobs
    ADD COLUMN IF NOT EXISTS stage VARCHAR(20) NOT NULL DEFAULT 'draft';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'check_batch_summary_jobs_stage'
    ) THEN
        ALTER TABLE public.batch_summary_jobs
            ADD CONSTRAINT check_batch_summary_jobs_stage
            CHECK (stage IN ('draft', 'polish'));
    END IF;
END $$;

INSERT INTO public.system_configs (key, value, description, updated_at)
VALUES
    (
        'summary_editor_enabled',
        'true',
        'When true, runs a second-pass literary copy-edit (natural modern Uyghur) and faithful English translation after summary draft generation.',
        NOW()
    ),
    (
        'summary_editor_model',
        'gemini-4-carbon',
        'Most capable Gemini model used for Pass 2 book summary Uyghur copy-editing and English translation (runs via Gemini Batch API when summary_batch_enabled=true).',
        NOW()
    )
ON CONFLICT (key) DO NOTHING;

COMMIT;
