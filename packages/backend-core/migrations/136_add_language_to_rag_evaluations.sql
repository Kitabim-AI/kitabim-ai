-- Track response/UI language ('ug' | 'en') on rag_evaluations so verified answer
-- caching, homepage featured questions, and sample-answer caches stay isolated
-- per language.
ALTER TABLE rag_evaluations
    ADD COLUMN IF NOT EXISTS language VARCHAR(8) NOT NULL DEFAULT 'ug';

CREATE INDEX IF NOT EXISTS ix_rag_evaluations_language
    ON rag_evaluations (language);
