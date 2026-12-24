-- Rollback for 138_add_book_title_author_en.sql

BEGIN;

ALTER TABLE public.books
    DROP COLUMN IF EXISTS author_en;

ALTER TABLE public.books
    DROP COLUMN IF EXISTS title_en;

COMMIT;
