"""Shared retrieval primitives used across RAG handlers and agent tools.

All I/O-backed retrieval helpers live here — no LLM calls, no prompt logic.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import select

from app.core import cache_config
from app.core.config import settings
from app.core.i18n import t
from app.db.models import Book
from app.services.cache_service import cache_service
from app.utils.observability import log_json

if TYPE_CHECKING:
    from app.services.rag.context import QueryContext

logger = logging.getLogger("app.rag.retrieval")


# ---------------------------------------------------------------------------
# Level-1 cache: query embedding
# ---------------------------------------------------------------------------


async def embed_query(query: str, ctx: "QueryContext") -> List[float]:
    """Embed *query* with Level-1 cache (shared across all RAG handlers) and request-local cache.

    Returns an empty list on any failure — callers must handle the empty-vector
    case (usually by returning no results rather than crashing).
    """
    query_stripped = query.strip()

    # 1. Request-local memory cache check
    local_cache = getattr(ctx, "_query_embeddings", None)
    if local_cache is None:
        local_cache = {}
        ctx._query_embeddings = local_cache

    if query_stripped in local_cache:
        return local_cache[query_stripped]

    # 2. Redis/External API check (v2 hash namespace includes asymmetric QA query prefix + model)
    embeddings_obj = getattr(ctx, "embeddings", None)
    emb_model_name = getattr(embeddings_obj, "model_name", None)
    hash_input = (
        f"v2:{emb_model_name}:{query_stripped}"
        if isinstance(emb_model_name, str) and emb_model_name
        else f"v2:{query_stripped}"
    )
    q_hash = hashlib.md5(hash_input.encode(), usedforsecurity=False).hexdigest()
    emb_cache_key = cache_config.KEY_RAG_EMBEDDING.format(hash=q_hash)
    try:
        vector = await cache_service.get(emb_cache_key)
        if not vector:
            embeddings = getattr(ctx, "embeddings", None)
            if not embeddings:
                log_json(
                    logger,
                    logging.WARNING,
                    "No embeddings provider configured on QueryContext",
                )
                return []
            vector = await embeddings.aembed_query(query)
            if vector:
                await cache_service.set(
                    emb_cache_key, vector, ttl=settings.cache_ttl_rag_query
                )
        if vector:
            local_cache[query_stripped] = vector
        return vector or []
    except Exception as exc:
        log_json(logger, logging.WARNING, "Embedding failed", error=str(exc))
        return []


# ---------------------------------------------------------------------------
# Level-2 cache: pgvector similarity search
# ---------------------------------------------------------------------------


async def exact_phrase_chunk_search(
    chunks_repo,
    phrases: List[str],
    book_ids: Optional[List[str]],
    categories: Optional[List[str]],
    limit: int,
) -> List[dict]:
    """Keyword-only exact-phrase retrieval — the phrase-search-intent leg
    (see keyword-search-rework-plan.md Phase 1). No vector or graph fusion:
    phrase mode is keyword-only by design.

    Multiple phrases are ANDed together (a result must contain all of them),
    per the resolved decision on multi-phrase queries. The AND runs in the
    database as one query (keyword_search's and_phrases), so the limit applies
    after matching every phrase — intersecting each phrase's own top-N in
    Python missed pages, and running the per-phrase queries concurrently on
    one session isn't allowed by asyncpg.
    """
    if not phrases:
        return []

    kwargs = {}
    if len(phrases) > 1:
        kwargs["and_phrases"] = list(phrases[1:])
    matched = await chunks_repo.keyword_search(
        phrase=phrases[0],
        book_ids=book_ids,
        categories=categories,
        limit=limit,
        **kwargs,
    )
    matched = sorted(matched, key=lambda c: c.get("rank", 0.0), reverse=True)
    return matched[:limit]


# Fallback default when the rag_keyword_top_k system_config row is missing —

# mirrors _EXACT_PHRASE_DEFAULT_LIMIT in chat/orchestrator.py; kept as a
# separate constant since this module has no dependency on orchestrator.py.
_AGENT_KEYWORD_SEARCH_DEFAULT_LIMIT = 10


async def agent_keyword_search(
    ctx: "QueryContext",
    phrase: str,
    book_ids: Optional[List[str]],
) -> List[dict]:
    """Keyword-leg assist for the ADK retrieval agent's search_keyword_phrase
    tool (see agent/tools.py).

    Unlike exact_phrase_chunk_search (the pre-agent quoted-phrase gate in
    phrase_intent.py, which runs standalone with no vector fusion and never
    reaches the agent loop), this is called *by* the agent alongside
    search_chunks for ordinary questions — the agent decides, per question,
    whether a specific named term is worth a lexical-match check. Reuses the
    same ChunksRepository.keyword_search leg (phraseto_tsquery phrase match,
    same work_mem/statement_timeout guards) and the same rag_keyword_top_k
    cap as the quoted-phrase gate, so a misused (e.g. too-generic) phrase
    argument still can't flood or time out — see
    docs/feature/graph-rag-with-GDS/keyword-search-rework-plan.md.
    """
    phrase = phrase.strip()
    if not phrase:
        return []
    # An explicit empty list is the agent's documented "broaden to the whole
    # library" signal (agent/prompts.py: "broaden by calling search_chunks
    # with an empty book_ids list to search the entire library") after a
    # scoped search or book-discovery step came up empty — treat it as an
    # unscoped search rather than silently returning nothing.
    if book_ids is not None and not book_ids:
        book_ids = None

    from app.core.providers import get_vector_store
    from app.db.repositories.system_configs_repository import SystemConfigsRepository

    configs_repo = SystemConfigsRepository(ctx.session)
    rag_keyword_top_k_str = await configs_repo.get_value(
        "rag_keyword_top_k", str(_AGENT_KEYWORD_SEARCH_DEFAULT_LIMIT)
    )
    try:
        rag_keyword_top_k = int(rag_keyword_top_k_str)
    except ValueError:
        rag_keyword_top_k = _AGENT_KEYWORD_SEARCH_DEFAULT_LIMIT

    # Own session: keyword_search runs SET LOCAL work_mem/statement_timeout,
    # which on ctx.session would stay in force for every later query in this
    # turn's transaction (e.g. the agent's next vector search). Read the
    # factory at call time — it is None until init_db() runs at startup.
    from app.db import session as db_session

    async with db_session.async_session_factory() as keyword_session:
        return await get_vector_store(keyword_session).keyword_search(
            phrase=phrase,
            book_ids=book_ids,
            categories=ctx.character_categories or None,
            limit=rag_keyword_top_k,
        )


def select_balanced_chunks(
    per_book_results: List[List[dict]], top_k: int
) -> List[dict]:
    """Pick at most *top_k* chunks from several books' search results.

    Each book is guaranteed its best min(3, max(1, top_k // n_books)) chunks,
    so a "compare A, B and C" question still sees every book; the remaining
    slots go to the best chunks overall, whichever book they come from. With
    more books than slots, the books with the strongest matches win. Returned
    sorted by similarity, best first.
    """
    books = list(per_book_results)
    if not books or top_k <= 0:
        return []

    def sim(c: dict) -> float:
        return c.get("similarity", c.get("bm25_score", 0.0))

    floor = min(3, max(1, top_k // len(books)))
    ranked = [sorted(r, key=sim, reverse=True) for r in books]
    guaranteed = sorted((c for r in ranked for c in r[:floor]), key=sim, reverse=True)
    if len(guaranteed) >= top_k:
        return guaranteed[:top_k]
    rest = sorted((c for r in ranked for c in r[floor:]), key=sim, reverse=True)
    picked = guaranteed + rest[: top_k - len(guaranteed)]
    picked.sort(key=sim, reverse=True)
    return picked


_RRF_DEFAULT_K = 60


def bm25_to_equiv_similarity(bm25_score: float) -> float:
    """Map a positive `pg_textsearch` BM25 magnitude into `[0.45, 0.85]` cosine-equivalent
    scale so BM25-only hits (dialogue verbs or newly healed unembedded books) satisfy
    downstream saturation (`0.58`) and context-switch (`0.55`) checks cleanly."""
    if bm25_score <= 0.0:
        return 0.0
    return round(min(0.85, 0.45 + 0.40 * (bm25_score / (bm25_score + 12.0))), 4)


def fuse_vector_and_bm25_rrf(
    vector_chunks: List[dict],
    bm25_chunks: List[dict],
    top_k: int,
    *,
    rrf_k: int = _RRF_DEFAULT_K,
) -> List[dict]:
    """Fuse `pgvector` and `pg_textsearch` Morphology-BM25 chunk lists via Reciprocal Rank Fusion."""
    if not bm25_chunks:
        return list(vector_chunks)[:top_k]
    if top_k <= 0:
        return []

    def _chunk_key(c: dict) -> tuple[str, int, int]:
        page = (
            c.get("page_number")
            if c.get("page_number") is not None
            else c.get("page", 0)
        )
        cidx = c.get("chunk_index") if c.get("chunk_index") is not None else -1
        return (str(c.get("book_id") or ""), int(page or 0), int(cidx))

    merged: dict[tuple[str, int, int], dict] = {}
    rrf_scores: dict[tuple[str, int, int], float] = {}

    for rank, vc in enumerate(vector_chunks, start=1):
        key = _chunk_key(vc)
        entry = dict(vc)
        entry["similarity"] = float(vc.get("similarity", 0.0) or 0.0)
        merged[key] = entry
        rrf_scores[key] = rrf_scores.get(key, 0.0) + 1.0 / (rrf_k + rank)

    for rank, bc in enumerate(bm25_chunks, start=1):
        key = _chunk_key(bc)
        bm25_mag = float(bc.get("bm25_score", 0.0) or 0.0)
        equiv_sim = bm25_to_equiv_similarity(bm25_mag)
        if key in merged:
            existing = merged[key]
            existing["bm25_score"] = round(bm25_mag, 4)
            existing["similarity"] = max(
                float(existing.get("similarity", 0.0)), equiv_sim
            )
        else:
            entry = dict(bc)
            entry["bm25_score"] = round(bm25_mag, 4)
            entry["similarity"] = equiv_sim
            merged[key] = entry
        rrf_scores[key] = rrf_scores.get(key, 0.0) + 1.0 / (rrf_k + rank)

    ordered_keys = sorted(
        merged.keys(),
        key=lambda k: (
            rrf_scores[k],
            float(merged[k].get("similarity", 0.0)),
            float(merged[k].get("bm25_score", 0.0)),
        ),
        reverse=True,
    )[:top_k]

    fused: List[dict] = []
    for k in ordered_keys:
        item = merged[k]
        item["rrf_score"] = round(rrf_scores[k], 6)
        fused.append(item)
    return fused


async def vector_search(
    ctx: "QueryContext",
    book_ids: Optional[List[str]],
    query_vector: Optional[List[float]] = None,
    section_ids: Optional[List[int]] = None,
    query_text: Optional[str] = None,
) -> List[dict]:
    """Cached pgvector similarity search with optional Morphology-BM25 Hybrid RRF.

    Uses *query_vector* when provided; falls back to ``ctx.query_vector``.
    When `rag_morphology_bm25_enabled` is true and `idx_chunks_bm25_text` is
    present, fuses `pgvector` cosine candidates with `pg_textsearch` Morphology-BM25
    candidates via Reciprocal Rank Fusion (`k=60`).
    Returns a list of dicts with keys: text, score, page, title, volume, author, book_id,
    plus optional rrf_score, bm25_score, end_page_number, section_id, section_title,
    content_page_number, end_content_page_number when present on the retrieved chunk.
    """
    effective_vector = query_vector if query_vector is not None else ctx.query_vector
    if not effective_vector:
        return []

    # An explicit empty list is the agent's documented "broaden to the whole
    # library" signal (agent/prompts.py: "broaden by calling search_chunks
    # with an empty book_ids list to search the entire library") after a
    # scoped search or book-discovery step came up empty — treat it as an
    # unscoped search rather than silently returning nothing.
    if book_ids is not None and not book_ids:
        book_ids = None

    from app.core.providers import get_vector_store
    from app.db.repositories.system_configs_repository import SystemConfigsRepository
    from app.services.rag.context import resolve_rag_is_staff

    chunks_repo = get_vector_store(ctx.session)
    section_kwargs = {"section_ids": section_ids} if section_ids is not None else {}
    effective_is_staff = resolve_rag_is_staff(getattr(ctx, "is_staff", None))

    configs_repo = SystemConfigsRepository(ctx.session)
    rag_top_k_str = await configs_repo.get_value(
        "rag_vector_top_k", str(settings.rag_top_k)
    )
    try:
        rag_top_k = int(rag_top_k_str)
    except ValueError:
        rag_top_k = settings.rag_top_k

    bm25_enabled_raw = await configs_repo.get_value(
        "rag_morphology_bm25_enabled", "false"
    )
    bm25_enabled = str(bm25_enabled_raw).strip().lower() == "true"
    bm25_top_k = rag_top_k
    bm25_query = ""
    if bm25_enabled:
        bm25_top_k_str = await configs_repo.get_value(
            "rag_morphology_bm25_top_k", str(rag_top_k)
        )
        try:
            bm25_top_k = max(1, int(bm25_top_k_str))
        except ValueError:
            bm25_top_k = rag_top_k

        active_q = getattr(ctx, "_active_search_query", None)
        retrieval_q = getattr(ctx, "retrieval_query", None)
        effective_q_text = (
            query_text
            or (active_q if isinstance(active_q, str) else None)
            or (retrieval_q if isinstance(retrieval_q, str) else None)
            or (
                ctx.enriched_question
                if isinstance(getattr(ctx, "enriched_question", None), str)
                else None
            )
            or (
                ctx.question
                if isinstance(getattr(ctx, "question", None), str)
                else None
            )
            or ""
        ).strip()
        if (
            effective_q_text
            and isinstance(retrieval_q, str)
            and retrieval_q.strip()
            and not any("\u0600" <= ch <= "\u06ff" for ch in effective_q_text)
        ):
            effective_q_text = retrieval_q.strip()
        if effective_q_text:
            from app.services.uyghur_bm25 import lemmatize_bm25_query_async

            try:
                bm25_query = await lemmatize_bm25_query_async(
                    ctx.session, effective_q_text
                )
            except Exception as exc:
                log_json(
                    logger,
                    logging.WARNING,
                    "BM25 query lemmatization skipped",
                    error=str(exc),
                )
                bm25_query = ""

    bm25_cache_suffix = (
        f":bm25={bm25_query}:bk={bm25_top_k}" if bm25_enabled and bm25_query else ""
    )
    emb_hash = hashlib.md5(
        f"{effective_vector}:k={rag_top_k}:th={settings.rag_score_threshold}{bm25_cache_suffix}".encode(),
        usedforsecurity=False,
    ).hexdigest()
    sorted_book_ids = sorted(book_ids) if book_ids else []
    book_ids_hash = (
        hashlib.md5(
            ",".join(sorted_book_ids).encode(), usedforsecurity=False
        ).hexdigest()
        if sorted_book_ids
        else "all"
    )

    if effective_is_staff:
        book_ids_hash += "_staff"

    if ctx.character_categories:
        cat_hash = hashlib.md5(
            ",".join(sorted(ctx.character_categories)).encode(),
            usedforsecurity=False,
        ).hexdigest()
        book_ids_hash += f"_cat_{cat_hash}"

    if section_ids:
        sec_hash = hashlib.md5(
            ",".join(str(s) for s in sorted(section_ids)).encode(),
            usedforsecurity=False,
        ).hexdigest()
        book_ids_hash += f"_sec_{sec_hash}"

    if (
        not ctx.is_global
        and len(sorted_book_ids) == 1
        and not ctx.character_categories
        and not section_ids
        and not effective_is_staff
    ):
        search_cache_key = cache_config.KEY_RAG_SEARCH_SINGLE.format(
            book_id=sorted_book_ids[0], hash=emb_hash
        )
    else:
        search_cache_key = cache_config.KEY_RAG_SEARCH_MULTI.format(
            book_ids_hash=book_ids_hash, hash=emb_hash
        )

    async def _search_multi_books_balanced(threshold: float) -> List[dict]:
        # Single-session partitioned top-K-per-book query (replaces spawning N
        # concurrent DB sessions via asyncio.gather, preventing pool exhaustion).
        raw_rows = await chunks_repo.similarity_search(
            query_embedding=effective_vector,
            book_ids=sorted_book_ids,
            categories=ctx.character_categories or None,
            limit=rag_top_k * len(sorted_book_ids),
            threshold=threshold,
            per_book_limit=rag_top_k,
            **section_kwargs,
        )
        by_book: dict[str, List[dict]] = {bid: [] for bid in sorted_book_ids}
        for row in raw_rows:
            bid = str(row.get("book_id") or "")
            if bid in by_book:
                by_book[bid].append(row)
        return select_balanced_chunks(
            [by_book[bid] for bid in sorted_book_ids], rag_top_k
        )

    try:
        top_results = await cache_service.get(search_cache_key)
        if top_results is None:
            if len(sorted_book_ids) > 1:
                similar_chunks = await _search_multi_books_balanced(
                    threshold=settings.rag_score_threshold
                )
            else:
                similar_chunks = await chunks_repo.similarity_search(
                    query_embedding=effective_vector,
                    book_ids=book_ids,
                    categories=ctx.character_categories or None,
                    limit=rag_top_k,
                    threshold=settings.rag_score_threshold,
                    **section_kwargs,
                )

            if not similar_chunks:
                # If vector search with strict threshold returns 0 chunks (e.g. meta/summary
                # questions, or a cold-start global query whose phrasing doesn't score above
                # threshold against body text), retry without threshold to guarantee the top
                # matching chunks are retrieved instead of an empty turn. Applies to both
                # book-scoped and global (book_ids=None) searches.
                if len(sorted_book_ids) > 1:
                    similar_chunks = await _search_multi_books_balanced(threshold=0.0)
                else:
                    similar_chunks = await chunks_repo.similarity_search(
                        query_embedding=effective_vector,
                        book_ids=book_ids,
                        categories=ctx.character_categories or None,
                        limit=rag_top_k,
                        threshold=0.0,
                        **section_kwargs,
                    )

            if bm25_enabled and bm25_query and hasattr(chunks_repo, "bm25_search"):
                if len(sorted_book_ids) > 1:
                    raw_bm25 = await chunks_repo.bm25_search(
                        bm25_query=bm25_query,
                        book_ids=sorted_book_ids,
                        categories=ctx.character_categories or None,
                        limit=bm25_top_k * len(sorted_book_ids),
                        per_book_limit=bm25_top_k,
                        is_staff=effective_is_staff,
                        **section_kwargs,
                    )
                    bm25_by_book: dict[str, List[dict]] = {
                        bid: [] for bid in sorted_book_ids
                    }
                    for row in raw_bm25:
                        bid = str(row.get("book_id") or "")
                        if bid in bm25_by_book:
                            bm25_by_book[bid].append(row)
                    bm25_chunks = select_balanced_chunks(
                        [bm25_by_book[bid] for bid in sorted_book_ids], bm25_top_k
                    )
                else:
                    bm25_chunks = await chunks_repo.bm25_search(
                        bm25_query=bm25_query,
                        book_ids=book_ids,
                        categories=ctx.character_categories or None,
                        limit=bm25_top_k,
                        is_staff=effective_is_staff,
                        **section_kwargs,
                    )
                vector_keys = {
                    (
                        str(c.get("book_id") or ""),
                        int(
                            (
                                c.get("page_number")
                                if c.get("page_number") is not None
                                else c.get("page", 0)
                            )
                            or 0
                        ),
                        int(
                            c.get("chunk_index")
                            if c.get("chunk_index") is not None
                            else -1
                        ),
                    )
                    for c in similar_chunks
                }
                vector_hits = len(similar_chunks)
                if bm25_chunks:
                    similar_chunks = fuse_vector_and_bm25_rrf(
                        similar_chunks,
                        bm25_chunks,
                        rag_top_k,
                    )
                bm25_in_top_k = sum(
                    1 for c in similar_chunks if c.get("bm25_score") is not None
                )
                bm25_rescued = sum(
                    1
                    for c in similar_chunks
                    if c.get("bm25_score") is not None
                    and (
                        str(c.get("book_id") or ""),
                        int(
                            (
                                c.get("page_number")
                                if c.get("page_number") is not None
                                else c.get("page", 0)
                            )
                            or 0
                        ),
                        int(
                            c.get("chunk_index")
                            if c.get("chunk_index") is not None
                            else -1
                        ),
                    )
                    not in vector_keys
                )
                log_json(
                    logger,
                    logging.INFO,
                    "BM25 hybrid retrieval",
                    bm25_query=bm25_query[:80],
                    vector_hits=vector_hits,
                    bm25_hits=len(bm25_chunks),
                    fused_hits=len(similar_chunks),
                    bm25_in_top_k=bm25_in_top_k,
                    bm25_rescued=bm25_rescued,
                    book_count=len(sorted_book_ids),
                )

            top_results = [
                {
                    "text": chunk.get("text", ""),
                    "score": chunk.get("similarity", 0.0),
                    "page": chunk.get("page_number")
                    if chunk.get("page") is None
                    else chunk.get("page"),
                    "page_number": chunk.get("page_number")
                    if chunk.get("page") is None
                    else chunk.get("page"),
                    "title": chunk.get("title") or "Unknown",
                    "volume": chunk.get("volume"),
                    "author": chunk.get("author") or None,
                    "book_id": chunk.get("book_id"),
                    **(
                        {"rrf_score": chunk["rrf_score"]}
                        if "rrf_score" in chunk
                        else {}
                    ),
                    **(
                        {"bm25_score": chunk["bm25_score"]}
                        if "bm25_score" in chunk
                        else {}
                    ),
                    **(
                        {"chunk_index": chunk["chunk_index"]}
                        if "chunk_index" in chunk
                        else {}
                    ),
                    **(
                        {"end_page_number": chunk["end_page_number"]}
                        if "end_page_number" in chunk
                        else {}
                    ),
                    **(
                        {"section_id": chunk["section_id"]}
                        if "section_id" in chunk
                        else {}
                    ),
                    **(
                        {"section_title": chunk["section_title"]}
                        if "section_title" in chunk
                        else {}
                    ),
                    **(
                        {"content_page_number": chunk["content_page_number"]}
                        if "content_page_number" in chunk
                        else {}
                    ),
                    **(
                        {"end_content_page_number": chunk["end_content_page_number"]}
                        if "end_content_page_number" in chunk
                        else {}
                    ),
                }
                for chunk in similar_chunks
            ]

            # Fallback to database text matching when vector embeddings are missing
            # (common in local dev dumps). Never runs in production — a genuine
            # zero-hit vector search there means "nothing relevant", not "no
            # embeddings backfilled yet", and this fuzzy match must not be mistaken
            # for a real semantic match.
            used_fallback = False
            if not top_results and book_ids and settings.environment != "production":
                from sqlalchemy import select, and_, or_
                from app.db.models import Chunk, Book, Page
                from app.db.repositories.books_repository import BooksRepository
                from app.services.rag.utils import (
                    normalize_uyghur,
                    fuzzy_token_similar,
                    PUNCTUATION_STRIP_CHARS,
                )

                try:
                    access_clauses = BooksRepository._rag_book_access_clauses(
                        effective_is_staff
                    )
                    stmt = (
                        select(
                            Chunk.book_id,
                            Chunk.page_number,
                            Chunk.chunk_index,
                            Chunk.text,
                            Book.title,
                            Book.volume,
                            Book.author,
                        )
                        .join(Book, Chunk.book_id == Book.id)
                        .outerjoin(
                            Page,
                            and_(
                                Chunk.book_id == Page.book_id,
                                Chunk.page_number == Page.page_number,
                            ),
                        )
                        .where(
                            Chunk.book_id.in_(book_ids),
                            *access_clauses,
                            or_(Page.is_toc.is_not(True), Page.id.is_(None)),
                        )
                        .order_by(Chunk.page_number.asc(), Chunk.chunk_index.asc())
                        .limit(1000)
                    )
                    db_res = await ctx.session.execute(stmt)
                    all_chunks = db_res.fetchall()

                    q_norm = normalize_uyghur(ctx.question or "")
                    q_words = [w.strip(PUNCTUATION_STRIP_CHARS) for w in q_norm.split()]
                    q_words = [w for w in q_words if w and len(w) >= 3]

                    if q_words:
                        matched_chunks = []
                        for row in all_chunks:
                            chunk_text = normalize_uyghur(row[3] or "")

                            # Check how many query keywords match this chunk (prefix or fuzzy)
                            match_count = 0
                            for qw in q_words:
                                if qw in chunk_text:
                                    match_count += 1
                                    continue
                                # Fuzzy spelling tolerance matching
                                if any(
                                    fuzzy_token_similar(
                                        qw,
                                        cw.strip(PUNCTUATION_STRIP_CHARS),
                                        threshold=0.8,
                                    )
                                    for cw in chunk_text.split()
                                ):
                                    match_count += 1

                            if match_count > 0:
                                matched_chunks.append(
                                    {"row": row, "match_count": match_count}
                                )

                        # Sort by match count DESC, then by page/index ASC
                        matched_chunks.sort(
                            key=lambda x: (-x["match_count"], x["row"][1], x["row"][2])
                        )

                        top_results = [
                            {
                                "text": mc["row"][3],
                                "score": 0.8 + (0.05 * mc["match_count"]),
                                "page": mc["row"][1],
                                "page_number": mc["row"][1],
                                "title": mc["row"][4] or "Unknown",
                                "volume": mc["row"][5],
                                "author": mc["row"][6] or None,
                                "book_id": mc["row"][0],
                            }
                            for mc in matched_chunks[:rag_top_k]
                        ]
                        used_fallback = bool(top_results)
                except Exception as exc:
                    log_json(
                        logger,
                        logging.WARNING,
                        "Fuzzy text search fallback failed",
                        error=str(exc),
                    )

            # 2. Integrate Quran vector search
            from app.services.rag.utils import is_islam_or_quran_query
            from sqlalchemy import text as sa_text

            is_islam = is_islam_or_quran_query(ctx.question) or (
                ctx.enriched_question and is_islam_or_quran_query(ctx.enriched_question)
            )

            if is_islam:
                embedding_str = str(effective_vector)
                # Query Quran table using pgvector
                quran_query = sa_text("""
                    SELECT 
                        id, surah, surah_name_en, surah_name_ar, surah_name_ug,
                        ayah, text_ar, text_en, text_ug,
                        1 - (embedding::halfvec(3072) <=> CAST(:embedding AS halfvec(3072))) AS similarity
                    FROM quran
                    WHERE embedding IS NOT NULL
                    ORDER BY embedding::halfvec(3072) <=> CAST(:embedding AS halfvec(3072))
                    LIMIT :limit
                """)
                res = await ctx.session.execute(
                    quran_query,
                    {"embedding": embedding_str, "limit": rag_top_k},
                )
                rows = res.fetchall()

                quran_results = []
                for row in rows:
                    similarity = float(row.similarity)
                    if similarity >= settings.rag_score_threshold:
                        quran_results.append(
                            {
                                "text": f"Arabic: {row.text_ar}\nUyghur Translation: {row.text_ug}",
                                "score": similarity,
                                "page": row.ayah,
                                "title": row.surah_name_ug,
                                "surah_name_en": row.surah_name_en,
                                "surah_name_ar": row.surah_name_ar,
                                "surah": row.surah,
                                "ayah": row.ayah,
                                "volume": row.surah,
                                "author": "Holy Quran",
                                "book_id": "quran",
                            }
                        )

                has_rrf = any(x.get("rrf_score", 0.0) > 0.0 for x in top_results)
                if has_rrf:
                    for q_rank, qr in enumerate(quran_results, start=1):
                        qr["rrf_score"] = round(1.0 / (_RRF_DEFAULT_K + q_rank), 6)

                # Merge, sort globally by (rrf_score, score), and limit
                top_results = top_results + quran_results
                top_results.sort(
                    key=lambda x: (x.get("rrf_score", 0.0), x["score"]),
                    reverse=True,
                )
                top_results = top_results[:rag_top_k]

            # Never cache fuzzy-fallback results under the same key real vector
            # search hits use — once real embeddings are backfilled, a stale
            # cached fallback entry must not keep shadowing them.
            if top_results is not None and not used_fallback:
                await cache_service.set(
                    search_cache_key, top_results, ttl=settings.cache_ttl_rag_query
                )
        return top_results or []
    except Exception as exc:
        log_json(
            logger,
            logging.WARNING,
            "Vector search failed",
            exc_type=type(exc).__name__,
            error=str(exc) or repr(exc),
        )
        try:
            await ctx.session.rollback()
        except Exception:
            pass
        raise


# ---------------------------------------------------------------------------
# Knowledge-graph entity lookup (design v2 §6)
# ---------------------------------------------------------------------------


async def graph_entity_lookup(
    question: str,
    top_k: int = 10,
    session=None,
    book_ids: Optional[List[str]] = None,
    categories: Optional[List[str]] = None,
    is_staff: Optional[bool] = None,
) -> List[dict]:
    """Query-time knowledge-graph lookup — Redis cache read with prefix enumeration (B1),
    partial-name token-intersection & IDF specificity scoring (B2), and miss-only
    Neo4j full-text fuzzy fallback (B3). No LLM call is made here.

    Returns [] on no match — callers fall back to the existing vector text search
    unchanged. On a match, returns chunk-shaped dicts (`text`/`score`/`page`/`title`/
    `book_id`/`is_graph`) scoped to *book_ids*, *categories*, and book visibility.
    """
    import math
    import unicodedata
    from app.core import cache_config
    from app.services.cache_service import cache_service
    from app.services.rag.context import resolve_rag_is_staff
    from app.services.rag.utils import PUNCTUATION_STRIP_CHARS
    from app.services.entity_resolution_service import (
        normalize_alias,
        TITLES_HONORIFICS,
    )
    from app.db.repositories.graph_repository import GraphRepository

    effective_is_staff = resolve_rag_is_staff(is_staff)
    scope_sig = (
        f"books={','.join(sorted(str(b) for b in book_ids)) if book_ids is not None else 'all'}"
        f"|cats={','.join(sorted(categories)) if categories else 'all'}"
        f"|staff={int(effective_is_staff)}"
    )
    q_hash = hashlib.md5(
        f"{scope_sig}:{question}".encode("utf-8"), usedforsecurity=False
    ).hexdigest()
    cache_key = f"rag_graph_lookup:{q_hash}"
    try:
        cached_results = await cache_service.get(cache_key)
        if cached_results is not None:
            return sorted(cached_results, key=lambda r: r["score"], reverse=True)[
                :top_k
            ]
    except Exception:
        pass

    # Preserve original NFC Uyghur script characters for Neo4j full-text fallback
    # (Lucene indexes standard Uyghur U+0649/U+06D0/U+064A), while normalize_alias
    # unifies y/e variants to U+06CC for Redis alias lookup keys.
    orig_raw_words = [
        unicodedata.normalize("NFC", w).strip(PUNCTUATION_STRIP_CHARS)
        for w in question.split()
    ]
    orig_words = [w for w in orig_raw_words if len(w) >= 3]
    if not orig_words:
        return []
    words = [normalize_alias(w) for w in orig_words]

    # 1. Generate prefix candidates per word (B1)
    word_prefix_candidates: dict[int, list[str]] = {}
    for idx, norm_w in enumerate(words):
        prefixes = []
        min_prefix_len = min(len(norm_w), 4)
        for length in range(len(norm_w), min_prefix_len - 1, -1):
            prefixes.append(norm_w[:length])
        word_prefix_candidates[idx] = list(dict.fromkeys(prefixes))

    candidate_keys_to_lookup: set[str] = set()

    # Bigrams & full phrase
    for a, b in zip(words, words[1:]):
        candidate_keys_to_lookup.add(normalize_alias(f"{a} {b}"))
    if len(words) >= 3:
        candidate_keys_to_lookup.add(normalize_alias(" ".join(words)))

    # Prefix stems for single words
    for idx, p_list in word_prefix_candidates.items():
        for p in p_list:
            candidate_keys_to_lookup.add(p)

    alias_to_ids: dict[str, list[str]] = {}
    try:
        ordered_candidates = list(candidate_keys_to_lookup)
        if ordered_candidates:
            fetched_lists = await asyncio.gather(
                *(
                    cache_service.get(
                        cache_config.KEY_GRAPH_ALIAS_LOOKUP.format(alias=c)
                    )
                    for c in ordered_candidates
                )
            )
            for candidate, ids in zip(ordered_candidates, fetched_lists):
                if ids:
                    alias_to_ids[candidate] = ids
    except Exception as exc:
        log_json(
            logger, logging.WARNING, "graph alias cache lookup failed", error=str(exc)
        )
        return []

    # 2. Select best matches per word token (longest prefix hit) & phrase matches (B1 & B2)
    entity_matched_tokens: dict[str, set[int]] = {}
    entity_is_phrase_match: dict[str, bool] = {}
    alias_doc_freq: dict[str, int] = {}

    for alias_key, ids in alias_to_ids.items():
        alias_doc_freq[alias_key] = len(ids)

    # Check multi-word phrase / bigram hits first
    for a_idx in range(len(words) - 1):
        w1, w2 = words[a_idx], words[a_idx + 1]
        bigram_key = normalize_alias(f"{w1} {w2}")
        if bigram_key in alias_to_ids:
            for eid in alias_to_ids[bigram_key]:
                entity_matched_tokens.setdefault(eid, set()).update({a_idx, a_idx + 1})
                entity_is_phrase_match[eid] = True

    # For each word index, find the longest matching prefix key
    for idx, p_list in word_prefix_candidates.items():
        for p in p_list:
            if p in alias_to_ids:
                for eid in alias_to_ids[p]:
                    entity_matched_tokens.setdefault(eid, set()).add(idx)
                break

    entity_scores: dict[str, float] = {}
    if entity_matched_tokens:
        max_tokens_matched = max(
            len(tokens) for tokens in entity_matched_tokens.values()
        )

        surviving_ids = set()
        for eid, matched_indices in entity_matched_tokens.items():
            if max_tokens_matched >= 2 and len(matched_indices) < max_tokens_matched:
                continue
            surviving_ids.add(eid)

            is_phrase = entity_is_phrase_match.get(eid, False)
            base_score = 0.95 if (is_phrase or len(matched_indices) >= 2) else 0.85

            matched_freqs = [
                alias_doc_freq[k] for k, ids in alias_to_ids.items() if eid in ids
            ]
            min_freq = min(matched_freqs) if matched_freqs else 1
            if min_freq > 1:
                idf_weight = 1.0 / (1.0 + 0.1 * math.log(min_freq))
                entity_scores[eid] = round(base_score * idf_weight, 3)
            else:
                entity_scores[eid] = base_score

        matched_ids = surviving_ids
    else:
        matched_ids = set()

    graph_repo = GraphRepository()

    # 3. Miss-Only Neo4j Full-Text Fuzzy Fallback (B3) — pass original NFC Uyghur words
    if not matched_ids:
        query_terms = [
            orig_w
            for orig_w, norm_w in zip(orig_words, words)
            if len(orig_w) >= 4 and norm_w not in TITLES_HONORIFICS
        ]
        if query_terms:
            try:
                fuzzy_hits = await graph_repo.search_entities_fulltext(
                    query_terms, edit_distance=1, limit=5
                )
                for hit in fuzzy_hits:
                    eid = hit["id"]
                    matched_ids.add(eid)
                    entity_scores[eid] = 0.80
            except Exception as exc:
                log_json(
                    logger,
                    logging.WARNING,
                    "graph fuzzy fulltext fallback failed",
                    error=str(exc),
                )

    if not matched_ids:
        return []

    if book_ids is not None and len(book_ids) == 0:
        return []
    allowed_book_scope = {str(b) for b in book_ids} if book_ids is not None else None

    results: List[dict] = []
    try:
        facts_map = await graph_repo.get_entities_facts_for_citation_bulk(
            list(matched_ids)
        )
        if not isinstance(facts_map, dict):
            facts_map = {}
    except Exception:
        facts_map = {}

    per_entity_facts: dict[str, list[dict]] = {}
    for entity_id in matched_ids:
        facts = facts_map.get(entity_id)
        if facts is None:
            try:
                facts = await graph_repo.get_entity_facts_for_citation(entity_id)
            except Exception:
                facts = []
        if isinstance(facts, list):
            per_entity_facts[entity_id] = facts

    book_titles: dict[str, str] = {}
    accessible_book_ids: Optional[set[str]] = None
    collected_book_ids = list(
        {
            str(f.get("book_id"))
            for facts in per_entity_facts.values()
            for f in facts
            if f and f.get("book_id") and f.get("book_id") != "knowledge_graph"
        }
    )

    if collected_book_ids:
        try:
            from sqlalchemy import select, text as sa_text
            from app.db.models import Book
            from app.db.repositories.books_repository import BooksRepository

            access_clauses = BooksRepository._rag_book_access_clauses(
                effective_is_staff
            )
            stmt = select(Book.id, Book.title).where(
                Book.id.in_(collected_book_ids),
                *access_clauses,
            )
            if categories:
                stmt = stmt.where(
                    sa_text("categories && CAST(:cats AS text[])").bindparams(
                        cats=categories
                    )
                )

            if session is not None:
                res = await session.execute(stmt)
                rows = res.fetchall()
                accessible_book_ids = {str(row[0]) for row in rows}
                book_titles = {str(row[0]): row[1] for row in rows if row[1]}
            else:
                from app.db.session import AsyncSessionLocal

                if AsyncSessionLocal is not None:
                    async with AsyncSessionLocal() as db_sess:
                        res = await db_sess.execute(stmt)
                        rows = res.fetchall()
                        accessible_book_ids = {str(row[0]) for row in rows}
                        book_titles = {str(row[0]): row[1] for row in rows if row[1]}
        except Exception as exc:
            log_json(
                logger,
                logging.WARNING,
                "failed to resolve book titles for graph facts",
                error=str(exc),
            )

    kg_label = t("rag.knowledge_graph_title", default="بىلىم گىرافى")

    for entity_id, facts in per_entity_facts.items():
        for fact in facts:
            b_id = fact.get("book_id")
            b_id_str = str(b_id) if b_id else None
            if allowed_book_scope is not None:
                if (
                    not b_id_str
                    or b_id_str == "knowledge_graph"
                    or b_id_str not in allowed_book_scope
                ):
                    continue
            if (
                accessible_book_ids is not None
                and b_id_str
                and b_id_str != "knowledge_graph"
                and b_id_str not in accessible_book_ids
            ):
                continue
            if categories and (not b_id_str or b_id_str == "knowledge_graph"):
                continue

            page_val = (
                fact.get("page")
                if fact.get("page") is not None
                else fact.get("page_number")
            )
            b_title = book_titles.get(b_id_str) if b_id_str else None
            if b_title:
                display_title = f"«{b_title}» ({kg_label})"
            else:
                display_title = kg_label

            results.append(
                {
                    "text": fact["text"],
                    "score": entity_scores.get(entity_id, 0.9),
                    "page": page_val,
                    "page_number": page_val,
                    "title": display_title,
                    "volume": None,
                    "author": None,
                    "book_id": b_id_str or "knowledge_graph",
                    "is_graph": True,
                }
            )

    try:
        await cache_service.set(cache_key, results, ttl=60)
    except Exception:
        pass

    return sorted(results, key=lambda r: r["score"], reverse=True)[:top_k]


# ---------------------------------------------------------------------------
# Title lookup
# ---------------------------------------------------------------------------


async def find_books_by_title_in_question(
    question: str,
    session,
    categories: Optional[List[str]] = None,
    is_staff: Optional[bool] = None,
) -> Optional[List[dict]]:
    """Return metadata (id, title, author, volume) for all volumes of a title mentioned in *question*, or None.

    Uses fuzzy word-prefix matching (Uyghur agglutinative-suffix aware).
    `«...»` has no special effect here — it now signals phrase-search intent
    elsewhere in the RAG pipeline, not a quoted title (keyword-search-rework-plan.md 1.7).
    """
    from app.db.repositories.books_repository import BooksRepository
    from app.services.rag.context import resolve_rag_is_staff
    from app.services.rag.utils import entity_matches_question, normalize_uyghur

    q = question.strip()
    effective_is_staff = resolve_rag_is_staff(is_staff)
    access_clauses = BooksRepository._rag_book_access_clauses(effective_is_staff)

    stmt = (
        select(Book.id, Book.title, Book.author, Book.volume)
        .where(*access_clauses)
        .order_by(Book.volume.asc().nulls_first())
    )
    if categories:
        from sqlalchemy import text as sa_text

        stmt = stmt.where(
            sa_text("categories && CAST(:cats AS text[])").bindparams(cats=categories)
        )

    # Use request-level cache if session has info dict to prevent duplicate DB queries
    cache_key = None
    if hasattr(session, "info") and isinstance(session.info, dict):
        cat_hash = (
            hashlib.md5(
                ",".join(sorted(categories)).encode(), usedforsecurity=False
            ).hexdigest()
            if categories
            else "all"
        )
        cache_key = f"find_books_by_title_rows_{cat_hash}_s{int(effective_is_staff)}"

    if cache_key and cache_key in session.info:
        rows = session.info[cache_key]
    else:
        title_result = await session.execute(stmt)
        rows = title_result.fetchall()
        if cache_key is not None:
            session.info[cache_key] = rows

    title_to_books: dict = {}
    for row in rows:
        book_id, title, author, volume = str(row[0]), row[1], row[2], row[3]
        if title:
            title_to_books.setdefault(title, []).append(
                {
                    "id": book_id,
                    "title": title,
                    "author": author,
                    "volume": volume,
                }
            )

    # --- Fuzzy word-prefix match ---
    # `«...»` no longer signals a quoted title (it now means phrase-search
    # intent, see keyword-search-rework-plan.md 1.7) — quoting a title has no
    # special effect here; it resolves the same way whether quoted or not.
    # Collect ALL matching titles so multi-book questions return info for every
    # named book (not just the first one that happens to match).
    matching_titles: list[str] = []
    for title in title_to_books.keys():
        if entity_matches_question(title, q):
            matching_titles.append(title)

    # Filter out titles that are strict subsets of other matched titles.
    # For example, if both "لېيىغان بۇلاق" and "بۇلاق" matched, we keep "لېيىغان بۇلاق"
    # and discard "بۇلاق" because its words are a subset of the longer title.
    # Normalize variants before checking subset relationship.
    filtered_titles = []
    for title in matching_titles:
        title_norm = normalize_uyghur(title.strip())
        title_words = set(title_norm.split())

        is_subset = False
        for other in matching_titles:
            if title == other:
                continue
            other_norm = normalize_uyghur(other.strip())
            other_words = set(other_norm.split())
            if title_words.issubset(other_words) and len(title_words) < len(
                other_words
            ):
                is_subset = True
                break
        if not is_subset:
            filtered_titles.append(title)

    all_matching_books: list = []
    for title in filtered_titles:
        all_matching_books.extend(title_to_books[title])
    return all_matching_books if all_matching_books else None
