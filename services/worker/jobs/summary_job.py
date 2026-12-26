"""
Summary Job — generates and stores a deep structured Uyghur summary + embedding for one book.

Triggered by:
  - pipeline_driver when a book first reaches 'ready' status
  - summary_scanner for backfill / retry of failed books (when summary_batch_enabled == 'false')
  - POST /api/books/{book_id}/reprocess/summary (admin manual regeneration)

Routing:
  - When `summary_batch_enabled == 'true'`, submits a Gemini Batch API summary job
    via `submit_batch_summary_job` (subsequently ingested by `batch_summary_poller_scanner`).
  - When `summary_batch_enabled == 'false'`, executes online via Gemini `generate_content`
    and `GeminiEmbeddings`, then upserts directly into `book_summaries`.

Job failure does not affect book availability — get_book_summary falls back to reading
introductory book pages when no precomputed summary row exists.
"""

from __future__ import annotations

import logging

from google.genai import types
from sqlalchemy import func, select, update

from app.core.prompts import BOOK_SUMMARY_PROMPT
from app.db import session as db_session
from app.db.models import Book, BookSummary, Page
from app.db.repositories.book_summaries_repository import BookSummariesRepository
from app.db.repositories.system_configs_repository import SystemConfigsRepository
from app.llm import build_text_chain
from app.llm.models import GeminiEmbeddings, disabled_thinking_config
from app.services.batch_summary_service import (
    _is_truthy_config,
    format_book_summary_title,
    polish_and_translate_summary_online,
    resolve_summary_max_chars,
    sample_book_summary_text,
    submit_batch_summary_job,
)
from app.services.cache_service import cache_service
from app.services.library_showcase_service import (
    clean_book_summary,
    is_latest_book_summary_format,
)
from app.utils.observability import log_json

logger = logging.getLogger("app.worker.summary_job")

# Backwards-compatible alias
_sample_text = sample_book_summary_text


async def summary_job(ctx, book_id: str, force: bool = False) -> None:
    log_json(logger, logging.INFO, "summary job started", book_id=book_id, force=force)

    try:
        async with db_session.async_session_factory() as session:
            config_repo = SystemConfigsRepository(session)
            editor_enabled = _is_truthy_config(
                await config_repo.get_value("summary_editor_enabled", "false")
            )
            if not force:
                existing_res = await session.execute(
                    select(BookSummary.summary, BookSummary.summary_en).where(
                        BookSummary.book_id == book_id,
                        BookSummary.summary.isnot(None),
                        BookSummary.embedding.isnot(None),
                    )
                )
                existing_row = (
                    existing_res.first() if hasattr(existing_res, "first") else None
                )
                existing_summary = existing_row[0] if existing_row else None
                existing_summary_en = existing_row[1] if existing_row else None
                has_required_en = (not editor_enabled) or bool(
                    isinstance(existing_summary_en, str) and existing_summary_en.strip()
                )
                if (
                    isinstance(existing_summary, str)
                    and is_latest_book_summary_format(existing_summary)
                    and has_required_en
                ):
                    log_json(
                        logger,
                        logging.INFO,
                        "summary job skipped: summary already in latest format",
                        book_id=book_id,
                    )
                    return

            batch_enabled_str = await config_repo.get_value(
                "summary_batch_enabled", "false"
            )
            batch_enabled = str(batch_enabled_str or "").lower() in (
                "true",
                "1",
                "yes",
            )
            if batch_enabled:
                jobs = await submit_batch_summary_job(session, [book_id], force=force)
                log_json(
                    logger,
                    logging.INFO,
                    "summary job routed to Gemini Batch API",
                    book_id=book_id,
                    force=force,
                    jobs_submitted=len(jobs),
                )
                return

            # Online fallback path: fetch models from system_configs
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

        max_chars = resolve_summary_max_chars(configured_max_chars, gemini_chat_model)
        sampled_text = sample_book_summary_text(pages_text, max_chars)
        title_for_prompt = format_book_summary_title(book)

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

        summary_en = None
        title_en = None
        author_en = None
        if editor_enabled:
            async with db_session.async_session_factory() as editor_session:
                polished_res = await polish_and_translate_summary_online(
                    editor_session, book, summary
                )
            if len(polished_res) == 4:
                polished_ug, polished_en, title_en, author_en = polished_res
            else:
                polished_ug, polished_en = polished_res
            if not polished_ug or not polished_en:
                raise RuntimeError(
                    f"Pass 2 polish/translate returned incomplete JSON for book {book_id}"
                )
            summary = polished_ug
            summary_en = polished_en

        # Embed the (polished) Uyghur summary
        embeddings_model = GeminiEmbeddings(gemini_embedding_model)
        vectors = await embeddings_model.aembed_documents([summary])
        embedding = vectors[0]

        async with db_session.async_session_factory() as session:
            repo = BookSummariesRepository(session)
            upsert_kwargs = {
                "book_id": book_id,
                "summary": summary,
                "embedding": embedding,
            }
            if summary_en is not None:
                upsert_kwargs["summary_en"] = summary_en
            await repo.upsert(**upsert_kwargs)
            book_update_values = {"summary_retry_count": 0}
            if title_en and not (getattr(book, "title_en", None) or "").strip():
                book_update_values["title_en"] = title_en
            if (
                author_en
                and (getattr(book, "author", None) or "").strip()
                and not (getattr(book, "author_en", None) or "").strip()
            ):
                book_update_values["author_en"] = author_en
            await session.execute(
                update(Book).where(Book.id == book_id).values(**book_update_values)
            )
            await session.commit()

        try:
            await cache_service.delete_pattern("rag:summary_search:*")
        except Exception:
            pass

        log_json(
            logger,
            logging.INFO,
            "summary job completed",
            book_id=book_id,
            summary_chars=len(summary),
            text_chars=len(sampled_text),
        )

    except Exception as exc:
        try:
            async with db_session.async_session_factory() as fail_session:
                await fail_session.execute(
                    update(Book)
                    .where(Book.id == book_id)
                    .values(summary_retry_count=Book.summary_retry_count + 1)
                )
                await fail_session.commit()
        except Exception:
            pass
        log_json(
            logger, logging.ERROR, "summary job failed", book_id=book_id, error=str(exc)
        )
        raise
