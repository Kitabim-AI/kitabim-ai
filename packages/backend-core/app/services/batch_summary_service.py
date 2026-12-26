"""
Batch Summary Service — Handles Gemini Batch API book summary request formatting,
audit storage staging, batch submission, status polling, summary cleaning, and
embedding/DB ingestion.
"""

from __future__ import annotations

import io
import json
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from google import genai
from google.genai import types
from sqlalchemy import and_, case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.prompts import (
    BOOK_SUMMARY_POLISH_AND_TRANSLATE_PROMPT,
    BOOK_SUMMARY_PROMPT,
)
from app.db.models import BatchSummaryJob, Book, BookSummary, Page
from app.db.repositories.book_summaries_repository import BookSummariesRepository
from app.db.repositories.system_configs_repository import SystemConfigsRepository
from app.llm.models import GeminiEmbeddings, disabled_thinking_config
from app.services.cache_service import cache_service
from app.services.library_showcase_service import (
    LATEST_SUMMARY_DETAILS_HEADER_PATTERN,
    LATEST_SUMMARY_OVERVIEW_HEADER_PATTERN,
    LATEST_SUMMARY_THEMES_HEADER_PATTERN,
    LEGACY_SUMMARY_ENGLISH_LABEL_PATTERN,
    LEGACY_SUMMARY_HEADER_PATTERN,
    clean_book_summary,
    is_latest_book_summary_format,
)
from app.services.storage_service import storage
from app.utils.observability import log_json

logger = logging.getLogger("app.services.batch_summary_service")

ACTIVE_BATCH_SUMMARY_STATUSES = ("submitting", "submitted", "running")
MAX_BOOKS_PER_BATCH_JOB = 25
MAX_JSONL_BYTES_PER_BATCH_JOB = (
    45 * 1024 * 1024
)  # 45 MiB safety ceiling per Files API upload

_SUMMARY_SAFETY_SETTINGS = [
    {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_CIVIC_INTEGRITY", "threshold": "BLOCK_NONE"},
]

_BLOCKED_FINISH_REASONS = (
    "SAFETY",
    "RECITATION",
    "BLOCKLIST",
    "PROHIBITED_CONTENT",
    "SPII",
    "MALICIOUS",
)


def _get_genai_client() -> genai.Client:
    return genai.Client(api_key=settings.gemini_api_key)


def sample_book_summary_text(pages_text: List[str], max_chars: int) -> str:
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


def resolve_summary_max_chars(configured_max_chars: Any, model_name: str) -> int:
    """Resolve effective summary character ceiling for the configured Gemini model."""
    try:
        max_chars = (
            int(configured_max_chars)
            if configured_max_chars is not None
            and str(configured_max_chars).strip() != ""
            else settings.summary_max_chars
        )
    except (TypeError, ValueError):
        max_chars = settings.summary_max_chars

    is_large_context_model = (
        any(
            m in model_name.lower()
            for m in [
                "1.5",
                "2.0",
                "gemini-3",
                "gemini-4",
                "hydrogen",
                "neon",
                "argon",
                "carbon",
                "flash",
                "pro",
                "ultra",
            ]
        )
        and "1.0" not in model_name.lower()
    )

    if not is_large_context_model:
        max_chars = min(max_chars, 100_000)
        log_json(
            logger,
            logging.INFO,
            "Detected smaller model context window, limiting text sample size",
            model=model_name,
            max_chars=max_chars,
        )

    return max_chars


def format_book_summary_title(book: Any) -> str:
    """Format book title with optional volume suffix for BOOK_SUMMARY_PROMPT."""
    book_volume = getattr(book, "volume", None)
    if isinstance(book_volume, int) and not isinstance(book_volume, bool):
        return f"{book.title or 'Unknown'} (Volume {book_volume})"
    return book.title or "Unknown"


def build_book_summary_prompt(book: Any, sampled_text: str) -> str:
    """Format BOOK_SUMMARY_PROMPT identically to online TextChain execution."""
    return BOOK_SUMMARY_PROMPT.format(
        title=format_book_summary_title(book),
        author=book.author or "Unknown",
        text=sampled_text,
    )


def build_book_summary_polish_prompt(book: Any, draft_summary: str) -> str:
    """Format BOOK_SUMMARY_POLISH_AND_TRANSLATE_PROMPT for Pass 2 copy-edit & English translation."""
    return BOOK_SUMMARY_POLISH_AND_TRANSLATE_PROMPT.format(
        title=format_book_summary_title(book),
        author=book.author or "Unknown",
        draft_summary=draft_summary,
    )


def build_summary_editor_response_schema() -> types.Schema:
    """Structured output schema guaranteeing `summary_ug` is generated before English fields."""
    return types.Schema(
        type=types.Type.OBJECT,
        properties={
            "summary_ug": types.Schema(
                type=types.Type.STRING,
                description="Polished, natural, idiomatic modern Uyghur book summary.",
            ),
            "summary_en": types.Schema(
                type=types.Type.STRING,
                description="Faithful English translation of the polished summary_ug.",
            ),
            "title_en": types.Schema(
                type=types.Type.STRING,
                description="Accurate English translation of the book title, or empty string if missing/unknown.",
            ),
            "author_en": types.Schema(
                type=types.Type.STRING,
                description="Standard Latin-script English rendering of the author name, or empty string if missing/unknown.",
            ),
        },
        required=["summary_ug", "summary_en"],
        property_ordering=["summary_ug", "summary_en", "title_en", "author_en"],
    )


def summary_editor_thinking_config(model_name: str) -> dict:
    """Thinking config tuned for Pass 2 Uyghur literary editing & translation.

    Uses `LOW` to avoid runaway hidden reasoning burning into the 32,768-token
    single-turn output cap (`finishReason=CONTINUATION`) and to keep per-book
    Batch API costs controlled.
    """
    clean = (
        model_name.replace("models/", "", 1)
        if model_name.startswith("models/")
        else model_name
    ).lower()
    if any(
        tag in clean
        for tag in ("gemini-4", "3.1-pro", "3-pro", "3.7", "3.8", "3.1", "3.6")
    ):
        return {"thinking_level": "LOW"}
    return {}


_JSON_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL)
_POLISH_MIN_CHARS = 200
_POLISH_LEAK_RE = re.compile(
    r"(?:^\s*\.{3}\s*$|\bWait[—-]\s*do NOT\b|\bWait no!\b|outside of the JSON)",
    re.IGNORECASE,
)


