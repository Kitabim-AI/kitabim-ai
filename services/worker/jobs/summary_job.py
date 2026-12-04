"""
Summary Job — generates and stores a deep structured Uyghur summary + embedding for one book.

Triggered by:
  - pipeline_driver when a book first reaches 'ready' status
  - summary_scanner for backfill / retry of failed books
  - POST /api/books/{book_id}/reprocess/summary (admin manual regeneration)

Process:
  1. Load all non-TOC page texts for the book (ordered by page_number)
  2. Pass full text to LLM (SUMMARY_MAX_CHARS=3M chars is a safety ceiling for outlier books)
  3. Call Gemini summary model (summary_gemini_model, falling back to rag_gemini_chat_model)
  4. Sanitize formatting and embed the summary using GeminiEmbeddings
  5. Upsert into book_summaries table

Job failure does not affect book availability — get_book_summary falls back to reading
introductory book pages when no precomputed summary row exists.
"""

from __future__ import annotations

import logging

from google.genai import types
from sqlalchemy import func, select, update

from app.core.config import settings
from app.core.prompts import BOOK_SUMMARY_PROMPT
from app.db import session as db_session
from app.db.models import Book, BookSummary, Page
from app.db.repositories.book_summaries_repository import BookSummariesRepository
from app.db.repositories.system_configs_repository import SystemConfigsRepository
from app.llm import build_text_chain
from app.llm.models import GeminiEmbeddings, disabled_thinking_config
from app.services.library_showcase_service import clean_book_summary
from app.utils.observability import log_json

logger = logging.getLogger("app.worker.summary_job")


def _sample_text(pages_text: list[str], max_chars: int) -> str:
    """
    Concatenate page texts and sample if total exceeds max_chars.
    Strategy: take first 40%, middle 20%, last 40% to get broad coverage.
    """
    full_text = "\n\n".join(t for t in pages_text if t)
    if len(full_text) <= max_chars:
        return full_text

    log_json(
        logger,
        logging.WARNING,
        "Truncating book text for summary LLM request",
        original_length=len(full_text),
        target_length=max_chars,
    )

    first = full_text[: int(max_chars * 0.4)]
    mid_start = len(full_text) // 2 - int(max_chars * 0.1)
    mid_end = mid_start + int(max_chars * 0.2)
    middle = full_text[mid_start:mid_end]
    last = full_text[-int(max_chars * 0.4) :]
    return first + "\n\n...\n\n" + middle + "\n\n...\n\n" + last


