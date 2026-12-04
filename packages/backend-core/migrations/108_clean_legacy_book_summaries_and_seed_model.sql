-- Migration: 108_clean_legacy_book_summaries_and_seed_model.sql
-- Description: Seed summary_gemini_model ('gemini-3.7-flash') in system_configs and clean retired
--              sections (Domain, Topic Coverage, Places/Orgs dumps, Keywords, English header labels,
--              and indexing preambles) from existing book_summaries.summary rows without clearing embeddings.
-- Author: Kitabim.AI
-- Date: 2026-12-01

BEGIN;

INSERT INTO public.system_configs (key, value, description, updated_at)
VALUES
    (
        'summary_gemini_model',
        'gemini-3.7-flash',
        'Gemini model used by summary_job to generate deep book-level Uyghur summaries (falls back to rag_gemini_chat_model if unset).',
        NOW()
    ),
    (
        'summary_max_chars',
        '3000000',
        'Maximum characters of concatenated book page text sent to the summary LLM before 40%/20%/40% sampling kicks in.',
        NOW()
    )
ON CONFLICT (key) DO NOTHING;

DO $$
DECLARE
    rec RECORD;
    raw_lines TEXT[];
    out_lines TEXT[];
    ent_lines TEXT[];
    ent_header TEXT;
    ln TEXT;
    clean_ln TEXT;
    hdr_prefix TEXT;
    hdr_sep TEXT;
    hdr_rest TEXT;
    preamble TEXT;
    first_sec_idx INT;
    idx INT;
    total_lines INT;
    sec_num INT;
    mode TEXT;
    cleaned TEXT;
