"""Books repository with SQLAlchemy"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from sqlalchemy import select, func, or_, and_, case
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.pipeline import (
    BOOK_MILESTONE_COMPLETE,
    CURRENT_SURYA_OCR_VERSION,
    FAILED_PAGE_MILESTONES,
    PAGE_MILESTONE_ATTR_BY_STEP,
    PAGE_MILESTONE_IDLE,
    PAGE_MILESTONE_IN_PROGRESS,
    PAGE_MILESTONE_SUCCEEDED,
    PIPELINE_STEP_STRUCTURE,
    PIPELINE_STEP_SUMMARY,
    STEP_DONE_MILESTONE_BY_STEP,
)
from app.db.models import Book, Page, BookSummary
from app.db.repositories.base_repository import BaseRepository


def _book_step_counts(
    milestone_val: Optional[str], total_pages: int, *, default_complete: bool = False
) -> tuple[int, int, int]:
    """Convert a book-scoped milestone ('idle'|'in_progress'|'complete'|'failed'|'partial_failure')
    into (done, failed, active) page-equivalent counts for pipeline_stats."""
    if milestone_val == BOOK_MILESTONE_COMPLETE or (
        default_complete and not isinstance(milestone_val, str)
    ):
        return total_pages, 0, 0
    if milestone_val == "in_progress":
        return 0, 0, total_pages
    if milestone_val in ("failed", "partial_failure"):
        return 0, total_pages, 0
    return 0, 0, 0


class BooksRepository(BaseRepository[Book]):
    """Repository for books with custom query methods"""

    def __init__(self, session: AsyncSession):
        super().__init__(session, Book)

    async def update_one(self, id: str, **kwargs) -> Optional[Book]:
        """Update book by primary key, preserving `structure_claimed_at` / `chunking_claimed_at`
        when resetting `structure_milestone` / `chunking_milestone` to `idle` while a job is `in_progress`."""
        from app.core.pipeline import BOOK_MILESTONE_IDLE
        from app.services.book_structure_service import (
            preserve_active_chunking_claim,
            preserve_active_structure_claim,
        )

        if kwargs.get("structure_milestone") == BOOK_MILESTONE_IDLE:
            kwargs.setdefault("structure_retry_count", 0)
            if kwargs.get("structure_claimed_at") is None:
                kwargs["structure_claimed_at"] = preserve_active_structure_claim()
        if kwargs.get("chunking_milestone") == BOOK_MILESTONE_IDLE:
            kwargs.setdefault("chunking_retry_count", 0)
            if kwargs.get("chunking_claimed_at") is None:
                kwargs["chunking_claimed_at"] = preserve_active_chunking_claim()
        return await super().update_one(id, **kwargs)

    async def find_by_hash(self, content_hash: str) -> Optional[Book]:
        """Find book by content hash (for duplicate detection)"""
        result = await self.session.execute(
            select(Book).where(Book.content_hash == content_hash)
        )
        return result.scalar_one_or_none()

    async def find_by_filename(self, file_name: str) -> Optional[Book]:
        """Find book by file name"""
        result = await self.session.execute(
            select(Book).where(Book.file_name == file_name)
        )
        return result.scalar_one_or_none()

    async def find_many(
        self,
        status: Optional[str] = None,
        visibility: Optional[str] = None,
        categories: Optional[List[str]] = None,
        search_query: Optional[str] = None,
        skip: int = 0,
        limit: int = 100,
        sort_by: str = "upload_date",
        sort_order: str = "DESC",
    ) -> List[Book]:
        """
        Find books with filtering, search, and pagination.

        Replaces the complex MongoDB-style query building in postgres_helpers.py.
        """
        stmt = select(Book)

        # Build WHERE conditions
        conditions = []

        if status:
            conditions.append(Book.status == status)

        if visibility:
            conditions.append(Book.visibility == visibility)

        if categories:
            # PostgreSQL array overlap operator &&
            # This checks if any category in the list exists in the book's categories array
            conditions.append(Book.categories.overlap(categories))

        if search_query:
            # Check if the query ends with a volume number (e.g. "لېيىغان بۇلاق 7")
            import re

            volume_match = re.search(r"\s+(\d+)\s*$", search_query)
            if volume_match:
                title_part = search_query[: volume_match.start()].strip()
                volume_num = int(volume_match.group(1))
                if title_part:
                    search_filter = or_(
                        Book.title.ilike(f"%{title_part}%"),
                        Book.title_en.ilike(f"%{title_part}%"),
                        Book.author.ilike(f"%{title_part}%"),
                        Book.author_en.ilike(f"%{title_part}%"),
                        func.array_to_string(Book.categories, ",").ilike(
                            f"%{title_part}%"
                        ),
                    )
                    conditions.append(search_filter)
                    conditions.append(Book.volume == volume_num)
                else:
                    # Only a number was typed — fall back to normal search
                    conditions.append(
                        or_(
                            Book.title.ilike(f"%{search_query}%"),
                            Book.title_en.ilike(f"%{search_query}%"),
                            Book.author.ilike(f"%{search_query}%"),
                            Book.author_en.ilike(f"%{search_query}%"),
                            func.array_to_string(Book.categories, ",").ilike(
                                f"%{search_query}%"
                            ),
                        )
                    )
            else:
                # Full-text search across title, author (Uyghur & English), and category
                conditions.append(
                    or_(
                        Book.title.ilike(f"%{search_query}%"),
                        Book.title_en.ilike(f"%{search_query}%"),
                        Book.author.ilike(f"%{search_query}%"),
                        Book.author_en.ilike(f"%{search_query}%"),
                        func.array_to_string(Book.categories, ",").ilike(
                            f"%{search_query}%"
                        ),
                    )
                )

        if conditions:
            stmt = stmt.where(and_(*conditions))

        # Sorting
        if sort_by == "upload_date":
            # Enhanced sorting: Group by (title, author) but sort groups by latest arrival,
            # and then sort volumes within each group.
            # This uses a window function to find the max upload date for each 'Work' (Series)
            series_latest = func.max(Book.upload_date).over(
                partition_by=[Book.title, Book.author]
            )

            if sort_order.upper() == "DESC":
                stmt = stmt.order_by(
                    series_latest.desc(),
                    Book.title.asc(),
                    Book.author.asc(),
                    Book.volume.asc().nulls_first(),
                )
            else:
                stmt = stmt.order_by(
                    series_latest.asc(),
                    Book.title.asc(),
                    Book.author.asc(),
                    Book.volume.asc().nulls_first(),
                )
        elif hasattr(Book, sort_by):
            order_col = getattr(Book, sort_by)
            if sort_order.upper() == "DESC":
                stmt = stmt.order_by(order_col.desc())
            else:
                stmt = stmt.order_by(order_col.asc())
        else:
            # Default fallback (same as upload_date enhanced)
            series_latest = func.max(Book.upload_date).over(
                partition_by=[Book.title, Book.author]
            )
            stmt = stmt.order_by(
                series_latest.desc(),
                Book.title.asc(),
                Book.author.asc(),
                Book.volume.asc().nulls_first(),
            )

        # Pagination
        stmt = stmt.offset(skip).limit(limit)

        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_with_page_stats(
        self, book_id: str, step: Optional[str] = None
    ) -> Optional[dict]:
        """
        Get book with aggregated page statistics.

        Args:
            book_id: The book ID to query
            step: Optional pipeline step to query (ocr, chunking, embedding, spell_check, summary)
                  If provided, only queries that specific step for performance optimization.

        Returns book data along with page counts by status.
        """
        # First get the book
        book = await self.get(book_id)
        if not book:
            return None

        # Optimization: If book is ready and all book-scoped milestones are complete
        # (or unset on synthetic test objects), return 100% stats for core steps
        ready_fast_path = book.status == "ready" and all(
            getattr(book, attr, None) in (None, BOOK_MILESTONE_COMPLETE)
            for attr in (
                "spell_check_milestone",
                "structure_milestone",
                "chunking_milestone",
                "embedding_milestone",
            )
        )
        if ready_fast_path:
            tp = book.total_pages or 0
            summary_stmt = select(func.count(BookSummary.book_id)).where(
                BookSummary.book_id == book_id
            )
            summary_res = await self.session.execute(summary_stmt)
            has_summary = (summary_res.scalar() or 0) > 0

            has_graph = book.graph_milestone == BOOK_MILESTONE_COMPLETE

            # For ready books, we still need to check if background spell check is running
            sc_stmt = (
                select(
                    func.count(
                        case(
                            (Page.spell_check_milestone == PAGE_MILESTONE_SUCCEEDED, 1)
                        )
                    ).label("done"),
                    func.count(
                        case(
                            (Page.spell_check_milestone.in_(FAILED_PAGE_MILESTONES), 1)
                        )
                    ).label("failed"),
                    func.count(
                        case(
                            (
                                Page.spell_check_milestone
                                == PAGE_MILESTONE_IN_PROGRESS,
                                1,
                            )
                        )
                    ).label("active"),
                )
                .where(Page.book_id == book_id)
                .group_by(Page.book_id)
            )
            sc_res = await self.session.execute(sc_stmt)
            sc_row = sc_res.fetchone()

            sc_done = sc_row.done if sc_row else 0
            sc_failed = sc_row.failed if sc_row else 0
            sc_active = sc_row.active if sc_row else 0

            return {
                "book": book,
                "page_stats": {},
                "pipeline_stats": {
                    "ocr": tp,
                    "ocr_failed": 0,
                    "ocr_active": 0,
                    "structure": tp,
                    "structure_failed": 0,
                    "structure_active": 0,
                    "chunking": tp,
                    "chunking_failed": 0,
                    "chunking_active": 0,
                    "embedding": tp,
                    "embedding_failed": 0,
                    "embedding_active": 0,
                    "spell_check": sc_done,
                    "spell_check_failed": sc_failed,
                    "spell_check_active": sc_active,
                },
                "has_summary": has_summary,
                "has_graph": has_graph,
                "ocr_done_count": tp,
                "error_count": sc_failed,
                "pending_count": tp - sc_done - sc_active - sc_failed,
                "ocr_processing_count": 0,
            }

        if step == PIPELINE_STEP_STRUCTURE:
            tp = book.total_pages or 0
            st_done, st_failed, st_active = _book_step_counts(
                getattr(book, "structure_milestone", None),
                tp,
                default_complete=(book.status == "ready"),
            )
            return {
                "book": book,
                "page_stats": {},
                "pipeline_stats": {
                    "structure": st_done,
                    "structure_failed": st_failed,
                    "structure_active": st_active,
                },
                "has_summary": False,
                "has_graph": False,
                "ocr_done_count": 0,
                "error_count": st_failed,
                "pending_count": 0,
                "ocr_processing_count": 0,
            }

        # Build query based on which step(s) to fetch
        # If step is provided, only query that specific step for performance
        if step and step != PIPELINE_STEP_SUMMARY:
            # Single-step query optimization
            milestone_field_map = {
                step_name: getattr(Page, field_name)
                for step_name, field_name in PAGE_MILESTONE_ATTR_BY_STEP.items()
            }

            milestone_field = milestone_field_map.get(step)
            if not milestone_field:
                return {
                    "book": book,
                    "page_stats": {},
                    "pipeline_stats": {},
                    "has_summary": False,
                    "ocr_done_count": 0,
                    "error_count": 0,
                    "pending_count": 0,
                    "ocr_processing_count": 0,
                }

            # Query only the specific step
            done_value = STEP_DONE_MILESTONE_BY_STEP[step]
            stats_stmt = (
                select(
                    func.count(Page.id).label("total"),
                    func.count(case((milestone_field == done_value, 1))).label(
                        f"{step}_done"
                    ),
                    func.count(
                        case((milestone_field.in_(FAILED_PAGE_MILESTONES), 1))
                    ).label(f"{step}_failed"),
                    func.count(
                        case((milestone_field == PAGE_MILESTONE_IN_PROGRESS, 1))
                    ).label(f"{step}_active"),
                )
                .where(Page.book_id == book_id)
                .group_by(Page.book_id)
            )
        else:
            # Query all steps (original behavior)
            stats_stmt = (
                select(
                    func.count(Page.id).label("total"),
                    func.count(
                        case((Page.ocr_milestone == PAGE_MILESTONE_SUCCEEDED, 1))
                    ).label("ocr_done"),
                    func.count(
                        case((Page.ocr_milestone.in_(FAILED_PAGE_MILESTONES), 1))
                    ).label("ocr_failed"),
                    func.count(
                        case((Page.ocr_milestone == PAGE_MILESTONE_IN_PROGRESS, 1))
                    ).label("ocr_active"),
                    func.count(
                        case((Page.chunking_milestone == PAGE_MILESTONE_SUCCEEDED, 1))
                    ).label("chunking_done"),
                    func.count(
                        case((Page.chunking_milestone.in_(FAILED_PAGE_MILESTONES), 1))
                    ).label("chunking_failed"),
                    func.count(
                        case((Page.chunking_milestone == PAGE_MILESTONE_IN_PROGRESS, 1))
                    ).label("chunking_active"),
                    func.count(
                        case((Page.embedding_milestone == PAGE_MILESTONE_SUCCEEDED, 1))
                    ).label("embedding_done"),
                    func.count(
                        case((Page.embedding_milestone.in_(FAILED_PAGE_MILESTONES), 1))
                    ).label("embedding_failed"),
                    func.count(
                        case(
                            (Page.embedding_milestone == PAGE_MILESTONE_IN_PROGRESS, 1)
                        )
                    ).label("embedding_active"),
                    func.count(
                        case(
                            (Page.spell_check_milestone == PAGE_MILESTONE_SUCCEEDED, 1)
                        )
                    ).label("spell_check_done"),
                    func.count(
                        case(
                            (Page.spell_check_milestone.in_(FAILED_PAGE_MILESTONES), 1)
                        )
                    ).label("spell_check_failed"),
                    func.count(
                        case(
                            (
                                Page.spell_check_milestone
                                == PAGE_MILESTONE_IN_PROGRESS,
                                1,
                            )
                        )
                    ).label("spell_check_active"),
                    func.count(case((Page.milestone == PAGE_MILESTONE_IDLE, 1))).label(
                        "pending_count"
                    ),
                    func.count(
                        case((Page.milestone == PAGE_MILESTONE_IN_PROGRESS, 1))
                    ).label("processing_count"),
                )
                .where(Page.book_id == book_id)
                .group_by(Page.book_id)
            )

        stats_result = await self.session.execute(stats_stmt)
        row = stats_result.fetchone()

        # Determine if summary exists (only if requested or querying all)
        has_summary = False
        if not step or step == PIPELINE_STEP_SUMMARY:
            summary_stmt = select(func.count(BookSummary.book_id)).where(
                BookSummary.book_id == book_id
            )
            summary_res = await self.session.execute(summary_stmt)
            has_summary = (summary_res.scalar() or 0) > 0

        has_graph = book.graph_milestone == "complete"

        # Handle single-step response
        if step and step != PIPELINE_STEP_SUMMARY:
            if not row:
                return {
                    "book": book,
                    "page_stats": {},
                    "pipeline_stats": {
                        step: 0,
                        f"{step}_failed": 0,
                        f"{step}_active": 0,
                    },
                    "has_summary": False,
                    "has_graph": has_graph if step == "graph" else False,
                    "ocr_done_count": 0,
                    "error_count": 0,
                    "pending_count": 0,
                    "ocr_processing_count": 0,
                }

            return {
                "book": book,
                "page_stats": {},
                "pipeline_stats": {
                    step: getattr(row, f"{step}_done", 0) or 0,
                    f"{step}_failed": getattr(row, f"{step}_failed", 0) or 0,
                    f"{step}_active": getattr(row, f"{step}_active", 0) or 0,
                },
                "has_summary": False,
                "has_graph": has_graph if step == "graph" else False,
                "ocr_done_count": 0,
                "error_count": 0,
                "pending_count": 0,
                "ocr_processing_count": 0,
            }

        st_done, st_failed, st_active = _book_step_counts(
            getattr(book, "structure_milestone", None),
            book.total_pages or 0,
            default_complete=(book.status == "ready"),
        )

        # Handle all-steps response (original behavior)
        # If no pages exist yet
        if not row:
            return {
                "book": book,
                "page_stats": {},
                "pipeline_stats": {
                    "ocr": 0,
                    "ocr_failed": 0,
                    "ocr_active": 0,
                    "structure": st_done,
                    "structure_failed": st_failed,
                    "structure_active": st_active,
                    "chunking": 0,
                    "chunking_failed": 0,
                    "chunking_active": 0,
                    "embedding": 0,
                    "embedding_failed": 0,
                    "embedding_active": 0,
                    "spell_check": 0,
                    "spell_check_failed": 0,
                    "spell_check_active": 0,
                },
                "has_summary": has_summary,
                "has_graph": has_graph,
                "ocr_done_count": 0,
                "error_count": 0,
                "pending_count": 0,
                "ocr_processing_count": 0,
            }

        return {
            "book": book,
            "page_stats": {},  # Removed detailed_stats to avoid DB errors; use pipeline_stats instead
            "pipeline_stats": {
                "ocr": row.ocr_done or 0,
                "ocr_failed": row.ocr_failed or 0,
                "ocr_active": row.ocr_active or 0,
                "structure": st_done,
                "structure_failed": st_failed,
                "structure_active": st_active,
                "chunking": row.chunking_done or 0,
                "chunking_failed": row.chunking_failed or 0,
                "chunking_active": row.chunking_active or 0,
                "embedding": row.embedding_done or 0,
                "embedding_failed": row.embedding_failed or 0,
                "embedding_active": row.embedding_active or 0,
                "spell_check": row.spell_check_done or 0,
                "spell_check_failed": row.spell_check_failed or 0,
                "spell_check_active": row.spell_check_active or 0,
            },
            "has_summary": has_summary,
            "has_graph": has_graph,
            "ocr_done_count": row.ocr_done or 0,
            "error_count": (row.ocr_failed or 0)
            + st_failed
            + (row.chunking_failed or 0)
            + (row.embedding_failed or 0)
            + (row.spell_check_failed or 0),
            "pending_count": row.pending_count or 0,
            "ocr_processing_count": row.processing_count or 0,
        }

    async def get_batch_stats(self, book_ids: List[str]) -> dict[str, dict]:
        """
        Fetch pipeline statistics and summary status for multiple books in batch.
        Replaces N+1 calls to get_with_page_stats for much better performance.
        """
        if not book_ids:
            return {}

        # Use a short-lived cache for batch stats to avoid hitting the pages table
        # on every admin page refresh/poll (books don't change that fast)
        # Note: We use a simple in-memory cache for now

        # 0. Optimization: Identify which books are 'ready' vs 'processing'
        # For 'ready' books, we can assume 100% stats and skip scanning pages
        books_stmt = select(
            Book.id,
            Book.status,
            Book.total_pages,
            Book.graph_milestone,
            Book.structure_milestone,
        ).where(Book.id.in_(book_ids))
        books_res = await self.session.execute(books_stmt)
        books_info = {
            str(row.id): {
                "status": row.status,
                "total_pages": row.total_pages,
                "graph_milestone": row.graph_milestone,
                "structure_milestone": getattr(row, "structure_milestone", None),
            }
            for row in books_res.fetchall()
        }

        # 1. Fetch milestone stats for ALL requested books
        # Note: We must scan all books because 'ready' books may still have background
        # spell-check or word-indexing tasks running (or reset to idle).
        milestone_stats_stmt = (
            select(
                Page.book_id,
                func.count(
                    case((Page.ocr_milestone == PAGE_MILESTONE_SUCCEEDED, 1))
                ).label("ocr"),
                func.count(
                    case((Page.ocr_milestone.in_(FAILED_PAGE_MILESTONES), 1))
                ).label("ocr_failed"),
                func.count(
                    case((Page.ocr_milestone == PAGE_MILESTONE_IN_PROGRESS, 1))
                ).label("ocr_active"),
                func.count(
                    case((Page.chunking_milestone == PAGE_MILESTONE_SUCCEEDED, 1))
                ).label("chunking"),
                func.count(
                    case((Page.chunking_milestone.in_(FAILED_PAGE_MILESTONES), 1))
                ).label("chunking_failed"),
                func.count(
                    case((Page.chunking_milestone == PAGE_MILESTONE_IN_PROGRESS, 1))
                ).label("chunking_active"),
                func.count(
                    case((Page.embedding_milestone == PAGE_MILESTONE_SUCCEEDED, 1))
                ).label("embedding"),
                func.count(
                    case((Page.embedding_milestone.in_(FAILED_PAGE_MILESTONES), 1))
                ).label("embedding_failed"),
                func.count(
                    case((Page.embedding_milestone == PAGE_MILESTONE_IN_PROGRESS, 1))
                ).label("embedding_active"),
                func.count(
                    case((Page.spell_check_milestone == PAGE_MILESTONE_SUCCEEDED, 1))
                ).label("spell_check"),
                func.count(
                    case((Page.spell_check_milestone.in_(FAILED_PAGE_MILESTONES), 1))
                ).label("spell_check_failed"),
                func.count(
                    case((Page.spell_check_milestone == PAGE_MILESTONE_IN_PROGRESS, 1))
                ).label("spell_check_active"),
            )
            .where(Page.book_id.in_(book_ids))
            .group_by(Page.book_id)
        )
        results = {}
        m_result = await self.session.execute(milestone_stats_stmt)
        for row in m_result.fetchall():
            bid = str(row.book_id)
            info = books_info.get(bid, {})
            tp = info.get("total_pages") or 0
            st_done, st_failed, st_active = _book_step_counts(
                info.get("structure_milestone"),
                tp,
                default_complete=(info.get("status") == "ready"),
            )
            results[bid] = {
                "pipeline_stats": {
                    "ocr": row.ocr,
                    "ocr_failed": row.ocr_failed,
                    "ocr_active": row.ocr_active,
                    "structure": st_done,
                    "structure_failed": st_failed,
                    "structure_active": st_active,
                    "chunking": row.chunking,
                    "chunking_failed": row.chunking_failed,
                    "chunking_active": row.chunking_active,
                    "embedding": row.embedding,
                    "embedding_failed": row.embedding_failed,
                    "embedding_active": row.embedding_active,
                    "spell_check": row.spell_check,
                    "spell_check_failed": row.spell_check_failed,
                    "spell_check_active": row.spell_check_active,
                }
            }

        # 2. Determine which books have summaries in one query
        summary_stmt = select(BookSummary.book_id).where(
            BookSummary.book_id.in_(book_ids)
        )
        summary_res = await self.session.execute(summary_stmt)
        books_with_summary = {row[0] for row in summary_res.fetchall()}

        books_with_graph = {
            bid
            for bid, info in books_info.items()
            if info.get("graph_milestone") == BOOK_MILESTONE_COMPLETE
        }

        # 3. Assemble final results
        final_results = {}
        for bid in book_ids:
            info = books_info.get(bid, {})
            status = info.get("status")
            tp = info.get("total_pages") or 0

            # Get stats (either from DB for processing or 100% for ready)
            if bid in results:
                # Stats from DB scan
                stats = results[bid]["pipeline_stats"]
            else:
                st_done, st_failed, st_active = _book_step_counts(
                    info.get("structure_milestone"),
                    tp,
                    default_complete=(status == "ready"),
                )
                stats = {
                    "ocr": tp if status == "ready" else 0,
                    "ocr_failed": 0,
                    "ocr_active": 0,
                    "structure": st_done,
                    "structure_failed": st_failed,
                    "structure_active": st_active,
                    "chunking": tp if status == "ready" else 0,
                    "chunking_failed": 0,
                    "chunking_active": 0,
                    "embedding": tp if status == "ready" else 0,
                    "embedding_failed": 0,
                    "embedding_active": 0,
                    "spell_check": 0,
                    "spell_check_failed": 0,
                    "spell_check_active": 0,
                }

            final_results[bid] = {
                "pipeline_stats": stats,
                "has_summary": bid in books_with_summary,
                "has_graph": bid in books_with_graph,
            }

        return final_results

    async def list_backfill_candidates(
        self,
        target_ocr_version: str = CURRENT_SURYA_OCR_VERSION,
        limit: int = 500,
    ) -> List[Book]:
        """Return PDF books eligible for Surya OCR backfill ordered by upload_date ASC, id ASC."""
        stmt = (
            select(Book)
            .where(
                Book.file_type == "pdf",
                Book.status != "error",
                Book.ocr_version.is_distinct_from(target_ocr_version),
            )
            .order_by(Book.upload_date.asc(), Book.id.asc())
            .limit(limit)
        )
        res = await self.session.execute(stmt)
        return list(res.scalars().all())

    async def count_pending_index_books(self, spell_check_enabled: bool = True) -> int:
        """Count books with unsubmitted worker backlog across spell_check, structure, chunking, or embedding=idle.

        Excludes books where `embedding_milestone == 'in_progress'` (which are already submitted
        to Gemini Batch API) so local GPU OCR is not throttled by external batch latency.
        """
        conditions = [
            Book.structure_milestone.in_(["idle", "in_progress"]),
            Book.chunking_milestone.in_(["idle", "in_progress"]),
            Book.embedding_milestone == "idle",
        ]
        if spell_check_enabled:
            conditions.append(
                Book.spell_check_milestone.in_(["idle", "in_progress"]),
            )
        stmt = select(func.count(Book.id)).where(
            Book.status != "error",
            Book.total_pages > 0,
            Book.ocr_milestone == BOOK_MILESTONE_COMPLETE,
            or_(*conditions),
        )
        res = await self.session.execute(stmt)
        return int(res.scalar_one() or 0)

    async def count_by_status(self, status: str) -> int:
        """Count books by status"""
        return await self.count(status=status)

    async def count_by_visibility(
        self, visibility: str, status: Optional[str] = None
    ) -> int:
        """Count books by visibility and optional status"""
        stmt = (
            select(func.count()).select_from(Book).where(Book.visibility == visibility)
        )

        if status:
            stmt = stmt.where(Book.status == status)

        result = await self.session.execute(stmt)
        return result.scalar_one()

    async def find_stale_processing_books(self, cutoff_time: datetime) -> List[Book]:
        """Find books stuck in processing state since before cutoff_time"""
        stmt = select(Book).where(
            and_(Book.status == "ocr_processing", Book.last_updated < cutoff_time)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def find_stale_pending_books(self, cutoff_time: datetime) -> List[Book]:
        """Find books stuck in pending state since before cutoff_time"""
        stmt = select(Book).where(
            and_(Book.status == "pending", Book.last_updated < cutoff_time)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def find_stale_ocr_done_books(self, cutoff_time: datetime) -> List[Book]:
        """Find books stuck in ocr_done state since before cutoff_time.
        These have finished OCR but indexing/embedding never started."""
        stmt = select(Book).where(
            and_(Book.status == "ocr_done", Book.last_updated < cutoff_time)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def find_stale_indexing_books(self, cutoff_time: datetime) -> List[Book]:
        """Find books stuck in indexing state since before cutoff_time.
        These started embedding but never finished (e.g. process crashed mid-embedding)."""
        stmt = select(Book).where(
            and_(Book.status == "indexing", Book.last_updated < cutoff_time)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    # ------------------------------------------------------------------
    # RAG catalog lookup helpers (used by modular RAG handlers)
    # ------------------------------------------------------------------

    @staticmethod
    def _rag_book_access_clauses(is_staff: Optional[bool] = None) -> list:
        from app.services.rag.context import resolve_rag_is_staff

        if resolve_rag_is_staff(is_staff):
            return [Book.status != "error"]
        return [
            Book.status == "ready",
            or_(
                Book.visibility == "public",
                Book.visibility.is_(None),
                Book.visibility == "",
            ),
        ]

    async def find_author_by_title_in_question(
        self,
        question: str,
        categories: Optional[List[str]] = None,
        is_staff: Optional[bool] = None,
    ) -> Optional[tuple[str, str]]:
        """Return (title, author) if a known book title is word-prefix matched in question.

        Uses the same Uyghur agglutinative suffix matching as the RAG pipeline.
        Returns None when no title is matched.
        """
        access_clauses = self._rag_book_access_clauses(is_staff)
        stmt = select(Book.title, Book.author).where(
            *access_clauses, Book.author.isnot(None)
        )
        if categories:
            from sqlalchemy import text as sa_text

            stmt = stmt.where(
                sa_text("categories && CAST(:cats AS text[])").bindparams(
                    cats=categories
                )
            )

        result = await self.session.execute(stmt)
        rows = [(row[0], row[1]) for row in result.fetchall() if row[0] and row[1]]

        q = question.strip()

        # Prefer longer / multi-word titles first so a shorter title (e.g. "ئىز")
        # never shadows a longer title containing it (e.g. "قانلىق ئىز").
        sorted_rows = sorted(
            rows, key=lambda r: (len(r[0].split()), len(r[0])), reverse=True
        )
        for title, author in sorted_rows:
            if _entity_matches_question(title, q):
                return title, author
        return None

    async def find_books_by_author_in_question(
        self,
        question: str,
        categories: Optional[List[str]] = None,
        is_staff: Optional[bool] = None,
    ) -> List[Book]:
        """Return all books by an author whose name is word-prefix matched in question.

        Returns an empty list when no author is matched.
        """
        access_clauses = self._rag_book_access_clauses(is_staff)
        cat_clause = None
        if categories:
            from sqlalchemy import text as sa_text

            cat_clause = sa_text("categories && CAST(:cats AS text[])").bindparams(
                cats=categories
            )

        stmt = (
            select(Book.author)
            .where(Book.author.isnot(None), *access_clauses)
            .distinct()
        )
        if cat_clause is not None:
            stmt = stmt.where(cat_clause)

        result = await self.session.execute(stmt)
        authors = [row[0] for row in result.fetchall() if row[0]]

        q = question.strip()
        matched_author = next(
            (a for a in authors if _entity_matches_question(a, q)), None
        )
        if not matched_author:
            return []

        stmt = (
            select(Book)
            .where(*access_clauses, Book.author == matched_author)
            .order_by(Book.volume.asc().nulls_first(), Book.title.asc())
        )
        if cat_clause is not None:
            stmt = stmt.where(cat_clause)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def find_sister_volumes(
        self, book_id: str, is_staff: Optional[bool] = None
    ) -> "List[Book]":
        """Return all volumes of the same title+author as book_id, sorted by volume."""
        stmt = select(Book).where(Book.id == book_id)
        result = await self.session.execute(stmt)
        book = result.scalar_one_or_none()
        if not book or not book.title:
            return []

        access_clauses = self._rag_book_access_clauses(is_staff)
        stmt = (
            select(Book)
            .where(
                Book.title == book.title,
                Book.author == book.author,
                *access_clauses,
            )
            .order_by(Book.volume.asc().nulls_first())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def find_existing_ids(
        self, book_ids: List[str], is_staff: Optional[bool] = None
    ) -> set[str]:
        """Return the subset of book_ids that exist and are accessible in `books`.

        Used to drop book IDs the retrieval agent invented (e.g. a title passed
        where an ID belongs) before they scope a search down to zero results.
        """
        if not book_ids:
            return set()
        access_clauses = self._rag_book_access_clauses(is_staff)
        stmt = select(Book.id).where(
            Book.id.in_([str(b) for b in book_ids]),
            *access_clauses,
        )
        result = await self.session.execute(stmt)
        return {str(row[0]) for row in result.fetchall()}

    async def find_titles_by_ids(
        self, book_ids: List[str], is_staff: Optional[bool] = None
    ) -> List[dict]:
        """Return [{id, title, author, volume}] for the given book IDs, title-bearing rows only.

        Used to surface human-readable book identity (not just opaque IDs) to the
        retrieval agent for carried-over conversation context.
        """
        if not book_ids:
            return []
        access_clauses = self._rag_book_access_clauses(is_staff)
        stmt = select(Book.id, Book.title, Book.author, Book.volume).where(
            Book.id.in_(book_ids),
            Book.title.is_not(None),
            *access_clauses,
        )
        result = await self.session.execute(stmt)
        return [
            {"id": str(row[0]), "title": row[1], "author": row[2], "volume": row[3]}
            for row in result.fetchall()
        ]

    async def find_volume_info_by_title_in_question(
        self,
        question: str,
        categories: Optional[List[str]] = None,
        is_staff: Optional[bool] = None,
    ) -> List[dict]:
        """Return [{title, volume, total_pages}] for a book title matched in question.

        Returns an empty list when no title is matched.
        """
        access_clauses = self._rag_book_access_clauses(is_staff)
        cat_clause = None
        if categories:
            from sqlalchemy import text as sa_text

            cat_clause = sa_text("categories && CAST(:cats AS text[])").bindparams(
                cats=categories
            )

        stmt = select(Book.title).where(*access_clauses)
        if cat_clause is not None:
            stmt = stmt.where(cat_clause)

        result = await self.session.execute(stmt)
        titles = [row[0] for row in result.fetchall() if row[0]]

        q = question.strip()

        # Prefer longer / multi-word titles first so a shorter title never
        # shadows a longer title containing it.
        sorted_titles = sorted(
            titles, key=lambda t: (len(t.split()), len(t)), reverse=True
        )
        matched_title = next(
            (t for t in sorted_titles if _entity_matches_question(t, q)), None
        )
        if not matched_title:
            return []

        stmt = (
            select(Book.title, Book.volume, Book.total_pages)
            .where(*access_clauses, Book.title == matched_title)
            .order_by(Book.volume.asc().nulls_first())
        )
        if cat_clause is not None:
            stmt = stmt.where(cat_clause)
        result = await self.session.execute(stmt)
        return [
            {"title": row[0], "volume": row[1], "total_pages": row[2]}
            for row in result.fetchall()
        ]


# ---------------------------------------------------------------------------
# Module-level helpers for Uyghur entity matching (used by catalog methods)
# ---------------------------------------------------------------------------


def _normalize_uyghur(text: str) -> str:
    return (
        text.replace("\u200b", "")
        .replace("\u200c", "")
        .replace("\u200d", "")
        .replace("\u0640", "")
        .replace("\ufeff", "")
        .replace("\u06d0", "\u06cc")
        .replace("\u06d1", "\u06cc")
        .replace("\u0649", "\u06cc")
        .replace("\u064a", "\u06cc")
    )


_PUNCT = "«»،؟!()[]{}\"''"


def _collapse_duplicates(text: str) -> str:
    """Collapse consecutive identical characters into a single character.

    Helps handle Uyghur spelling/transliteration variations where consonants
    are sometimes doubled or simplified (e.g. جالالىددىن vs جالالىدىن).
    """
    if not text:
        return ""
    res = [text[0]]
    for char in text[1:]:
        if char != res[-1]:
            res.append(char)
    return "".join(res)


def _entity_matches_question(entity: str, question: str) -> bool:
    """Word-prefix match handling Uyghur agglutinative suffixes and spelling variants.

    Single-word entities shorter than 4 characters (e.g. 'ئىز', 'داغ') are
    allowed only when explicitly signaled (quoted, followed by a strong title
    indicator, or a bare single-word query) using strict stem+case-suffix
    matching.
    Leading/trailing punctuation (e.g. «») is stripped from question tokens
    so that quoted titles are matched correctly.

    Also handles the ە (U+06D5) → ى alternation that occurs when Uyghur case
    suffixes are attached (e.g. 'بابۇرنامە' matches 'بابۇرنامىنىڭ').
    """
    entity_words = _normalize_uyghur(entity.strip()).split()
    if not entity_words:
        return False
    if len(entity_words) == 1 and len(entity_words[0]) < 4:
        from app.services.rag.utils import entity_matches_question

        return entity_matches_question(entity, question)
    q_words = [_normalize_uyghur(w).strip(_PUNCT) for w in question.strip().split()]

    def _word_matches(e_word: str) -> bool:
        e_norm = _collapse_duplicates(e_word)
        alt = None
        if e_word.endswith("ە"):
            alt = _collapse_duplicates(e_word[:-1] + "\u06cc")

        for q_word in q_words:
            q_norm = _collapse_duplicates(q_word)
            if q_norm.startswith(e_norm) or (
                alt is not None and q_norm.startswith(alt)
            ):
                return True
        return False

    return all(_word_matches(e_word) for e_word in entity_words)


def get_books_repository(session: AsyncSession) -> BooksRepository:
    """Factory function for dependency injection"""
    return BooksRepository(session)
