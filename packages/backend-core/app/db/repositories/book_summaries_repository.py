"""Book summaries repository — vector search over per-book semantic summaries."""

from __future__ import annotations

from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import BookSummary
from app.db.repositories.base_repository import BaseRepository


class BookSummariesRepository(BaseRepository[BookSummary]):
    def __init__(self, session: AsyncSession):
        super().__init__(session, BookSummary)

    async def summary_search(
        self,
        query_embedding: List[float],
        book_ids: Optional[List[str]] = None,
        categories: Optional[List[str]] = None,
        threshold: float = 0.30,
        limit: Optional[int] = None,
        is_staff: Optional[bool] = None,
    ) -> List[str]:
        """
        Return book_ids whose summaries are most similar to query_embedding.

        Uses pgvector cosine distance (<=>). Results are ordered by similarity DESC.
        Pass limit to cap the number of returned books (e.g. for agent tool calls).
        """
        from sqlalchemy import text
        from app.services.rag.context import resolve_rag_is_staff

        embedding_str = str(query_embedding)
        limit_clause = "LIMIT :limit" if limit is not None else ""
        join_clause = "JOIN books b ON s.book_id = b.id"
        access_sql = (
            "b.status != 'error'"
            if resolve_rag_is_staff(is_staff)
            else "b.status = 'ready' AND (b.visibility = 'public' OR b.visibility IS NULL)"
        )
        cat_filter = (
            "AND b.categories && CAST(:categories AS text[])" if categories else ""
        )

        if book_ids is not None:
            if not book_ids:
                return []
            query = text(f"""
                SELECT
                    s.book_id,
                    1 - (s.embedding <=> CAST(:embedding AS vector(3072))) AS similarity
                FROM book_summaries s
                {join_clause}
                WHERE s.book_id = ANY(:book_ids)
                  AND {access_sql}
                  {cat_filter}
                  AND 1 - (s.embedding <=> CAST(:embedding AS vector(3072))) > :threshold
                ORDER BY similarity DESC
                {limit_clause}
            """)
            params = {
                "embedding": embedding_str,
                "threshold": threshold,
                "book_ids": book_ids,
            }
        else:
            query = text(f"""
                SELECT
                    s.book_id,
                    1 - (s.embedding::halfvec(3072) <=> CAST(:embedding AS halfvec(3072))) AS similarity
                FROM book_summaries s
                {join_clause}
                WHERE 1 - (s.embedding::halfvec(3072) <=> CAST(:embedding AS halfvec(3072))) > :threshold
                  AND {access_sql}
                  {cat_filter}
                ORDER BY similarity DESC
                {limit_clause}
            """)
            params = {"embedding": embedding_str, "threshold": threshold}

        if categories:
            params["categories"] = categories

        if limit is not None:
            params["limit"] = limit

        result = await self.session.execute(query, params)
        return [str(row.book_id) for row in result.fetchall()]

    async def upsert(
        self,
        book_id: str,
        summary: str,
        embedding: List[float],
        summary_en: Optional[str] = None,
    ) -> None:
        """Insert or replace the summary (and optional English translation) for a book."""
        from sqlalchemy import func

        values = {
            "book_id": book_id,
            "summary": summary,
            "embedding": embedding,
            "generated_at": func.now(),
        }
        if summary_en is not None:
            values["summary_en"] = summary_en

        stmt = insert(BookSummary).values(**values)
        update_set = {
            "summary": stmt.excluded.summary,
            "embedding": stmt.excluded.embedding,
            "generated_at": func.now(),
        }
        if summary_en is not None:
            update_set["summary_en"] = stmt.excluded.summary_en

        stmt = stmt.on_conflict_do_update(
            index_elements=["book_id"],
            set_=update_set,
        )
        await self.session.execute(stmt)
        await self.session.flush()

    async def get_summaries_for_books(
        self,
        book_ids: List[str],
        text_filter: Optional[List[str]] = None,
        is_staff: Optional[bool] = None,
    ) -> List[dict]:
        """Return summary text + book metadata for the given book_ids.

        If text_filter is given, only summaries that contain at least one of
        those terms (case-insensitive) are returned.
        """
        from app.db.models import Book
        from app.services.rag.context import resolve_rag_is_staff
        from sqlalchemy import or_

        access_clauses = (
            [Book.status != "error"]
            if resolve_rag_is_staff(is_staff)
            else [
                Book.status == "ready",
                or_(
                    Book.visibility == "public",
                    Book.visibility.is_(None),
                    Book.visibility == "",
                ),
            ]
        )

        stmt = (
            select(
                BookSummary.book_id,
                BookSummary.summary,
                Book.title,
                Book.volume,
                Book.author,
            )
            .join(Book, Book.id == BookSummary.book_id)
            .where(BookSummary.book_id.in_(book_ids))
            .where(BookSummary.summary.isnot(None))
            .where(*access_clauses)
        )
        if text_filter:
            stmt = stmt.where(
                or_(*[BookSummary.summary.ilike(f"%{term}%") for term in text_filter])
            )
        result = await self.session.execute(stmt)
        return [
            {
                "book_id": str(row.book_id),
                "summary": row.summary,
                "title": row.title,
                "volume": row.volume,
                "author": row.author,
            }
            for row in result.fetchall()
        ]

    async def get_by_book_id(self, book_id: str) -> Optional[BookSummary]:
        result = await self.session.execute(
            select(BookSummary).where(BookSummary.book_id == book_id)
        )
        return result.scalar_one_or_none()
