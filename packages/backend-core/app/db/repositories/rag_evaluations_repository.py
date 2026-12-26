"""RAG evaluations repository"""

from __future__ import annotations

import re
from typing import List, Optional
from datetime import datetime, UTC

from sqlalchemy import select, func, update as sql_update
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.models import RAGEvaluation
from app.db.repositories.base_repository import BaseRepository

MIN_SAMPLE_EVAL_SCORE = 0.8
MIN_VERIFIED_CACHE_SCORE = 0.85

_DEICTIC_PAGE_QUERY_RE = re.compile(
    r"(?:بۇ\s*بەت|مۇشۇ\s*بەت|ھازىرقى\s*بەت|ئوقۇۋاتقان\s*بەت|\bthis\s+page\b|\bcurrent\s+page\b)",
    re.IGNORECASE,
)


def is_qualifying_sample_answer(
    row: Optional[RAGEvaluation],
    min_score: float = MIN_SAMPLE_EVAL_SCORE,
) -> bool:
    """Return True when a RAGEvaluation row has a non-empty answer and all
    completed evaluation scores are >= min_score (default 0.8 / 80%)."""
    if row is None:
        return False
    if not row.answer or not row.answer.strip():
        return False
    if row.eval_status != "completed":
        return False
    required_scores = (
        row.faithfulness_score,
        row.answer_relevance_score,
        row.context_precision_score,
    )
    if any(score is None or score < min_score for score in required_scores):
        return False
    if row.context_recall_score is not None and row.context_recall_score < min_score:
        return False
    return True


