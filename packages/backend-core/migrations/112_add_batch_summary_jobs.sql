-- Migration 112: Add batch_summary_jobs table, books.summary_retry_count, and summary batch system configs

BEGIN;

CREATE TABLE IF NOT EXISTS batch_summary_jobs (
    id VARCHAR(64) PRIMARY KEY,
    gemini_batch_id VARCHAR(255) UNIQUE,
    book_ids VARCHAR(64)[] NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'submitting',
    gcs_input_uri TEXT,
    gcs_output_uri TEXT,
    total_books INT NOT NULL DEFAULT 0,
    processed_books INT NOT NULL DEFAULT 0,
    error TEXT,
    submitted_at TIMESTAMP WITH TIME ZONE,
    completed_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT check_batch_summary_jobs_status CHECK (
        status IN ('submitting', 'submitted', 'running', 'succeeded', 'failed', 'cancelled')
    )
);

CREATE INDEX IF NOT EXISTS idx_batch_summary_jobs_book_ids ON batch_summary_jobs USING GIN (book_ids);
CREATE INDEX IF NOT EXISTS idx_batch_summary_jobs_status ON batch_summary_jobs(status);

ALTER TABLE books
    ADD COLUMN IF NOT EXISTS summary_retry_count INT NOT NULL DEFAULT 0;

INSERT INTO public.system_configs (key, value, description, updated_at)
VALUES
    (
        'summary_batch_enabled',
        'true',
        'Globally enable/disable Gemini Batch API for book summary generation. Set to ''true'' to use Batch API (50% cost discount) or ''false'' for online real-time summary generation.',
        NOW()
    ),
    (
        'summary_batch_timeout_hours',
        '24',
        'Timeout threshold in hours after which a pending/running Gemini Batch API summary job is marked failed for retry.',
        NOW()
    ),
    (
        'summary_batch_max_retry_count',
        '3',
        'Maximum consecutive summary generation failures per book before automatic summary scanner retries pause.',
        NOW()
    )
ON CONFLICT (key) DO NOTHING;

COMMIT;
