"""Morphology-aware Uyghur BM25 lemmatizer for PostgreSQL `pg_textsearch`.

Transforms Uyghur literary & historical chunks (`chunks.bm25_text`) and user search
queries into canonical root-lemma space so `pg_textsearch` (`USING bm25`) bridges:
  - Regressive vowel raising (`ئات -> ئېتىمنى`, `ۋەتەن -> ۋەتىنىمدىن`, `بەرمەك -> بېرىش`)
  - Syncope (`ئوغۇل -> ئوغلى / ئوغۇللىرى`) & consonant assimilation (`تەگمەك -> تەككەندەك`)
  - Finite verb, converb, participle & verbal-noun conjugations (`بەلگىلەش <-> بەلگىلىدىڭلارمۇ`)
  - Personal-name / finite-verb homographs (`بەردى -> بەردى بەرمەك`)
  - OOV proper-noun outer-case peeling (`غەزنىنى <-> غەزنەنى -> غەزنە`)
  - Interrogative, postpositional & meta-container query stopword stripping (`كىتابتا`, `ھەققىدە`, `نېمە`, `دېيىلگەن`)
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Collection, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.uyghur_morphology import (
    MorphRequirement,
    analyze_uyghur_word,
    collect_lexicon_probes,
    extract_verified_lemmas,
    is_clean_uyghur_word,
)
from app.utils.text import normalize_section_title, normalize_uyghur_chars

BM25_CHUNKS_INDEX_NAME = "idx_chunk_bm25_text"

_TOKEN_RE = re.compile(
    r"[\u0621-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF\u200C\u200D]+|[0-9]{2,4}"
)

# Surface interrogatives, postpositions, conjunctions & meta-question words stripped
# BEFORE lemmatization so postpositions like `ھەققىدە` do not collide with noun `ھەق`
# and meta-locatives (`كىتابتا`, `روماندا`) do not flood negative-control book queries.
QUERY_SURFACE_STOPWORDS: frozenset[str] = frozenset(
    {
        "كىم",
        "كىملەر",
        "كىمنىڭ",
        "كىمگە",
        "كىمدىن",
        "نېمە",
        "نېمىلەر",
        "نېمىشقا",
        "نېمىگە",
        "نىمە",
        "قايسى",
        "قانداق",
        "قەيەر",
        "قەيەردە",
        "قەيەرگە",
        "قەيەردىن",
        "قاچان",
        "قانچە",
        "نەچچە",
        "قېنى",
        "ھەققىدە",
        "ھەققىدىكى",
        "توغرىسىدا",
        "توغرىسىدىكى",
        "تەرىپىدىن",
        "ئۈچۈن",
        "بىلەن",
        "ۋە",
        "ياكى",
        "ھەم",
        "ھەمدە",
        "لېكىن",
        "ئەمما",
        "بىراق",
        "چۈنكى",
        "شۇڭا",
        "بويىچە",
        "ئىچىدە",
        "ئۈستىدە",
        "ئاستىدا",
        "كېيىن",
        "بۇرۇن",
        "ئىكەن",
        "ئىدى",
        "ئەمەس",
        "بار",
        "يوق",
        "بىر",
        "بۇ",
        "شۇ",
        "ئۇ",
        "مۇشۇ",
        "ئاشۇ",
        "مەن",
        "سەن",
        "بىز",
        "سىز",
        "سىلەر",
        "ئۇلار",
        "بۇلار",
        "شۇلار",
        "دېگەن",
        "دېيىلگەن",
        "دەيدۇ",
        "بولغان",
        "بولۇپ",
        "بولىدۇ",
        "قىلغان",
        "قىلىپ",
        "قىلىنغان",
        # Meta-container locatives used in Reader/Chat framing ("in this book/novel/work/page...")
        "كىتابتا",
        "كىتابتىكى",
        "كىتابلاردا",
        "روماندا",
        "روماندىكى",
        "ئەسەردە",
        "ئەسەردىكى",
        "بەتتە",
        "بەتتىكى",
        "بۆلەكتە",
    }
)

# Light-verb / pronoun base lemmas dropped at query time AFTER lemmatization
QUERY_LEMMA_STOPWORDS: frozenset[str] = frozenset(
    {
        "بولماق",
        "قىلماق",
        "دېمەك",
        "دېيىلمەك",
        "ئىكەن",
        "ئىدى",
        "ئۇ",
        "بۇ",
        "شۇ",
        "مۇشۇ",
        "ئاشۇ",
        "مەن",
        "سەن",
        "بىز",
        "سىز",
        "سىلەر",
    }
)

_FRONT_VOWELS: frozenset[str] = frozenset("ەېۆۈ")
_LEXICON_TTL_SECONDS = 3600.0
_MAX_TOKEN_CACHE_SIZE = 250000


class UyghurBM25Lemmatizer:
    """Bounded-cache morphological lemmatizer for `pg_textsearch` BM25 documents and queries."""

    def __init__(
        self,
        lexicon: Collection[str],
        lexical_headwords: Collection[str] = (),
        personal_names: Collection[str] = (),
        *,
        max_cache_size: int = _MAX_TOKEN_CACHE_SIZE,
    ) -> None:
        self.lexicon: set[str] = lexicon if isinstance(lexicon, set) else set(lexicon)
        self.lexical_headwords: set[str] = (
            lexical_headwords
            if isinstance(lexical_headwords, set)
            else set(lexical_headwords)
        )
        self.personal_names: set[str] = (
            personal_names if isinstance(personal_names, set) else set(personal_names)
        )
        self._max_cache_size = max(0, int(max_cache_size))
        self._doc_cache: dict[str, str] = {}
        self._query_cache: dict[str, str] = {}

    def _lemmatize_token(self, raw_tok: str, *, is_query: bool) -> list[str]:
        if raw_tok.isdigit():
            return [raw_tok]

        w = normalize_uyghur_chars(raw_tok).strip("\u200c\u200d")
        if len(w) < 2:
            return []

        if is_query and w in QUERY_SURFACE_STOPWORDS:
            return []

        if not is_clean_uyghur_word(w):
            return [w]

        # 1. Canonical dictionary / history headwords (`قاراڭغۇ`, `ئوقۇتقۇچى`, `ئىنى`)
        if w in self.lexical_headwords:
            if is_query and w in QUERY_LEMMA_STOPWORDS:
                return []
            return [w]

        # 2. Personal names (`سەئىدخان`, `بەردى`, `تۇردى`):
        # Traditional Uyghur names include finite verb forms (`بەردى`, `كەلدى`, `تۇرسۇن`).
        # Keep the name token AND include any verified verbal infinitive (`بەرمەك`) so
        # verb queries match conjugated verbs without breaking person-name searches.
        if w in self.personal_names:
            lemmas = extract_verified_lemmas(w, self.lexicon)
            verb_lemmas = [
                lm
                for lm in lemmas
                if lm != w
                and lm.endswith(("ماق", "مەك"))
                and lm in self.lexical_headwords
                and not (is_query and lm in QUERY_LEMMA_STOPWORDS)
            ][:1]
            return [w, *verb_lemmas] if verb_lemmas else [w]

        lemmas = extract_verified_lemmas(w, self.lexicon)
        non_self = [lm for lm in lemmas if lm != w]

        if non_self:
            # Prefer canonical `dictionary / history_dictionary` headwords (avoiding
            # `names_dictionary` false collisions like `ئىنىسى` -> given name `ئىنىس`),
            # then shortest stem length (`ئوغۇللىرى` -> `ئوغۇل`), keeping up to 2 tied
            # homographs (`بېرىش` -> `بارماق` & `بەرمەك`).
            head_matches = [lm for lm in non_self if lm in self.lexical_headwords]
            pool = head_matches if head_matches else non_self

            def _stem_len(lm: str) -> int:
                return (
                    len(lm) - 3
                    if lm.endswith(("ماق", "مەك")) and len(lm) > 4
                    else len(lm)
                )

            min_len = min(_stem_len(lm) for lm in pool)
            best = [
                lm
                for lm in pool
                if _stem_len(lm) == min_len
                and not (is_query and lm in QUERY_LEMMA_STOPWORDS)
            ][:2]
            return best

        if w in self.lexicon:
            if is_query and w in QUERY_LEMMA_STOPWORDS:
                return []
            return [w]

        # 3. OOV Proper-Noun & Raised-Stem Fallback:
        # Peel pure outer nominal case (`سەئىدخاننىڭ -> سەئىدخان`, `غەزنىنى -> غەزنى + غەزنە`).
        if len(w) >= 5:
            reqs = [
                req
                for req in analyze_uyghur_word(w)
                if req.rule.startswith("Case(")
                and "+" not in req.rule
                and req.rule != "Case(nom)"
                and len(req.root) >= 4
                and req.root != w
            ]
            if reqs:
                base_stem = reqs[0].root
                oov_best = [base_stem]
                if base_stem.endswith("ى"):
                    unraised = base_stem[:-1] + (
                        "ە" if any(ch in _FRONT_VOWELS for ch in base_stem) else "ا"
                    )
                    if any(r.root == unraised for r in reqs):
                        oov_best.append(unraised)
                return oov_best if is_query else [w, *oov_best]

        return [w]

    def _transform_tokens(self, text_value: str, *, is_query: bool) -> str:
        if not text_value:
            return ""
        out: list[str] = []
        cache = self._query_cache if is_query else self._doc_cache
        use_cache = self._max_cache_size > 0
        if use_cache and len(cache) >= self._max_cache_size:
            cache.clear()

        for m in _TOKEN_RE.finditer(text_value):
            tok = m.group(0)
            cached = cache.get(tok) if use_cache else None
            if cached is None:
                pieces = self._lemmatize_token(tok, is_query=is_query)
                cached = " ".join(pieces)
                if use_cache:
                    cache[tok] = cached
            if cached:
                out.append(cached)
        return " ".join(out)

    def lemmatize_document(
        self,
        text_value: Optional[str],
        *,
        section_title: Optional[str] = None,
    ) -> str:
        """Build space-separated root-lemma text for `chunks.bm25_text`."""
        body = (text_value or "").strip()
        if not body:
            return ""

        s_clean = (section_title or "").strip()
        if s_clean:
            s_norm = normalize_section_title(s_clean)
            head_norm = normalize_section_title(body[:140])
            if s_norm and s_norm not in head_norm:
                body = f"{s_clean}\n{body}"

        return self._transform_tokens(body, is_query=False)

    def lemmatize_query(self, query: Optional[str]) -> str:
        """Build stopword-filtered root-lemma query string for `to_bm25query(...)`.

        Returns `""` if the query contains only generic stopwords/meta-framing so
        callers skip lexical BM25 cleanly rather than matching stopwords.
        """
        return self._transform_tokens((query or "").strip(), is_query=True)


# ── Process-Level Bulk Cache (Worker Chunking & Backfill Scripts) ─────────────

_bulk_lemmatizer: Optional[UyghurBM25Lemmatizer] = None
_bulk_loaded_at: float = 0.0
_bulk_lock = asyncio.Lock()


def invalidate_uyghur_bm25_lemmatizer() -> None:
    """Clear the cached bulk `UyghurBM25Lemmatizer` instance."""
    global _bulk_lemmatizer, _bulk_loaded_at
    _bulk_lemmatizer = None
    _bulk_loaded_at = 0.0


async def load_full_bm25_lemmatizer(session: AsyncSession) -> UyghurBM25Lemmatizer:
    """Load the full unified Uyghur lexicon (`words + dictionary + history + names`) from DB."""
    words_res = await session.execute(text("SELECT word FROM words"))
    words_set = {str(r[0]) for r in words_res.fetchall() if r[0]}

    dict_res = await session.execute(
        text("SELECT word FROM dictionary WHERE position(' ' in word) = 0")
    )
    dict_set = {normalize_uyghur_chars(str(r[0])) for r in dict_res.fetchall() if r[0]}

    hist_res = await session.execute(
        text("SELECT term FROM history_dictionary WHERE position(' ' in term) = 0")
    )
    hist_set = {normalize_uyghur_chars(str(r[0])) for r in hist_res.fetchall() if r[0]}

    names_res = await session.execute(
        text("SELECT name FROM names_dictionary WHERE position(' ' in name) = 0")
    )
    names_set = {
        normalize_uyghur_chars(str(r[0])) for r in names_res.fetchall() if r[0]
    }

    lexical_headwords = dict_set | hist_set
    lexicon = words_set | lexical_headwords | names_set
    return UyghurBM25Lemmatizer(lexicon, lexical_headwords, names_set)


async def get_uyghur_bm25_lemmatizer(session: AsyncSession) -> UyghurBM25Lemmatizer:
    """Return a TTL-cached full-lexicon `UyghurBM25Lemmatizer` for bulk chunk indexing."""
    global _bulk_lemmatizer, _bulk_loaded_at
    now = time.monotonic()
    if _bulk_lemmatizer is not None and (now - _bulk_loaded_at) < _LEXICON_TTL_SECONDS:
        return _bulk_lemmatizer

    async with _bulk_lock:
        now = time.monotonic()
        if (
            _bulk_lemmatizer is not None
            and (now - _bulk_loaded_at) < _LEXICON_TTL_SECONDS
        ):
            return _bulk_lemmatizer
        _bulk_lemmatizer = await load_full_bm25_lemmatizer(session)
        _bulk_loaded_at = time.monotonic()
        return _bulk_lemmatizer


# ── Zero-RAM Online Query Lemmatization (Backend RAG Requests) ────────────────


async def lemmatize_bm25_query_async(
    session: AsyncSession,
    query: Optional[str],
) -> str:
    """Lemmatize a single search query using a <1 ms targeted B-tree probe query.

    Avoids loading 1.47M words (~130 MB RAM per Uvicorn worker) into API processes
    while producing identical output to `UyghurBM25Lemmatizer.lemmatize_query` and
    reflecting newly added dictionary/root words immediately.
    """
    raw = (query or "").strip()
    if not raw:
        return ""

    # Fast path if this process already loaded the full bulk lemmatizer
    if (
        _bulk_lemmatizer is not None
        and (time.monotonic() - _bulk_loaded_at) < _LEXICON_TTL_SECONDS
    ):
        return _bulk_lemmatizer.lemmatize_query(raw)

    reqs_by_word: dict[str, list[MorphRequirement]] = {}
    probes: set[str] = set()
    has_candidate_tokens = False

    for m in _TOKEN_RE.finditer(raw):
        tok = m.group(0)
        if tok.isdigit():
            has_candidate_tokens = True
            continue
        w = normalize_uyghur_chars(tok).strip("\u200c\u200d")
        if len(w) < 2 or w in QUERY_SURFACE_STOPWORDS:
            continue
        has_candidate_tokens = True
        if not is_clean_uyghur_word(w):
            continue
        probes.add(w)
        if w not in reqs_by_word:
            reqs = analyze_uyghur_word(w)
            reqs_by_word[w] = reqs
            for req in reqs:
                probes.add(req.root)

    if not has_candidate_tokens:
        return ""

    probes.update(collect_lexicon_probes(reqs_by_word))
    if not probes:
        return UyghurBM25Lemmatizer((), (), (), max_cache_size=0).lemmatize_query(raw)

    probe_list = list(probes)
    res = await session.execute(
        text(
            """
            SELECT word AS entry, 'words' AS src FROM words WHERE word = ANY(:probes)
            UNION ALL
            SELECT word AS entry, 'dict' AS src FROM dictionary WHERE word = ANY(:probes)
            UNION ALL
            SELECT term AS entry, 'hist' AS src FROM history_dictionary WHERE term = ANY(:probes)
            UNION ALL
            SELECT name AS entry, 'names' AS src FROM names_dictionary WHERE name = ANY(:probes)
            """
        ),
        {"probes": probe_list},
    )

    lexicon: set[str] = set()
    lexical_headwords: set[str] = set()
    personal_names: set[str] = set()
    for entry, src in res.fetchall():
        if not entry:
            continue
        norm_entry = normalize_uyghur_chars(str(entry))
        lexicon.add(norm_entry)
        if src in ("dict", "hist"):
            lexical_headwords.add(norm_entry)
        elif src == "names":
            personal_names.add(norm_entry)

    mini_lemmatizer = UyghurBM25Lemmatizer(
        lexicon,
        lexical_headwords,
        personal_names,
        max_cache_size=0,
    )
    return mini_lemmatizer.lemmatize_query(raw)
