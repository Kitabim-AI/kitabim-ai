"""Unit tests for Uyghur Morphology-BM25 lemmatization, repository search, and Hybrid RRF."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from app.db.repositories.chunks_repository import (
    ChunksRepository,
    reset_bm25_index_ready_cache,
)
from app.services.rag.context import QueryContext
from app.services.rag.retrieval import (
    bm25_to_equiv_similarity,
    fuse_vector_and_bm25_rrf,
    vector_search,
)
from app.services.uyghur_bm25 import (
    UyghurBM25Lemmatizer,
    invalidate_uyghur_bm25_lemmatizer,
    lemmatize_bm25_query_async,
)


def _sample_lemmatizer() -> UyghurBM25Lemmatizer:
    lexical_headwords = {
        "ئات",
        "ۋەتەن",
        "تۇپراق",
        "چېدىر",
        "دۆلەت",
        "ئوغۇل",
        "تارىخ",
        "قاراڭغۇ",
        "تاغ",
        "شۆبە",
        "سىنىپ",
        "ئوقۇتقۇچى",
        "بەلگىلىمەك",
        "بەرمەك",
        "بارماق",
        "ئىنى",
        "پادىشاھ",
        "قارار",
    }
    personal_names = {
        "سەئىدخان",
        "بابۇر",
        "بەردى",  # Personal name homograph of finite past verb `بەردى` -> `بەرمەك`
        "ئىنىس",  # Personal name that must NOT hijack `ئىنىسى` -> `ئىنى`
    }
    words_extra = {
        "ئوغۇللار",
        "ئوغلى",
        "ئوغۇلنى",
        "دۆلەتلەر",
        "دۆلىتى",
        "تۇپراقلار",
        "تۇپرىقى",
        "ۋەتەنلەر",
        "ۋەتىنى",
        "ئاتلار",
        "ئېتى",
        "سىنىپلار",
        "سىنىپى",
        "ئىنىلەر",
        "ئىنىسى",
        "تارىخلار",
        "بەلگىلىگەن",
        "بەلگىلەش",
        "بەرگەن",
        "بېرىش",
        "بارغان",
    }
    lexicon = lexical_headwords | personal_names | words_extra
    return UyghurBM25Lemmatizer(lexicon, lexical_headwords, personal_names)


def test_lemmatize_query_vowel_raising_syncope_and_stopword_stripping():
    lem = _sample_lemmatizer()

    q1 = lem.lemmatize_query(
        "ھۇن دۆلىتىدە ئات، چېدىر ۋە ۋەتەن تۇپرىقى ھەققىدە نېمە دېيىلگەن؟"
    )
    assert q1 == "ھۇن دۆلەت ئات چېدىر ۋەتەن تۇپراق"

    # Deep plural+possessive collapses to shortest canonical stem `ئوغۇل` (matching `ئوغلى`)
    q2 = lem.lemmatize_query("سەئىدخاننىڭ ئوغۇللىرى ھەققىدە تارىختا نېمە دېيىلگەن؟")
    assert q2 == "سەئىدخان ئوغۇل تارىخ"

    # Negative-control meta-container framing (`بۇ كىتابتا ... ھەققىدە نېمە دېيىلگەن؟`)
    q_neg = lem.lemmatize_query("بۇ كىتابتا سەئىدخان ھەققىدە نېمە دېيىلگەن؟")
    assert q_neg == "سەئىدخان"

    # Pure stopword query returns empty string so BM25 skips lexical flooding
    assert lem.lemmatize_query("بۇ كىتابتا نېمە دېيىلگەن؟") == ""


def test_lemmatize_document_protects_headwords_dual_indexes_name_verbs_and_peels_oov():
    lem = _sample_lemmatizer()

    doc = lem.lemmatize_document(
        "بابۇر پادىشاھ غەزنەنى كىچىك ئىنىسى ناسىرغا بەردى. ئوقۇتقۇچى بەلگىلىدىڭلارمۇ؟ بەلگىلىدۇق.",
        section_title="بىرىنچى باب",
    )
    tokens = doc.split()
    # `بەردى` keeps personal name `بەردى` AND indexes verbal infinitive `بەرمەك`
    assert "بەردى" in tokens
    assert "بەرمەك" in tokens
    # `ئىنىسى` resolves to canonical dictionary headword `ئىنى`, NOT personal name `ئىنىس`
    assert "ئىنى" in tokens
    assert "ئىنىس" not in tokens
    # `قاراڭغۇ` / `ئوقۇتقۇچى` protected from false suffix stripping; dialogue verbs -> `بەلگىلىمەك`
    assert "ئوقۇتقۇچى" in tokens
    assert tokens.count("بەلگىلىمەك") == 2
    # OOV `غەزنەنى` peels outer accusative `-نى` -> `غەزنە`, matching query `غەزنىنى -> غەزنى غەزنە`
    assert "غەزنە" in tokens
    q_oov = lem.lemmatize_query("غەزنىنى كىمگە بېرىشنى قارار قىلغان؟")
    assert "غەزنە" in q_oov.split()
    assert "بەرمەك" in q_oov.split()


@pytest.mark.asyncio
async def test_lemmatize_bm25_query_async_matches_in_memory_lemmatizer():
    invalidate_uyghur_bm25_lemmatizer()
    lem = _sample_lemmatizer()

    session = AsyncMock()

    async def fake_execute(_sql, params=None):
        probes = set((params or {}).get("probes") or [])
        rows = []
        for p in probes:
            if p in lem.lexicon:
                rows.append((p, "words"))
            if p in lem.lexical_headwords:
                rows.append((p, "dict"))
            if p in lem.personal_names:
                rows.append((p, "names"))
        res = MagicMock()
        res.fetchall.return_value = rows
        return res

    session.execute = AsyncMock(side_effect=fake_execute)

    query = "قاراڭغۇ تاغ شۆبە سىنىپىغا ئوقۇتقۇچى بەلگىلەش توغرىسىدا نېمە دېيىلگەن؟"
    online_q = await lemmatize_bm25_query_async(session, query)
    assert online_q == lem.lemmatize_query(query)
    assert online_q == "قاراڭغۇ تاغ شۆبە سىنىپ ئوقۇتقۇچى بەلگىلىمەك"


def test_fuse_vector_and_bm25_rrf_boosts_consensus_and_rescues_bm25_only_hits():
    vec = [
        {
            "book_id": "b1",
            "page_number": 5,
            "chunk_index": 0,
            "text": "v1",
            "similarity": 0.71,
        },
        {
            "book_id": "b1",
            "page_number": 9,
            "chunk_index": 1,
            "text": "shared",
            "similarity": 0.69,
        },
    ]
    bm25 = [
        {
            "book_id": "b1",
            "page_number": 9,
            "chunk_index": 1,
            "text": "shared",
            "bm25_score": 24.0,
        },
        {
            "book_id": "b2",
            "page_number": 10,
            "chunk_index": 0,
            "text": "dialogue_rescue",
            "bm25_score": 29.4,
        },
    ]

    fused = fuse_vector_and_bm25_rrf(vec, bm25, top_k=5)
    assert len(fused) == 3
    # Consensus hit (`b1` p.9) ranked #2 in vec + #1 in BM25 jumps to #1 overall
    assert (fused[0]["book_id"], fused[0]["page_number"]) == ("b1", 9)
    assert fused[0]["rrf_score"] > fused[1]["rrf_score"]
    # BM25-only dialogue rescue (`b2` p.10) gets a calibrated cosine-equivalent similarity >= 0.58
    rescued = next(c for c in fused if c["book_id"] == "b2")
    assert rescued["similarity"] == bm25_to_equiv_similarity(29.4)
    assert rescued["similarity"] >= 0.58


@pytest.mark.asyncio
async def test_chunks_repository_bm25_search_gracefully_skips_when_index_absent():
    reset_bm25_index_ready_cache()
    session = AsyncMock()
    probe_res = MagicMock()
    probe_res.scalar.return_value = False
    session.execute.return_value = probe_res

    repo = ChunksRepository(session)
    rows = await repo.bm25_search("سەئىدخان ئوغۇل", book_ids=["b1"], limit=10)
    assert rows == []
    reset_bm25_index_ready_cache()


@pytest.mark.asyncio
async def test_vector_search_fuses_bm25_when_config_enabled():
    ctx = MagicMock(spec=QueryContext)
    ctx.session = AsyncMock()
    ctx.question = "ئوقۇتقۇچى بەلگىلەش توغرىسىدا نېمە دېيىلگەن؟"
    ctx.enriched_question = None
    ctx.query_vector = [0.1] * 3072
    ctx.is_global = True
    ctx.character_categories = []

    mock_chunks_repo = AsyncMock()
    mock_chunks_repo.similarity_search = AsyncMock(
        return_value=[
            {
                "book_id": "b1",
                "page_number": 3,
                "chunk_index": 0,
                "text": "Vector hit",
                "title": "Book 1",
                "volume": None,
                "author": "Author 1",
                "similarity": 0.68,
            }
        ]
    )
    mock_chunks_repo.bm25_search = AsyncMock(
        return_value=[
            {
                "book_id": "b2",
                "page_number": 10,
                "chunk_index": 0,
                "text": "Dialogue verb BM25 hit",
                "title": "Mehrigiyah",
                "volume": None,
                "author": "Author 2",
                "bm25_score": 29.4,
            }
        ]
    )

    with (
        patch("app.core.providers.get_vector_store", return_value=mock_chunks_repo),
        patch("app.services.rag.retrieval.cache_service.get", return_value=None),
        patch("app.services.rag.retrieval.cache_service.set", new_callable=AsyncMock),
        patch(
            "app.services.uyghur_bm25.lemmatize_bm25_query_async",
            new=AsyncMock(return_value="ئوقۇتقۇچى بەلگىلىمەك"),
        ),
        patch(
            "app.db.repositories.system_configs_repository.SystemConfigsRepository"
        ) as mock_cfg_cls,
    ):

        async def fake_get_val(key: str, default: str = "") -> str:
            if key == "rag_morphology_bm25_enabled":
                return "true"
            if key == "rag_morphology_bm25_top_k":
                return "20"
            return default

        mock_cfg_cls.return_value.get_value = AsyncMock(side_effect=fake_get_val)

        results = await vector_search(
            ctx,
            book_ids=None,
            query_text=ctx.question,
        )

    assert len(results) == 2
    assert {r["book_id"] for r in results} == {"b1", "b2"}
    assert all(r.get("rrf_score", 0.0) > 0 for r in results)
    mock_chunks_repo.bm25_search.assert_awaited_once()