class RAGEvaluationsRepository(BaseRepository[RAGEvaluation]):
    """Repository for RAG evaluation metrics and analytics"""

    def __init__(self, session: AsyncSession):
        super().__init__(session, RAGEvaluation)

    async def create_evaluation(
        self,
        book_id: Optional[str],
        is_global: bool,
        question: str,
        current_page: Optional[int],
        retrieved_count: int,
        context_chars: int,
        scores: Optional[List[float]],
        category_filter: List[str],
        latency_ms: int,
        answer_chars: int,
        user_id: Optional[str] = None,
        agent_steps: Optional[int] = None,
        tools_called: Optional[List[str]] = None,
        retry_count: Optional[int] = None,
        final_chunk_count: Optional[int] = None,
        faithfulness_score: Optional[float] = None,
        answer_relevance_score: Optional[float] = None,
        context_precision_score: Optional[float] = None,
        context_recall_score: Optional[float] = None,
        eval_status: str = "skipped",
        answer: Optional[str] = None,
        retrieved_context: Optional[str] = None,
        is_first_turn: bool = False,
        language: str = "ug",
        input_tokens: int = 0,
        output_tokens: int = 0,
        cost_usd: float = 0,
    ) -> RAGEvaluation:
        """Create a new RAG evaluation record"""
        evaluation = await self.create(
            book_id=book_id,
            is_global=is_global,
            question=question,
            current_page=current_page,
            retrieved_count=retrieved_count,
            context_chars=context_chars,
            scores=scores,
            category_filter=category_filter,
            latency_ms=latency_ms,
            answer_chars=answer_chars,
            user_id=user_id,
            ts=datetime.now(UTC),
            agent_steps=agent_steps,
            tools_called=tools_called,
            retry_count=retry_count,
            final_chunk_count=final_chunk_count,
            faithfulness_score=faithfulness_score,
            answer_relevance_score=answer_relevance_score,
            context_precision_score=context_precision_score,
            context_recall_score=context_recall_score,
            eval_status=eval_status,
            answer=answer,
            retrieved_context=retrieved_context,
            is_first_turn=is_first_turn,
            language=(language or "ug")[:8],
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
        )
        return evaluation

    async def get_recent_standalone_questions(
        self, limit: int = 20, language: Optional[str] = None
    ) -> List[str]:
        """Return recent distinct first-turn questions for the home page rotator."""
        stmt = select(RAGEvaluation.question).where(
            RAGEvaluation.is_first_turn.is_(True)
        )
        if language:
            stmt = stmt.where(RAGEvaluation.language == language)
        stmt = stmt.order_by(RAGEvaluation.ts.desc()).limit(limit * 3)
        result = await self.session.execute(stmt)
        rows = result.scalars().all()
        seen: set[str] = set()
        unique: List[str] = []
        for q in rows:
            key = q.strip().lower()
            if key not in seen:
                seen.add(key)
                unique.append(q)
            if len(unique) == limit:
                break
        return unique

    async def get_recent_evaluations(
        self, limit: int = 100, book_id: Optional[str] = None
    ) -> List[RAGEvaluation]:
        """Get recent evaluations, optionally filtered by book"""
        stmt = select(RAGEvaluation).order_by(RAGEvaluation.ts.desc()).limit(limit)

        if book_id:
            stmt = stmt.where(RAGEvaluation.book_id == book_id)

        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_average_latency(
        self, since: Optional[datetime] = None, book_id: Optional[str] = None
    ) -> float:
        """Calculate average latency for RAG queries"""
        stmt = select(func.avg(RAGEvaluation.latency_ms))

        conditions = []
        if since:
            conditions.append(RAGEvaluation.ts >= since)
        if book_id:
            conditions.append(RAGEvaluation.book_id == book_id)

        if conditions:
            from sqlalchemy import and_

            stmt = stmt.where(and_(*conditions))

        result = await self.session.execute(stmt)
        avg = result.scalar_one_or_none()
        return float(avg) if avg is not None else 0.0

    async def get_stats_summary(self, since: Optional[datetime] = None) -> dict:
        """
        Get summary statistics for RAG evaluations.

        Returns metrics like average latency, retrieval count, context size, etc.
        """
        stmt = select(
            func.count().label("total_queries"),
            func.avg(RAGEvaluation.latency_ms).label("avg_latency_ms"),
            func.avg(RAGEvaluation.retrieved_count).label("avg_retrieved"),
            func.avg(RAGEvaluation.context_chars).label("avg_context_chars"),
            func.avg(RAGEvaluation.answer_chars).label("avg_answer_chars"),
            func.avg(RAGEvaluation.faithfulness_score).label("avg_faithfulness"),
            func.avg(RAGEvaluation.answer_relevance_score).label(
                "avg_answer_relevance"
            ),
        )

        if since:
            stmt = stmt.where(RAGEvaluation.ts >= since)

        result = await self.session.execute(stmt)
        row = result.fetchone()

        return {
            "total_queries": row.total_queries or 0,
            "avg_latency_ms": float(row.avg_latency_ms or 0),
            "avg_retrieved": float(row.avg_retrieved or 0),
            "avg_context_chars": float(row.avg_context_chars or 0),
            "avg_answer_chars": float(row.avg_answer_chars or 0),
            "avg_faithfulness": float(row.avg_faithfulness)
            if row.avg_faithfulness is not None
            else None,
            "avg_answer_relevance": float(row.avg_answer_relevance)
            if row.avg_answer_relevance is not None
            else None,
        }

    async def get_questions_paginated(
        self,
        limit: int = 20,
        offset: int = 0,
        query: Optional[str] = None,
        language: Optional[str] = None,
    ) -> tuple[List[RAGEvaluation], int]:
        """Return all questions descending by ts, with total count for pagination."""
        from app.db.models import User, Book

        count_stmt = select(func.count()).select_from(RAGEvaluation)
        if query:
            count_stmt = count_stmt.where(RAGEvaluation.question.ilike(f"%{query}%"))
        if language:
            count_stmt = count_stmt.where(RAGEvaluation.language == language)
        count_result = await self.session.execute(count_stmt)
        total = count_result.scalar_one()

        stmt = (
            select(
                RAGEvaluation,
                User.display_name,
                User.email,
                Book.title.label("book_title"),
                Book.title_en.label("book_title_en"),
                Book.author.label("book_author"),
                Book.author_en.label("book_author_en"),
            )
            .outerjoin(User, RAGEvaluation.user_id == User.id)
            .outerjoin(Book, RAGEvaluation.book_id == Book.id)
            .order_by(RAGEvaluation.ts.desc())
            .limit(limit)
            .offset(offset)
        )
        if query:
            stmt = stmt.where(RAGEvaluation.question.ilike(f"%{query}%"))
        if language:
            stmt = stmt.where(RAGEvaluation.language == language)
        result = await self.session.execute(stmt)
        items: List[RAGEvaluation] = []
        for (
            eval_row,
            display_name,
            email,
            book_title,
            book_title_en,
            book_author,
            book_author_en,
        ) in result.all():
            eval_row.user_display_name = display_name or email  # type: ignore[attr-defined]
            eval_row.book_title = book_title  # type: ignore[attr-defined]
            eval_row.book_title_en = book_title_en  # type: ignore[attr-defined]
            eval_row.book_author = book_author  # type: ignore[attr-defined]
            eval_row.book_author_en = book_author_en  # type: ignore[attr-defined]
            items.append(eval_row)
        return items, total

    async def toggle_show_on_homepage(
        self, eval_id: int, value: bool
    ) -> Optional[RAGEvaluation]:
        """Set or clear the show_on_homepage flag for a question."""
        await self.session.execute(
            sql_update(RAGEvaluation)
            .where(RAGEvaluation.id == eval_id)
            .values(show_on_homepage=value)
        )
        await self.session.commit()
        return await self.session.get(RAGEvaluation, eval_id)

    async def get_featured_questions(
        self, limit: int = 20, language: Optional[str] = None
    ) -> List[str]:
        """Return questions flagged show_on_homepage=True, most recent first."""
        stmt = select(RAGEvaluation.question).where(
            RAGEvaluation.show_on_homepage.is_(True)
        )
        if language:
            stmt = stmt.where(RAGEvaluation.language == language)
        stmt = stmt.order_by(RAGEvaluation.ts.desc()).limit(limit)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_featured_question_items(
        self, limit: int = 20, language: Optional[str] = None
    ) -> List[RAGEvaluation]:
        """Return RAGEvaluation rows flagged show_on_homepage=True, most recent first."""
        stmt = select(RAGEvaluation).where(RAGEvaluation.show_on_homepage.is_(True))
        if language:
            stmt = stmt.where(RAGEvaluation.language == language)
        stmt = stmt.order_by(RAGEvaluation.ts.desc()).limit(limit)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_qualifying_sample_evaluation(
        self,
        question: str,
        eval_id: Optional[int] = None,
        min_score: float = MIN_SAMPLE_EVAL_SCORE,
        language: Optional[str] = None,
    ) -> Optional[RAGEvaluation]:
        """Look up the original homepage sample question row (show_on_homepage=True)
        and return it only if it has a stored answer and all eval scores >= min_score."""
        normalized_q = (question or "").strip()
        if not normalized_q:
            return None

        row: Optional[RAGEvaluation] = None
        if eval_id is not None:
            conds = [
                RAGEvaluation.id == eval_id,
                RAGEvaluation.show_on_homepage.is_(True),
                func.trim(RAGEvaluation.question) == normalized_q,
            ]
            if language:
                conds.append(RAGEvaluation.language == language)
            stmt = select(RAGEvaluation).where(*conds)
            result = await self.session.execute(stmt)
            row = result.scalar_one_or_none()
            if row is not None:
                return (
                    row
                    if is_qualifying_sample_answer(row, min_score=min_score)
                    else None
                )

        fallback_conds = [
            RAGEvaluation.show_on_homepage.is_(True),
            func.trim(RAGEvaluation.question) == normalized_q,
        ]
        if language:
            fallback_conds.append(RAGEvaluation.language == language)
        fallback_stmt = (
            select(RAGEvaluation)
            .where(*fallback_conds)
            .order_by(RAGEvaluation.ts.desc())
            .limit(1)
        )
        fallback_res = await self.session.execute(fallback_stmt)
        row = fallback_res.scalar_one_or_none()
        return row if is_qualifying_sample_answer(row, min_score=min_score) else None

    async def get_qualifying_cached_evaluation(
        self,
        *,
        question: str,
        is_global: bool,
        book_id: Optional[str] = None,
        category_filter: Optional[List[str]] = None,
        min_score: float = MIN_VERIFIED_CACHE_SCORE,
        language: Optional[str] = None,
    ) -> Optional[RAGEvaluation]:
        """Look up a verified first-turn `RAGEvaluation` matching exact normalized
        question + scope (`is_global`, `book_id`, `category_filter`, `language`)
        with all judge scores >= `min_score` (default 85%) and no negative user feedback.

        Never caches deictic current-page questions or turns that executed
        `get_current_page`.
        """
        normalized_q = " ".join((question or "").strip().split())
        if not normalized_q or _DEICTIC_PAGE_QUERY_RE.search(normalized_q):
            return None

        conditions = [
            RAGEvaluation.is_first_turn.is_(True),
            RAGEvaluation.eval_status == "completed",
            RAGEvaluation.is_global.is_(bool(is_global)),
            (RAGEvaluation.user_feedback.is_(None))
            | (RAGEvaluation.user_feedback != "negative"),
            func.regexp_replace(func.trim(RAGEvaluation.question), r"\s+", " ", "g")
            == normalized_q,
        ]
        if language:
            conditions.append(RAGEvaluation.language == language)
        if is_global:
            conditions.append(RAGEvaluation.book_id.is_(None))
        else:
            if not book_id:
                return None
            conditions.append(RAGEvaluation.book_id == book_id)

        stmt = (
            select(RAGEvaluation)
            .where(*conditions)
            .order_by(RAGEvaluation.ts.desc())
            .limit(5)
        )
        res = await self.session.execute(stmt)
        target_cats = list(category_filter or [])
        for row in res.scalars().all():
            if "get_current_page" in (row.tools_called or []):
                continue
            if list(row.category_filter or []) != target_cats:
                continue
            if is_qualifying_sample_answer(row, min_score=min_score):
                return row
        return None

    async def resolve_sample_used_book_ids(self, eval_row: RAGEvaluation) -> List[str]:
        """Recover used_book_ids for a cached RAGEvaluation from its linked
        ConversationMessage (if any) and/or ref:<book_id>: citations in the answer."""
        import re
        from app.db.models import ConversationMessage

        ordered_ids: List[str] = []
        seen: set[str] = set()
        non_book_targets = {"quran", "graph", "knowledge_graph"}

        def _add(bid: object) -> None:
            if isinstance(bid, str):
                cleaned = bid.strip()
                if cleaned and cleaned not in non_book_targets and cleaned not in seen:
                    seen.add(cleaned)
                    ordered_ids.append(cleaned)

        if eval_row.id is not None:
            msg_stmt = (
                select(ConversationMessage.used_book_ids)
                .where(
                    ConversationMessage.eval_id == eval_row.id,
                    ConversationMessage.role == "model",
                )
                .limit(1)
            )
            msg_res = await self.session.execute(msg_stmt)
            stored_ids = msg_res.scalar_one_or_none()
            if isinstance(stored_ids, list):
                for item in stored_ids:
                    _add(item)

        if eval_row.answer:
            for match in re.finditer(r"\(ref:([^:)\s]+)(?::[^)]*)?\)", eval_row.answer):
                _add(match.group(1))

        if eval_row.book_id:
            _add(eval_row.book_id)

        return ordered_ids

    async def update_feedback(
        self,
        eval_id: int,
        feedback: Optional[str],
    ) -> Optional[RAGEvaluation]:
        """Record or clear user thumbs-up/down feedback on an evaluation row."""
        values: dict = {"user_feedback": feedback}

        await self.session.execute(
            sql_update(RAGEvaluation)
            .where(RAGEvaluation.id == eval_id)
            .values(**values)
        )
        await self.session.commit()
        return await self.session.get(RAGEvaluation, eval_id)


def get_rag_evaluations_repository(session: AsyncSession) -> RAGEvaluationsRepository:
    """Factory function for dependency injection"""
    return RAGEvaluationsRepository(session)