def _is_valid_polished_text(text: str) -> bool:
    """Reject placeholder ('...'), truncated stubs, and reasoning-leak outputs."""
    stripped = (text or "").strip()
    if len(stripped) < _POLISH_MIN_CHARS:
        return False
    if _POLISH_LEAK_RE.search(stripped):
        return False
    return True


def _clean_english_summary(text: str) -> str:
    """Trim English summary output and strip accidental leading code fences/whitespace."""
    return text.strip()


def _clean_optional_metadata_en(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned or cleaned.lower() == "unknown":
        return None
    return cleaned


def parse_polished_summary_bundle(
    raw_text: str,
) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str]]:
    """Parse Pass 2 JSON output into `(summary_ug, summary_en, title_en, author_en)`."""
    if not raw_text or not raw_text.strip():
        return None, None, None, None
    candidate = raw_text.strip()
    m = _JSON_FENCE_RE.match(candidate)
    if m:
        candidate = m.group(1).strip()
    try:
        payload = json.loads(candidate)
    except json.JSONDecodeError:
        # Fallback: extract outer JSON object if extra text surrounded it
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start == -1 or end <= start:
            return None, None, None, None
        try:
            payload = json.loads(candidate[start : end + 1])
        except json.JSONDecodeError:
            return None, None, None, None

    if not isinstance(payload, dict):
        return None, None, None, None

    raw_ug = payload.get("summary_ug")
    raw_en = payload.get("summary_en")
    cleaned_ug = clean_book_summary(raw_ug) if isinstance(raw_ug, str) else ""
    cleaned_en = _clean_english_summary(raw_en) if isinstance(raw_en, str) else ""
    if not _is_valid_polished_text(cleaned_ug):
        cleaned_ug = ""
    if not _is_valid_polished_text(cleaned_en):
        cleaned_en = ""
    title_en = _clean_optional_metadata_en(payload.get("title_en"))
    author_en = _clean_optional_metadata_en(payload.get("author_en"))
    return (cleaned_ug or None), (cleaned_en or None), title_en, author_en


def parse_polished_summary_payload(
    raw_text: str,
) -> Tuple[Optional[str], Optional[str]]:
    """Parse Pass 2 JSON output into `(cleaned_summary_ug, cleaned_summary_en)`."""
    ug, en, _title_en, _author_en = parse_polished_summary_bundle(raw_text)
    return ug, en


def _is_truthy_config(val: Any) -> bool:
    return str(val or "").strip().lower() in ("true", "1", "yes")


def _build_polish_generation_config(model: str) -> types.GenerateContentConfig:
    thinking_kwargs = summary_editor_thinking_config(model)
    cfg_kwargs: Dict[str, Any] = {
        "temperature": 0.3,
        "response_mime_type": "application/json",
        "response_schema": build_summary_editor_response_schema(),
        "safety_settings": [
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
    }
    if thinking_kwargs:
        cfg_kwargs["thinking_config"] = types.ThinkingConfig(**thinking_kwargs)
    return types.GenerateContentConfig(**cfg_kwargs)


async def polish_and_translate_summary_online(
    session: AsyncSession,
    book: Any,
    draft_summary: str,
) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str]]:
    """Run Pass 2 (Uyghur copy-edit + English summary/title/author) online in a single call."""
    config_repo = SystemConfigsRepository(session)
    editor_model_raw = (
        await config_repo.get_value("summary_editor_model") or "gemini-4-carbon"
    )
    model = (
        editor_model_raw.replace("models/", "", 1)
        if editor_model_raw.startswith("models/")
        else editor_model_raw
    )
    prompt = build_book_summary_polish_prompt(book, draft_summary)
    gen_config = _build_polish_generation_config(model)
    client = _get_genai_client()
    response = await client.aio.models.generate_content(
        model=model,
        contents=prompt,
        config=gen_config,
    )
    raw_text = response.text or ""
    return parse_polished_summary_bundle(raw_text)


