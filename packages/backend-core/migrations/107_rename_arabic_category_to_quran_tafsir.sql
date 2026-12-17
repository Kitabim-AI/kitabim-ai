-- Rename legacy 'ئەرەبچە' book category (used for Quran/Tafsir books) to 'قۇرئان ۋە تەپسىر'
-- while preserving category order and deduplicating entries.
UPDATE books
SET categories = (
    SELECT ARRAY(
        SELECT mapped
        FROM (
            SELECT
                CASE
                    WHEN regexp_replace(btrim(cat, E' \t\r\n''"'), E'[\u200B-\u200D\uFEFF]', '', 'g') = 'ئەرەبچە'
                        THEN 'قۇرئان ۋە تەپسىر'
                    ELSE cat
                END AS mapped,
                MIN(ord) AS first_ord
            FROM unnest(books.categories) WITH ORDINALITY AS t(cat, ord)
            GROUP BY 1
        ) sub
        ORDER BY first_ord
    )
)
WHERE EXISTS (
    SELECT 1
    FROM unnest(books.categories) AS c(cat)
    WHERE regexp_replace(btrim(cat, E' \t\r\n''"'), E'[\u200B-\u200D\uFEFF]', '', 'g') = 'ئەرەبچە'
);
