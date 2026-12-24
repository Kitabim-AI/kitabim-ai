DROP INDEX IF EXISTS ix_rag_evaluations_language;

ALTER TABLE rag_evaluations
    DROP COLUMN IF EXISTS language;