async def _upload_and_create_batch_summary_jobs(
    session: AsyncSession,
    prepared_entries: List[Tuple[str, bytes]],
    *,
    model: str,
    stage: str,
) -> List[BatchSummaryJob]:
    """Chunk prepared JSONL entries, upload to audit storage + Gemini Files API, and create BatchSummaryJob rows."""
    sub_batches: List[List[Tuple[str, bytes]]] = []
    cur_batch: List[Tuple[str, bytes]] = []
    cur_bytes = 0
    for item in prepared_entries:
        item_len = len(item[1]) + 1
        if cur_batch and (
            len(cur_batch) >= MAX_BOOKS_PER_BATCH_JOB
            or cur_bytes + item_len > MAX_JSONL_BYTES_PER_BATCH_JOB
        ):
            sub_batches.append(cur_batch)
            cur_batch = []
            cur_bytes = 0
        cur_batch.append(item)
        cur_bytes += item_len
    if cur_batch:
        sub_batches.append(cur_batch)

    created_jobs: List[BatchSummaryJob] = []

    for batch_items in sub_batches:
        job_id = str(uuid.uuid4())
        slice_book_ids = [bid for bid, _ in batch_items]
        jsonl_content = b"\n".join(line for _, line in batch_items)
        remote_input_path = f"batch_summary/{stage}/inputs/{job_id}.jsonl"
        gcs_input_uri: Optional[str] = None
        gemini_batch_id: Optional[str] = None
        status = "submitted"
        err_msg: Optional[str] = None

        try:
            await storage.upload_bytes(jsonl_content, remote_input_path)
            gcs_input_uri = storage.get_gs_uri(remote_input_path)

            client = _get_genai_client()
            uploaded_file = client.files.upload(
                file=io.BytesIO(jsonl_content),
                config=types.UploadFileConfig(
                    display_name=f"batch_summary_{stage}_{job_id}",
                    mime_type="application/jsonl",
                ),
            )
            batch_job = client.batches.create(
                model=model,
                src=uploaded_file.name,
            )
            gemini_batch_id = batch_job.name
            log_json(
                logger,
                logging.INFO,
                "Submitted Gemini Batch Summary job",
                job_id=job_id,
                stage=stage,
                model=model,
                gemini_batch_id=gemini_batch_id,
                book_ids=slice_book_ids,
                book_count=len(slice_book_ids),
            )
        except Exception as exc:
            err_msg = str(exc)[:500]
            log_json(
                logger,
                logging.ERROR,
                "Failed to submit Gemini Batch Summary job",
                job_id=job_id,
                stage=stage,
                model=model,
                book_ids=slice_book_ids,
                error=err_msg,
            )
            status = "failed"

        batch_job_row = BatchSummaryJob(
            id=job_id,
            gemini_batch_id=gemini_batch_id,
            book_ids=slice_book_ids,
            status=status,
            stage=stage,
            gcs_input_uri=gcs_input_uri,
            total_books=len(slice_book_ids),
            error=err_msg,
            submitted_at=datetime.now(timezone.utc) if status == "submitted" else None,
        )
        session.add(batch_job_row)
        created_jobs.append(batch_job_row)

        if status == "failed":
            await session.execute(
                update(Book)
                .where(Book.id.in_(slice_book_ids))
                .values(summary_retry_count=Book.summary_retry_count + 1)
            )

    await session.commit()
    return created_jobs


async def submit_batch_summary_polish_job(
    session: AsyncSession,
    book_drafts: List[Tuple[str, str]],
    *,
    force: bool = False,
) -> List[BatchSummaryJob]:
    """
    Submit Pass 2 Gemini Batch API job(s) that polish draft Uyghur summaries and
    produce faithful English translations in a single structured JSON call per book.
    """
    if not book_drafts:
        return []

    deduped: List[Tuple[str, str]] = []
    seen: Set[str] = set()
    for bid, draft_text in book_drafts:
        if bid and draft_text and draft_text.strip() and bid not in seen:
            seen.add(bid)
            deduped.append((bid, draft_text.strip()))

    if not deduped:
        return []

    if force:
        await _supersede_active_batch_summary_for_books(
            session, {bid for bid, _ in deduped}
        )

    config_repo = SystemConfigsRepository(session)
    editor_model_raw = (
        await config_repo.get_value("summary_editor_model") or "gemini-4-carbon"
    )
    model = (
        editor_model_raw.replace("models/", "", 1)
        if editor_model_raw.startswith("models/")
        else editor_model_raw
    )
    gen_config = _build_polish_generation_config(model)
    gen_config_dict = gen_config.model_dump(
        by_alias=True, mode="json", exclude_none=True
    )
    # Remove duplicate safetySettings if serialized inside generationConfig (batch expects top-level request.safetySettings)
    gen_config_dict.pop("safetySettings", None)

    prepared_entries: List[Tuple[str, bytes]] = []
    for book_id, draft_text in deduped:
        book_res = await session.execute(select(Book).where(Book.id == book_id))
        book = book_res.scalar_one_or_none()
        if not book:
            log_json(
                logger,
                logging.WARNING,
                "Batch summary polish submission: book not found",
                book_id=book_id,
            )
            continue

        prompt = build_book_summary_polish_prompt(book, draft_text)
        request_entry = {
            "custom_id": f"book_{book_id}",
            "key": f"book_{book_id}",
            "request": {
                "contents": [
                    {
                        "role": "user",
                        "parts": [{"text": prompt}],
                    }
                ],
                "safetySettings": _SUMMARY_SAFETY_SETTINGS,
                "generationConfig": gen_config_dict,
            },
        }
        prepared_entries.append((book_id, json.dumps(request_entry).encode("utf-8")))

    if not prepared_entries:
        return []

    return await _upload_and_create_batch_summary_jobs(
        session,
        prepared_entries,
        model=model,
        stage="polish",
    )


async def submit_batch_summary_polish_for_existing(
    session: AsyncSession,
    book_ids: List[str],
    *,
    force: bool = False,
) -> List[BatchSummaryJob]:
    """
    Submit existing `book_summaries` rows directly into Pass 2 (`stage='polish'`)
    without re-reading raw book pages.
    """
    if not book_ids:
        return []

    deduped_ids: List[str] = []
    seen: Set[str] = set()
    for bid in book_ids:
        if bid and bid not in seen:
            seen.add(bid)
            deduped_ids.append(bid)

    if not force:
        in_flight = await get_active_batch_summary_book_ids(session)
        if in_flight:
            deduped_ids = [bid for bid in deduped_ids if bid not in in_flight]
            if not deduped_ids:
                return []

    stmt = select(BookSummary.book_id, BookSummary.summary).where(
        BookSummary.book_id.in_(deduped_ids),
        BookSummary.summary.isnot(None),
    )
    if not force:
        stmt = stmt.where(BookSummary.summary_en.is_(None))
    res = await session.execute(stmt)
    drafts = [
        (row[0], row[1])
        for row in res.fetchall()
        if isinstance(row[0], str) and isinstance(row[1], str) and row[1].strip()
    ]
    if not drafts:
        return []

    return await submit_batch_summary_polish_job(session, drafts, force=force)


