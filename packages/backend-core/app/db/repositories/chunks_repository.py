"""Chunks repository with pgvector similarity search"""

from __future__ import annotations

import logging
import time
from typing import List, Optional

from sqlalchemy import select, delete, func, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.models import Chunk, ChunkBM25
from app.db.repositories.base_repository import BaseRepository
from app.services.uyghur_bm25 import BM25_CHUNKS_INDEX_NAME

logger = logging.getLogger("app.db.repositories.chunks_repository")

_BM25_READY_CACHE_TTL_SECONDS = 60.0
_bm25_index_ready_cached: Optional[bool] = None
_bm25_index_ready_checked_at: float = 0.0


def reset_bm25_index_ready_cache() -> None:
    """Reset the cached `idx_chunks_bm25_text` readiness probe."""
    global _bm25_index_ready_cached, _bm25_index_ready_checked_at
    _bm25_index_ready_cached = None
    _bm25_index_ready_checked_at = 0.0


# Tuned against a production case where a common word matched ~194K rows and
# took 40-60s: work_mem avoids the disk-bound fallback strategies, the
# timeout bounds whatever it doesn't fix. See keyword_search() below.
_KEYWORD_SEARCH_WORK_MEM = "128MB"
_KEYWORD_SEARCH_STATEMENT_TIMEOUT_MS = "5000"

# HNSW returns at most hnsw.ef_search rows (pgvector default 40). The unscoped
# similarity search filters TOC pages, the score threshold and character
# categories *after* the index scan, so over-fetch generously and raise
# ef_search to match. pgvector caps ef_search at 1000.
_VECTOR_OVERFETCH_FACTOR = 8
_HNSW_EF_SEARCH_MAX = 1000


def _opt_int(val: object) -> Optional[int]:
    return int(val) if isinstance(val, int) and not isinstance(val, bool) else None


def _opt_str(val: object) -> Optional[str]:
    return val if isinstance(val, str) else None


def _section_title_case_sql(
    bs_alias: str = "bs", parent_alias: str = "parent_bs"
) -> str:
    """Shared SQL `CASE` expression formatting `Parent › Child` section titles."""
    return f"""CASE
        WHEN {bs_alias}.section_type IN ('front_matter', 'synthetic_body') THEN NULL
        WHEN {parent_alias}.title IS NOT NULL
             AND {parent_alias}.section_type NOT IN ('front_matter', 'synthetic_body')
             AND {bs_alias}.title IS NOT NULL
             AND {parent_alias}.title <> {bs_alias}.title
            THEN {parent_alias}.title || ' › ' || {bs_alias}.title
        ELSE {bs_alias}.title
    END"""


