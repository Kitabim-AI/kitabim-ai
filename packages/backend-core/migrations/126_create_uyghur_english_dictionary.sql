-- Migration: 126_create_uyghur_english_dictionary.sql
-- Description: Create uyghur_english_dictionary table
-- Date: 2026-12-13

BEGIN;

CREATE TABLE IF NOT EXISTS public.uyghur_english_dictionary (
    id           SERIAL PRIMARY KEY,
    uyghur       character varying(500) NOT NULL,
    english      TEXT NOT NULL,
    letter_group character varying(10) NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_uyghur_english_dictionary_uyghur
    ON public.uyghur_english_dictionary (uyghur);

CREATE INDEX IF NOT EXISTS idx_uyghur_english_dictionary_letter_group
    ON public.uyghur_english_dictionary (letter_group);

CREATE INDEX IF NOT EXISTS idx_uyghur_english_dictionary_uyghur_trgm
    ON public.uyghur_english_dictionary USING gin (uyghur public.gin_trgm_ops);

COMMIT;