def has_latest_book_summary_sql_expr():
    """SQLAlchemy predicate matching `BookSummary` rows already generated in the latest format with a valid embedding."""
    return and_(
        BookSummary.book_id.isnot(None),
        BookSummary.summary.isnot(None),
        BookSummary.embedding.isnot(None),
        BookSummary.summary.op("~")(LATEST_SUMMARY_OVERVIEW_HEADER_PATTERN),
        BookSummary.summary.op("~")(LATEST_SUMMARY_DETAILS_HEADER_PATTERN),
        BookSummary.summary.op("~")(LATEST_SUMMARY_THEMES_HEADER_PATTERN),
        BookSummary.summary.op("!~")(LEGACY_SUMMARY_HEADER_PATTERN),
        BookSummary.summary.op("!~*")(LEGACY_SUMMARY_ENGLISH_LABEL_PATTERN),
    )


async def get_active_batch_summary_book_ids(
    session: AsyncSession,
    *,
    exclude_job_id: Optional[str] = None,
) -> Set[str]:
    """Return all book_ids currently tracked by an active BatchSummaryJob."""
    stmt = select(BatchSummaryJob).where(
        BatchSummaryJob.status.in_(ACTIVE_BATCH_SUMMARY_STATUSES)
    )
    if exclude_job_id is not None:
        stmt = stmt.where(BatchSummaryJob.id != exclude_job_id)

    res = await session.execute(stmt)
    scalars = res.scalars() if hasattr(res, "scalars") else None
    rows = (
        list(scalars.all()) if scalars is not None and hasattr(scalars, "all") else []
    )

    in_flight: Set[str] = set()
    for row in rows:
        for bid in getattr(row, "book_ids", None) or []:
            if isinstance(bid, str) and bid:
                in_flight.add(bid)
    return in_flight


async def _supersede_active_batch_summary_for_books(
    session: AsyncSession,
    target_book_ids: Set[str],
) -> None:
    """
    Remove `target_book_ids` from any active BatchSummaryJob rows (used when an admin
    triggers a forced manual summary reprocess). Cancels single-book active jobs in place.
    """
    if not target_book_ids:
        return

    res = await session.execute(
        select(BatchSummaryJob).where(
            BatchSummaryJob.status.in_(ACTIVE_BATCH_SUMMARY_STATUSES)
        )
    )
    scalars = res.scalars() if hasattr(res, "scalars") else None
    rows = (
        list(scalars.all()) if scalars is not None and hasattr(scalars, "all") else []
    )
    if not rows:
        return

    now = datetime.now(timezone.utc)
    client: Optional[genai.Client] = None

    for job in rows:
        current_ids = list(getattr(job, "book_ids", None) or [])
        if not any(bid in target_book_ids for bid in current_ids):
            continue

        remaining = [bid for bid in current_ids if bid not in target_book_ids]
        if not remaining:
            if getattr(job, "gemini_batch_id", None):
                try:
                    if client is None:
                        client = _get_genai_client()
                    if hasattr(client.batches, "cancel"):
                        client.batches.cancel(name=job.gemini_batch_id)
                except Exception as exc:
                    log_json(
                        logger,
                        logging.WARNING,
                        "Best-effort cancel of superseded Gemini Batch Summary job failed",
                        job_id=job.id,
                        gemini_batch_id=job.gemini_batch_id,
                        error=str(exc)[:300],
                    )
            job.status = "cancelled"
            job.error = "Superseded by manual summary reprocess"
            job.completed_at = now
        else:
            job.book_ids = remaining
            job.total_books = len(remaining)

    await session.flush()


