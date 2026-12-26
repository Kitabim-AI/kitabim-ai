"""
Summary Scanner — backfill and retry for book_summaries.

Catches cases the pipeline_driver hook misses:
  1. Books that were already 'ready' before this feature was deployed
  2. Books whose summary generation failed (no row in book_summaries, with retries remaining)
  3. Books whose summary was cleared for regeneration (summary IS NULL)
  4. Books whose OCR was replaced via backfill (`BookSummary.generated_at < Book.ocr_backfill_at`)
     and whose existing summary is NOT already in the latest format

Routing:
  - `summary_batch_enabled == 'true'`: bundles claimed books into Gemini Batch API job(s)
    via `submit_batch_summary_job`, skipping books already in an active BatchSummaryJob.
  - `summary_batch_enabled == 'false'`: enqueues online `summary_job` per book.

Runs every 5 minutes. Batch size controlled by system_config 'summary_scanner_batch_size'
(default 5).
"""

from __future__ import annotations

import logging

from sqlalchemy import and_, exists, or_, select

from app.db import session as db_session
from app.db.models import Book, BookSummary, Page
from app.db.repositories.system_configs_repository import SystemConfigsRepository
from app.services.batch_summary_service import (
    _is_truthy_config,
    get_active_batch_summary_book_ids,
    has_latest_book_summary_sql_expr,
    submit_batch_summary_job,
)
from app.services.book_metadata_translation_service import (
    translate_missing_book_metadata,
)
from app.utils.observability import log_json

logger = logging.getLogger("app.worker.summary_scanner")


async def run_summary_scanner(ctx) -> None:
    redis = ctx["redis"]

    async with db_session.async_session_factory() as session:
        config_repo = SystemConfigsRepository(session)
        batch_size = int(await config_repo.get_value("summary_scanner_batch_size", "5"))
        batch_enabled_str = await config_repo.get_value(
            "summary_batch_enabled", "false"
        )
        batch_enabled = str(batch_enabled_str or "").lower() in ("true", "1", "yes")
        editor_enabled = _is_truthy_config(
            await config_repo.get_value("summary_editor_enabled", "false")
        )
        max_retries = int(
            await config_repo.get_value("summary_batch_max_retry_count", "3")
        )

        in_flight_book_ids = await get_active_batch_summary_book_ids(session)

        has_non_toc_text = exists(
            select(1).where(
                Page.book_id == Book.id,
                Page.text.isnot(None),
                Page.is_toc.is_(False),
            )
        )

        conditions = [
            Book.status == "ready",
            Book.summary_retry_count < max_retries,
            has_non_toc_text,
            or_(
                BookSummary.book_id.is_(None),
                BookSummary.summary.is_(None),
                BookSummary.embedding.is_(None),
                and_(
                    Book.ocr_backfill_at.isnot(None),
                    BookSummary.generated_at < Book.ocr_backfill_at,
                    ~has_latest_book_summary_sql_expr(),
                ),
            ),
        ]
        if in_flight_book_ids:
            conditions.append(~Book.id.in_(list(in_flight_book_ids)))

        stmt = (
            select(Book.id)
            .outerjoin(BookSummary, Book.id == BookSummary.book_id)
            .where(*conditions)
            .limit(batch_size)
        )
        result = await session.execute(stmt)
        book_ids = [row[0] for row in result.fetchall()]

    if editor_enabled:
        try:
            async with db_session.async_session_factory() as meta_session:
                await translate_missing_book_metadata(meta_session)
        except Exception as exc:
            log_json(
                logger,
                logging.ERROR,
                "summary scanner: failed to auto-translate missing book metadata",
                error=str(exc),
            )

    if not book_ids:
        return

    if batch_enabled:
        async with db_session.async_session_factory() as submit_session:
            jobs = await submit_batch_summary_job(submit_session, book_ids)
        if jobs:
            log_json(
                logger,
                logging.INFO,
                "summary scanner submitted batch summary jobs",
                books_claimed=len(book_ids),
                jobs_submitted=len(jobs),
            )
        return

    newly_enqueued = []
    for book_id in book_ids:
        job = await redis.enqueue_job(
            "summary_job", book_id=book_id, _job_id=f"summary:{book_id}"
        )
        if job is not None:
            newly_enqueued.append(book_id)
        else:
            log_json(
                logger,
                logging.DEBUG,
                "summary scanner: job already queued or running",
                book_id=book_id,
            )

    if not newly_enqueued:
        return

    log_json(
        logger, logging.INFO, "summary scanner enqueued jobs", count=len(newly_enqueued)
    )