BEGIN
    FOR rec IN
        SELECT book_id, summary
        FROM public.book_summaries
        WHERE summary IS NOT NULL AND btrim(summary) <> ''
    LOOP
        raw_lines := string_to_array(btrim(rec.summary), E'\n');
        total_lines := coalesce(array_length(raw_lines, 1), 0);
        IF total_lines = 0 THEN
            CONTINUE;
        END IF;

        -- 1. Find the first top-level numbered section line
        first_sec_idx := NULL;
        FOR idx IN 1..total_lines LOOP
            IF raw_lines[idx] ~ '^[ \t]*(#+\s*)?\*{0,2}[1-9]\.\s+' THEN
                first_sec_idx := idx;
                EXIT;
            END IF;
        END LOOP;

        -- Plain text summary with no numbered sections -> leave untouched
        IF first_sec_idx IS NULL THEN
            CONTINUE;
        END IF;

        out_lines := ARRAY[]::TEXT[];

        -- 2. Keep pre-section text ONLY if it is not a short LLM indexing preamble
        IF first_sec_idx > 1 THEN
            preamble := btrim(array_to_string(raw_lines[1:first_sec_idx - 1], E'\n'));
            IF preamble <> '' AND NOT (
                length(preamble) < 350 AND (
                    preamble ~ '[:：]$'
                    OR preamble ~ '(سېمانتىك ئىزدەش|ئىندېكسلاندى|ئىزدەشكە ئەلالاشتۇرۇلغان|تۆۋەندىكىچە|تۆۋەندىكىدەك|تۆۋەندىكىسى|كۇتۇپخانىچى|كۇتۇپخانا)'
                )
            ) THEN
                out_lines := raw_lines[1:first_sec_idx - 1] || ARRAY[''];
            END IF;
        END IF;

        -- 3. Line-by-line state machine (avoids POSIX multi-line regex mixed-greediness pitfalls)
        sec_num := 0;
        mode := 'keep';
        ent_header := '';
        ent_lines := ARRAY[]::TEXT[];

        FOR idx IN first_sec_idx..total_lines LOOP
            ln := raw_lines[idx];

            IF ln ~ '^[ \t]*---+[ \t]*$' THEN
                CONTINUE;
            END IF;

            IF ln ~ '^[ \t]*(#+\s*)?\*{0,2}[1-9]\.\s+' THEN
                -- Flush buffered entities section if non-empty
                IF mode = 'entities' AND coalesce(array_length(ent_lines, 1), 0) > 0 THEN
                    sec_num := sec_num + 1;
                    out_lines := array_append(
                        out_lines,
                        replace(ent_header, '__SEC_NUM__', sec_num::TEXT)
                    );
                    out_lines := out_lines || ent_lines || ARRAY[''];
                    ent_lines := ARRAY[]::TEXT[];
                END IF;

                hdr_prefix := substring(ln FROM '^([ \t]*(?:#+\s*)?\*{0,2})[1-9]\.\s+');
                hdr_sep := substring(ln FROM '^[ \t]*(?:#+\s*)?\*{0,2}[1-9]\.(\s+)');
                hdr_rest := regexp_replace(ln, '^[ \t]*(?:#+\s*)?\*{0,2}[1-9]\.\s+', '');

                -- Retired sections: Domain, Topic Coverage, Hypothetical Queries, Keywords
                IF hdr_rest ~* '(تۈرى\s*\(Domain\)|^\*{0,2}\s*تۈرى([:：\s*]|$)|\mDomain\M|مەزم[ۇو]ن\s+دائىرىسى|Topic\s+Coverage|تىپىك\s+سوئاللار|Hypothetical\s+Queries|ئاچقۇچلۇق\s+سۆزلەر|\mKeywords\M)' THEN
                    mode := 'skip';
                    CONTINUE;
                END IF;

                hdr_rest := btrim(regexp_replace(
                    hdr_rest,
                    '[ \t]*\((Overview|Concepts\s*&\s*Themes|Themes|Entities|People|Places|Organizations\s*&\s*Events|Topic\s*Coverage|Hypothetical\s*Queries|Keywords|Domain)\)',
                    '',
                    'gi'
                ));

                IF hdr_rest ~ 'شەخسلەر[،,]\s*ئورۇنلار[،,]\s*تەشكىلاتلار\s+ۋە\s+ۋەقەلەر' OR hdr_rest ~ 'مۇھىم شەخسلەر' THEN
                    mode := 'entities';
                    hdr_rest := regexp_replace(
                        hdr_rest,
                        'شەخسلەر[،,]\s*ئورۇنلار[،,]\s*تەشكىلاتلار\s+ۋە\s+ۋەقەلەر',
                        'مۇھىم شەخسلەر',
                        'g'
                    );
                    ent_header := coalesce(hdr_prefix, '') || '__SEC_NUM__.' || coalesce(hdr_sep, ' ') || hdr_rest;
                    ent_lines := ARRAY[]::TEXT[];
                    CONTINUE;
                END IF;

                mode := 'keep';
                sec_num := sec_num + 1;
                out_lines := array_append(
                    out_lines,
                    coalesce(hdr_prefix, '') || sec_num::TEXT || '.' || coalesce(hdr_sep, ' ') || hdr_rest
                );
                CONTINUE;
            END IF;

            IF mode = 'skip' THEN
                CONTINUE;
            END IF;

            clean_ln := regexp_replace(
                ln,
                '[ \t]*\((Overview|Concepts\s*&\s*Themes|Themes|Entities|People|Places|Organizations\s*&\s*Events|Topic\s*Coverage|Hypothetical\s*Queries|Keywords|Domain)\)',
                '',
                'gi'
            );

            IF mode = 'entities' THEN
                IF clean_ln ~ '^[ \t]*([-*•]\s*)?\*{0,2}(ئورۇنلار|تەشكىلاتلار\s+ۋە\s+ۋەقەلەر)\*{0,2}\s*[:：]' THEN
                    CONTINUE;
                END IF;
                clean_ln := regexp_replace(
                    clean_ln,
                    '^[ \t]*([-*•]\s*)?\*{0,2}شەخسلەر\*{0,2}\s*[:：]\*{0,2}[ \t]*',
                    ''
                );
                IF btrim(clean_ln) <> '' AND btrim(clean_ln) !~ '^([-*•]\s*)?(يوق\.?|ئېنىق شەخس يوق\.?|تىلغا ئېلىنمىغان\.?|—|-)$' THEN
                    ent_lines := array_append(ent_lines, clean_ln);
                END IF;
            ELSE
                out_lines := array_append(out_lines, clean_ln);
            END IF;
        END LOOP;

        IF mode = 'entities' AND coalesce(array_length(ent_lines, 1), 0) > 0 THEN
            sec_num := sec_num + 1;
            out_lines := array_append(
                out_lines,
                replace(ent_header, '__SEC_NUM__', sec_num::TEXT)
            );
            out_lines := out_lines || ent_lines;
        END IF;

        cleaned := btrim(regexp_replace(array_to_string(out_lines, E'\n'), E'\n{3,}', E'\n\n', 'g'));

        -- Safety guard: never overwrite a summary unless at least 1 kept section and >= 250 chars remain
        IF sec_num >= 1 AND length(cleaned) >= 250 AND cleaned IS DISTINCT FROM rec.summary THEN
            UPDATE public.book_summaries
            SET summary = cleaned
            WHERE book_id = rec.book_id;
        END IF;
    END LOOP;
END $$;

COMMIT;