async def submit_batch_summary_job(
    session: AsyncSession,
    book_ids: List[str],
    *,
    force: bool = False,
) -> List[BatchSummaryJob]:
    """
    Build Gemini Batch API JSONL dataset for one or more books, upload an audit copy
    to storage and the request file to Gemini Files API, submit batch job(s), and
    persist BatchSummaryJob tracking rows.
    """
    deduped_book_ids: List[str] = []
    seen: Set[str] = set()
    for bid in book_ids:
        if bid and bid not in seen:
            seen.add(bid)
            deduped_book_ids.append(bid)

    if not deduped_book_ids:
        return []

    if force:
        await _supersede_active_batch_summary_for_books(session, set(deduped_book_ids))
    else:
        in_flight = await get_active_batch_summary_book_ids(session)
        if in_flight:
            deduped_book_ids = [bid for bid in deduped_book_ids if bid not in in_flight]
            if not deduped_book_ids:
                return []

        existing_res = await session.execute(
            select(BookSummary.book_id, BookSummary.summary).where(
                BookSummary.book_id.in_(deduped_book_ids),
                BookSummary.summary.isnot(None),
                BookSummary.embedding.isnot(None),
            )
        )
        existing_rows = (
            existing_res.fetchall() if hasattr(existing_res, "fetchall") else []
        )
        already_latest_ids: Set[str] = set()
        for row in existing_rows:
            try:
                bid, summary_text = row[0], row[1]
            except (TypeError, IndexError, KeyError):
                continue
            if (
                isinstance(bid, str)
                and isinstance(summary_text, str)
                and is_latest_book_summary_format(summary_text)
            ):
                already_latest_ids.add(bid)

        if already_latest_ids:
            log_json(
                logger,
                logging.INFO,
                "Skipping batch summary for books already in latest format",
                skipped_book_ids=sorted(already_latest_ids),
                skipped_count=len(already_latest_ids),
            )
            deduped_book_ids = [
                bid for bid in deduped_book_ids if bid not in already_latest_ids
            ]
            if not deduped_book_ids:
                return []

    config_repo = SystemConfigsRepository(session)
    gemini_summary_model = await config_repo.get_value(
        "summary_gemini_model"
    ) or await config_repo.get_value("rag_gemini_chat_model")
    if not gemini_summary_model:
        raise RuntimeError(
            "system_config 'summary_gemini_model' (or 'rag_gemini_chat_model') is not set"
        )
    configured_max_chars = await config_repo.get_value("summary_max_chars")
    max_chars = resolve_summary_max_chars(configured_max_chars, gemini_summary_model)

    model = (
        gemini_summary_model.replace("models/", "", 1)
        if gemini_summary_model.startswith("models/")
        else gemini_summary_model
    )
    gen_config = types.GenerateContentConfig(
        thinking_config=types.ThinkingConfig(**disabled_thinking_config(model)),
    )
    gen_config_dict = gen_config.model_dump(
        by_alias=True, mode="json", exclude_none=True
    )

    prepared_entries: List[Tuple[str, bytes]] = []
    touched_empty_books = False

    for book_id in deduped_book_ids:
        book_res = await session.execute(select(Book).where(Book.id == book_id))
        book = book_res.scalar_one_or_none()
        if not book:
            log_json(
                logger,
                logging.WARNING,
                "Batch summary submission: book not found",
                book_id=book_id,
            )
            continue

        pages_res = await session.execute(
            select(Page.text)
            .where(
                Page.book_id == book_id,
                Page.text.isnot(None),
                Page.is_toc.is_(False),
            )
            .order_by(Page.page_number)
        )
        pages_text = [row[0] for row in pages_res.fetchall() if row[0]]
        if not pages_text:
            await session.execute(
                update(BookSummary)
                .where(BookSummary.book_id == book_id)
                .values(generated_at=func.now())
            )
            touched_empty_books = True
            log_json(
                logger,
                logging.WARNING,
                "Batch summary submission: no page text found, skipping book",
                book_id=book_id,
            )
            continue

        sampled_text = sample_book_summary_text(pages_text, max_chars)
        prompt = build_book_summary_prompt(book, sampled_text)
        request_entry = {
            "custom_id": f"book_{book_id}",
            "key": f"book_{book_id}",
            "request": {
                "contents": [
                    {
                        "role": "user",
                        "parts": [{"text": prompt}],
                    }
                ],
                "safetySettings": _SUMMARY_SAFETY_SETTINGS,
                "generationConfig": gen_config_dict,
            },
        }
        line_bytes = json.dumps(request_entry).encode("utf-8")
        prepared_entries.append((book_id, line_bytes))

    if not prepared_entries:
        if touched_empty_books:
            await session.commit()
        return []

    # Slice into sub-batches bounded by book count and JSONL byte size
    sub_batches: List[List[Tuple[str, bytes]]] = []
    cur_batch: List[Tuple[str, bytes]] = []
    cur_bytes = 0
    for item in prepared_entries:
        item_len = len(item[1]) + 1
        if cur_batch and (
            len(cur_batch) >= MAX_BOOKS_PER_BATCH_JOB
            or cur_bytes + item_len > MAX_JSONL_BYTES_PER_BATCH_JOB
        ):
            sub_batches.append(cur_batch)
            cur_batch = []
            cur_bytes = 0
        cur_batch.append(item)
        cur_bytes += item_len
    if cur_batch:
        sub_batches.append(cur_batch)

    created_jobs: List[BatchSummaryJob] = []

    for batch_items in sub_batches:
        job_id = str(uuid.uuid4())
        slice_book_ids = [bid for bid, _ in batch_items]
        jsonl_content = b"\n".join(line for _, line in batch_items)
        remote_input_path = f"batch_summary/inputs/{job_id}.jsonl"
        gcs_input_uri: Optional[str] = None
        gemini_batch_id: Optional[str] = None
        status = "submitted"
        err_msg: Optional[str] = None

        try:
            await storage.upload_bytes(jsonl_content, remote_input_path)
            gcs_input_uri = storage.get_gs_uri(remote_input_path)

            client = _get_genai_client()
            uploaded_file = client.files.upload(
                file=io.BytesIO(jsonl_content),
                config=types.UploadFileConfig(
                    display_name=f"batch_summary_{job_id}",
                    mime_type="application/jsonl",
                ),
            )
            batch_job = client.batches.create(
                model=model,
                src=uploaded_file.name,
            )
            gemini_batch_id = batch_job.name
            log_json(
                logger,
                logging.INFO,
                "Submitted Gemini Batch Summary job",
                job_id=job_id,
                gemini_batch_id=gemini_batch_id,
                book_ids=slice_book_ids,
                book_count=len(slice_book_ids),
            )
        except Exception as exc:
            err_msg = str(exc)[:500]
            log_json(
                logger,
                logging.ERROR,
                "Failed to submit Gemini Batch Summary job",
                job_id=job_id,
                book_ids=slice_book_ids,
                error=err_msg,
            )
            status = "failed"

        batch_job_row = BatchSummaryJob(
            id=job_id,
            gemini_batch_id=gemini_batch_id,
            book_ids=slice_book_ids,
            status=status,
            gcs_input_uri=gcs_input_uri,
            total_books=len(slice_book_ids),
            error=err_msg,
            submitted_at=datetime.now(timezone.utc) if status == "submitted" else None,
        )
        session.add(batch_job_row)
        created_jobs.append(batch_job_row)

        if status == "failed":
            await session.execute(
                update(Book)
                .where(Book.id.in_(slice_book_ids))
                .values(summary_retry_count=Book.summary_retry_count + 1)
            )

    await session.commit()
    return created_jobs