class ChunksRepository(BaseRepository[Chunk]):
    """
    Repository for chunks with vector similarity search.

    This is critical for RAG functionality using pgvector.
    """

    def __init__(self, session: AsyncSession):
        super().__init__(session, Chunk)

    async def upsert_many(self, chunks: List[dict]) -> None:
        """
        Batch upsert chunks using PostgreSQL INSERT ... ON CONFLICT.

        This replaces executemany with SQLAlchemy's insert().on_conflict_do_update().
        Used during OCR processing to insert/update chunks with embeddings.
        """
        if not chunks:
            return

        bm25_by_key: dict[tuple[str, int, int], str] = {}
        chunk_rows: List[dict] = []
        for raw in chunks:
            item = dict(raw)
            bm25_val = item.pop("bm25_text", None)
            if isinstance(bm25_val, str) and bm25_val:
                bm25_by_key[
                    (
                        str(item["book_id"]),
                        int(item["page_number"]),
                        int(item.get("chunk_index", 0)),
                    )
                ] = bm25_val
            chunk_rows.append(item)

        stmt = insert(Chunk).values(chunk_rows)
        stmt = stmt.on_conflict_do_update(
            index_elements=["book_id", "page_number", "chunk_index"],
            set_={
                "text": stmt.excluded.text,
                "end_page_number": stmt.excluded.end_page_number,
                "section_id": stmt.excluded.section_id,
                "text_hash": stmt.excluded.text_hash,
                "embedding": stmt.excluded.embedding,
            },
        )

        if bm25_by_key:
            stmt = stmt.returning(
                Chunk.id, Chunk.book_id, Chunk.page_number, Chunk.chunk_index
            )
            res = await self.session.execute(stmt)
            bm25_rows = []
            for row in res.fetchall():
                key = (str(row[1]), int(row[2]), int(row[3]))
                btxt = bm25_by_key.get(key)
                if btxt is not None:
                    bm25_rows.append(
                        {
                            "chunk_id": int(row[0]),
                            "book_id": str(row[1]),
                            "bm25_text": btxt,
                        }
                    )
            if bm25_rows:
                bm25_stmt = insert(ChunkBM25).values(bm25_rows)
                bm25_stmt = bm25_stmt.on_conflict_do_update(
                    index_elements=["chunk_id"],
                    set_={
                        "book_id": bm25_stmt.excluded.book_id,
                        "bm25_text": bm25_stmt.excluded.bm25_text,
                    },
                )
                await self.session.execute(bm25_stmt)
        else:
            await self.session.execute(stmt)
        await self.session.flush()

    async def get_embedding_hash_map(self, book_id: str) -> dict[str, List[float]]:
        """Return `{text_hash: embedding}` for existing embedded chunks of `book_id`."""
        stmt = select(Chunk.text_hash, Chunk.embedding).where(
            Chunk.book_id == book_id,
            Chunk.text_hash.is_not(None),
            Chunk.embedding.is_not(None),
        )
        res = await self.session.execute(stmt)
        hash_map: dict[str, List[float]] = {}
        for row in res.fetchall():
            th = row[0]
            emb = row[1]
            if th and emb is not None:
                hash_map[str(th)] = list(emb)
        return hash_map

    async def replace_for_book(
        self,
        book_id: str,
        chunks: List[dict],
        embedding_hash_map: Optional[dict[str, List[float]]] = None,
    ) -> int:
        """Atomically replace all chunks for `book_id` in batches, carrying over
        existing embeddings by `text_hash` inside PostgreSQL and returning the
        number of remaining unembedded chunks (`embedding IS NULL`).
        """
        use_sql_carryover = embedding_hash_map is None and bool(chunks)
        if use_sql_carryover:
            await self.session.execute(
                text(
                    """
                    CREATE TEMP TABLE IF NOT EXISTS _tmp_book_chunk_embeddings_v2 (
                        text_hash VARCHAR(64) PRIMARY KEY,
                        embedding vector(3072)
                    ) ON COMMIT DROP
                    """
                )
            )
            await self.session.execute(text("TRUNCATE _tmp_book_chunk_embeddings_v2"))
            await self.session.execute(
                text(
                    """
                    INSERT INTO _tmp_book_chunk_embeddings_v2 (text_hash, embedding)
                    SELECT DISTINCT ON (c.text_hash)
                        c.text_hash,
                        c.embedding
                    FROM chunks c
                    WHERE c.book_id = :book_id
                      AND c.text_hash IS NOT NULL
                      AND c.embedding IS NOT NULL
                    ON CONFLICT (text_hash) DO NOTHING
                    """
                ),
                {"book_id": book_id},
            )

        await self.delete_by_book(book_id)
        if not chunks:
            return 0

        normalized_chunks: List[dict] = []
        for raw in chunks:
            item = dict(raw)
            item.setdefault("book_id", book_id)
            if embedding_hash_map is not None and item.get("embedding") is None:
                th = item.get("text_hash")
                if th and th in embedding_hash_map:
                    item["embedding"] = embedding_hash_map[th]
            else:
                item.setdefault("embedding", None)
            normalized_chunks.append(item)

        batch_size = 250
        for idx in range(0, len(normalized_chunks), batch_size):
            await self.upsert_many(normalized_chunks[idx : idx + batch_size])

        if use_sql_carryover:
            await self.session.execute(
                text(
                    """
                    UPDATE chunks AS c
                    SET embedding = old.embedding
                    FROM _tmp_book_chunk_embeddings_v2 AS old
                    WHERE c.book_id = :book_id
                      AND c.embedding IS NULL
                      AND c.text_hash IS NOT NULL
                      AND c.text_hash = old.text_hash
                    """
                ),
                {"book_id": book_id},
            )
            count_res = await self.session.execute(
                text(
                    """
                    SELECT count(*)
                    FROM chunks
                    WHERE book_id = :book_id
                      AND embedding IS NULL
                    """
                ),
                {"book_id": book_id},
            )
            scalar_count = count_res.scalar() if count_res is not None else None
            if isinstance(scalar_count, int) and not isinstance(scalar_count, bool):
                return int(scalar_count)

        return sum(1 for c in normalized_chunks if c.get("embedding") is None)

    async def delete_by_book(self, book_id: str) -> int:
        """Delete all chunks for a book"""
        stmt = delete(Chunk).where(Chunk.book_id == book_id)
        result = await self.session.execute(stmt)
        await self.session.flush()
        return result.rowcount

    async def delete_by_page(self, book_id: str, page_number: int) -> int:
        """Delete chunks overlapping a specific page (including cross-page spans)."""
        stmt = delete(Chunk).where(
            Chunk.book_id == book_id,
            Chunk.page_number <= page_number,
            func.coalesce(Chunk.end_page_number, Chunk.page_number) >= page_number,
        )
        result = await self.session.execute(stmt)
        await self.session.flush()
        return result.rowcount

    async def find_by_book(self, book_id: str, limit: int = 10000) -> List[Chunk]:
        """Find all chunks for a book"""
        stmt = (
            select(Chunk)
            .where(Chunk.book_id == book_id)
            .order_by(Chunk.page_number, Chunk.chunk_index)
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def find_by_section_ids(
        self,
        section_ids: List[int],
        limit: int = 25,
        is_staff: Optional[bool] = None,
    ) -> List[dict]:
        """Fetch chunks belonging to `section_ids` (or child sections whose
        `parent_id` is in `section_ids`), ordered in reading order by
        `page_number ASC, chunk_index ASC`, with full book/page/section metadata.
        """
        if not section_ids:
            return []

        from app.services.rag.context import resolve_rag_is_staff

        access_sql = (
            "b.status != 'error'"
            if resolve_rag_is_staff(is_staff)
            else "b.status = 'ready' AND (b.visibility = 'public' OR b.visibility IS NULL)"
        )
        sec_title_expr = _section_title_case_sql()
        query = text(f"""
            SELECT
                c.book_id,
                c.page_number,
                COALESCE(c.end_page_number, c.page_number) AS end_page_number,
                c.section_id,
                {sec_title_expr} AS section_title,
                c.chunk_index,
                c.text,
                b.title,
                b.volume,
                b.author,
                p.content_page_number,
                p_end.content_page_number AS end_content_page_number
            FROM chunks c
            JOIN books b ON c.book_id = b.id
            LEFT JOIN book_sections bs ON c.section_id = bs.id
            LEFT JOIN book_sections parent_bs ON bs.parent_id = parent_bs.id
            LEFT JOIN pages p ON c.book_id = p.book_id AND c.page_number = p.page_number
            LEFT JOIN pages p_end
                ON c.book_id = p_end.book_id
               AND COALESCE(c.end_page_number, c.page_number) = p_end.page_number
            WHERE (c.section_id = ANY(:section_ids) OR bs.parent_id = ANY(:section_ids))
              AND {access_sql}
              AND (p.is_toc IS NOT TRUE OR p.id IS NULL)
            ORDER BY c.book_id ASC, c.page_number ASC, c.chunk_index ASC
            LIMIT :limit
        """)
        result = await self.session.execute(
            query,
            {
                "section_ids": [int(sid) for sid in section_ids],
                "limit": int(limit),
            },
        )
        rows = result.fetchall()
        return [
            {
                "book_id": str(row.book_id),
                "page": row.page_number,
                "page_number": row.page_number,
                "end_page_number": _opt_int(getattr(row, "end_page_number", None))
                or row.page_number,
                "section_id": _opt_int(getattr(row, "section_id", None)),
                "section_title": _opt_str(getattr(row, "section_title", None)),
                "content_page_number": _opt_str(
                    getattr(row, "content_page_number", None)
                ),
                "end_content_page_number": _opt_str(
                    getattr(row, "end_content_page_number", None)
                )
                or _opt_str(getattr(row, "content_page_number", None)),
                "chunk_index": row.chunk_index,
                "text": row.text,
                "title": row.title,
                "volume": row.volume,
                "author": row.author,
                "score": 1.0,
                "similarity": 1.0,
            }
            for row in rows
        ]

    async def similarity_search(
        self,
        query_embedding: List[float],
        book_ids: Optional[List[str]] = None,
        categories: Optional[List[str]] = None,
        limit: int = 12,
        threshold: float = 0.35,
        section_ids: Optional[List[int]] = None,
        per_book_limit: Optional[int] = None,
        is_staff: Optional[bool] = None,
    ) -> List[dict]:
        """
        Vector similarity search using pgvector cosine distance.

        Uses <=> operator for cosine distance: 1 - cosine_distance = similarity score
        Returns chunks with similarity > threshold, ordered by similarity DESC.

        When *per_book_limit* is provided alongside *book_ids*, caps candidate rows
        per book via `ROW_NUMBER() OVER (PARTITION BY c.book_id ...)` in a single
        SQL query so multi-book balanced retrieval needs only one DB session.
        """
        if section_ids is not None and not section_ids:
            return []

        from app.services.rag.context import resolve_rag_is_staff

        access_sql = (
            "b.status != 'error'"
            if resolve_rag_is_staff(is_staff)
            else "b.status = 'ready' AND (b.visibility = 'public' OR b.visibility IS NULL)"
        )
        embedding_str = str(query_embedding)

        cat_filter = (
            "AND b.categories && CAST(:categories AS text[])" if categories else ""
        )
        sec_filter = (
            """AND (
                c.section_id = ANY(:section_ids)
                OR EXISTS (
                    SELECT 1 FROM book_sections bs_f
                    WHERE bs_f.id = c.section_id
                      AND bs_f.parent_id = ANY(:section_ids)
                )
            )"""
            if section_ids
            else ""
        )

        # Over-fetch to compensate for TOC/threshold/category rows filtered out
        # in the outer query (see _VECTOR_OVERFETCH_FACTOR).
        inner_limit = min(int(limit) * _VECTOR_OVERFETCH_FACTOR, _HNSW_EF_SEARCH_MAX)
        sec_title_expr = _section_title_case_sql()

        if book_ids is not None:
            if not book_ids:
                return []
            if per_book_limit is not None:
                query = text(f"""
                    WITH ranked_matches AS (
                        SELECT
                            c.book_id,
                            c.page_number,
                            COALESCE(c.end_page_number, c.page_number) AS end_page_number,
                            c.section_id,
                            {sec_title_expr} AS section_title,
                            c.chunk_index,
                            c.text,
                            b.title,
                            b.volume,
                            b.author,
                            p.content_page_number,
                            p_end.content_page_number AS end_content_page_number,
                            1 - (c.embedding <=> CAST(:embedding AS vector(3072))) AS similarity,
                            ROW_NUMBER() OVER (
                                PARTITION BY c.book_id
                                ORDER BY c.embedding <=> CAST(:embedding AS vector(3072)) ASC
                            ) AS book_rn
                        FROM chunks c
                        JOIN books b ON c.book_id = b.id
                        LEFT JOIN pages p ON c.book_id = p.book_id AND c.page_number = p.page_number
                        LEFT JOIN pages p_end
                            ON c.book_id = p_end.book_id
                           AND COALESCE(c.end_page_number, c.page_number) = p_end.page_number
                        LEFT JOIN book_sections bs ON c.section_id = bs.id
                        LEFT JOIN book_sections parent_bs ON bs.parent_id = parent_bs.id
                        WHERE c.book_id = ANY(:book_ids)
                          AND c.embedding IS NOT NULL
                          AND 1 - (c.embedding <=> CAST(:embedding AS vector(3072))) > :threshold
                          AND {access_sql}
                          AND (p.is_toc IS NOT TRUE OR p.id IS NULL)
                          {cat_filter}
                          {sec_filter}
                    )
                    SELECT
                        rm.book_id,
                        rm.page_number,
                        rm.end_page_number,
                        rm.section_id,
                        rm.section_title,
                        rm.chunk_index,
                        rm.text,
                        rm.title,
                        rm.volume,
                        rm.author,
                        rm.content_page_number,
                        rm.end_content_page_number,
                        rm.similarity
                    FROM ranked_matches rm
                    WHERE rm.book_rn <= :per_book_limit
                    ORDER BY rm.similarity DESC
                    LIMIT :limit
                """)
                params = {
                    "embedding": embedding_str,
                    "book_ids": [str(bid) for bid in book_ids],
                    "threshold": threshold,
                    "per_book_limit": int(per_book_limit),
                    "limit": int(limit),
                }
            else:
                query = text(f"""
                    WITH filtered_chunks AS (
                        SELECT
                            c.book_id,
                            c.page_number,
                            c.end_page_number,
                            c.section_id,
                            c.chunk_index,
                            c.text,
                            c.embedding
                        FROM chunks c
                        WHERE c.book_id = ANY(:book_ids)
                          AND c.embedding IS NOT NULL
                          {sec_filter}
                    ),
                    ranked_matches AS (
                        SELECT
                            fc.book_id,
                            fc.page_number,
                            fc.end_page_number,
                            fc.section_id,
                            fc.chunk_index,
                            fc.text,
                            1 - (fc.embedding <=> CAST(:embedding AS vector(3072))) AS similarity
                        FROM filtered_chunks fc
                    )
                    SELECT
                        rm.book_id,
                        rm.page_number,
                        COALESCE(rm.end_page_number, rm.page_number) AS end_page_number,
                        rm.section_id,
                        {sec_title_expr} AS section_title,
                        rm.chunk_index,
                        rm.text,
                        b.title,
                        b.volume,
                        b.author,
                        p.content_page_number,
                        p_end.content_page_number AS end_content_page_number,
                        rm.similarity
                    FROM ranked_matches rm
                    JOIN books b ON rm.book_id = b.id
                    LEFT JOIN pages p ON rm.book_id = p.book_id AND rm.page_number = p.page_number
                    LEFT JOIN pages p_end
                        ON rm.book_id = p_end.book_id
                       AND COALESCE(rm.end_page_number, rm.page_number) = p_end.page_number
                    LEFT JOIN book_sections bs ON rm.section_id = bs.id
                    LEFT JOIN book_sections parent_bs ON bs.parent_id = parent_bs.id
                    WHERE rm.similarity > :threshold
                      AND {access_sql}
                      AND (p.is_toc IS NOT TRUE OR p.id IS NULL)
                      {cat_filter}
                    ORDER BY rm.similarity DESC
                    LIMIT :limit
                """)
                params = {
                    "embedding": embedding_str,
                    "book_ids": [str(bid) for bid in book_ids],
                    "threshold": threshold,
                    "limit": limit,
                }
            if categories:
                params["categories"] = categories
            if section_ids:
                params["section_ids"] = [int(sid) for sid in section_ids]
        else:
            query = text(f"""
                WITH vector_matches AS (
                    SELECT
                        c.book_id,
                        c.page_number,
                        c.end_page_number,
                        c.section_id,
                        c.chunk_index,
                        c.text,
                        1 - (c.embedding::halfvec(3072) <=> CAST(:embedding AS halfvec(3072))) AS similarity
                    FROM chunks c
                    WHERE c.embedding IS NOT NULL
                      {sec_filter}
                    ORDER BY c.embedding::halfvec(3072) <=> CAST(:embedding AS halfvec(3072))
                    LIMIT :inner_limit
                )
                SELECT
                    vm.book_id,
                    vm.page_number,
                    COALESCE(vm.end_page_number, vm.page_number) AS end_page_number,
                    vm.section_id,
                    {sec_title_expr} AS section_title,
                    vm.chunk_index,
                    vm.text,
                    b.title,
                    b.volume,
                    b.author,
                    p.content_page_number,
                    p_end.content_page_number AS end_content_page_number,
                    vm.similarity
                FROM vector_matches vm
                JOIN books b ON vm.book_id = b.id
                LEFT JOIN pages p ON vm.book_id = p.book_id AND vm.page_number = p.page_number
                LEFT JOIN pages p_end
                    ON vm.book_id = p_end.book_id
                   AND COALESCE(vm.end_page_number, vm.page_number) = p_end.page_number
                LEFT JOIN book_sections bs ON vm.section_id = bs.id
                LEFT JOIN book_sections parent_bs ON bs.parent_id = parent_bs.id
                WHERE vm.similarity > :threshold
                  AND {access_sql}
                  AND (p.is_toc IS NOT TRUE OR p.id IS NULL)
                  {cat_filter}
                ORDER BY vm.similarity DESC
                LIMIT :limit
            """)
            params = {
                "embedding": embedding_str,
                "threshold": threshold,
                "limit": limit,
                "inner_limit": inner_limit,
            }
            if categories:
                params["categories"] = categories
            if section_ids:
                params["section_ids"] = [int(sid) for sid in section_ids]

        if book_ids is None:
            # Int-validated, never user input — SET does not accept bind params.
            # SET LOCAL scopes it to this transaction only.
            await self.session.execute(
                text(f"SET LOCAL hnsw.ef_search = {int(inner_limit)}")
            )

        result = await self.session.execute(query, params)
        rows = result.fetchall()

        return [
            {
                "book_id": str(row.book_id),
                "page_number": row.page_number,
                "end_page_number": _opt_int(getattr(row, "end_page_number", None))
                or row.page_number,
                "section_id": _opt_int(getattr(row, "section_id", None)),
                "section_title": _opt_str(getattr(row, "section_title", None)),
                "content_page_number": _opt_str(
                    getattr(row, "content_page_number", None)
                ),
                "end_content_page_number": _opt_str(
                    getattr(row, "end_content_page_number", None)
                )
                or _opt_str(getattr(row, "content_page_number", None)),
                "chunk_index": row.chunk_index,
                "text": row.text,
                "title": row.title,
                "volume": row.volume,
                "author": row.author,
                "similarity": float(row.similarity),
            }
            for row in rows
        ]

    async def is_bm25_index_ready(self) -> bool:
        """Check (with 60s TTL cache) whether `pg_textsearch` and `idx_chunks_bm25_text` exist."""
        global _bm25_index_ready_cached, _bm25_index_ready_checked_at
        now = time.monotonic()
        if (
            _bm25_index_ready_cached is not None
            and (now - _bm25_index_ready_checked_at) < _BM25_READY_CACHE_TTL_SECONDS
        ):
            return _bm25_index_ready_cached

        try:
            res = await self.session.execute(
                text(
                    """
                    SELECT
                        EXISTS (
                            SELECT 1 FROM pg_extension WHERE extname = 'pg_textsearch'
                        )
                        AND EXISTS (
                            SELECT 1
                            FROM pg_indexes
                            WHERE schemaname = 'public'
                              AND indexname = :index_name
                        ) AS ready
                    """
                ),
                {"index_name": BM25_CHUNKS_INDEX_NAME},
            )
            ready = bool(res.scalar())
        except Exception:
            ready = False

        _bm25_index_ready_cached = ready
        _bm25_index_ready_checked_at = now
        if not ready:
            logger.warning(
                "BM25 index not ready (pg_textsearch or %s missing)",
                BM25_CHUNKS_INDEX_NAME,
            )
        return ready

    async def bm25_search(
        self,
        bm25_query: str,
        book_ids: Optional[List[str]] = None,
        categories: Optional[List[str]] = None,
        limit: int = 25,
        section_ids: Optional[List[int]] = None,
        per_book_limit: Optional[int] = None,
        is_staff: Optional[bool] = None,
    ) -> List[dict]:
        """Morphology-aware BM25 chunk retrieval via `pg_textsearch` (`USING bm25`).

        `pg_textsearch` `<@>` returns negative BM25 scores (`< 0`, more negative = better match)
        and `0` for non-matching rows; all branches enforce `bm25_raw_score < 0` and return
        positive `bm25_score = -bm25_raw_score` ordered best-first.
        """
        q_clean = (bm25_query or "").strip()
        if not q_clean:
            return []
        if section_ids is not None and not section_ids:
            return []
        if book_ids is not None and not book_ids:
            return []
        if not await self.is_bm25_index_ready():
            return []

        from app.services.rag.context import resolve_rag_is_staff

        access_sql = (
            "b.status != 'error'"
            if resolve_rag_is_staff(is_staff)
            else "b.status = 'ready' AND (b.visibility = 'public' OR b.visibility IS NULL)"
        )
        cat_filter = (
            "AND b.categories && CAST(:categories AS text[])" if categories else ""
        )
        sec_filter = (
            """AND (
                c.section_id = ANY(:section_ids)
                OR EXISTS (
                    SELECT 1 FROM book_sections bs_f
                    WHERE bs_f.id = c.section_id
                      AND bs_f.parent_id = ANY(:section_ids)
                )
            )"""
            if section_ids
            else ""
        )
        # Unlike pgvector HNSW (whose approximate graph walk needs 8x ef_search),
        # pg_textsearch Block-Max WAND is exact top-K; 3x headroom covers TOC/category filtering.
        inner_limit = min(max(int(limit) * 3, 50), 300)
        sec_title_expr = _section_title_case_sql()
        idx_name = BM25_CHUNKS_INDEX_NAME

        if book_ids is not None:
            if per_book_limit is not None:
                query = text(f"""
                    WITH scored_chunks AS (
                        SELECT
                            c.book_id,
                            c.page_number,
                            c.end_page_number,
                            c.section_id,
                            c.chunk_index,
                            c.text,
                            cb.bm25_text <@> to_bm25query(:bm25_query, '{idx_name}') AS bm25_raw_score
                        FROM chunk_bm25 cb
                        JOIN chunks c ON c.id = cb.chunk_id
                        WHERE cb.book_id = ANY(:book_ids)
                          {sec_filter}
                    ),
                    ranked_matches AS (
                        SELECT
                            sc.book_id,
                            sc.page_number,
                            COALESCE(sc.end_page_number, sc.page_number) AS end_page_number,
                            sc.section_id,
                            {sec_title_expr} AS section_title,
                            sc.chunk_index,
                            sc.text,
                            b.title,
                            b.volume,
                            b.author,
                            p.content_page_number,
                            p_end.content_page_number AS end_content_page_number,
                            sc.bm25_raw_score,
                            ROW_NUMBER() OVER (
                                PARTITION BY sc.book_id
                                ORDER BY sc.bm25_raw_score ASC
                            ) AS book_rn
                        FROM scored_chunks sc
                        JOIN books b ON sc.book_id = b.id
                        LEFT JOIN pages p ON sc.book_id = p.book_id AND sc.page_number = p.page_number
                        LEFT JOIN pages p_end
                            ON sc.book_id = p_end.book_id
                           AND COALESCE(sc.end_page_number, sc.page_number) = p_end.page_number
                        LEFT JOIN book_sections bs ON sc.section_id = bs.id
                        LEFT JOIN book_sections parent_bs ON bs.parent_id = parent_bs.id
                        WHERE sc.bm25_raw_score < 0
                          AND {access_sql}
                          AND (p.is_toc IS NOT TRUE OR p.id IS NULL)
                          {cat_filter}
                    )
                    SELECT
                        rm.book_id,
                        rm.page_number,
                        rm.end_page_number,
                        rm.section_id,
                        rm.section_title,
                        rm.chunk_index,
                        rm.text,
                        rm.title,
                        rm.volume,
                        rm.author,
                        rm.content_page_number,
                        rm.end_content_page_number,
                        (-rm.bm25_raw_score) AS bm25_score
                    FROM ranked_matches rm
                    WHERE rm.book_rn <= :per_book_limit
                    ORDER BY rm.bm25_raw_score ASC
                    LIMIT :limit
                """)
                params: dict = {
                    "bm25_query": q_clean,
                    "book_ids": [str(bid) for bid in book_ids],
                    "per_book_limit": int(per_book_limit),
                    "limit": int(limit),
                }
            else:
                query = text(f"""
                    WITH scored_chunks AS (
                        SELECT
                            c.book_id,
                            c.page_number,
                            c.end_page_number,
                            c.section_id,
                            c.chunk_index,
                            c.text,
                            cb.bm25_text <@> to_bm25query(:bm25_query, '{idx_name}') AS bm25_raw_score
                        FROM chunk_bm25 cb
                        JOIN chunks c ON c.id = cb.chunk_id
                        WHERE cb.book_id = ANY(:book_ids)
                          {sec_filter}
                    )
                    SELECT
                        sc.book_id,
                        sc.page_number,
                        COALESCE(sc.end_page_number, sc.page_number) AS end_page_number,
                        sc.section_id,
                        {sec_title_expr} AS section_title,
                        sc.chunk_index,
                        sc.text,
                        b.title,
                        b.volume,
                        b.author,
                        p.content_page_number,
                        p_end.content_page_number AS end_content_page_number,
                        (-sc.bm25_raw_score) AS bm25_score
                    FROM scored_chunks sc
                    JOIN books b ON sc.book_id = b.id
                    LEFT JOIN pages p ON sc.book_id = p.book_id AND sc.page_number = p.page_number
                    LEFT JOIN pages p_end
                        ON sc.book_id = p_end.book_id
                       AND COALESCE(sc.end_page_number, sc.page_number) = p_end.page_number
                    LEFT JOIN book_sections bs ON sc.section_id = bs.id
                    LEFT JOIN book_sections parent_bs ON bs.parent_id = parent_bs.id
                    WHERE sc.bm25_raw_score < 0
                      AND {access_sql}
                      AND (p.is_toc IS NOT TRUE OR p.id IS NULL)
                      {cat_filter}
                    ORDER BY sc.bm25_raw_score ASC
                    LIMIT :limit
                """)
                params = {
                    "bm25_query": q_clean,
                    "book_ids": [str(bid) for bid in book_ids],
                    "limit": int(limit),
                }
        else:
            # Unscoped library search: `pg_textsearch` Block-Max WAND index scan
            # directly over `chunk_bm25` (`idx_chunk_bm25_text`), joining `chunks`
            # only for the top `:inner_limit` candidate IDs.
            query = text(f"""
                WITH bm25_matches AS (
                    SELECT
                        cb.chunk_id,
                        cb.bm25_text <@> to_bm25query(:bm25_query, '{idx_name}') AS bm25_raw_score
                    FROM chunk_bm25 cb
                    ORDER BY cb.bm25_text <@> to_bm25query(:bm25_query, '{idx_name}') ASC
                    LIMIT :inner_limit
                )
                SELECT
                    c.book_id,
                    c.page_number,
                    COALESCE(c.end_page_number, c.page_number) AS end_page_number,
                    c.section_id,
                    {sec_title_expr} AS section_title,
                    c.chunk_index,
                    c.text,
                    b.title,
                    b.volume,
                    b.author,
                    p.content_page_number,
                    p_end.content_page_number AS end_content_page_number,
                    (-bm.bm25_raw_score) AS bm25_score
                FROM bm25_matches bm
                JOIN chunks c ON c.id = bm.chunk_id
                JOIN books b ON c.book_id = b.id
                LEFT JOIN pages p ON c.book_id = p.book_id AND c.page_number = p.page_number
                LEFT JOIN pages p_end
                    ON c.book_id = p_end.book_id
                   AND COALESCE(c.end_page_number, c.page_number) = p_end.page_number
                LEFT JOIN book_sections bs ON c.section_id = bs.id
                LEFT JOIN book_sections parent_bs ON bs.parent_id = parent_bs.id
                WHERE bm.bm25_raw_score < 0
                  AND {access_sql}
                  AND (p.is_toc IS NOT TRUE OR p.id IS NULL)
                  {cat_filter}
                  {sec_filter}
                ORDER BY bm.bm25_raw_score ASC
                LIMIT :limit
            """)
            params = {
                "bm25_query": q_clean,
                "limit": int(limit),
                "inner_limit": int(inner_limit),
            }

        if categories:
            params["categories"] = categories
        if section_ids:
            params["section_ids"] = [int(sid) for sid in section_ids]

        try:
            async with self.session.begin_nested():
                result = await self.session.execute(query, params)
                rows = result.fetchall()
        except Exception as exc:
            logger.warning("BM25 chunk search skipped on error: %s", exc)
            reset_bm25_index_ready_cache()
            return []

        return [
            {
                "book_id": str(row.book_id),
                "page_number": row.page_number,
                "end_page_number": _opt_int(getattr(row, "end_page_number", None))
                or row.page_number,
                "section_id": _opt_int(getattr(row, "section_id", None)),
                "section_title": _opt_str(getattr(row, "section_title", None)),
                "content_page_number": _opt_str(
                    getattr(row, "content_page_number", None)
                ),
                "end_content_page_number": _opt_str(
                    getattr(row, "end_content_page_number", None)
                )
                or _opt_str(getattr(row, "content_page_number", None)),
                "chunk_index": row.chunk_index,
                "text": row.text,
                "title": row.title,
                "volume": row.volume,
                "author": row.author,
                "bm25_score": float(row.bm25_score),
            }
            for row in rows
        ]

    async def keyword_search(
        self,
        phrase: str,
        book_ids: Optional[List[str]] = None,
        categories: Optional[List[str]] = None,
        limit: int = 10,
        and_phrases: Optional[List[str]] = None,
        section_ids: Optional[List[int]] = None,
        is_staff: Optional[bool] = None,
    ) -> List[dict]:
        """
        Postgres full-text EXACT PHRASE search over `pages.text_search`
        (a generated tsvector column, migration 076).
        """
        if section_ids is not None and not section_ids:
            return []

        from app.services.rag.context import resolve_rag_is_staff

        access_sql = (
            "b.status != 'error'"
            if resolve_rag_is_staff(is_staff)
            else "b.status = 'ready' AND (b.visibility = 'public' OR b.visibility IS NULL)"
        )
        cat_filter = (
            "AND b.categories && CAST(:categories AS text[])" if categories else ""
        )
        sec_exists_filter = (
            """AND EXISTS (
                SELECT 1
                FROM chunks c2
                LEFT JOIN book_sections bs_f ON bs_f.id = c2.section_id
                WHERE c2.book_id = p.book_id
                  AND (
                      c2.section_id = ANY(:section_ids)
                      OR bs_f.parent_id = ANY(:section_ids)
                  )
                  AND p.page_number BETWEEN c2.page_number AND COALESCE(c2.end_page_number, c2.page_number)
            )"""
            if section_ids
            else ""
        )
        extra = list(and_phrases or [])
        tsquery_expr = "phraseto_tsquery('simple', :phrase)" + "".join(
            f" && phraseto_tsquery('simple', :and_phrase_{i})"
            for i in range(len(extra))
        )
        extra_params = {f"and_phrase_{i}": p for i, p in enumerate(extra)}

        if book_ids is not None and not book_ids:
            return []

        book_filter = "p.book_id = ANY(:book_ids) AND " if book_ids is not None else ""
        sec_title_expr = _section_title_case_sql()
        query = text(f"""
            WITH keyword_matches AS (
                SELECT
                    p.book_id,
                    p.page_number,
                    p.content_page_number,
                    p.text,
                    ts_rank(p.text_search, ({tsquery_expr})) AS rank
                FROM pages p
                WHERE {book_filter}p.text_search @@ ({tsquery_expr})
                  AND p.is_toc IS NOT TRUE
                  {sec_exists_filter}
            )
            SELECT
                km.book_id,
                km.page_number,
                km.content_page_number,
                km.text,
                b.title,
                b.title_en,
                b.volume,
                b.author,
                b.author_en,
                sec.section_id,
                sec.section_title,
                km.rank
            FROM keyword_matches km
            JOIN books b ON km.book_id = b.id
            LEFT JOIN LATERAL (
                SELECT
                    bs.id AS section_id,
                    {sec_title_expr} AS section_title
                FROM book_sections bs
                LEFT JOIN book_sections parent_bs ON parent_bs.id = bs.parent_id
                WHERE bs.book_id = km.book_id
                  AND km.page_number BETWEEN bs.start_page AND bs.end_page
                ORDER BY bs.level DESC, bs.section_index ASC
                LIMIT 1
            ) sec ON true
            WHERE {access_sql}
              {cat_filter}
            ORDER BY km.rank DESC
            LIMIT :limit
        """)
        params: dict = {"phrase": phrase, "limit": limit, **extra_params}
        if book_ids is not None:
            params["book_ids"] = [str(bid) for bid in book_ids]
        if categories:
            params["categories"] = categories
        if section_ids:
            params["section_ids"] = [int(sid) for sid in section_ids]

        await self.session.execute(
            text(f"SET LOCAL work_mem = '{_KEYWORD_SEARCH_WORK_MEM}'")
        )
        await self.session.execute(
            text(
                f"SET LOCAL statement_timeout = '{_KEYWORD_SEARCH_STATEMENT_TIMEOUT_MS}'"
            )
        )
        result = await self.session.execute(query, params)
        rows = result.fetchall()

        return [
            {
                "book_id": str(row.book_id),
                "page_number": row.page_number,
                "end_page_number": row.page_number,
                "page": row.page_number,
                "section_id": _opt_int(getattr(row, "section_id", None)),
                "section_title": _opt_str(getattr(row, "section_title", None)),
                "content_page_number": _opt_str(
                    getattr(row, "content_page_number", None)
                ),
                "end_content_page_number": _opt_str(
                    getattr(row, "content_page_number", None)
                ),
                "text": row.text,
                "title": row.title,
                "title_en": _opt_str(getattr(row, "title_en", None)),
                "volume": row.volume,
                "author": row.author,
                "author_en": _opt_str(getattr(row, "author_en", None)),
                "rank": float(row.rank),
            }
            for row in rows
        ]

    async def inspect_for_book(
        self,
        book_id: str,
        *,
        page: Optional[int] = None,
        section_id: Optional[int] = None,
        filter_type: str = "all",
        text_query: Optional[str] = None,
        query_embedding: Optional[List[float]] = None,
        skip: int = 0,
        limit: int = 100,
    ) -> dict:
        """Fetch book-level chunk diagnostics, section tree counts, and filtered chunks
        for the Admin Chunk Inspector without serializing raw vector arrays."""
        stats_res = await self.session.execute(
            text("""
                SELECT
                    COUNT(*) AS total_chunks,
                    COUNT(*) FILTER (WHERE embedding IS NOT NULL) AS embedded_chunks,
                    COUNT(*) FILTER (WHERE embedding IS NULL) AS unembedded_chunks,
                    COUNT(*) FILTER (WHERE COALESCE(end_page_number, page_number) > page_number) AS cross_page_chunks,
                    COUNT(*) FILTER (WHERE char_length(text) < 350) AS short_chunks,
                    COUNT(*) FILTER (WHERE char_length(text) > 2500) AS oversized_chunks
                FROM chunks
                WHERE book_id = :book_id
            """),
            {"book_id": book_id},
        )
        stats_row = stats_res.first()

        sections_res = await self.session.execute(
            text("""
                SELECT
                    bs.id,
                    bs.parent_id,
                    bs.section_index,
                    bs.level,
                    bs.section_type,
                    bs.source,
                    bs.title,
                    bs.start_page,
                    bs.end_page,
                    COUNT(c.id) AS chunk_count
                FROM book_sections bs
                LEFT JOIN chunks c ON c.section_id = bs.id AND c.book_id = bs.book_id
                WHERE bs.book_id = :book_id
                GROUP BY bs.id
                ORDER BY bs.section_index ASC
            """),
            {"book_id": book_id},
        )
        sections = [
            {
                "id": int(r.id),
                "parent_id": _opt_int(r.parent_id),
                "section_index": int(r.section_index),
                "level": int(r.level),
                "section_type": str(r.section_type),
                "source": _opt_str(r.source),
                "title": str(r.title),
                "start_page": int(r.start_page),
                "end_page": int(r.end_page),
                "chunk_count": int(r.chunk_count or 0),
            }
            for r in sections_res.fetchall()
        ]
        sec_by_id = {s["id"]: s for s in sections}
        for s in sections:
            pid = s.get("parent_id")
            if pid is not None and pid in sec_by_id:
                sec_by_id[pid]["chunk_count"] += s["chunk_count"]

        where_clauses: List[str] = ["TRUE"]
        params: dict = {
            "book_id": book_id,
            "skip": int(skip),
            "limit": int(limit),
        }

        if section_id is not None:
            where_clauses.append(
                "(bc.section_id = :section_id OR bs.parent_id = :section_id)"
            )
            params["section_id"] = int(section_id)

        if page is not None:
            where_clauses.append(
                "((bc.page_number <= :page AND bc.end_page_number >= :page)"
                " OR p.content_page_number = :page_str"
                " OR p_end.content_page_number = :page_str)"
            )
            params["page"] = int(page)
            params["page_str"] = str(page)

        if filter_type == "cross_page":
            where_clauses.append("bc.end_page_number > bc.page_number")
        elif filter_type == "unembedded":
            where_clauses.append("NOT bc.has_embedding")
        elif filter_type == "short":
            where_clauses.append("bc.char_count < 350")
        elif filter_type == "oversized":
            where_clauses.append("bc.char_count > 2500")

        if text_query:
            escaped_q = (
                text_query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            )
            where_clauses.append("bc.text ILIKE :ilike_q ESCAPE '\\'")
            params["ilike_q"] = f"%{escaped_q}%"

        if query_embedding is not None:
            params["embedding"] = str(query_embedding)
            sim_select_sql = """
                CASE
                    WHEN c.embedding IS NOT NULL
                        THEN 1 - (c.embedding <=> CAST(:embedding AS vector))
                    ELSE NULL
                END AS similarity
            """
            order_sql = (
                "bc.similarity DESC NULLS LAST, bc.page_number ASC, bc.chunk_index ASC"
            )
        else:
            sim_select_sql = "NULL::float8 AS similarity"
            order_sql = "bc.page_number ASC, bc.chunk_index ASC"

        sec_title_expr = _section_title_case_sql()
        where_sql = " AND ".join(where_clauses)

        chunks_res = await self.session.execute(
            text(f"""
                WITH book_chunks AS (
                    SELECT
                        c.id,
                        c.chunk_index,
                        c.page_number,
                        COALESCE(c.end_page_number, c.page_number) AS end_page_number,
                        c.section_id,
                        c.text,
                        char_length(c.text) AS char_count,
                        c.text_hash,
                        (c.embedding IS NOT NULL) AS has_embedding,
                        LAG(c.text) OVER (
                            PARTITION BY c.section_id
                            ORDER BY c.page_number ASC, c.chunk_index ASC
                        ) AS prev_text,
                        {sim_select_sql}
                    FROM chunks c
                    WHERE c.book_id = :book_id
                )
                SELECT
                    bc.id,
                    bc.chunk_index,
                    bc.page_number,
                    bc.end_page_number,
                    bc.section_id,
                    {sec_title_expr} AS section_title,
                    bc.text,
                    bc.char_count,
                    bc.text_hash,
                    bc.has_embedding,
                    bc.prev_text,
                    bc.similarity,
                    p.content_page_number,
                    p_end.content_page_number AS end_content_page_number,
                    COUNT(*) OVER() AS total_matching
                FROM book_chunks bc
                LEFT JOIN pages p
                    ON p.book_id = :book_id AND p.page_number = bc.page_number
                LEFT JOIN pages p_end
                    ON p_end.book_id = :book_id AND p_end.page_number = bc.end_page_number
                LEFT JOIN book_sections bs ON bs.id = bc.section_id
                LEFT JOIN book_sections parent_bs ON parent_bs.id = bs.parent_id
                WHERE {where_sql}
                ORDER BY {order_sql}
                OFFSET :skip
                LIMIT :limit
            """),
            params,
        )
        rows = chunks_res.fetchall()
        total_matching = int(rows[0].total_matching) if rows else 0

        return {
            "stats": {
                "total_chunks": int(getattr(stats_row, "total_chunks", 0) or 0),
                "embedded_chunks": int(getattr(stats_row, "embedded_chunks", 0) or 0),
                "unembedded_chunks": int(
                    getattr(stats_row, "unembedded_chunks", 0) or 0
                ),
                "cross_page_chunks": int(
                    getattr(stats_row, "cross_page_chunks", 0) or 0
                ),
                "short_chunks": int(getattr(stats_row, "short_chunks", 0) or 0),
                "oversized_chunks": int(getattr(stats_row, "oversized_chunks", 0) or 0),
                "sections_count": len(sections),
            },
            "sections": sections,
            "total_matching": total_matching,
            "chunks": [
                {
                    "id": int(r.id),
                    "chunk_index": int(r.chunk_index),
                    "page_number": int(r.page_number),
                    "end_page_number": int(r.end_page_number),
                    "content_page_number": _opt_str(r.content_page_number),
                    "end_content_page_number": _opt_str(r.end_content_page_number)
                    or _opt_str(r.content_page_number),
                    "section_id": _opt_int(r.section_id),
                    "section_title": _opt_str(r.section_title),
                    "text": str(r.text),
                    "char_count": int(r.char_count),
                    "text_hash": _opt_str(r.text_hash),
                    "has_embedding": bool(r.has_embedding),
                    "prev_text": _opt_str(r.prev_text),
                    "similarity": (
                        round(float(r.similarity), 4)
                        if r.similarity is not None
                        else None
                    ),
                }
                for r in rows
            ],
        }


def get_chunks_repository(session: AsyncSession) -> ChunksRepository:
    """Factory function for dependency injection"""
    return ChunksRepository(session)