async def summary_job(ctx, book_id: str) -> None:
    log_json(logger, logging.INFO, "summary job started", book_id=book_id)

    try:
        async with db_session.async_session_factory() as session:
            # Fetch models from system_configs (summary_gemini_model falls back to rag_gemini_chat_model)
            config_repo = SystemConfigsRepository(session)
            gemini_chat_model = await config_repo.get_value(
                "summary_gemini_model"
            ) or await config_repo.get_value("rag_gemini_chat_model")
            if not gemini_chat_model:
                raise RuntimeError(
                    "system_config 'summary_gemini_model' (or 'rag_gemini_chat_model') is not set"
                )
            gemini_embedding_model = await config_repo.get_value("embed_gemini_model")
            if not gemini_embedding_model:
                raise RuntimeError("system_config 'embed_gemini_model' is not set")
            configured_max_chars = await config_repo.get_value("summary_max_chars")

            # Load book metadata
            result = await session.execute(select(Book).where(Book.id == book_id))
            book = result.scalar_one_or_none()
            if not book:
                log_json(
                    logger,
                    logging.WARNING,
                    "summary job: book not found",
                    book_id=book_id,
                )
                return

            # Load all page texts ordered by page_number, excluding TOC
            result = await session.execute(
                select(Page.text)
                .where(
                    Page.book_id == book_id,
                    Page.text.isnot(None),
                    Page.is_toc.is_(False),
                )
                .order_by(Page.page_number)
            )
            pages_text = [row[0] for row in result.fetchall() if row[0]]

        if not pages_text:
            async with db_session.async_session_factory() as session:
                await session.execute(
                    update(BookSummary)
                    .where(BookSummary.book_id == book_id)
                    .values(generated_at=func.now())
                )
                await session.commit()
            log_json(
                logger,
                logging.WARNING,
                "summary job: no page text found",
                book_id=book_id,
            )
            return

        # Determine safety limit from system_configs (falling back to env SUMMARY_MAX_CHARS)
        try:
            max_chars = (
                int(configured_max_chars)
                if configured_max_chars is not None
                and str(configured_max_chars).strip() != ""
                else settings.summary_max_chars
            )
        except (TypeError, ValueError):
            max_chars = settings.summary_max_chars
        # If it's a 1.0 model or custom/smaller, restrict to a safe default (e.g., 100k chars)
        # to prevent API errors. Most modern models (1.5, 2.0) support 1M+ tokens.
        is_large_context_model = (
            any(
                m in gemini_chat_model.lower()
                for m in [
                    "1.5",
                    "2.0",
                    "gemini-3",
                    "gemini-4",
                    "hydrogen",
                    "argon",
                    "carbon",
                    "flash",
                    "pro",
                    "ultra",
                ]
            )
            and "1.0" not in gemini_chat_model.lower()
        )

        if not is_large_context_model:
            max_chars = min(max_chars, 100_000)
            log_json(
                logger,
                logging.INFO,
                "Detected smaller model context window, limiting text sample size",
                model=gemini_chat_model,
                max_chars=max_chars,
            )

        sampled_text = _sample_text(pages_text, max_chars)

        # Generate summary via configured Gemini summary model
        book_volume = getattr(book, "volume", None)
        title_for_prompt = (
            f"{book.title or 'Unknown'} (Volume {book_volume})"
            if isinstance(book_volume, int) and not isinstance(book_volume, bool)
            else (book.title or "Unknown")
        )
        summary_gen_config = types.GenerateContentConfig(
            thinking_config=types.ThinkingConfig(
                **disabled_thinking_config(gemini_chat_model)
            ),
            safety_settings=[
                types.SafetySetting(
                    category=types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
                    threshold=types.HarmBlockThreshold.BLOCK_NONE,
                ),
                types.SafetySetting(
                    category=types.HarmCategory.HARM_CATEGORY_HARASSMENT,
                    threshold=types.HarmBlockThreshold.BLOCK_NONE,
                ),
                types.SafetySetting(
                    category=types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
                    threshold=types.HarmBlockThreshold.BLOCK_NONE,
                ),
                types.SafetySetting(
                    category=types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
                    threshold=types.HarmBlockThreshold.BLOCK_NONE,
                ),
                types.SafetySetting(
                    category=types.HarmCategory.HARM_CATEGORY_CIVIC_INTEGRITY,
                    threshold=types.HarmBlockThreshold.BLOCK_NONE,
                ),
            ],
        )
        chain = build_text_chain(
            BOOK_SUMMARY_PROMPT,
            gemini_chat_model,
            run_name="summary_chain",
        )
        summary = await chain.ainvoke(
            {
                "title": title_for_prompt,
                "author": book.author or "Unknown",
                "text": sampled_text,
            },
            config=summary_gen_config,
            timeout_config_key="gemini_summary_timeout",
        )
        summary = clean_book_summary(summary)
        if not summary:
            log_json(
                logger,
                logging.WARNING,
                "summary job: LLM returned empty summary",
                book_id=book_id,
            )
            return

        # Embed the summary
        embeddings_model = GeminiEmbeddings(gemini_embedding_model)
        vectors = await embeddings_model.aembed_documents([summary])
        embedding = vectors[0]

        async with db_session.async_session_factory() as session:
            repo = BookSummariesRepository(session)
            await repo.upsert(book_id=book_id, summary=summary, embedding=embedding)
            await session.commit()

        log_json(
            logger,
            logging.INFO,
            "summary job completed",
            book_id=book_id,
            summary_chars=len(summary),
            text_chars=len(sampled_text),
        )

    except Exception as exc:
        log_json(
            logger, logging.ERROR, "summary job failed", book_id=book_id, error=str(exc)
        )
        raise