async def _download_batch_summary_output(
    job: BatchSummaryJob,
    batch_job_info: Any,
    client: genai.Client,
) -> Tuple[Optional[bytes], Optional[str]]:
    dest = getattr(batch_job_info, "dest", None)
    gcs_output_uri = getattr(dest, "gcs_uri", None) if dest else None
    output_file_name = getattr(dest, "file_name", None) if dest else None

    if not output_file_name and isinstance(dest, str):
        output_file_name = dest
    if (
        not output_file_name
        and hasattr(batch_job_info, "output_file")
        and batch_job_info.output_file
    ):
        output_file_name = str(batch_job_info.output_file)

    if output_file_name:
        try:
            return client.files.download(file=output_file_name), output_file_name
        except Exception as exc:
            log_json(
                logger,
                logging.ERROR,
                "Failed downloading Batch Summary output file",
                job_id=job.id,
                output_file=output_file_name,
                error=str(exc),
            )

    target_gcs_uri = gcs_output_uri or getattr(job, "gcs_output_uri", None)
    if target_gcs_uri:
        try:
            bucket_name = settings.gcs_data_bucket or ""
            relative_path = target_gcs_uri.replace(f"gs://{bucket_name}/", "")
            if uri_parts := relative_path.split("/", 1):
                if len(uri_parts) == 2 and target_gcs_uri.startswith("gs://"):
                    relative_path = uri_parts[1]
            return await storage.read_bytes(relative_path), target_gcs_uri
        except Exception as exc:
            log_json(
                logger,
                logging.ERROR,
                "Failed downloading Batch Summary GCS output file",
                job_id=job.id,
                gcs_uri=target_gcs_uri,
                error=str(exc),
            )

    return None, output_file_name or target_gcs_uri


