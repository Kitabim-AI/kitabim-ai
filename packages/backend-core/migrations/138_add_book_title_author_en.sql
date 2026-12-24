-- Migration: 138_add_book_title_author_en.sql
-- Description: Add nullable English title (`title_en`) and Latin-script author (`author_en`)
--              columns to `public.books` for English UI display.
-- Author: Kitabim.AI
-- Date: 2026-12-23

BEGIN;

ALTER TABLE public.books
    ADD COLUMN IF NOT EXISTS title_en TEXT;

ALTER TABLE public.books
    ADD COLUMN IF NOT EXISTS author_en TEXT;

COMMIT;