async def _ingest_batch_summary_results(
    session: AsyncSession,
    job: BatchSummaryJob,
    batch_job_info: Any,
    client: genai.Client,
    embed_gemini_model: str,
) -> None:
    now = datetime.now(timezone.utc)
    expected_book_ids = list(getattr(job, "book_ids", None) or [])

    if not expected_book_ids:
        job.status = "cancelled"
        job.completed_at = now
        await session.commit()
        return

    jsonl_bytes, output_ref = await _download_batch_summary_output(
        job, batch_job_info, client
    )
    if jsonl_bytes is None:
        job.status = "failed"
        job.error = "Batch summary completed but output payload could not be downloaded"
        job.completed_at = now
        await session.execute(
            update(Book)
            .where(Book.id.in_(expected_book_ids))
            .values(summary_retry_count=Book.summary_retry_count + 1)
        )
        await session.commit()
        return

    job_stage = getattr(job, "stage", "draft") or "draft"
    expected_set = set(expected_book_ids)
    succeeded_summaries: Dict[str, str] = {}
    book_errors: Dict[str, str] = {}

    lines = jsonl_bytes.decode("utf-8").strip().split("\n")
    for line in lines:
        if not line.strip():
            continue
        try:
            item = json.loads(line)
            custom_id = (
                item.get("custom_id") or item.get("customId") or item.get("key") or ""
            )
            if not custom_id.startswith("book_"):
                continue
            book_id = custom_id[len("book_") :]
            if book_id not in expected_set:
                continue

            response = item.get("response") or item
            error = item.get("error") or (
                response.get("error") if isinstance(response, dict) else None
            )
            if error:
                err_msg = str(error)[:300]
                book_errors[book_id] = err_msg
                log_json(
                    logger,
                    logging.WARNING,
                    "Batch summary book returned error from Gemini API",
                    job_id=job.id,
                    book_id=book_id,
                    error=err_msg,
                )
                continue

            prompt_feedback = (
                response.get("promptFeedback") if isinstance(response, dict) else None
            ) or {}
            block_reason = prompt_feedback.get("blockReason")
            if block_reason:
                err_msg = f"Prompt blocked: {block_reason}"
                book_errors[book_id] = err_msg
                log_json(
                    logger,
                    logging.WARNING,
                    "Batch summary book prompt was blocked by Gemini API",
                    job_id=job.id,
                    book_id=book_id,
                    block_reason=block_reason,
                )
                continue

            candidates = (
                response.get("candidates", []) if isinstance(response, dict) else []
            )
            finish_reason = None
            raw_text = ""
            if candidates:
                first_cand = candidates[0] or {}
                finish_reason = first_cand.get("finishReason")
                parts = (first_cand.get("content") or {}).get("parts") or []
                raw_text = "".join(
                    p.get("text", "")
                    for p in parts
                    if isinstance(p, dict)
                    and not p.get("thought")
                    and isinstance(p.get("text"), str)
                )

            if finish_reason in _BLOCKED_FINISH_REASONS:
                err_msg = f"Candidate blocked: {finish_reason}"
                book_errors[book_id] = err_msg
                log_json(
                    logger,
                    logging.WARNING,
                    "Batch summary candidate blocked by safety filter",
                    job_id=job.id,
                    book_id=book_id,
                    finish_reason=finish_reason,
                )
                continue

            cleaned = (
                raw_text.strip()
                if job_stage == "polish"
                else clean_book_summary(raw_text)
            )
            if not cleaned:
                book_errors[book_id] = "Empty summary returned by LLM"
                log_json(
                    logger,
                    logging.WARNING,
                    "Batch summary returned empty output after cleaning",
                    job_id=job.id,
                    book_id=book_id,
                )
                continue

            succeeded_summaries[book_id] = cleaned
        except Exception as exc:
            log_json(
                logger,
                logging.ERROR,
                "Error parsing batch summary result line",
                job_id=job.id,
                error=str(exc),
            )

    failed_book_ids = [
        bid for bid in expected_book_ids if bid not in succeeded_summaries
    ]

    if job_stage == "polish":
        polished_ug_map: Dict[str, str] = {}
        polished_en_map: Dict[str, str] = {}
        polished_title_en_map: Dict[str, str] = {}
        polished_author_en_map: Dict[str, str] = {}
        for bid, raw_payload in succeeded_summaries.items():
            ug_text, en_text, title_en, author_en = parse_polished_summary_bundle(
                raw_payload
            )
            if not ug_text or not en_text:
                book_errors[bid] = (
                    "Polish JSON missing summary_ug or summary_en"
                    if (ug_text or en_text)
                    else "Polish response was not valid JSON"
                )
                log_json(
                    logger,
                    logging.WARNING,
                    "Batch summary polish output failed validation",
                    job_id=job.id,
                    book_id=bid,
                    has_ug=bool(ug_text),
                    has_en=bool(en_text),
                )
                continue
            polished_ug_map[bid] = ug_text
            polished_en_map[bid] = en_text
            if title_en:
                polished_title_en_map[bid] = title_en
            if author_en:
                polished_author_en_map[bid] = author_en

        failed_book_ids = [
            bid for bid in expected_book_ids if bid not in polished_ug_map
        ]

        if polished_ug_map:
            ordered_books = list(polished_ug_map.keys())
            ordered_ug_texts = [polished_ug_map[bid] for bid in ordered_books]
            embeddings_model = GeminiEmbeddings(embed_gemini_model)
            vectors = await embeddings_model.aembed_documents(ordered_ug_texts)
            if len(vectors) != len(ordered_books) or any(v is None for v in vectors):
                raise RuntimeError(
                    f"Incomplete summary embedding response for polish batch job {job.id}: "
                    f"expected {len(ordered_books)} vectors, got {len(vectors)}"
                )

            summaries_repo = BookSummariesRepository(session)
            for bid, ug_text, vector in zip(ordered_books, ordered_ug_texts, vectors):
                await summaries_repo.upsert(
                    book_id=bid,
                    summary=ug_text,
                    summary_en=polished_en_map[bid],
                    embedding=vector,
                )

            for bid in ordered_books:
                book_meta_values: Dict[str, Any] = {}
                if bid in polished_title_en_map:
                    book_meta_values["title_en"] = func.coalesce(
                        func.nullif(func.btrim(Book.title_en), ""),
                        polished_title_en_map[bid],
                    )
                if bid in polished_author_en_map:
                    book_meta_values["author_en"] = case(
                        (
                            and_(
                                Book.author.isnot(None),
                                func.btrim(Book.author) != "",
                            ),
                            func.coalesce(
                                func.nullif(func.btrim(Book.author_en), ""),
                                polished_author_en_map[bid],
                            ),
                        ),
                        else_=Book.author_en,
                    )
                if book_meta_values:
                    await session.execute(
                        update(Book).where(Book.id == bid).values(**book_meta_values)
                    )

            await session.execute(
                update(Book)
                .where(Book.id.in_(ordered_books))
                .values(summary_retry_count=0)
            )

        if failed_book_ids:
            await session.execute(
                update(Book)
                .where(Book.id.in_(failed_book_ids))
                .values(summary_retry_count=Book.summary_retry_count + 1)
            )

        job.processed_books = len(polished_ug_map)
        job.completed_at = now
        job.gcs_output_uri = output_ref

        if not polished_ug_map:
            first_err = next(iter(book_errors.values()), None)
            job.status = "failed"
            job.error = first_err or "Batch summary polish produced no valid summaries"
        else:
            job.status = "succeeded"
            if failed_book_ids:
                sample_err = next(iter(book_errors.values()), "missing/empty result")
                job.error = (
                    f"{len(failed_book_ids)}/{len(expected_book_ids)} book(s) failed "
                    f"(e.g. {sample_err})"
                )[:500]

        await session.commit()

        if polished_ug_map:
            try:
                await cache_service.delete_pattern("rag:summary_search:*")
            except Exception:
                pass

        log_json(
            logger,
            logging.INFO,
            "Batch Summary polish job completed & ingested",
            job_id=job.id,
            succeeded_books=len(polished_ug_map),
            failed_books=len(failed_book_ids),
            total_books=len(expected_book_ids),
        )
        return

    config_repo = SystemConfigsRepository(session)
    editor_enabled = _is_truthy_config(
        await config_repo.get_value("summary_editor_enabled", "false")
    )

    if editor_enabled and succeeded_summaries:
        polish_jobs = await submit_batch_summary_polish_job(
            session, list(succeeded_summaries.items())
        )
        if failed_book_ids:
            await session.execute(
                update(Book)
                .where(Book.id.in_(failed_book_ids))
                .values(summary_retry_count=Book.summary_retry_count + 1)
            )
        job.processed_books = len(succeeded_summaries)
        job.completed_at = now
        job.gcs_output_uri = output_ref
        job.status = "succeeded"
        if failed_book_ids:
            sample_err = next(iter(book_errors.values()), "missing/empty result")
            job.error = (
                f"{len(failed_book_ids)}/{len(expected_book_ids)} book(s) failed draft "
                f"(e.g. {sample_err})"
            )[:500]
        await session.commit()
        log_json(
            logger,
            logging.INFO,
            "Batch Summary draft job completed; chained to polish batch",
            job_id=job.id,
            succeeded_drafts=len(succeeded_summaries),
            failed_books=len(failed_book_ids),
            polish_jobs_submitted=len(polish_jobs),
        )
        return

    if succeeded_summaries:
        ordered_books = list(succeeded_summaries.keys())
        ordered_texts = [succeeded_summaries[bid] for bid in ordered_books]
        embeddings_model = GeminiEmbeddings(embed_gemini_model)
        vectors = await embeddings_model.aembed_documents(ordered_texts)
        if len(vectors) != len(ordered_books) or any(v is None for v in vectors):
            raise RuntimeError(
                f"Incomplete summary embedding response for batch job {job.id}: "
                f"expected {len(ordered_books)} vectors, got {len(vectors)}"
            )

        summaries_repo = BookSummariesRepository(session)
        for bid, summary_text, vector in zip(ordered_books, ordered_texts, vectors):
            await summaries_repo.upsert(
                book_id=bid, summary=summary_text, embedding=vector
            )

        await session.execute(
            update(Book).where(Book.id.in_(ordered_books)).values(summary_retry_count=0)
        )

    if failed_book_ids:
        await session.execute(
            update(Book)
            .where(Book.id.in_(failed_book_ids))
            .values(summary_retry_count=Book.summary_retry_count + 1)
        )

    job.processed_books = len(succeeded_summaries)
    job.completed_at = now
    job.gcs_output_uri = output_ref

    if not succeeded_summaries:
        first_err = next(iter(book_errors.values()), None)
        job.status = "failed"
        job.error = first_err or "Batch summary produced no valid book summaries"
    else:
        job.status = "succeeded"
        if failed_book_ids:
            sample_err = next(iter(book_errors.values()), "missing/empty result")
            job.error = (
                f"{len(failed_book_ids)}/{len(expected_book_ids)} book(s) failed "
                f"(e.g. {sample_err})"
            )[:500]

    await session.commit()

    if succeeded_summaries:
        try:
            await cache_service.delete_pattern("rag:summary_search:*")
        except Exception:
            pass

    log_json(
        logger,
        logging.INFO,
        "Batch Summary job completed & ingested",
        job_id=job.id,
        succeeded_books=len(succeeded_summaries),
        failed_books=len(failed_book_ids),
        total_books=len(expected_book_ids),
    )


async def poll_and_process_batch_summary_jobs(session: AsyncSession) -> int:
    """
    Poll active BatchSummaryJob rows against the Gemini Batch API, ingesting
    completed summaries + embeddings or recording timeouts/failures.
    """
    config_repo = SystemConfigsRepository(session)
    timeout_hours = float(
        await config_repo.get_value("summary_batch_timeout_hours", "24")
    )

    result = await session.execute(
        select(BatchSummaryJob).where(
            BatchSummaryJob.status.in_(ACTIVE_BATCH_SUMMARY_STATUSES)
        )
    )
    active_jobs = list(result.scalars().all())
    if not active_jobs:
        return 0

    embed_gemini_model: Optional[str] = None
    processed_count = 0
    client = _get_genai_client()

    for job in active_jobs:
        now = datetime.now(timezone.utc)
        created_at = getattr(job, "created_at", None)
        if created_at is not None and created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)

        if (
            created_at is not None
            and (now - created_at).total_seconds() > timeout_hours * 3600
        ):
            log_json(
                logger,
                logging.WARNING,
                "Batch Summary job timed out",
                job_id=job.id,
                gemini_batch_id=job.gemini_batch_id,
            )
            job.status = "failed"
            job.error = f"Batch summary job timed out after {timeout_hours} hours"
            job.completed_at = now
            if job.book_ids:
                await session.execute(
                    update(Book)
                    .where(Book.id.in_(job.book_ids))
                    .values(summary_retry_count=Book.summary_retry_count + 1)
                )
            await session.commit()
            processed_count += 1
            continue

        if not job.gemini_batch_id:
            continue

        try:
            batch_job_info = client.batches.get(name=job.gemini_batch_id)
            state_str = str(getattr(batch_job_info, "state", "")).upper()

            if "RUNNING" in state_str:
                if job.status != "running":
                    job.status = "running"
                    await session.commit()
                continue

            if (
                "PENDING" in state_str
                or "SUBMITTED" in state_str
                or "QUEUED" in state_str
            ):
                continue

            if "SUCCEEDED" in state_str:
                if not embed_gemini_model:
                    embed_gemini_model = await config_repo.get_value(
                        "embed_gemini_model"
                    )
                    if not embed_gemini_model:
                        raise RuntimeError(
                            "system_config 'embed_gemini_model' is not set"
                        )

                await _ingest_batch_summary_results(
                    session, job, batch_job_info, client, embed_gemini_model
                )
                processed_count += 1
                continue

            if "CANCELLED" in state_str:
                job.status = "cancelled"
                job.error = f"Gemini Batch job end state: {state_str}"
                job.completed_at = now
                await session.commit()
                processed_count += 1
                continue

            if "FAILED" in state_str or "EXPIRED" in state_str:
                log_json(
                    logger,
                    logging.ERROR,
                    "Batch Summary job failed or expired",
                    job_id=job.id,
                    gemini_batch_id=job.gemini_batch_id,
                    state=state_str,
                )
                job.status = "failed"
                job.error = f"Gemini Batch job end state: {state_str}"
                job.completed_at = now
                if job.book_ids:
                    await session.execute(
                        update(Book)
                        .where(Book.id.in_(job.book_ids))
                        .values(summary_retry_count=Book.summary_retry_count + 1)
                    )
                await session.commit()
                processed_count += 1

        except Exception as exc:
            log_json(
                logger,
                logging.ERROR,
                "Error polling or processing Gemini Batch Summary job",
                job_id=job.id,
                gemini_batch_id=job.gemini_batch_id,
                error=str(exc),
            )

    return processed_count
