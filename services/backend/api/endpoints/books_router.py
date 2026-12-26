from __future__ import annotations

import gzip
import hashlib
import secrets
import uuid
import os
import io
import re
import warnings
from datetime import datetime, timezone
from typing import Optional, List, Union

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Body,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from sqlalchemy import text, and_, or_, case, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
import random
from app.core.config import settings
from app.core.pipeline import (
    BOOK_MILESTONE_COMPLETE,
    BOOK_MILESTONE_IDLE,
    CURRENT_SURYA_OCR_VERSION,
    FAILED_PAGE_MILESTONES,
    PAGE_MILESTONE_IDLE,
    PAGE_MILESTONE_SUCCEEDED,
    PIPELINE_STEP_CHUNKING,
    PIPELINE_STEP_EMBEDDING,
    PIPELINE_STEP_OCR,
    PIPELINE_STEP_SPELL_CHECK,
    PIPELINE_STEP_STRUCTURE,
)
from app.db.session import get_session
from app.db.repositories.books_repository import BooksRepository
from app.db.repositories.pages_repository import PagesRepository
from app.db.repositories.chunks_repository import ChunksRepository
from app.db.repositories.system_configs_repository import SystemConfigsRepository
from app.db.models import (
    Book as BookDB,
    BookSection,
    Page,
    Chunk,
    BookSummary,
)
from app.models.schemas import (
    BackfillCandidateOut,
    BackfillCandidatesResponse,
    Book,
    BookLeaseRequest,
    BookLeaseResponse,
    BookStoredAnswerResponse,
    ChatCostInfo,
    LibraryShowcaseResponse,
    PaginatedBooks,
    ContentSearchHit,
    PaginatedContentHits,
    ExtractionResult,
    OcrPageInput,
    PageTocUpdate,
    ReplaceOcrRequest,
    ReplaceOcrResponse,
    SetStartPageRequest,
    SetStartPageResponse,
    to_camel,
)
from app.models.user import User
from app.services.storage_service import storage
from app.utils.categories import normalize_categories
from app.services.chunking_service import (
    chunking_service,
    compute_chunk_text_hash,
    extract_chunk_embedding_prefix,
    extract_leading_overlap,
    format_chunk_embedding_text,
    load_book_embedding_context,
)
from app.utils.markdown import normalize_markdown
from app.llm.models import GeminiEmbeddings
from auth.dependencies import (
    get_current_user_optional,
    require_admin,
    require_editor,
    require_reader,
    security,
)
from auth.jwt_handler import create_download_token, decode_jwt
from fastapi.security import HTTPAuthorizationCredentials
from app.models.user import UserRole
import logging
from app.utils.text import (
    clean_uyghur_text,
    generate_uyghur_regex,
    normalize_uyghur_chars,
)
from app.core.i18n import t
from app.utils.observability import log_json
from app.services.pdf_service import (
    read_pdf_page_count,
    extract_pdf_cover,
    create_page_stubs,
)
from app.services.docx_service import extract_docx_pages, extract_docx_cover
from app.services.cache_service import cache_service
from app.core import cache_config
import json


logger = logging.getLogger(__name__)
PUBLIC_BOOK_CACHE_SCOPE = "public"
STAFF_BOOK_CACHE_SCOPE = "staff"


def camel_to_snake(name: str) -> str:
    """Convert camelCase to snake_case"""
    # Insert underscore before uppercase letters and convert to lowercase
    name = re.sub("(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub("([a-z0-9])([A-Z])", r"\1_\2", name).lower()


def convert_dict_keys_to_snake(d: dict) -> dict:
    """Recursively convert all dict keys from camelCase to snake_case"""
    result = {}
    for key, value in d.items():
        snake_key = camel_to_snake(key)
        if isinstance(value, dict):
            result[snake_key] = convert_dict_keys_to_snake(value)
        elif isinstance(value, list):
            result[snake_key] = [
                convert_dict_keys_to_snake(item) if isinstance(item, dict) else item
                for item in value
            ]
        else:
            result[snake_key] = value
    return result


def _normalize_categories(categories: Optional[List[str]]) -> List[str]:
    """Clean category strings for API output (see app.utils.categories)."""
    return normalize_categories(categories)


router = APIRouter()

_MAX_REPLACE_OCR_DECOMPRESSED_BYTES = 25 * 1024 * 1024


async def _enqueue_structure_job_best_effort(
    book_id: str,
    *,
    require_spell_check_terminal: bool = False,
) -> None:
    """Atomically claim `structure_milestone = 'in_progress'` (only if OCR is complete)
    and enqueue `structure_job` for `book_id` if ARQ Redis is reachable.
    """
    from app.services.book_structure_service import (
        claim_and_enqueue_structure_for_book,
    )

    await claim_and_enqueue_structure_for_book(
        book_id,
        require_spell_check_terminal=require_spell_check_terminal,
    )


async def _increment_read_count(book_id: str) -> None:
    """Background task: atomically increment read_count with its own DB session."""
    from app.db.session import async_session_factory
    from app.db.models import Book as BookDB

    if async_session_factory is None:
        return
    async with async_session_factory() as session:
        await session.execute(
            update(BookDB)
            .where(BookDB.id == book_id)
            .values(read_count=BookDB.read_count + 1)
        )
        await session.commit()


def _user_role_name(user: Optional[User]) -> Optional[str]:
    if user is None:
        return None
    role = user.role
    return role.value if hasattr(role, "value") else str(role)


def _can_staff_access_book(user: Optional[User]) -> bool:
    return _user_role_name(user) in {"admin", "editor"}


def _is_public_book(book: dict) -> bool:
    status = book.get("status")
    visibility = book.get("visibility", "public")
    return status == "ready" and visibility in {"public", None}


def can_access_book(book: dict, user: Optional[User]) -> bool:
    if _can_staff_access_book(user):
        return True
    return _is_public_book(book)


async def ensure_book_access(book: dict, user: Optional[User]) -> None:
    if not can_access_book(book, user):
        raise HTTPException(status_code=403, detail=t("errors.unauthorized_access"))


def get_book_cache_scope(user: Optional[User]) -> str:
    return (
        STAFF_BOOK_CACHE_SCOPE
        if _can_staff_access_book(user)
        else PUBLIC_BOOK_CACHE_SCOPE
    )


def get_book_cache_key(book_id: str, user: Optional[User]) -> str:
    return (
        f"{cache_config.KEY_BOOK.format(book_id=book_id)}:{get_book_cache_scope(user)}"
    )


async def read_limited_upload_bytes(file: UploadFile, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0

    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds {max_bytes // (1024 * 1024)} MB limit",
            )
        chunks.append(chunk)

    return b"".join(chunks)


def load_safe_cover_image(image_data: bytes):
    from PIL import Image, UnidentifiedImageError

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(image_data))
            img.load()
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as exc:
        raise HTTPException(status_code=400, detail="Invalid image file") from exc

    if img.width * img.height > settings.max_cover_image_pixels:
        raise HTTPException(
            status_code=413,
            detail=f"Image exceeds {settings.max_cover_image_pixels} pixels limit",
        )

    if img.mode in ("RGBA", "P", "LA"):
        img = img.convert("RGB")

    return img


async def process_cover_upload(file: UploadFile, book_id: str) -> str:
    allowed_types = {"image/png", "image/jpeg", "image/jpg", "image/webp"}
    if file.content_type not in allowed_types:
        raise HTTPException(
            status_code=400,
            detail=t(
                "errors.invalid_file_type", allowed=", ".join(sorted(allowed_types))
            ),
        )

    image_data = await read_limited_upload_bytes(file, settings.max_cover_upload_bytes)
    img = load_safe_cover_image(image_data)

    temp_cover_path = settings.uploads_dir / f".cover_update_{book_id}.jpg"
    try:
        img.save(temp_cover_path, "JPEG", quality=90)
        remote_cover_path = f"covers/{book_id}.jpg"
        await storage.upload_file(temp_cover_path, remote_cover_path)
        return remote_cover_path
    finally:
        temp_cover_path.unlink(missing_ok=True)


@router.get("/", response_model=PaginatedBooks)
async def get_books(
    page: int = Query(1, ge=1),
    pageSize: int = Query(10, ge=1, le=50),
    q: Optional[str] = Query(None, max_length=500),
    category: Optional[str] = Query(None, max_length=100),
    sortBy: str = Query(
        "title",
        pattern="^(title|author|date|uploadDate|created_at|updated_at|lastUpdated|readCount|totalPages)$",
    ),
    order: int = Query(1),
    groupByWork: bool = False,
    includeStats: bool = False,
    current_user: Optional[User] = Depends(get_current_user_optional),
    session: AsyncSession = Depends(get_session),
):
    """Get paginated books list with SQLAlchemy"""
    from sqlalchemy import or_, and_, any_
    from app.db.models import Book as BookDB
    from app.models.schemas import Book as BookSchema

    # Cap pageSize to prevent extreme batch operations and connection pool exhaustion
    pageSize = min(max(1, pageSize), 50)

    skip = (page - 1) * pageSize
    repo = BooksRepository(session)
    # --- PART 0: Cache Lookup ---
    # Dual-track caching: Separate metadata cache from real-time stats
    # When includeStats=true (admin page), we need fresh stats but can cache book metadata
    cache_params_base = {
        "page": page,
        "pageSize": pageSize,
        "q": q,
        "category": category,
        "sortBy": sortBy,
        "order": order,
        "groupByWork": groupByWork,
        "user_role": current_user.role if current_user else "guest",
    }

    # Create separate cache keys for requests with/without stats
    # This allows caching metadata while keeping stats fresh
    cache_params_with_stats = {**cache_params_base, "includeStats": True}
    cache_params_no_stats = {**cache_params_base, "includeStats": False}

    version = await cache_service.get_namespace_version("books:list")
    param_hash = hashlib.md5(
        json.dumps(
            cache_params_with_stats if includeStats else cache_params_no_stats,
            sort_keys=True,
        ).encode(),
        usedforsecurity=False,
    ).hexdigest()
    cache_key = cache_config.KEY_BOOKS_LIST.format(hash=f"{version}:{param_hash}")

    skip_cache = (
        settings.cache_skip_for_admins and current_user and current_user.role == "admin"
    )

    # For admin page with stats, try to load cached metadata (without stats)
    # Then append fresh stats afterwards to avoid stale pipeline progress
    cached_metadata = None
    if (
        not skip_cache
        and includeStats
        and current_user
        and current_user.role in ["admin", "editor"]
    ):
        # Try loading from metadata-only cache (excludeStats version)
        metadata_hash = hashlib.md5(
            json.dumps(cache_params_no_stats, sort_keys=True).encode(),
            usedforsecurity=False,
        ).hexdigest()
        metadata_cache_key = cache_config.KEY_BOOKS_LIST.format(
            hash=f"{version}:{metadata_hash}"
        )
        cached_metadata = await cache_service.get(metadata_cache_key)

    if not skip_cache and not includeStats:
        # For non-stats requests, use normal caching
        cached_result = await cache_service.get(cache_key)
        if cached_result:
            return PaginatedBooks.model_validate(cached_result)

    # If we have cached metadata for admin stats request, use it and only fetch fresh stats
    if cached_metadata and includeStats:
        # Reuse cached book list, counts, etc.
        cached_books = [
            Book.model_validate(b) for b in cached_metadata.get("books", [])
        ]

        # Fetch ONLY fresh stats for the cached books
        if cached_books:
            book_ids = [str(b.id) for b in cached_books]
            batch_stats = await repo.get_batch_stats(book_ids)
            for book in cached_books:
                stats = batch_stats.get(str(book.id), {})
                book.pipeline_stats = stats.get("pipeline_stats", {})
                book.has_summary = stats.get("has_summary", False)
                book.has_graph = stats.get("has_graph", False)

        # Return immediately with cached metadata + fresh stats
        return PaginatedBooks.model_validate(
            {
                "books": cached_books,
                "total": cached_metadata.get("total", 0),
                "total_ready": cached_metadata.get("total_ready", 0),
                "page": page,
                "page_size": pageSize,
            }
        )

    # --- PART 1: Define Filters ---
    # conditions: for the main list (total)
    # ready_conditions: for the 'ready' list (total_ready) - only relevant for admins/editors
    can_see_all = _can_staff_access_book(current_user)
    conditions = []
    if not can_see_all:
        conditions.append(BookDB.status == "ready")
        conditions.append(
            or_(BookDB.visibility == "public", BookDB.visibility.is_(None))
        )

    if category:
        conditions.append(category == any_(BookDB.categories))

    if q:
        # Detect trailing volume number e.g. "ئانا يۇرت 3"
        volume_match = re.search(r"\s+(\d+)\s*$", q)
        if volume_match:
            title_q = q[: volume_match.start()].strip()
            volume_num = int(volume_match.group(1))
            if title_q:
                words = [w for w in title_q.split() if w.strip()]
                word_conditions = []
                for w in words:
                    w_alt = (
                        w.replace("\u0626", "\u064a\u0654")
                        if "\u0626" in w
                        else (
                            w.replace("\u064a\u0654", "\u0626")
                            if "\u064a\u0654" in w
                            else w
                        )
                    )
                    search_filter = or_(
                        BookDB.title.ilike(f"%{w}%"),
                        BookDB.title_en.ilike(f"%{w}%"),
                        BookDB.author.ilike(f"%{w}%"),
                        BookDB.author_en.ilike(f"%{w}%"),
                        BookDB.title.ilike(f"%{w_alt}%"),
                        BookDB.author.ilike(f"%{w_alt}%"),
                        func.array_to_string(BookDB.categories, ",").ilike(f"%{w}%"),
                        func.array_to_string(BookDB.categories, ",").ilike(
                            f"%{w_alt}%"
                        ),
                    )
                    word_conditions.append(search_filter)
                if word_conditions:
                    conditions.append(and_(*word_conditions))
            conditions.append(BookDB.volume == volume_num)
        else:
            words = [w for w in q.split() if w.strip()]
            word_conditions = []
            for w in words:
                w_alt = (
                    w.replace("\u0626", "\u064a\u0654")
                    if "\u0626" in w
                    else (
                        w.replace("\u064a\u0654", "\u0626")
                        if "\u064a\u0654" in w
                        else w
                    )
                )
                search_filter = or_(
                    BookDB.title.ilike(f"%{w}%"),
                    BookDB.title_en.ilike(f"%{w}%"),
                    BookDB.author.ilike(f"%{w}%"),
                    BookDB.author_en.ilike(f"%{w}%"),
                    BookDB.title.ilike(f"%{w_alt}%"),
                    BookDB.author.ilike(f"%{w_alt}%"),
                    func.array_to_string(BookDB.categories, ",").ilike(f"%{w}%"),
                    func.array_to_string(BookDB.categories, ",").ilike(f"%{w_alt}%"),
                )
                word_conditions.append(search_filter)
            if word_conditions:
                conditions.append(and_(*word_conditions))

    # --- PART 2: Optimized Counting ---
    # Merge total and total_ready counts into a single query for better performance
    can_see_all = current_user and current_user.role in ["admin", "editor"]

    if groupByWork:
        # Count unique works (title, author)
        count_stmt = select(
            func.count().label("total"),
            func.count(
                case(
                    (
                        and_(
                            BookDB.status == "ready",
                            or_(
                                BookDB.visibility == "public",
                                BookDB.visibility.is_(None),
                            ),
                        ),
                        1,
                    )
                )
            ).label("total_ready"),
        ).select_from(
            select(BookDB.title, BookDB.author, BookDB.status, BookDB.visibility)
            .where(and_(*conditions))
            .distinct()
            .subquery()
        )
    else:
        # Standard flat count
        count_stmt = select(
            func.count(BookDB.id).label("total"),
            func.count(
                case(
                    (
                        and_(
                            BookDB.status == "ready",
                            or_(
                                BookDB.visibility == "public",
                                BookDB.visibility.is_(None),
                            ),
                        ),
                        1,
                    )
                )
            ).label("total_ready"),
        ).where(and_(*conditions))

    count_res = await session.execute(count_stmt)
    row = count_res.fetchone()
    total = row.total if row else 0
    total_ready = row.total_ready if row else 0

    if not can_see_all:
        total_ready = total

    # --- PART 3: Main Data Fetching ---
    if groupByWork:
        # Optimized grouping: Pick the LATEST volume per (title, author)
        # and attach the series arrival date for sorting.
        from sqlalchemy.orm import aliased

        inner_stmt = (
            select(
                BookDB,
                func.max(BookDB.upload_date)
                .over(partition_by=[BookDB.title, BookDB.author])
                .label("series_latest"),
            )
            .where(and_(*conditions))
            .distinct(BookDB.title, BookDB.author)  # Truly group works
            .order_by(BookDB.title, BookDB.author, BookDB.upload_date.desc())
        ).subquery()

        book_alias = aliased(BookDB, inner_stmt)
        main_stmt = select(book_alias)

        if order == -1:
            main_stmt = main_stmt.order_by(
                inner_stmt.c.series_latest.desc(), inner_stmt.c.title.asc()
            )
        else:
            main_stmt = main_stmt.order_by(
                inner_stmt.c.series_latest.asc(), inner_stmt.c.title.asc()
            )

        main_stmt = main_stmt.offset(skip).limit(pageSize)
        result = await session.execute(main_stmt)
        books_objs = result.scalars().all()
    else:
        # Standard flat list fetch
        stmt = select(BookDB).where(and_(*conditions))

        if sortBy == "uploadDate":
            series_latest = func.max(BookDB.upload_date).over(
                partition_by=[BookDB.title, BookDB.author]
            )
            if order == -1:
                stmt = stmt.order_by(
                    series_latest.desc(),
                    BookDB.title.asc(),
                    BookDB.volume.asc().nulls_first(),
                )
            else:
                stmt = stmt.order_by(
                    series_latest.asc(),
                    BookDB.title.asc(),
                    BookDB.volume.asc().nulls_first(),
                )
        else:
            sort_map = {
                "title": BookDB.title,
                "author": BookDB.author,
                "lastUpdated": BookDB.last_updated,
                "updated_at": BookDB.last_updated,
                "created_at": BookDB.upload_date,
                "date": BookDB.upload_date,
                "readCount": BookDB.read_count,
                "totalPages": BookDB.total_pages,
            }
            sort_col = sort_map.get(sortBy, BookDB.upload_date)
            primary_order = (
                sort_col.desc().nulls_last()
                if order == -1
                else sort_col.asc().nulls_last()
            )
            stmt = stmt.order_by(
                primary_order, BookDB.upload_date.desc(), BookDB.id.asc()
            )

        stmt = stmt.offset(skip).limit(pageSize)
        result = await session.execute(stmt)
        books_objs = result.scalars().all()

    # --- PART 4: Asset Serialization (Optimized for List View) ---
    books_data = []

    # Only include expensive pipeline stats when explicitly requested via includeStats=true
    # This is needed only on the admin book management page, not on library/home views
    # Huge performance gain: Avoids expensive JOIN + GROUP BY on pages table for every book
    should_include_stats = (
        includeStats and current_user and current_user.role in ["admin", "editor"]
    )

    for b in books_objs:
        last_error_obj = None
        if b.last_error:
            if isinstance(b.last_error, str):
                try:
                    last_error_obj = json.loads(b.last_error)
                except Exception:
                    last_error_obj = None
            else:
                last_error_obj = b.last_error

        b_dict = {
            "id": b.id,
            "content_hash": b.content_hash,
            "title": b.title,
            "title_en": getattr(b, "title_en", None),
            "author": b.author or "",
            "author_en": getattr(b, "author_en", None),
            "volume": b.volume,
            "total_pages": b.total_pages or 0,
            "content_page_offset": getattr(b, "content_page_offset", 0) or 0,
            "pages": [],
            "status": b.status,
            "pipeline_step": b.pipeline_step,
            "upload_date": b.upload_date,
            "last_updated": b.last_updated,
            "updated_by": b.updated_by,
            "created_by": b.created_by,
            "cover_url": f"{storage.get_public_url(b.cover_url)}?v={int(b.last_updated.timestamp())}"
            if b.cover_url and b.last_updated
            else (storage.get_public_url(b.cover_url) if b.cover_url else None),
            "visibility": b.visibility,
            "categories": _normalize_categories(b.categories),
            "last_error": last_error_obj,
            "read_count": b.read_count or 0,
            "file_name": b.file_name,
            "file_type": b.file_type,
            "source": b.source,
            "ocr_version": getattr(b, "ocr_version", None),
            "pipeline_stats": {},
            "has_summary": False,
            "has_graph": getattr(b, "graph_milestone", "idle") == "complete",
            # Book-level milestones for accurate icon colors
            "ocr_milestone": b.ocr_milestone,
            "structure_milestone": getattr(b, "structure_milestone", "idle") or "idle",
            "chunking_milestone": b.chunking_milestone,
            "embedding_milestone": b.embedding_milestone,
            "spell_check_milestone": b.spell_check_milestone,
            "auto_correct_milestone": getattr(b, "auto_correct_milestone", "idle")
            or "idle",
        }
        books_data.append(BookSchema.model_validate(b_dict))

    # Batch-fetch summary status for all books in the list (very cheap)
    summary_ids = set()
    if books_data:
        bid_list = [str(b.id) for b in books_objs]
        s_stmt = select(BookSummary.book_id).where(BookSummary.book_id.in_(bid_list))
        s_res = await session.execute(s_stmt)
        summary_ids = {str(row[0]) for row in s_res.fetchall()}

        for pydantic_book in books_data:
            if str(pydantic_book.id) in summary_ids:
                pydantic_book.has_summary = True

    # Only fetch expensive pipeline stats if explicitly requested (non-lite)
    if should_include_stats and books_data:
        book_ids = [str(b.id) for b in books_data]
        batch_stats = await repo.get_batch_stats(book_ids)
        for pydantic_book in books_data:
            stats = batch_stats.get(str(pydantic_book.id), {})
            pydantic_book.pipeline_stats = stats.get("pipeline_stats", {})
            # has_summary is already set above, but stats might have a more recent view
            if stats.get("has_summary"):
                pydantic_book.has_summary = True
            if stats.get("has_graph"):
                pydantic_book.has_graph = True

    result = {
        "books": books_data,
        "total": total,
        "total_ready": total_ready,
        "page": page,
        "page_size": pageSize,
    }

    if not skip_cache:
        # Dual-track caching strategy:
        # 1. Always cache the full result (with or without stats) for normal requests
        # 2. For admin stats requests, ALSO cache a metadata-only version (no stats)
        #    This allows future requests to reuse book list + counts and only fetch fresh stats

        cache_ttl = 1800 if not can_see_all else 600

        if includeStats and current_user and current_user.role in ["admin", "editor"]:
            # Create metadata-only version (strip out stats)
            metadata_result = {
                "books": [
                    {
                        **book.model_dump(),
                        "pipeline_stats": {},
                        "has_summary": False,
                        "has_graph": False,
                    }
                    for book in books_data
                ],
                "total": total,
                "total_ready": total_ready,
                "page": page,
                "page_size": pageSize,
            }

            # Cache metadata version (longer TTL since metadata is stable)
            metadata_hash = hashlib.md5(
                json.dumps(cache_params_no_stats, sort_keys=True).encode(),
                usedforsecurity=False,
            ).hexdigest()
            metadata_cache_key = cache_config.KEY_BOOKS_LIST.format(
                hash=f"{version}:{metadata_hash}"
            )
            await cache_service.set(
                metadata_cache_key, metadata_result, ttl=cache_ttl * 2
            )  # 20 min for metadata

            # Note: We do NOT cache the full stats result to ensure stats are always fresh
        else:
            # For non-stats requests, cache normally
            await cache_service.set(cache_key, result, ttl=cache_ttl)

    return result


@router.get("/content-search", response_model=PaginatedContentHits)
async def search_book_content(
    q: str = Query(..., min_length=1, max_length=500),
    page: int = Query(1, ge=1),
    pageSize: int = Query(40, ge=1, le=100),
    current_user: Optional[User] = Depends(get_current_user_optional),
    session: AsyncSession = Depends(get_session),
):
    """Home 'Content' tab: exact-phrase search over book content, returning
    matching page content hits with snippets and page numbers, paginated for infinite scroll.
    """
    skip = (page - 1) * pageSize
    restrict_to_public = current_user is None or current_user.role not in (
        "admin",
        "editor",
    )

    pages_repo = PagesRepository(session)
    hits, total = await pages_repo.search_content_pages(
        q, skip=skip, limit=pageSize, restrict_to_public=restrict_to_public
    )

    return PaginatedContentHits(
        hits=[ContentSearchHit.model_validate(h) for h in hits],
        total=total,
        page=page,
        page_size=pageSize,
    )


@router.get("/random-proverb")
async def get_random_proverb(
    response: Response,
    keyword: Optional[str] = None,
    session: AsyncSession = Depends(get_session),
):
    """Fetch a random proverb with SQLAlchemy"""
    from app.db.repositories.proverbs_repository import ProverbsRepository

    proverbs_repo = ProverbsRepository(session)

    # Disable browser caching for proverbs to ensure fresh selection from server
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"

    # Cache Lookup for the LIST of proverbs for this keyword
    keyword_hash = hashlib.md5(
        (keyword or "default").encode(), usedforsecurity=False
    ).hexdigest()[:8]
    list_cache_key = f"proverbs:list:{keyword_hash}"

    proverbs_list = await cache_service.get(list_cache_key)

    if proverbs_list is None:
        if keyword:
            keywords = [k.strip() for k in keyword.split(",") if k.strip()]
            patterns = [generate_uyghur_regex(k) for k in keywords]
        else:
            keywords = ["كىتاب", "بىلىم", "ئەقىل", "پاراسەت"]
            patterns = [generate_uyghur_regex(k) for k in keywords]

        if patterns:
            combined_pattern = "(" + "|".join(patterns) + ")"
        else:
            combined_pattern = ".*"

        # Fetch matching proverbs (list)
        results = await proverbs_repo.find_by_text_pattern(combined_pattern)

        if results:
            proverbs_list = [
                {"text": p.text, "volume": p.volume, "pageNumber": p.page_number}
                for p in results
            ]
        else:
            proverbs_list = [
                {"text": "كىتاب — بىلىم بۇلىقى.", "volume": 1, "pageNumber": 1}
            ]

        # Cache the list (longer TTL as proverbs change infrequently)
        await cache_service.set(
            list_cache_key, proverbs_list, ttl=settings.cache_ttl_proverbs
        )

    # Randomly select one from the cached list (Dynamic on every refresh)
    return random.choice(proverbs_list)


@router.get("/top-categories")
async def get_top_categories(
    response: Response,
    limit: int = Query(100, ge=1, le=200),
    sort: str = "count",  # "count" or "alphabetical"
    current_user: Optional[User] = Depends(get_current_user_optional),
    session: AsyncSession = Depends(get_session),
):
    """Get categories with optional sorting and limit"""
    is_staff = _can_staff_access_book(current_user)

    # Add HTTP cache headers for browser caching (15 minutes = 900 seconds)
    # Set this early so it applies to both cached and fresh responses
    if is_staff:
        response.headers["Cache-Control"] = "private, no-cache"
    else:
        response.headers["Cache-Control"] = (
            f"public, max-age={settings.cache_ttl_categories}, stale-while-revalidate=120"
        )

    # Cache Lookup
    cache_params = {"limit": limit, "sort": sort, "is_staff": is_staff}
    version = await cache_service.get_namespace_version("category")
    param_hash = hashlib.md5(
        json.dumps(cache_params, sort_keys=True).encode(),
        usedforsecurity=False,
    ).hexdigest()[:8]
    cache_key = cache_config.KEY_CATEGORY.format(
        type="top", params=f"{version}:{param_hash}"
    )

    cached_result = await cache_service.get(cache_key)
    if cached_result:
        return cached_result

    where_conditions = []
    params = {"limit": limit}

    if not is_staff:
        # Guests and non-staff readers can only see public ready books
        where_conditions.append("status = 'ready'")
        where_conditions.append("(visibility = 'public' OR visibility IS NULL)")

    where_clause = " AND ".join(where_conditions) if where_conditions else "TRUE"

    order_by = "count DESC"
    if sort == "alphabetical":
        order_by = "category ASC"

    # SQL to unnest categories and count while stripping quotes and whitespace
    sql = text(f"""
        SELECT TRIM(BOTH ' "' FROM category) as clean_category, COUNT(*) as count
        FROM books,
        UNNEST(categories) AS category
        WHERE {where_clause}
        GROUP BY clean_category
        ORDER BY {order_by.replace("category", "clean_category")}
        LIMIT :limit
    """)

    result = await session.execute(sql, params)
    rows = result.fetchall()
    categories = [row.clean_category for row in rows]

    result = {"categories": categories}

    # Store in cache
    await cache_service.set(cache_key, result, ttl=settings.cache_ttl_categories)

    return result


@router.get("/suggest")
async def suggest_books(
    q: str = "",
    current_user: Optional[User] = Depends(get_current_user_optional),
    session: AsyncSession = Depends(get_session),
):
    """Provide autocomplete suggestions with SQLAlchemy"""
    from sqlalchemy import or_, and_
    from app.db.models import Book

    if not q or len(q) < 2:
        return {"suggestions": []}

    # Cache Lookup
    # Limit to first 10 chars to increase hit rate, hash to prevent key injection
    q_prefix = hashlib.md5(q[:10].encode(), usedforsecurity=False).hexdigest()[:8]
    user_role = current_user.role if current_user else "guest"
    cache_key = f"suggestions:{q_prefix}:{user_role}"

    cached_result = await cache_service.get(cache_key)
    if cached_result:
        return cached_result

    # Build base query for guest access

    conditions = []
    if not _can_staff_access_book(current_user):
        # Guests and non-staff readers can only see public ready books
        conditions.extend(
            [
                Book.status == "ready",
                or_(
                    Book.visibility == "public",
                    Book.visibility.is_(None),  # Legacy books default to public
                ),
            ]
        )

    # Define search filter using ILIKE for case-insensitive search
    normalized_q = generate_uyghur_regex(q)

    search_conditions = or_(
        Book.title.op("~*")(normalized_q),  # PostgreSQL regex, case-insensitive
        Book.title_en.op("~*")(normalized_q),
        Book.author.op("~*")(normalized_q),
        Book.author_en.op("~*")(normalized_q),
        # For array search, we need to use raw SQL or array_to_string
        func.array_to_string(Book.categories, ",").op("~*")(normalized_q),
    )
    conditions.append(search_conditions)

    # Build final query
    stmt = select(
        Book.title, Book.title_en, Book.author, Book.author_en, Book.categories
    )
    if conditions:
        stmt = stmt.where(and_(*conditions))
    stmt = stmt.limit(10)

    result = await session.execute(stmt)
    books = result.fetchall()

    suggestions = []
    seen = set()

    # Use regex for matching because Uyghur characters have multiple encodings
    search_re = re.compile(normalized_q, re.IGNORECASE)

    for row in books:
        title, title_en, author, author_en, categories = row

        if title and search_re.search(title) and title not in seen:
            suggestions.append({"text": title, "type": "title"})
            seen.add(title)
        if title_en and search_re.search(title_en) and title_en not in seen:
            suggestions.append({"text": title_en, "type": "title"})
            seen.add(title_en)

        if author and search_re.search(author) and author not in seen:
            suggestions.append({"text": author, "type": "author"})
            seen.add(author)
        if author_en and search_re.search(author_en) and author_en not in seen:
            suggestions.append({"text": author_en, "type": "author"})
            seen.add(author_en)

        normalized_cats = _normalize_categories(categories)
        for cat in normalized_cats:
            if cat and search_re.search(cat) and cat not in seen:
                suggestions.append({"text": cat, "type": "category"})
                seen.add(cat)

    # Sort suggestions: titles first, then authors, then categories
    type_priority = {"title": 0, "author": 1, "category": 2}
    suggestions.sort(key=lambda x: type_priority.get(x["type"], 3))

    result = {"suggestions": suggestions[:10]}
    # Cache for 30 seconds (autocomplete changes fast)
    await cache_service.set(cache_key, result, ttl=30)

    return result


@router.get("/graph")
async def get_global_graph(
    q: Optional[str] = Query(None, max_length=100),
    book_id: Optional[str] = Query(None, max_length=100),
    current_user: Optional[User] = Depends(get_current_user_optional),
    session: AsyncSession = Depends(get_session),
):
    """Retrieve global or book-specific knowledge graph data for visualization."""
    from app.db.repositories.graph_repository import GraphRepository

    is_staff = _can_staff_access_book(current_user)
    allowed_book_ids: Optional[List[str]] = None

    if not is_staff:
        pub_stmt = select(BookDB.id).where(
            BookDB.status == "ready",
            or_(BookDB.visibility == "public", BookDB.visibility.is_(None)),
        )
        pub_res = await session.execute(pub_stmt)
        allowed_book_ids = [str(row[0]) for row in pub_res.fetchall()]
        if not allowed_book_ids:
            return {"nodes": [], "links": []}
        if book_id and book_id.strip() and book_id.strip() not in set(allowed_book_ids):
            return {"nodes": [], "links": []}

    graph_repo = GraphRepository()

    query = """
    MATCH (s:Entity)-[r:RELATED_TO]->(t:Entity)
    WHERE ($q IS NULL OR toLower(s.canonical_name) CONTAINS toLower($q) OR toLower(t.canonical_name) CONTAINS toLower($q))
      AND ($book_id IS NULL OR r.book_id = $book_id OR s.book_id = $book_id OR t.book_id = $book_id)
      AND ($allowed_book_ids IS NULL OR r.book_id IN $allowed_book_ids)
    RETURN s.id AS source_id, s.canonical_name AS source_name, s.type AS source_type,
           s.year_hijri AS source_year_hijri, s.year_gregorian AS source_year_gregorian, s.century_gregorian AS source_century_gregorian,
           s.context_summary AS source_context_summary,
           r.id AS rel_id, r.rel_type AS rel_type, r.book_id AS rel_book_id, r.chunk_refs AS rel_chunk_refs, r.evidence AS rel_evidence,
           r.year_hijri AS rel_year_hijri, r.year_gregorian AS rel_year_gregorian, r.century_gregorian AS rel_century_gregorian,
           t.id AS target_id, t.canonical_name AS target_name, t.type AS target_type,
           t.year_hijri AS target_year_hijri, t.year_gregorian AS target_year_gregorian, t.century_gregorian AS target_century_gregorian,
           t.context_summary AS target_context_summary
    LIMIT 150
    """
    params = {
        "q": q.strip() if q and q.strip() else None,
        "book_id": book_id.strip() if book_id and book_id.strip() else None,
        "allowed_book_ids": allowed_book_ids,
    }

    try:
        async with graph_repo._driver.session() as neo4j_session:
            result = await neo4j_session.run(query, **params)
            records = await result.data()
    except Exception as exc:
        # Fallback to empty if Neo4j is not configured or not running
        logger.error(f"Error querying Neo4j graph: {exc}")
        return {"nodes": [], "links": []}
    finally:
        await graph_repo.close()

    nodes_seen = set()
    nodes = []
    links = []

    for rec in records:
        src_id = rec["source_id"]
        tgt_id = rec["target_id"]

        # Add source node if new
        if src_id not in nodes_seen:
            nodes_seen.add(src_id)
            nodes.append(
                {
                    "id": src_id,
                    "label": rec["source_name"],
                    "type": rec["source_type"],
                    "year_hijri": rec.get("source_year_hijri"),
                    "year_gregorian": rec.get("source_year_gregorian"),
                    "century_gregorian": rec.get("source_century_gregorian"),
                    "context_summary": rec.get("source_context_summary"),
                }
            )

        # Add target node if new
        if tgt_id not in nodes_seen:
            nodes_seen.add(tgt_id)
            nodes.append(
                {
                    "id": tgt_id,
                    "label": rec["target_name"],
                    "type": rec["target_type"],
                    "year_hijri": rec.get("target_year_hijri"),
                    "year_gregorian": rec.get("target_year_gregorian"),
                    "century_gregorian": rec.get("target_century_gregorian"),
                    "context_summary": rec.get("target_context_summary"),
                }
            )

        # Add relationship
        links.append(
            {
                "id": rec["rel_id"],
                "source": src_id,
                "target": tgt_id,
                "label": rec["rel_type"],
                "book_id": rec.get("rel_book_id"),
                "chunk_refs": rec.get("rel_chunk_refs") or [],
                "evidence": rec.get("rel_evidence"),
                "year_hijri": rec.get("rel_year_hijri"),
                "year_gregorian": rec.get("rel_year_gregorian"),
                "century_gregorian": rec.get("rel_century_gregorian"),
            }
        )

    return {"nodes": nodes, "links": links}


@router.get("/graph/chunk")
async def get_graph_chunk_detail(
    ref: str = Query(
        ..., description="Chunk ref string (e.g. book_id:page:chunk_index or chunk_id)"
    ),
    current_user: Optional[User] = Depends(get_current_user_optional),
    session: AsyncSession = Depends(get_session),
):
    """Retrieve original text and metadata for a chunk referenced by a graph edge."""
    from app.db.models import Chunk, Book
    from sqlalchemy import select

    parts = ref.split(":")
    stmt = None

    if len(parts) >= 3:
        # Format: book_id:page_number:chunk_index
        book_id, page_num_str, chunk_idx_str = parts[0], parts[1], parts[2]
        try:
            page_num = int(page_num_str)
            chunk_idx = int(chunk_idx_str)
            stmt = (
                select(
                    Chunk,
                    Book.title.label("book_title"),
                    Book.status.label("book_status"),
                    Book.visibility.label("book_visibility"),
                    Book.title_en.label("book_title_en"),
                )
                .outerjoin(Book, Chunk.book_id == Book.id)
                .where(
                    Chunk.book_id == book_id,
                    Chunk.page_number == page_num,
                    Chunk.chunk_index == chunk_idx,
                )
            )
        except ValueError:
            pass

    if stmt is None:
        # Fallback to chunk.id numeric if ref is an int or book_id:chunk_id
        chunk_id_str = parts[-1]
        try:
            chunk_id = int(chunk_id_str)
            stmt = (
                select(
                    Chunk,
                    Book.title.label("book_title"),
                    Book.status.label("book_status"),
                    Book.visibility.label("book_visibility"),
                    Book.title_en.label("book_title_en"),
                )
                .outerjoin(Book, Chunk.book_id == Book.id)
                .where(Chunk.id == chunk_id)
            )
        except ValueError:
            pass

    if stmt is None:
        raise HTTPException(status_code=400, detail="Invalid chunk reference format")

    result = await session.execute(stmt)
    row = result.first()
    if not row:
        raise HTTPException(status_code=404, detail="Chunk not found")

    chunk, book_title = row[0], row[1]
    book_status = row[2] if len(row) > 2 else "ready"
    book_visibility = row[3] if len(row) > 3 else "public"
    book_title_en = row[4] if len(row) > 4 else None

    if not _can_staff_access_book(current_user):
        if book_status != "ready" or book_visibility not in ("public", None):
            raise HTTPException(status_code=404, detail="Chunk not found")
        if current_user is None and chunk.page_number > 20:
            raise HTTPException(
                status_code=401, detail=t("errors.authentication_required")
            )

    return {
        "id": chunk.id,
        "bookId": chunk.book_id,
        "bookTitle": book_title or chunk.book_id,
        "bookTitleEn": book_title_en,
        "pageNumber": chunk.page_number,
        "chunkIndex": chunk.chunk_index,
        "text": chunk.text,
    }


from pydantic import BaseModel, ConfigDict, field_validator


class MergeEntitiesRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    keep_id: str
    remove_id: str


@router.post("/graph/merge")
async def merge_graph_entities(
    request: MergeEntitiesRequest,
    current_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    """Merge two knowledge graph entities by id (admin only)."""
    from app.db.repositories.graph_repository import GraphRepository
    from app.services.entity_resolution_service import execute_merge

    graph_repo = GraphRepository()
    try:
        merge_log_id = await execute_merge(
            session,
            graph_repo,
            keep_id=request.keep_id,
            remove_id=request.remove_id,
            performed_by=current_user.email,
            user_id=current_user.id,
        )
    except Exception as exc:
        logger.error(f"Failed to merge entities: {exc}")
        raise HTTPException(
            status_code=500, detail="Internal server error during entity merge."
        )
    finally:
        await graph_repo.close()

    if merge_log_id is None:
        raise HTTPException(
            status_code=400,
            detail=f"Entity '{request.keep_id}' or '{request.remove_id}' does not exist.",
        )

    return {
        "status": "success",
        "message": f"Merged entity '{request.remove_id}' into '{request.keep_id}'",
        "mergeLogId": merge_log_id,
    }


class DeleteRelationshipRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    edge_id: str


@router.post("/graph/relationship/delete")
async def delete_graph_relationship(
    request: DeleteRelationshipRequest,
    current_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    """Delete a relationship between two knowledge graph entities by edge id (admin only)."""
    from app.db.repositories.graph_repository import GraphRepository

    graph_repo = GraphRepository()
    try:
        await graph_repo.delete_relationship_by_id(request.edge_id)
    except ValueError:
        raise HTTPException(status_code=400, detail=t("errors.relationship_not_found"))
    except Exception as exc:
        logger.error(f"Failed to delete relationship: {exc}")
        raise HTTPException(
            status_code=500,
            detail="Internal server error during relationship deletion.",
        )

    return {
        "status": "success",
        "message": f"Deleted relationship '{request.edge_id}'",
    }


class RenameEntityRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    entity_id: str
    new_name: str


@router.post("/graph/entity/rename")
async def rename_graph_entity(
    request: RenameEntityRequest,
    current_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    """Rename a knowledge graph entity by id (admin only).

    The previous canonical_name is folded into aliases (see GraphRepository.rename_entity)
    so existing citations/lookups by the old spelling keep resolving.
    """
    from app.db.repositories.graph_repository import GraphRepository
    from app.services.entity_resolution_service import update_alias_cache

    graph_repo = GraphRepository()
    try:
        await graph_repo.rename_entity(request.entity_id, request.new_name)
        await update_alias_cache(graph_repo, request.entity_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.error(f"Failed to rename entity: {exc}")
        raise HTTPException(
            status_code=500, detail="Internal server error during entity rename."
        )

    return {
        "status": "success",
        "message": f"Renamed entity '{request.entity_id}' to '{request.new_name}'",
    }


def _ocr_lease_redis_key(book_id: str) -> str:
    return f"{settings.redis_cache_key_prefix}ocr_lease:{book_id}"


_RELEASE_OWNED_LEASE_LUA = """
local raw = redis.call('GET', KEYS[1])
if not raw then
    return 1
end
if ARGV[1] == '' then
    redis.call('DEL', KEYS[1])
    return 1
end
local ok, parsed = pcall(cjson.decode, raw)
if ok and parsed and parsed['worker_id'] == ARGV[1] then
    redis.call('DEL', KEYS[1])
    return 1
end
return 0
"""


@router.post("/{book_id}/lease", response_model=BookLeaseResponse)
async def acquire_book_ocr_lease(
    book_id: str,
    req: BookLeaseRequest,
    current_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> BookLeaseResponse:
    """Acquire or renew an exclusive Redis book lease for parallel local OCR/heal workers."""
    from app.utils.circuit_breaker import get_redis

    books_repo = BooksRepository(session)
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    worker_id = req.worker_id.strip()
    if not worker_id:
        raise HTTPException(status_code=400, detail="workerId must not be empty")

    ttl = max(60, min(14400, int(req.ttl_seconds or settings.ocr_lease_ttl_seconds)))
    lease_key = _ocr_lease_redis_key(book_id)
    lease_doc = json.dumps(
        {
            "worker_id": worker_id,
            "purpose": req.purpose or "ocr",
            "user_id": current_user.id,
            "acquired_at": datetime.now(timezone.utc).isoformat(),
        }
    )

    redis = get_redis()
    acquired = await redis.set(lease_key, lease_doc, nx=True, ex=ttl)
    if not acquired:
        existing_raw = await redis.get(lease_key)
        existing_owner = None
        if existing_raw:
            try:
                existing_owner = json.loads(existing_raw).get("worker_id")
            except Exception:
                existing_owner = str(existing_raw)
        if existing_owner != worker_id:
            raise HTTPException(
                status_code=409,
                detail=f"Book {book_id} is currently leased by worker '{existing_owner}'",
            )
        await redis.set(lease_key, lease_doc, xx=True, ex=ttl)

    return BookLeaseResponse(
        status="leased",
        book_id=book_id,
        worker_id=worker_id,
        purpose=req.purpose or "ocr",
        expires_in=ttl,
    )


@router.delete("/{book_id}/lease")
async def release_book_ocr_lease(
    book_id: str,
    worker_id: Optional[str] = Query(None, alias="workerId"),
    current_user: User = Depends(require_admin),
):
    """Release an active Redis book lease when owned by worker_id (or unconditionally if omitted)."""
    from app.utils.circuit_breaker import get_redis

    lease_key = _ocr_lease_redis_key(book_id)
    redis = get_redis()
    released = await redis.eval(
        _RELEASE_OWNED_LEASE_LUA, 1, lease_key, (worker_id or "").strip()
    )
    if not released:
        raise HTTPException(
            status_code=409,
            detail=f"Book {book_id} lease is owned by a different worker",
        )
    return {"status": "released", "bookId": book_id}


@router.get("/backfill-candidates", response_model=BackfillCandidatesResponse)
async def get_backfill_candidates(
    ocr_version: str = Query(
        CURRENT_SURYA_OCR_VERSION,
        description="Target Surya OCR version string",
    ),
    limit: int = Query(100, ge=1, le=1000),
    current_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> BackfillCandidatesResponse:
    """List PDF books eligible for Surya OCR backfill and unsubmitted worker backlog count."""
    repo = BooksRepository(session)
    configs_repo = SystemConfigsRepository(session)
    sc_val = await configs_repo.get_value("spell_check_enabled", "true")
    spell_check_enabled = str(sc_val).strip().lower() == "true"

    pending_index_books = await repo.count_pending_index_books(
        spell_check_enabled=spell_check_enabled
    )
    books = await repo.list_backfill_candidates(
        target_ocr_version=ocr_version, limit=limit
    )

    leased_ids: set[str] = set()
    if books:
        try:
            from app.utils.circuit_breaker import get_redis

            redis = get_redis()
            lease_keys = [_ocr_lease_redis_key(str(b.id)) for b in books]
            lease_vals = await redis.mget(lease_keys)
            for b, val in zip(books, lease_vals):
                if val is not None:
                    leased_ids.add(str(b.id))
        except Exception as exc:
            logger.debug(f"Skipping Redis lease filter in backfill-candidates: {exc}")

    candidates = [
        BackfillCandidateOut(
            id=str(b.id),
            title=b.title or "",
            author=b.author or "",
            volume=b.volume,
            total_pages=int(b.total_pages or 0),
            status=b.status or "pending",
            ocr_version=getattr(b, "ocr_version", None),
            upload_date=b.upload_date.isoformat() if b.upload_date else None,
        )
        for b in books
        if str(b.id) not in leased_ids
    ]
    return BackfillCandidatesResponse(
        pending_index_books=pending_index_books,
        candidates=candidates,
    )


@router.get("/library-showcase", response_model=LibraryShowcaseResponse)
async def get_library_showcase(
    response: Response,
    current_user: Optional[User] = Depends(get_current_user_optional),
    session: AsyncSession = Depends(get_session),
):
    """Return aggregated Netflix-style shelves for the Library Discover view.

    Caches the heavy shelves + per-category spotlight pools in Redis, then on
    every request samples 5 spotlight books:
    - Logged-in user with reading history: round-robin unread books from their
      recently read categories.
    - Guest or empty reading history: one random book per admin-selected (or
      top 5) category.
    """
    from app.db.repositories.system_configs_repository import SystemConfigsRepository
    from app.models.schemas import FeaturedBookSpotlight
    from app.services.library_showcase_service import (
        build_library_showcase_with_pools,
        get_user_recent_reading_context,
        parse_spotlight_categories,
        sample_personalized_featured,
    )

    response.headers["Cache-Control"] = "no-store"

    is_staff = _can_staff_access_book(current_user)
    scope = STAFF_BOOK_CACHE_SCOPE if is_staff else PUBLIC_BOOK_CACHE_SCOPE
    skip_cache = (
        settings.cache_skip_for_admins and current_user and current_user.role == "admin"
    )

    user_categories: List[str] = []
    read_book_ids: set[str] = set()
    if current_user is not None:
        try:
            user_categories, read_book_ids = await get_user_recent_reading_context(
                session, str(current_user.id)
            )
        except Exception as e:
            logger.warning("Failed to load user reading context for showcase: %s", e)
            try:
                await session.rollback()
            except Exception as rollback_err:
                logger.warning(
                    "Failed to rollback session after showcase reading context error: %s",
                    rollback_err,
                )

    version = await cache_service.get_namespace_version("books:list")
    cache_key = cache_config.KEY_BOOKS_LIST.format(
        hash=f"{version}:showcase_v7:{scope}"
    )

    if not skip_cache:
        cached = await cache_service.get(cache_key)
        if cached:
            if isinstance(cached, dict) and "showcase" in cached:
                showcase = LibraryShowcaseResponse.model_validate(cached["showcase"])
                raw_items = cached.get("spotlight_items", {})
                items_by_id = {
                    bid: FeaturedBookSpotlight.model_validate(item)
                    for bid, item in raw_items.items()
                }
                category_pools = {
                    cat: [items_by_id[bid] for bid in bids if bid in items_by_id]
                    for cat, bids in cached.get("category_pool_ids", {}).items()
                }
                default_categories = cached.get("default_categories", [])
                fallback = [
                    items_by_id[bid]
                    for bid in cached.get("fallback_pool_ids", [])
                    if bid in items_by_id
                ]
                showcase.featured = (
                    sample_personalized_featured(
                        category_pools,
                        user_categories=user_categories,
                        exclude_book_ids=read_book_ids,
                        default_categories=default_categories,
                        fallback_pool=fallback,
                    )
                    if (category_pools or fallback)
                    else []
                )
                return showcase
            return LibraryShowcaseResponse.model_validate(cached)

    config_repo = SystemConfigsRepository(session)
    raw_spotlight_cats = await config_repo.get_value(
        "sys_library_spotlight_categories", "[]"
    )
    spotlight_categories = parse_spotlight_categories(raw_spotlight_cats)

    # Build the shared showcase neutrally so user-specific featured items never enter shared Redis cache.
    (
        showcase,
        category_pools,
        default_categories,
        fallback_pool,
    ) = await build_library_showcase_with_pools(
        session,
        is_staff=is_staff,
        spotlight_categories=spotlight_categories,
        user_categories=None,
        exclude_book_ids=None,
    )

    if not skip_cache:
        spotlight_items_serialized: dict = {}
        category_pool_ids: dict = {}
        for cat, pool in category_pools.items():
            ids_for_cat = []
            for item in pool:
                bid = item.book.id
                ids_for_cat.append(bid)
                if bid not in spotlight_items_serialized:
                    spotlight_items_serialized[bid] = item.model_dump(
                        mode="json", by_alias=True
                    )
            category_pool_ids[cat] = ids_for_cat

        fallback_pool_ids = []
        for item in fallback_pool:
            bid = item.book.id
            fallback_pool_ids.append(bid)
            if bid not in spotlight_items_serialized:
                spotlight_items_serialized[bid] = item.model_dump(
                    mode="json", by_alias=True
                )

        cached_showcase = showcase.model_dump(mode="json", by_alias=True)
        cached_showcase["featured"] = []
        cache_ttl = 900 if not is_staff else 300
        await cache_service.set(
            cache_key,
            {
                "showcase": cached_showcase,
                "spotlight_items": spotlight_items_serialized,
                "category_pool_ids": category_pool_ids,
                "default_categories": default_categories,
                "fallback_pool_ids": fallback_pool_ids,
            },
            ttl=cache_ttl,
        )

    if current_user is not None and (category_pools or fallback_pool):
        showcase.featured = sample_personalized_featured(
            category_pools,
            user_categories=user_categories,
            exclude_book_ids=read_book_ids,
            default_categories=default_categories,
            fallback_pool=fallback_pool,
        )

    return showcase


@router.get("/{book_id}", response_model=Book)
async def get_book(
    book_id: str,
    background_tasks: BackgroundTasks,
    current_user: Optional[User] = Depends(get_current_user_optional),
    session: AsyncSession = Depends(get_session),
):
    """Get a single book by ID with SQLAlchemy - returns metadata only, no pages"""
    repo = BooksRepository(session)

    # --- PART 0: Cache Lookup ---
    skip_cache = (
        settings.cache_skip_for_admins and current_user and current_user.role == "admin"
    )

    if not skip_cache:
        cache_key = get_book_cache_key(book_id, current_user)
        cached_book = await cache_service.get(cache_key)
        if cached_book:
            await ensure_book_access(
                {
                    "status": cached_book.get("status"),
                    "visibility": cached_book.get("visibility"),
                },
                current_user,
            )
            # Increment read counter asynchronously even on cache hit
            background_tasks.add_task(_increment_read_count, book_id)
            return Book.model_validate(cached_book)

    # Get book from SQLAlchemy with stats
    stats = await repo.get_with_page_stats(book_id)

    if not stats:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    book_model = stats["book"]

    # Convert to dict for access check (legacy function expects dict)
    book_dict = {
        "id": str(book_model.id),
        "status": book_model.status,
        "visibility": book_model.visibility,
    }

    await ensure_book_access(book_dict, current_user)

    # Increment read counter asynchronously (non-blocking)
    background_tasks.add_task(_increment_read_count, book_id)

    # No longer fetch pages here - frontend fetches them via /pages endpoint
    # This saves a wasteful DB query for up to 10,000 rows we were discarding

    # Parse last_error from JSON string if needed
    last_error_obj = None
    if book_model.last_error:
        if isinstance(book_model.last_error, str):
            try:
                last_error_obj = json.loads(book_model.last_error)
            except Exception:
                last_error_obj = None
        else:
            last_error_obj = book_model.last_error

    # Reuse previously fetched stats for the book metadata
    pipeline_stats = stats.get("pipeline_stats", {})
    has_summary = stats.get("has_summary", False)
    has_graph = stats.get("has_graph", False)
    pages_repo = PagesRepository(session)
    content_page_map = await pages_repo.get_content_page_map(book_id)

    # Create a dict with only metadata
    book_dict = {
        "id": book_model.id,
        "content_hash": book_model.content_hash,
        "title": book_model.title,
        "title_en": getattr(book_model, "title_en", None),
        "author": book_model.author or "",
        "author_en": getattr(book_model, "author_en", None),
        "volume": book_model.volume,
        "total_pages": book_model.total_pages or 0,
        "content_page_offset": getattr(book_model, "content_page_offset", 0) or 0,
        "content_page_map": content_page_map,
        "pages": [],  # Empty list as we don't load pages here anymore
        "status": book_model.status,
        "pipeline_step": book_model.pipeline_step,
        "upload_date": book_model.upload_date,
        "last_updated": book_model.last_updated,
        "updated_by": book_model.updated_by,
        "created_by": book_model.created_by,
        "cover_url": f"{storage.get_public_url(book_model.cover_url)}?v={int(book_model.last_updated.timestamp())}"
        if book_model.cover_url and book_model.last_updated
        else (
            storage.get_public_url(book_model.cover_url)
            if book_model.cover_url
            else None
        ),
        "visibility": book_model.visibility,
        "categories": _normalize_categories(book_model.categories),
        "last_error": last_error_obj,
        "read_count": book_model.read_count or 0,
        "file_name": book_model.file_name,
        "file_type": book_model.file_type,
        "source": book_model.source,
        "ocr_version": getattr(book_model, "ocr_version", None),
        "pipeline_stats": pipeline_stats,
        "has_summary": has_summary,
        "has_graph": has_graph,
        "ocr_milestone": getattr(book_model, "ocr_milestone", "idle") or "idle",
        "structure_milestone": getattr(book_model, "structure_milestone", "idle")
        or "idle",
        "chunking_milestone": getattr(book_model, "chunking_milestone", "idle")
        or "idle",
        "embedding_milestone": getattr(book_model, "embedding_milestone", "idle")
        or "idle",
        "spell_check_milestone": getattr(book_model, "spell_check_milestone", "idle")
        or "idle",
        "auto_correct_milestone": getattr(book_model, "auto_correct_milestone", "idle")
        or "idle",
    }

    # Convert SQLAlchemy models to Pydantic (automatic camelCase conversion)
    book_response = Book.model_validate(book_dict)

    # We intentionally return empty pages here. The frontend should fetch content
    # via the /content endpoint or paginated API.
    book_response.pages = []

    # Cache with visibility-aware scope.
    if not skip_cache and (
        _can_staff_access_book(current_user) or _is_public_book(book_dict)
    ):
        await cache_service.set(
            get_book_cache_key(book_id, current_user),
            book_dict,
            ttl=settings.cache_ttl_books,
        )

    return book_response


@router.get("/{book_id}/pipeline-stats")
async def get_book_pipeline_stats(
    book_id: str,
    step: Optional[
        str
    ] = None,  # Optional: ocr, chunking, embedding, spell_check, summary
    current_user: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
):
    """Fetch detailed page-level pipeline statistics for a single book (for UI hover)

    If step is provided, only fetches stats for that specific pipeline step for performance.
    """
    repo = BooksRepository(session)
    # Using existing repo method that returns {book, page_stats, pipeline_stats, has_summary}
    stats = await repo.get_with_page_stats(book_id, step=step)
    if not stats:
        raise HTTPException(status_code=404, detail="Book not found")

    return {
        "pipeline_stats": stats.get("pipeline_stats", {}),
        "has_summary": stats.get("has_summary", False),
        "has_graph": stats.get("has_graph", False),
        "auto_correct_milestone": getattr(
            stats["book"], "auto_correct_milestone", "idle"
        )
        or "idle",
        "total_pages": stats["book"].total_pages,
    }


@router.get("/stats")
async def get_book_stats(
    current_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    """Get book statistics for admin dashboard"""
    repo = BooksRepository(session)

    # Count by status
    pending = await repo.count_by_status("pending")
    processing = await repo.count_by_status("ocr_processing")
    completed = await repo.count_by_status("ready")
    error = await repo.count_by_status("error")

    # Count total
    total = pending + processing + completed + error

    return {
        "total": total,
        "pending": pending,
        "processing": processing,
        "completed": completed,
        "error": error,
    }


@router.get("/{book_id}/content")
async def get_book_content(
    book_id: str,
    current_user: User = Depends(require_reader),
    session: AsyncSession = Depends(get_session),
):
    """Get full book content with SQLAlchemy"""
    books_repo = BooksRepository(session)
    pages_repo = PagesRepository(session)

    # Verify book exists
    book_model = await books_repo.get(book_id)
    if not book_model:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    book_dict = {
        "id": str(book_model.id),
        "status": book_model.status,
        "visibility": book_model.visibility,
    }
    await ensure_book_access(book_dict, current_user)

    # Get all pages using repository
    pages = await pages_repo.find_by_book(book_id, limit=10000)
    logger.info(f"DEBUG: Found {len(pages)} pages for book {book_id}")

    content_blocks = []
    for p in pages:
        content_blocks.append(f"[[PAGE {p.page_number}]]\n{p.text or ''}")

    full_text = "\n\n".join(content_blocks)
    logger.info(
        f"DEBUG: Returning full content for book {book_id}, length={len(full_text)}"
    )

    return {"content": full_text.strip()}


@router.get("/{book_id}/pages/{page_num}", response_model=ExtractionResult)
async def get_book_page(
    book_id: str,
    page_num: int,
    current_user: Optional[User] = Depends(get_current_user_optional),
    session: AsyncSession = Depends(get_session),
):
    """Get a specific book page by page number with SQLAlchemy"""
    books_repo = BooksRepository(session)
    pages_repo = PagesRepository(session)

    # Verify book exists and check access
    book_model = await books_repo.get(book_id)
    if not book_model:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    # Convert to dict for access check
    book_dict = {
        "id": str(book_model.id),
        "status": book_model.status,
        "visibility": book_model.visibility,
    }

    await ensure_book_access(book_dict, current_user)

    # Guest user restriction: guests can only read the first 20 pages
    if current_user is None and page_num > 20:
        raise HTTPException(
            status_code=403, detail=t("errors.guest_page_limit_reached")
        )

    # Get page by number
    page = await pages_repo.find_one(book_id, page_num)
    if not page:
        raise HTTPException(status_code=404, detail=t("errors.page_not_found"))

    # Convert to Pydantic with automatic camelCase
    return ExtractionResult.model_validate(page)


@router.get("/{book_id}/chunks")
async def get_book_chunks_inspector(
    book_id: str,
    page: Optional[int] = Query(None, ge=1),
    section_id: Optional[int] = Query(None, alias="sectionId"),
    filter_type: str = Query("all", alias="filterType"),
    mode: str = Query("semantic"),
    q: Optional[str] = Query(None, max_length=500),
    rerank: bool = Query(False),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    current_user: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
):
    """Inspect sections, chunk boundaries, contextual embedding prefixes, and semantic/text/reranked search scores for a book."""
    if filter_type not in ("all", "cross_page", "unembedded", "short", "oversized"):
        raise HTTPException(status_code=400, detail="Invalid filterType")
    if mode not in ("semantic", "text"):
        raise HTTPException(status_code=400, detail="Invalid mode")

    books_repo = BooksRepository(session)
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    cleaned_q = (q or "").strip() or None
    query_embedding: Optional[List[float]] = None
    text_query: Optional[str] = None
    configs_repo: Optional[SystemConfigsRepository] = None

    if cleaned_q:
        if mode == "semantic":
            configs_repo = SystemConfigsRepository(session)
            gemini_embedding_model = await configs_repo.get_value("embed_gemini_model")
            if not gemini_embedding_model:
                raise HTTPException(
                    status_code=500,
                    detail="system_config 'embed_gemini_model' is not set",
                )
            embedder = GeminiEmbeddings(gemini_embedding_model)
            query_embedding = await embedder.aembed_query(cleaned_q)
        else:
            text_query = cleaned_q

    rag_threshold = settings.rag_score_threshold
    chunks_repo = ChunksRepository(session)
    inspected = await chunks_repo.inspect_for_book(
        book_id,
        page=page,
        section_id=section_id,
        filter_type=filter_type,
        text_query=text_query,
        query_embedding=query_embedding,
        skip=skip,
        limit=limit,
    )

    raw_chunks = list(inspected["chunks"])
    rerank_rank_by_id: dict[int, int] = {}
    rerank_pool_ids: set[int] = set()
    did_rerank = False

    is_rerank = rerank is True
    if is_rerank and cleaned_q and mode == "semantic" and skip == 0 and raw_chunks:
        from app.services.rag.agent.config import RERANK_MAX_INPUT_CHUNKS
        from app.services.rag.agent.reranker import rerank_documents
        from app.services.rag.answer_builder import Document

        if configs_repo is None:
            configs_repo = SystemConfigsRepository(session)
        reranker_model = await configs_repo.get_value(
            "rag_gemini_reranker_model", "gemini-decision-2"
        )
        pool_chunks = [
            c
            for c in raw_chunks
            if c.get("similarity") is not None
            and float(c["similarity"]) >= rag_threshold
        ][:RERANK_MAX_INPUT_CHUNKS]

        if pool_chunks:
            cand_docs = [
                Document(
                    page_content=c["text"],
                    metadata={
                        "chunk_id": c["id"],
                        "title": book.title or "Unknown",
                        "author": getattr(book, "author", None) or None,
                        "volume": getattr(book, "volume", None),
                        "page": c["page_number"],
                        "page_number": c["page_number"],
                        "chunk_index": c["chunk_index"],
                        "end_page_number": c["end_page_number"],
                        "section_id": c["section_id"],
                        "section_title": c["section_title"],
                        "content_page_number": c["content_page_number"],
                        "end_content_page_number": c["end_content_page_number"],
                        "book_id": str(book.id),
                        "score": c["similarity"],
                    },
                )
                for c in pool_chunks
            ]
            try:
                graded_docs = await rerank_documents(
                    cleaned_q, cand_docs, reranker_model
                )
            except Exception as exc:
                logger.warning(
                    "Reranker failed during chunks inspection for book %s: %s",
                    book.id,
                    exc,
                )
                raise HTTPException(
                    status_code=502,
                    detail="Reranker service unavailable",
                ) from exc
            rerank_pool_ids = {int(c["id"]) for c in pool_chunks}
            rerank_rank_by_id = {
                int(d.metadata["chunk_id"]): rank_pos
                for rank_pos, d in enumerate(graded_docs, start=1)
            }
            did_rerank = True
            raw_chunks.sort(
                key=lambda c: (
                    0 if int(c["id"]) in rerank_rank_by_id else 1,
                    rerank_rank_by_id.get(int(c["id"]), 999999),
                    -(
                        float(c["similarity"])
                        if c.get("similarity") is not None
                        else -1.0
                    ),
                    int(c["page_number"]),
                    int(c["chunk_index"]),
                )
            )

    book_title = (book.title or "").strip() if isinstance(book.title, str) else None
    stats = inspected["stats"]
    return {
        "bookId": str(book.id),
        "bookTitle": book.title or "",
        "contentPageOffset": int(getattr(book, "content_page_offset", 0) or 0),
        "ragThreshold": rag_threshold,
        "reranked": did_rerank,
        "rerankSelectedCount": len(rerank_rank_by_id),
        "stats": {
            "totalChunks": stats["total_chunks"],
            "embeddedChunks": stats["embedded_chunks"],
            "unembeddedChunks": stats["unembedded_chunks"],
            "crossPageChunks": stats["cross_page_chunks"],
            "shortChunks": stats["short_chunks"],
            "oversizedChunks": stats["oversized_chunks"],
            "sectionsCount": stats["sections_count"],
        },
        "sections": [
            {
                "id": s["id"],
                "parentId": s["parent_id"],
                "sectionIndex": s["section_index"],
                "level": s["level"],
                "sectionType": s["section_type"],
                "source": s["source"],
                "title": s["title"],
                "startPage": s["start_page"],
                "endPage": s["end_page"],
                "chunkCount": s["chunk_count"],
            }
            for s in inspected["sections"]
        ],
        "totalMatching": inspected["total_matching"],
        "chunks": [
            {
                "id": c["id"],
                "chunkIndex": c["chunk_index"],
                "pageNumber": c["page_number"],
                "endPageNumber": c["end_page_number"],
                "contentPageNumber": c["content_page_number"],
                "endContentPageNumber": c["end_content_page_number"],
                "sectionId": c["section_id"],
                "sectionTitle": c["section_title"],
                "text": c["text"],
                "charCount": c["char_count"],
                "textHash": c["text_hash"],
                "hasEmbedding": c["has_embedding"],
                "embeddingPrefix": extract_chunk_embedding_prefix(
                    c["text"],
                    book_title=book_title,
                    section_title=c["section_title"],
                ),
                "overlapPrefix": extract_leading_overlap(c["prev_text"], c["text"]),
                "similarity": c["similarity"],
                "rerankRank": rerank_rank_by_id.get(int(c["id"])),
                "rerankDropped": (
                    int(c["id"]) in rerank_pool_ids
                    and int(c["id"]) not in rerank_rank_by_id
                ),
            }
            for c in raw_chunks
        ],
    }


@router.get("/{book_id}/pages", response_model=List[ExtractionResult])
async def get_book_pages(
    book_id: str,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=200),
    current_user: Optional[User] = Depends(get_current_user_optional),
    session: AsyncSession = Depends(get_session),
):
    """Get paginated book pages with SQLAlchemy"""
    books_repo = BooksRepository(session)
    pages_repo = PagesRepository(session)

    # Verify book exists and check access
    book_model = await books_repo.get(book_id)
    if not book_model:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    # Convert to dict for access check
    book_dict = {
        "id": str(book_model.id),
        "status": book_model.status,
        "visibility": book_model.visibility,
    }

    await ensure_book_access(book_dict, current_user)

    # Guest user restriction: guests can only read the first 20 pages
    if current_user is None:
        if skip >= 20:
            raise HTTPException(
                status_code=403, detail=t("errors.guest_page_limit_reached")
            )
        limit = min(limit, max(0, 20 - skip))

    # Get pages with pagination
    pages = await pages_repo.find_by_book(book_id, skip=skip, limit=limit)

    # Convert to Pydantic with automatic camelCase
    return [ExtractionResult.model_validate(p) for p in pages]


@router.get("/hash/{content_hash}", response_model=Book)
async def get_book_by_hash(
    content_hash: str,
    current_user: Optional[User] = Depends(get_current_user_optional),
    session: AsyncSession = Depends(get_session),
):
    """Get book by content hash with SQLAlchemy"""
    books_repo = BooksRepository(session)

    # Use repository method to find by hash
    book_model = await books_repo.find_by_hash(content_hash)
    if not book_model:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    # Convert to dict for access check (legacy function expects dict)
    book_dict = {
        "id": str(book_model.id),
        "status": book_model.status,
        "visibility": book_model.visibility,
    }

    await ensure_book_access(book_dict, current_user)

    # Convert to Pydantic with automatic camelCase
    return Book.model_validate(book_model)


async def _get_max_book_upload_bytes(session: AsyncSession) -> tuple[int, int]:
    """Return (max_bytes, max_mb) from system_configs with fallback to settings."""
    try:
        config_repo = SystemConfigsRepository(session)
        val = await config_repo.get_value("sys_max_book_upload_mb")
        if val:
            try:
                max_mb = int(val)
                if max_mb > 0:
                    return max_mb * 1024 * 1024, max_mb
            except (ValueError, TypeError):
                pass
    except Exception:
        pass
    fallback_bytes = settings.max_book_upload_bytes
    return fallback_bytes, max(1, fallback_bytes // (1024 * 1024))


@router.post("/upload")
async def upload_pdf(
    file: UploadFile = File(...),
    current_user: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
):
    """Upload a PDF or DOCX book file."""
    books_repo = BooksRepository(session)

    fname_lower = file.filename.lower()
    if fname_lower.endswith(".pdf"):
        file_type = "pdf"
    elif fname_lower.endswith(".docx"):
        file_type = "docx"
    else:
        raise HTTPException(
            status_code=400, detail=t("errors.invalid_file_type", allowed=".pdf, .docx")
        )

    ext = "." + file_type
    temp_path = settings.uploads_dir / f".upload_{uuid.uuid4().hex}{ext}"
    hasher = hashlib.sha256()

    max_upload_bytes, max_upload_mb = await _get_max_book_upload_bytes(session)
    total_bytes = 0
    try:
        with open(temp_path, "wb") as handle:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_upload_bytes:
                    handle.close()
                    temp_path.unlink(missing_ok=True)
                    raise HTTPException(
                        status_code=413,
                        detail=f"File size exceeds maximum limit of {max_upload_mb}MB",
                    )
                hasher.update(chunk)
                handle.write(chunk)

        content_hash = hasher.hexdigest()

        # Check for existing book by hash
        existing = await books_repo.find_by_hash(content_hash)
        if existing:
            temp_path.unlink(missing_ok=True)
            return {"bookId": str(existing.id), "status": "existing"}

        book_id = secrets.token_hex(6)
        remote_path = f"uploads/{book_id}{ext}"
        cover_url = None
        cover_temp_path = settings.uploads_dir / f".cover_{book_id}.jpg"

        if file_type == "pdf":
            page_count = read_pdf_page_count(temp_path)
            if extract_pdf_cover(temp_path, cover_temp_path):
                try:
                    remote_cover_path = f"covers/{book_id}.jpg"
                    await storage.upload_file(cover_temp_path, remote_cover_path)
                    cover_url = remote_cover_path
                finally:
                    cover_temp_path.unlink(missing_ok=True)
            await storage.upload_file(temp_path, remote_path)
            temp_path.unlink(missing_ok=True)
        else:
            # DOCX: extract pages immediately, skip OCR
            config_repo = SystemConfigsRepository(session)
            docx_char_val = await config_repo.get_value("sys_docx_page_char_size")
            try:
                docx_char_size = int(docx_char_val) if docx_char_val else 2000
            except (ValueError, TypeError):
                docx_char_size = 2000
            docx_pages = extract_docx_pages(temp_path, page_char_size=docx_char_size)
            page_count = len(docx_pages)
            if extract_docx_cover(temp_path, cover_temp_path):
                try:
                    remote_cover_path = f"covers/{book_id}.jpg"
                    await storage.upload_file(cover_temp_path, remote_cover_path)
                    cover_url = remote_cover_path
                finally:
                    cover_temp_path.unlink(missing_ok=True)
            await storage.upload_file(temp_path, remote_path)
            temp_path.unlink(missing_ok=True)

    except Exception:
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)
        raise

    now = datetime.now(timezone.utc)
    title_raw = file.filename[: file.filename.lower().rfind(ext)]

    await books_repo.create(
        id=book_id,
        content_hash=content_hash,
        title=normalize_uyghur_chars(title_raw),
        file_name=file.filename,
        file_type=file_type,
        author="",
        volume=None,
        total_pages=page_count,
        cover_url=cover_url,
        status="pending" if file_type == "pdf" else "ocr_done",
        pipeline_step=None if file_type == "pdf" else PIPELINE_STEP_STRUCTURE,
        upload_date=now,
        last_updated=now,
        created_by=current_user.email,
        updated_by=current_user.email,
        categories=[],
        visibility="private",
        source="upload",
        ocr_milestone=PAGE_MILESTONE_IDLE if file_type == "pdf" else "complete",
        structure_milestone=BOOK_MILESTONE_IDLE,
        chunking_milestone=PAGE_MILESTONE_IDLE,
        embedding_milestone=PAGE_MILESTONE_IDLE,
        spell_check_milestone=PAGE_MILESTONE_IDLE,
    )

    if file_type == "pdf":
        create_page_stubs(session, book_id, page_count)
    else:
        # Pre-populate page text; start pipeline at chunking (skip OCR)
        session.add_all(
            [
                Page(
                    book_id=book_id,
                    page_number=i + 1,
                    text=(text or "").replace("\x00", ""),
                    pipeline_step=PIPELINE_STEP_CHUNKING,
                    milestone=PAGE_MILESTONE_IDLE,
                    status="ocr_done",
                    ocr_milestone=PAGE_MILESTONE_SUCCEEDED,
                    chunking_milestone=PAGE_MILESTONE_IDLE,
                    embedding_milestone=PAGE_MILESTONE_IDLE,
                    spell_check_milestone=PAGE_MILESTONE_IDLE,
                )
                for i, text in enumerate(docx_pages)
            ]
        )

    await session.commit()

    # Invalidate lists by bumping versions
    await cache_service.bump_namespace_version("books:list")
    await cache_service.bump_namespace_version("category")

    return {"bookId": book_id, "status": "uploaded"}


@router.post("/upload-ocrd")
async def upload_pdf_ocrd(
    file: UploadFile = File(...),
    pages: Union[UploadFile, str] = File(...),
    ocr_version: Optional[str] = Form(default=None),
    current_user: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
):
    """Upload a PDF whose OCR has already been done externally (e.g. the
    local Surya OCR client). Pages arrive pre-filled and the book enters
    the pipeline at chunking, the same shape DOCX uploads already use."""
    from pydantic import TypeAdapter, ValidationError

    try:
        if isinstance(pages, str):
            raw_pages = json.loads(pages)
        elif hasattr(pages, "read"):
            pages_bytes = await pages.read()
            raw_pages = json.loads(
                pages_bytes.decode("utf-8")
                if isinstance(pages_bytes, bytes)
                else pages_bytes
            )
        else:
            raise ValueError("Invalid pages payload type")
        pages_data = TypeAdapter(List[OcrPageInput]).validate_python(raw_pages)
    except (
        json.JSONDecodeError,
        ValidationError,
        UnicodeDecodeError,
        ValueError,
        AttributeError,
    ):
        raise HTTPException(status_code=400, detail=t("errors.invalid_pages_payload"))

    books_repo = BooksRepository(session)

    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=400, detail=t("errors.invalid_file_type", allowed=".pdf")
        )

    temp_path = settings.uploads_dir / f".upload_{uuid.uuid4().hex}.pdf"
    hasher = hashlib.sha256()
    max_upload_bytes, max_upload_mb = await _get_max_book_upload_bytes(session)
    total_bytes = 0
    try:
        with open(temp_path, "wb") as handle:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_upload_bytes:
                    handle.close()
                    temp_path.unlink(missing_ok=True)
                    raise HTTPException(
                        status_code=413,
                        detail=f"File size exceeds maximum limit of {max_upload_mb}MB",
                    )
                hasher.update(chunk)
                handle.write(chunk)

        content_hash = hasher.hexdigest()

        existing = await books_repo.find_by_hash(content_hash)
        if existing:
            temp_path.unlink(missing_ok=True)
            return {"bookId": str(existing.id), "status": "existing"}

        page_count = read_pdf_page_count(temp_path)
        expected_numbers = set(range(1, page_count + 1))
        got_numbers = {p.page_number for p in pages_data}
        if len(pages_data) != page_count or got_numbers != expected_numbers:
            temp_path.unlink(missing_ok=True)
            raise HTTPException(
                status_code=400,
                detail=t(
                    "errors.pages_count_mismatch",
                    total=page_count,
                    count=len(pages_data),
                ),
            )

        book_id = secrets.token_hex(6)
        remote_path = f"uploads/{book_id}.pdf"
        cover_url = None
        cover_temp_path = settings.uploads_dir / f".cover_{book_id}.jpg"

        if extract_pdf_cover(temp_path, cover_temp_path):
            try:
                remote_cover_path = f"covers/{book_id}.jpg"
                await storage.upload_file(cover_temp_path, remote_cover_path)
                cover_url = remote_cover_path
            finally:
                cover_temp_path.unlink(missing_ok=True)
        await storage.upload_file(temp_path, remote_path)
        temp_path.unlink(missing_ok=True)

    except HTTPException:
        raise
    except Exception:
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)
        raise

    now = datetime.now(timezone.utc)
    ext = ".pdf"
    title_raw = file.filename[: file.filename.lower().rfind(ext)]

    resolved_ocr_version = (
        ocr_version
        if isinstance(ocr_version, str) and ocr_version.strip()
        else CURRENT_SURYA_OCR_VERSION
    )

    await books_repo.create(
        id=book_id,
        content_hash=content_hash,
        title=normalize_uyghur_chars(title_raw),
        file_name=file.filename,
        file_type="pdf",
        author="",
        volume=None,
        total_pages=page_count,
        cover_url=cover_url,
        status="ocr_done",
        pipeline_step=PIPELINE_STEP_STRUCTURE,
        upload_date=now,
        last_updated=now,
        created_by=current_user.email,
        updated_by=current_user.email,
        categories=[],
        visibility="private",
        source="surya_local",
        ocr_version=resolved_ocr_version,
        ocr_milestone="complete",
        structure_milestone=BOOK_MILESTONE_IDLE,
        chunking_milestone=PAGE_MILESTONE_IDLE,
        embedding_milestone=PAGE_MILESTONE_IDLE,
        spell_check_milestone=PAGE_MILESTONE_IDLE,
    )

    pages_by_number = {p.page_number: p for p in pages_data}
    pages_to_add = []
    for n in range(1, page_count + 1):
        p_in = pages_by_number[n]
        cleaned_text = (p_in.text or "").replace("\x00", "")
        pages_to_add.append(
            Page(
                book_id=book_id,
                page_number=n,
                text=cleaned_text,
                is_toc=p_in.is_toc,
                detected_page_number=p_in.detected_page_number,
                pipeline_step=PIPELINE_STEP_STRUCTURE,
                milestone=PAGE_MILESTONE_IDLE,
                status="ocr_done",
                ocr_milestone=PAGE_MILESTONE_SUCCEEDED,
                chunking_milestone=PAGE_MILESTONE_IDLE,
                embedding_milestone=PAGE_MILESTONE_IDLE,
                spell_check_milestone=PAGE_MILESTONE_IDLE,
            )
        )
    session.add_all(pages_to_add)

    await session.commit()

    configs_repo = SystemConfigsRepository(session)
    sc_val = await configs_repo.get_value("spell_check_enabled", "false")
    spell_check_enabled = str(sc_val).strip().lower() == "true"

    await cache_service.bump_namespace_version("books:list")
    await cache_service.bump_namespace_version("category")
    if not spell_check_enabled:
        await _enqueue_structure_job_best_effort(book_id)

    return {"bookId": book_id, "status": "uploaded"}


@router.post("/{book_id}/replace-ocr", response_model=ReplaceOcrResponse)
async def replace_book_ocr(
    book_id: str,
    request: Request,
    current_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> ReplaceOcrResponse:
    """Replace OCR page texts for an existing book in one compressed batch."""
    from pydantic import ValidationError

    raw_body = await request.body()
    content_encoding = (request.headers.get("content-encoding") or "").lower().strip()
    if content_encoding == "gzip":
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(raw_body)) as gz:
                decompressed = gz.read(_MAX_REPLACE_OCR_DECOMPRESSED_BYTES + 1)
        except Exception:
            raise HTTPException(
                status_code=400, detail=t("errors.invalid_gzip_request_body")
            )
        if len(decompressed) > _MAX_REPLACE_OCR_DECOMPRESSED_BYTES:
            raise HTTPException(
                status_code=413,
                detail=t("errors.ocr_payload_too_large"),
            )
    else:
        if len(raw_body) > _MAX_REPLACE_OCR_DECOMPRESSED_BYTES:
            raise HTTPException(
                status_code=413,
                detail=t("errors.ocr_payload_too_large"),
            )
        decompressed = raw_body

    try:
        parsed_json = json.loads(decompressed.decode("utf-8"))
        req = ReplaceOcrRequest.model_validate(parsed_json)
    except (json.JSONDecodeError, UnicodeDecodeError, ValidationError, ValueError):
        raise HTTPException(status_code=400, detail=t("errors.invalid_pages_payload"))

    books_repo = BooksRepository(session)
    pages_repo = PagesRepository(session)
    configs_repo = SystemConfigsRepository(session)

    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    if req.expected_ocr_version is not None:
        current_ver = getattr(book, "ocr_version", None) or ""
        if current_ver != req.expected_ocr_version:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"OCR version conflict for book {book_id}: "
                    f"expected '{req.expected_ocr_version}', current is '{current_ver}'"
                ),
            )

    if not req.force_lease_override:
        try:
            from app.utils.circuit_breaker import get_redis

            redis = get_redis()
            lease_raw = await redis.get(_ocr_lease_redis_key(book_id))
            if lease_raw is not None:
                lease_owner = json.loads(lease_raw).get("worker_id")
                caller_worker = (req.worker_id or "").strip()
                if lease_owner and lease_owner != caller_worker:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            f"Book {book_id} is leased by worker '{lease_owner}' "
                            f"(got '{caller_worker or 'none'}')"
                        ),
                    )
        except HTTPException:
            raise
        except Exception as exc:
            logger.debug(f"Skipping Redis lease check in replace-ocr: {exc}")

    total_pages = int(book.total_pages or 0)
    expected_numbers = set(range(1, total_pages + 1))
    got_numbers = {p.page_number for p in req.pages}
    if len(req.pages) != total_pages or got_numbers != expected_numbers:
        raise HTTPException(
            status_code=400,
            detail=t(
                "errors.pages_count_mismatch",
                total=total_pages,
                count=len(req.pages),
            ),
        )

    now = datetime.now(timezone.utc)
    backup_uri = getattr(book, "gcs_ocr_backup_uri", None)
    existing_pages = await pages_repo.find_by_book(book_id, limit=20000)
    if not backup_uri or req.force_overwrite_manual:
        ts_str = now.strftime("%Y%m%dT%H%M%SZ")
        backup_key = f"backups/ocr_pre_backfill/{book_id}_{ts_str}.jsonl.gz"
        lines: list[str] = []
        for ep in existing_pages:
            lines.append(
                json.dumps(
                    {
                        "page_number": ep.page_number,
                        "text": ep.text,
                        "is_toc": bool(ep.is_toc),
                        "content_page_number": ep.content_page_number,
                        "content_page_number_manual": bool(
                            getattr(ep, "content_page_number_manual", False)
                        ),
                        "detected_page_number": getattr(
                            ep, "detected_page_number", None
                        ),
                        "updated_by": ep.updated_by,
                        "status": ep.status,
                        "ocr_milestone": ep.ocr_milestone,
                        "spell_check_milestone": ep.spell_check_milestone,
                    },
                    ensure_ascii=False,
                )
            )
        gz_payload = gzip.compress(("\n".join(lines) + "\n").encode("utf-8"))
        await storage.upload_bytes(gz_payload, backup_key)
        backup_uri = backup_key

    sc_val = await configs_repo.get_value("spell_check_enabled", "false")
    spell_check_enabled = str(sc_val).strip().lower() == "true"

    try:
        pages_updated, pages_unchanged = await pages_repo.bulk_replace_pages(
            book_id,
            [p.model_dump() for p in req.pages],
            reset_spell_check=spell_check_enabled,
            force_overwrite_manual=bool(req.force_overwrite_manual),
            existing_pages=existing_pages,
            book_title=getattr(book, "title", None),
        )
    except TypeError:
        pages_updated, pages_unchanged = await pages_repo.bulk_replace_pages(
            book_id,
            [p.model_dump() for p in req.pages],
            reset_spell_check=spell_check_enabled,
            force_overwrite_manual=bool(req.force_overwrite_manual),
            existing_pages=existing_pages,
        )
    pages_skipped = sum(1 for p in req.pages if p.skipped)

    preserved_status = "ready" if book.status == "ready" else "ocr_done"
    next_spell_milestone = (
        BOOK_MILESTONE_IDLE
        if (spell_check_enabled and pages_updated > 0)
        else (getattr(book, "spell_check_milestone", None) or BOOK_MILESTONE_COMPLETE)
    )

    from app.services.book_structure_service import structure_dirty_values

    await books_repo.update_one(
        book_id,
        **structure_dirty_values(
            status=preserved_status,
            ocr_version=req.ocr_version or CURRENT_SURYA_OCR_VERSION,
            ocr_backfill_at=now,
            summary_retry_count=0,
            gcs_ocr_backup_uri=backup_uri,
            ocr_milestone=BOOK_MILESTONE_COMPLETE,
            spell_check_milestone=next_spell_milestone,
            auto_correct_milestone=BOOK_MILESTONE_IDLE,
            last_updated=now,
            updated_by=current_user.email,
        ),
    )
    await session.commit()

    try:
        from app.utils.circuit_breaker import get_redis

        await get_redis().delete(_ocr_lease_redis_key(book_id))
    except Exception:
        pass

    await cache_service.delete(f"book:{book_id}")
    await cache_service.delete_pattern(f"book:{book_id}:*")
    await cache_service.delete_pattern(f"rag:search:{book_id}:*")
    await cache_service.bump_namespace_version("books:list")

    if not spell_check_enabled or pages_updated == 0:
        await _enqueue_structure_job_best_effort(book_id)

    return ReplaceOcrResponse(
        status="ok",
        book_id=book_id,
        ocr_version=req.ocr_version or CURRENT_SURYA_OCR_VERSION,
        pages_updated=pages_updated,
        pages_unchanged=pages_unchanged,
        pages_skipped=pages_skipped,
        backup_uri=backup_uri,
    )


@router.post("/{book_id}/reprocess/ocr")
async def reprocess_ocr(
    book_id: str,
    current_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    """Reprocess OCR by resetting milestones. Text will be overwritten by OCR scanner.

    This is a non-destructive operation that:
    - Resets OCR and downstream milestones to 'idle'
    - Preserves existing text until OCR scanner overwrites it
    - Preserves chunks until chunking scanner processes the new text
    - Allows scanners to handle data updates atomically
    """
    books_repo = BooksRepository(session)
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    # Reset milestones - scanners will handle data updates
    await session.execute(
        update(Page)
        .where(Page.book_id == book_id)
        .values(
            ocr_milestone=PAGE_MILESTONE_IDLE,
            chunking_milestone=PAGE_MILESTONE_IDLE,
            embedding_milestone=PAGE_MILESTONE_IDLE,
            spell_check_milestone=PAGE_MILESTONE_IDLE,
            retry_count=0,
            is_indexed=False,
            last_updated=datetime.now(timezone.utc),
            updated_by=current_user.email,
        )
    )

    # Update book-level milestones
    from app.services.book_structure_service import (
        preserve_active_chunking_claim,
        structure_dirty_values,
    )

    await books_repo.update_one(
        book_id,
        **structure_dirty_values(
            ocr_milestone=PAGE_MILESTONE_IDLE,
            auto_correct_milestone=PAGE_MILESTONE_IDLE,
            chunking_milestone=PAGE_MILESTONE_IDLE,
            chunking_retry_count=0,
            chunking_claimed_at=preserve_active_chunking_claim(),
            embedding_milestone=PAGE_MILESTONE_IDLE,
            embedding_retry_count=0,
            embedding_claimed_at=None,
            spell_check_milestone=PAGE_MILESTONE_IDLE,
            status="pending",
            pipeline_step=PIPELINE_STEP_OCR,
            last_updated=datetime.now(timezone.utc),
            updated_by=current_user.email,
        ),
    )
    await session.commit()

    # Invalidate cache - fresh data will be cached after reprocessing
    await cache_service.delete(f"book:{book_id}")
    await cache_service.delete_pattern(f"book:{book_id}:*")
    await cache_service.delete_pattern(f"rag:search:{book_id}:*")
    await cache_service.delete_pattern("rag:summary_search:*")

    return {
        "status": "ocr_reprocess_started",
        "message": "OCR milestones reset. Scanner will reprocess pages.",
    }


@router.post("/{book_id}/reprocess/structure")
async def reprocess_structure(
    book_id: str,
    current_user: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
):
    """Reprocess book structure (printed page numbers + section tree) and downstream chunking/embedding."""
    books_repo = BooksRepository(session)
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    now = datetime.now(timezone.utc)
    from app.services.book_structure_service import (
        preserve_active_chunking_claim,
        structure_dirty_values,
    )

    await books_repo.update_one(
        book_id,
        **structure_dirty_values(
            chunking_milestone=BOOK_MILESTONE_IDLE,
            chunking_retry_count=0,
            chunking_claimed_at=preserve_active_chunking_claim(),
            embedding_milestone=BOOK_MILESTONE_IDLE,
            embedding_retry_count=0,
            embedding_claimed_at=None,
            pipeline_step=PIPELINE_STEP_STRUCTURE,
            last_updated=now,
            updated_by=current_user.email,
        ),
    )
    await session.commit()

    await cache_service.delete(f"book:{book_id}")
    await cache_service.delete_pattern(f"book:{book_id}:*")
    await cache_service.delete_pattern(f"rag:search:{book_id}:*")

    await _enqueue_structure_job_best_effort(book_id)

    return {
        "status": "structure_reprocess_started",
        "message": t("messages.structure_reprocess_started"),
    }


@router.post("/{book_id}/reprocess/chunking")
async def reprocess_chunking(
    book_id: str,
    current_user: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
):
    """Reprocess chunking by resetting milestones. Chunks will be recreated by chunking scanner.

    This is a non-destructive operation that:
    - Resets chunking and downstream milestones to 'idle'
    - Preserves OCR text (not re-OCR'd)
    - Preserves chunks until chunking scanner deletes and recreates them atomically
    - Allows chunking scanner to handle chunk updates per-page
    """
    books_repo = BooksRepository(session)
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    sec_cnt_res = await session.execute(
        select(func.count(BookSection.id)).where(BookSection.book_id == book_id)
    )
    needs_structure_first = int(sec_cnt_res.scalar_one()) == 0

    now = datetime.now(timezone.utc)
    # Reset page chunking/embedding milestones without invalidating spell check
    await session.execute(
        update(Page)
        .where(Page.book_id == book_id)
        .values(
            chunking_milestone=PAGE_MILESTONE_IDLE,
            embedding_milestone=PAGE_MILESTONE_IDLE,
            retry_count=0,
            is_indexed=False,
            last_updated=now,
            updated_by=current_user.email,
        )
    )

    next_status = "ready" if book.status == "ready" else "pending"
    book_updates = dict(
        chunking_milestone=BOOK_MILESTONE_IDLE,
        chunking_retry_count=0,
        chunking_claimed_at=None,
        embedding_milestone=BOOK_MILESTONE_IDLE,
        embedding_retry_count=0,
        embedding_claimed_at=None,
        status=next_status,
        pipeline_step=(
            PIPELINE_STEP_STRUCTURE if needs_structure_first else PIPELINE_STEP_CHUNKING
        ),
        last_updated=now,
        updated_by=current_user.email,
    )
    if needs_structure_first:
        from app.services.book_structure_service import structure_dirty_values

        book_updates = structure_dirty_values(**book_updates)

    await books_repo.update_one(book_id, **book_updates)
    await session.commit()

    # Invalidate cache - fresh data will be cached after reprocessing
    await cache_service.delete(f"book:{book_id}")
    await cache_service.delete_pattern(f"rag:search:{book_id}:*")
    await cache_service.delete_pattern("rag:summary_search:*")

    if needs_structure_first:
        await _enqueue_structure_job_best_effort(book_id)

    return {
        "status": "chunking_reprocess_started",
        "message": "Chunking milestones reset. Scanner will recreate chunks.",
    }


@router.post("/{book_id}/reprocess/embedding")
async def reprocess_embedding(
    book_id: str,
    current_user: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
):
    """Reprocess embeddings by resetting milestones. Preserves text and chunks.

    This is a non-destructive operation that:
    - Resets embedding and downstream milestones to 'idle'
    - Clears chunk embeddings (vectors) to trigger regeneration
    - Preserves chunk text and all other data
    - Allows embedding scanner to regenerate vectors in place
    """
    books_repo = BooksRepository(session)
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    now = datetime.now(timezone.utc)
    # Reset page embedding milestones without invalidating spell check
    await session.execute(
        update(Page)
        .where(Page.book_id == book_id)
        .values(
            embedding_milestone=PAGE_MILESTONE_IDLE,
            retry_count=0,
            is_indexed=False,
            last_updated=now,
            updated_by=current_user.email,
        )
    )

    # Clear embeddings to trigger regeneration (preserves chunk text)
    await session.execute(
        update(Chunk).where(Chunk.book_id == book_id).values(embedding=None)
    )

    # Update book-level milestones (status='pending' while all chunk vectors are cleared)
    await books_repo.update_one(
        book_id,
        embedding_milestone=BOOK_MILESTONE_IDLE,
        embedding_retry_count=0,
        embedding_claimed_at=None,
        status="pending",
        pipeline_step=PIPELINE_STEP_EMBEDDING,
        last_updated=now,
        updated_by=current_user.email,
    )
    await session.commit()

    # Invalidate RAG cache (vectors will change)
    await cache_service.delete_pattern(f"rag:search:{book_id}:*")
    await cache_service.delete_pattern("rag:summary_search:*")

    return {
        "status": "embedding_reprocess_started",
        "message": "Embedding milestones reset. Scanner will regenerate vectors.",
    }


@router.post("/{book_id}/reprocess/spell-check")
async def reprocess_spell_check(
    book_id: str,
    current_user: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
):
    """Reprocess spell check by resetting milestones. Preserves all existing data.

    This operation:
    - Resets spell-check milestone to 'idle'
    - Preserves all text, chunks, embeddings, and word index
    - Allows spell-check scanner to reprocess pages
    """
    books_repo = BooksRepository(session)
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    # Reset page milestones
    await session.execute(
        update(Page)
        .where(Page.book_id == book_id)
        .values(
            spell_check_milestone=PAGE_MILESTONE_IDLE,
            retry_count=0,
            last_updated=datetime.now(timezone.utc),
            updated_by=current_user.email,
        )
    )

    # Update book-level milestone
    from app.services.book_structure_service import structure_dirty_values

    await books_repo.update_one(
        book_id,
        **structure_dirty_values(
            spell_check_milestone=PAGE_MILESTONE_IDLE,
            pipeline_step=PIPELINE_STEP_SPELL_CHECK,
            last_updated=datetime.now(timezone.utc),
            updated_by=current_user.email,
        ),
    )
    await session.commit()

    return {
        "status": "spell_check_reprocess_started",
        "message": "Spell check milestone reset. Scanner will reprocess.",
    }


class ReprocessGraphRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    scope: str

    @field_validator("scope")
    @classmethod
    def validate_scope(cls, v: str) -> str:
        if v not in ("fiction", "nonfiction"):
            raise ValueError("scope must be 'fiction' or 'nonfiction'")
        return v


@router.post("/{book_id}/reprocess/graph")
async def reprocess_graph(
    book_id: str,
    request: ReprocessGraphRequest,
    current_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    """Manually trigger/reprocess Knowledge Graph extraction for a book.

    This queues the `knowledge_graph_job` to extract entities and relations in Neo4j.
    `scope` ("fiction" | "nonfiction") is required — the admin already knows which,
    since they're the one choosing to extract this specific book (design v2 §3).
    """
    books_repo = BooksRepository(session)
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    configs_repo = SystemConfigsRepository(session)
    kg_enabled = await configs_repo.get_value("kg_enabled", "false")
    if kg_enabled != "true":
        raise HTTPException(
            status_code=400, detail="Knowledge Graph generation is currently disabled."
        )

    # Set milestone to in_progress atomically before enqueuing
    await books_repo.update_one(
        book_id,
        graph_milestone="in_progress",
        last_updated=datetime.now(timezone.utc),
        updated_by=current_user.email,
    )
    await session.commit()

    try:
        import arq

        redis_pool = await arq.create_pool(
            arq.connections.RedisSettings.from_dsn(settings.redis_url)
        )
        try:
            await redis_pool.enqueue_job(
                "knowledge_graph_job",
                book_id=book_id,
                scope=request.scope,
                _job_id=f"knowledge_graph:{book_id}",
            )
        finally:
            await redis_pool.aclose()
        log_json(
            logger,
            logging.INFO,
            "manually enqueued knowledge_graph_job",
            book_id=book_id,
            user=current_user.email,
        )
    except Exception as exc:
        log_json(
            logger,
            logging.ERROR,
            "failed to enqueue knowledge_graph_job",
            book_id=book_id,
            error=str(exc),
        )
        # Rollback graph milestone to idle if enqueueing failed
        await books_repo.update_one(
            book_id,
            graph_milestone="idle",
            last_updated=datetime.now(timezone.utc),
            updated_by=current_user.email,
        )
        await session.commit()
        raise HTTPException(status_code=500, detail=t("errors.graph_enqueue_failed"))

    return {
        "status": "graph_reprocess_started",
        "message": "Knowledge Graph extraction queued.",
    }


@router.post("/{book_id}/reprocess/summary")
async def reprocess_summary(
    book_id: str,
    current_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    """Manually trigger/reprocess AI summary generation for a book.

    Deletes any existing summary row so the summary_job generates a fresh one.
    """
    from app.db.repositories.book_summaries_repository import BookSummariesRepository

    books_repo = BooksRepository(session)
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    # Delete existing summary and reset summary_retry_count so a fresh one is generated
    summaries_repo = BookSummariesRepository(session)
    existing = await summaries_repo.get_by_book_id(book_id)
    if existing:
        await summaries_repo.delete_one(book_id)
    await books_repo.update_one(book_id, summary_retry_count=0)
    await session.commit()

    # Invalidate summary search cache
    await cache_service.delete_pattern("rag:summary_search:*")

    try:
        import arq

        redis_pool = await arq.create_pool(
            arq.connections.RedisSettings.from_dsn(settings.redis_url)
        )
        try:
            await redis_pool.enqueue_job(
                "summary_job",
                book_id=book_id,
                force=True,
                _job_id=f"summary:{book_id}",
            )
        finally:
            await redis_pool.aclose()
        log_json(
            logger,
            logging.INFO,
            "manually enqueued summary_job",
            book_id=book_id,
            user=current_user.email,
        )
    except Exception as exc:
        log_json(
            logger,
            logging.ERROR,
            "failed to enqueue summary_job",
            book_id=book_id,
            error=str(exc),
        )
        raise HTTPException(status_code=500, detail=t("errors.summary_enqueue_failed"))

    return {
        "status": "summary_reprocess_started",
        "message": "Summary generation queued.",
    }


@router.post("/{book_id}/auto-correct")
async def trigger_book_auto_correct(
    book_id: str,
    current_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    """Manually trigger high-precision OCR auto-correction for a single book (Admin only)."""
    books_repo = BooksRepository(session)
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    now = datetime.now(timezone.utc)
    await books_repo.update_one(
        book_id,
        auto_correct_milestone="in_progress",
        last_updated=now,
        updated_by=current_user.email,
    )
    await session.commit()
    await cache_service.delete(f"book:{book_id}")
    await cache_service.bump_namespace_version("books:list")

    try:
        import arq

        redis_pool = await arq.create_pool(
            arq.connections.RedisSettings.from_dsn(settings.redis_url)
        )
        try:
            await redis_pool.enqueue_job(
                "book_auto_correct_job",
                book_id=book_id,
                updated_by=current_user.email,
                _job_id=f"book_auto_correct:{book_id}",
            )
        finally:
            await redis_pool.aclose()
        log_json(
            logger,
            logging.INFO,
            "manually enqueued book_auto_correct_job",
            book_id=book_id,
            user=current_user.email,
        )
    except Exception as exc:
        log_json(
            logger,
            logging.ERROR,
            "failed to enqueue book_auto_correct_job",
            book_id=book_id,
            error=str(exc),
        )
        await books_repo.update_one(
            book_id,
            auto_correct_milestone="idle",
            last_updated=datetime.now(timezone.utc),
            updated_by=current_user.email,
        )
        await session.commit()
        await cache_service.delete(f"book:{book_id}")
        await cache_service.bump_namespace_version("books:list")
        raise HTTPException(
            status_code=500, detail=t("errors.auto_correct_enqueue_failed")
        )

    return {
        "status": "auto_correct_started",
        "bookId": book_id,
        "message": "Book OCR auto-correction queued.",
    }


@router.post("/{book_id}/retry-failed")
async def retry_failed_pages(
    book_id: str,
    current_user: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
):
    """Smart Retry: Reset failed milestones to 'idle' at their current step."""
    books_repo = BooksRepository(session)
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    # Reset any milestone that is in 'failed' state back to 'idle'
    # Also reset pages that were skipped during OCR after exhausting retries (succeeded with empty text and an error).
    failed_ocr_condition = or_(
        Page.ocr_milestone.in_(FAILED_PAGE_MILESTONES),
        and_(
            Page.ocr_milestone == PAGE_MILESTONE_SUCCEEDED,
            func.coalesce(Page.text, "") == "",
            Page.error.isnot(None),
        ),
    )

    result = await session.execute(
        update(Page)
        .where(
            Page.book_id == book_id,
            or_(
                failed_ocr_condition,
                Page.chunking_milestone.in_(FAILED_PAGE_MILESTONES),
                Page.embedding_milestone.in_(FAILED_PAGE_MILESTONES),
                Page.spell_check_milestone.in_(FAILED_PAGE_MILESTONES),
            ),
        )
        .values(
            ocr_milestone=case(
                (
                    failed_ocr_condition,
                    text(f"'{PAGE_MILESTONE_IDLE}'"),
                ),
                else_=Page.ocr_milestone,
            ),
            chunking_milestone=case(
                (
                    Page.chunking_milestone.in_(FAILED_PAGE_MILESTONES),
                    text(f"'{PAGE_MILESTONE_IDLE}'"),
                ),
                else_=Page.chunking_milestone,
            ),
            embedding_milestone=case(
                (
                    Page.embedding_milestone.in_(FAILED_PAGE_MILESTONES),
                    text(f"'{PAGE_MILESTONE_IDLE}'"),
                ),
                else_=Page.embedding_milestone,
            ),
            spell_check_milestone=case(
                (
                    Page.spell_check_milestone.in_(FAILED_PAGE_MILESTONES),
                    text(f"'{PAGE_MILESTONE_IDLE}'"),
                ),
                else_=Page.spell_check_milestone,
            ),
            error=None,
            retry_count=0,  # Reset retries for manual intervention
            last_updated=datetime.now(timezone.utc),
            updated_by=current_user.email,
        )
        .returning(Page.id)
    )
    reset_count = len(result.fetchall())

    if reset_count > 0:
        from app.services.book_milestone_service import BookMilestoneService

        await BookMilestoneService.update_book_milestones(session, book_id)
        await books_repo.update_one(
            book_id,
            status="pending",
            last_updated=datetime.now(timezone.utc),
            updated_by=current_user.email,
        )
        await session.commit()
        return {"status": "retry_started", "count": reset_count}

    return {"status": "no_failed_pages", "count": 0}


@router.post("/{book_id}/pages/{page_num}/reset")
async def reset_page(
    book_id: str,
    page_num: int,
    current_user: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
):
    """Reset a single page so the OCR scanner re-processes it from scratch."""
    from app.services.book_milestone_service import BookMilestoneService

    books_repo = BooksRepository(session)
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    await session.execute(
        update(Page)
        .where(Page.book_id == book_id, Page.page_number == page_num)
        .values(
            status="pending",
            text=None,
            is_indexed=False,
            pipeline_step=PIPELINE_STEP_OCR,
            ocr_milestone=PAGE_MILESTONE_IDLE,
            chunking_milestone=PAGE_MILESTONE_IDLE,
            embedding_milestone=PAGE_MILESTONE_IDLE,
            spell_check_milestone=PAGE_MILESTONE_IDLE,
            retry_count=0,
            last_updated=datetime.now(timezone.utc),
            updated_by=current_user.email,
        )
    )

    # Recompute book-level milestones from page state so the OCR scanner
    # sees this book's ocr_milestone as non-complete and picks it up.
    from app.services.book_structure_service import structure_dirty_values

    await BookMilestoneService.update_book_milestones(session, book_id)
    await books_repo.update_one(
        book_id,
        **structure_dirty_values(
            status="pending",
            last_updated=datetime.now(timezone.utc),
            updated_by=current_user.email,
        ),
    )
    await session.commit()
    return {"status": "page_reset_started"}


@router.post("/{book_id}/pages/{page_num}/update")
async def update_page_text(
    book_id: str,
    page_num: int,
    payload: dict,
    current_user: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
):
    """Update page text with SQLAlchemy and synchronously re-chunk/re-embed (Edge Case #4a)"""
    books_repo = BooksRepository(session)
    pages_repo = PagesRepository(session)
    configs_repo = SystemConfigsRepository(session)

    # Fetch embedding model from system_configs (no fallback — must be configured in DB)
    gemini_embedding_model = await configs_repo.get_value("embed_gemini_model")
    if not gemini_embedding_model:
        raise HTTPException(
            status_code=500, detail="system_config 'embed_gemini_model' is not set"
        )

    new_text = normalize_markdown(payload.get("text", ""))
    new_text = normalize_uyghur_chars(new_text)

    # 1. Update page text and status
    page = await pages_repo.find_one(book_id, page_num)
    if not page:
        raise HTTPException(status_code=404, detail=t("errors.page_not_found"))

    # Check if text actually changed
    text_changed = page.text != new_text
    now_ts = datetime.now(timezone.utc)

    page.last_updated = now_ts
    page.updated_by = current_user.email

    if not text_changed:
        await books_repo.update_one(
            book_id,
            last_updated=now_ts,
            updated_by=current_user.email,
        )
        await session.commit()
        await cache_service.delete(f"book:{book_id}")
        await cache_service.delete_pattern(f"book:{book_id}:*")
        return {
            "status": "page_updated",
            "requires_rag": False,
            "synchronous": True,
        }

    page.text = new_text
    page.status = "ocr_done"
    page.is_indexed = False

    # Text changed: invalidate stale spell check issues (offsets are now invalid)
    from app.db.models import PageSpellIssue

    await session.execute(
        delete(PageSpellIssue).where(PageSpellIssue.page_id == page.id)
    )
    page.spell_check_milestone = PAGE_MILESTONE_IDLE

    await session.flush()

    # 2. Synchronous Re-chunking (Instant Feedback) — transitively widen and delete
    #    any overlapping cross-page chunks until the affected page span stabilizes.
    text_content = new_text.strip()
    span_start_page = page_num
    span_end_page = page_num
    while True:
        del_res = await session.execute(
            delete(Chunk)
            .where(
                Chunk.book_id == book_id,
                Chunk.page_number <= span_end_page,
                func.coalesce(Chunk.end_page_number, Chunk.page_number)
                >= span_start_page,
            )
            .returning(
                Chunk.page_number,
                func.coalesce(Chunk.end_page_number, Chunk.page_number),
            )
        )
        deleted_spans = del_res.fetchall()
        if not deleted_spans:
            break
        new_start = min([span_start_page, *(int(r[0]) for r in deleted_spans)])
        new_end = max([span_end_page, *(int(r[1]) for r in deleted_spans)])
        if new_start == span_start_page and new_end == span_end_page:
            break
        span_start_page = new_start
        span_end_page = new_end

    from app.db.repositories.book_sections_repository import BookSectionsRepository
    from app.services.book_structure_service import structure_dirty_values

    # Resolve leaf sections and embedding context covering the affected page span
    leaf_sections = await BookSectionsRepository(session).list_leaf_sections(book_id)
    book_title, section_titles = await load_book_embedding_context(session, book_id)

    covering_section_id: Optional[int] = None
    matching_sections = [
        sec
        for sec in leaf_sections
        if sec.start_page is not None
        and sec.end_page is not None
        and sec.start_page <= page_num <= sec.end_page
    ]
    if matching_sections:
        matching_sections.sort(
            key=lambda sec: (
                -int(getattr(sec, "level", 1) or 1),
                int(getattr(sec, "section_index", 0) or 0),
            )
        )
        covering_section_id = getattr(matching_sections[0], "id", None)

    chunk_records: list[Chunk] = []
    if span_start_page < page_num or span_end_page > page_num:
        span_pages_res = await session.execute(
            select(Page)
            .where(
                Page.book_id == book_id,
                Page.page_number >= span_start_page,
                Page.page_number <= span_end_page,
            )
            .order_by(Page.page_number.asc())
        )
        span_pages = list(span_pages_res.scalars().all()) or [page]
        rebuilt_section_chunks = chunking_service.chunk_book_sections(
            span_pages,
            leaf_sections or None,
            book_title=book_title,
            section_titles=section_titles,
        )
        for sc in rebuilt_section_chunks:
            resolved_sec_id = (
                sc.section_id if sc.section_id is not None else covering_section_id
            )
            resolved_hash = (
                sc.text_hash
                if sc.section_id is not None or resolved_sec_id is None
                else compute_chunk_text_hash(
                    sc.text,
                    book_title=book_title,
                    section_title=section_titles.get(resolved_sec_id),
                )
            )
            chunk = Chunk(
                book_id=book_id,
                page_number=sc.page_number,
                end_page_number=sc.end_page_number,
                section_id=resolved_sec_id,
                chunk_index=sc.chunk_index,
                text=sc.text,
                text_hash=resolved_hash,
                embedding=None,
                created_at=now_ts,
            )
            session.add(chunk)
            chunk_records.append(chunk)
    elif text_content:
        # Split single page into chunks after running canonical Uyghur text cleaning
        cleaned_single = clean_uyghur_text(text_content) or text_content
        chunks_text = [
            c for c in chunking_service.split_text(cleaned_single) if c.strip()
        ]
        if not chunks_text and cleaned_single.strip():
            chunks_text = [cleaned_single.strip()]

        covering_sec_title = (
            section_titles.get(covering_section_id)
            if covering_section_id is not None
            else None
        )
        for idx, txt in enumerate(chunks_text):
            chunk = Chunk(
                book_id=book_id,
                page_number=page_num,
                end_page_number=page_num,
                section_id=covering_section_id,
                chunk_index=idx,
                text=txt,
                text_hash=compute_chunk_text_hash(
                    txt,
                    book_title=book_title,
                    section_title=covering_sec_title,
                ),
                embedding=None,
                created_at=now_ts,
            )
            session.add(chunk)
            chunk_records.append(chunk)

    if chunk_records:
        page.status = "chunked"
        page.pipeline_step = PIPELINE_STEP_CHUNKING
        page.chunking_milestone = (
            PAGE_MILESTONE_SUCCEEDED  # Use decoupled milestone name
        )
        page.embedding_milestone = (
            PAGE_MILESTONE_IDLE  # Reset to trigger re-embedding via worker if needed
        )

        update_fields = structure_dirty_values(
            last_updated=now_ts,
            updated_by=current_user.email,
        )
        await books_repo.update_one(book_id, **update_fields)
        await session.commit()

        # 3. Synchronous Embedding (Instant Feedback) - RELEASED TRANSACTION
        try:
            embedder = GeminiEmbeddings(gemini_embedding_model)
            embed_inputs = [
                format_chunk_embedding_text(
                    c.text,
                    book_title=book_title,
                    section_title=section_titles.get(c.section_id),
                )
                for c in chunk_records
            ]
            vectors = await embedder.aembed_documents(embed_inputs)

            # Start a new transaction for vectors
            for chunk, vector in zip(chunk_records, vectors):
                # We need to re-query or use a fresh statement because old session.commit() might have detached objects
                await session.execute(
                    update(Chunk).where(Chunk.id == chunk.id).values(embedding=vector)
                )

            await session.execute(
                update(Page)
                .where(Page.id == page.id)
                .values(
                    status="indexed",
                    is_indexed=True,
                    pipeline_step=PIPELINE_STEP_EMBEDDING,
                    embedding_milestone=PAGE_MILESTONE_SUCCEEDED,
                )
            )
            await session.commit()
            final_status = "indexed"
        except Exception as e:
            logger.error(
                f"Failed to embed page {page_num} for book {book_id} during update: {e}"
            )
            await session.rollback()
            # Page remains 'chunked'; batch cron will embed it on next cycle
            await session.execute(
                update(BookDB)
                .where(BookDB.id == book_id)
                .values(
                    last_error=f"Page {page_num} embedding failed during manual update: {e}",
                    last_updated=datetime.now(timezone.utc),
                )
            )
            await session.commit()
            final_status = "chunked"
    else:
        # If text is empty, just mark as indexed
        page.status = "indexed"
        page.is_indexed = True
        page.pipeline_step = PIPELINE_STEP_EMBEDDING
        page.embedding_milestone = PAGE_MILESTONE_SUCCEEDED
        update_fields = structure_dirty_values(
            last_updated=now_ts,
            updated_by=current_user.email,
        )
        await books_repo.update_one(book_id, **update_fields)
        await session.commit()
        final_status = "indexed"

    # Invalidate book and RAG cache
    await cache_service.delete(f"book:{book_id}")
    await cache_service.delete_pattern(f"book:{book_id}:*")
    await cache_service.delete_pattern(f"rag:search:{book_id}:*")

    # Update book milestones to reflect manual change
    from app.services.book_milestone_service import BookMilestoneService

    await BookMilestoneService.update_book_milestones(session, book_id)
    await session.commit()

    await _enqueue_structure_job_best_effort(book_id)

    return {
        "status": "page_updated",
        "requires_rag": True,
        "synchronous": final_status == "indexed",
    }


@router.post("/{book_id}/pages/{page_num}/toc")
async def set_page_toc(
    book_id: str,
    page_num: int,
    body: PageTocUpdate,
    current_user: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
):
    """Manually mark or unmark a page as a Table of Contents page"""
    pages_repo = PagesRepository(session)
    chunks_repo = ChunksRepository(session)

    updated = await pages_repo.set_is_toc(
        book_id, page_num, body.is_toc, current_user.email
    )
    if not updated:
        raise HTTPException(status_code=404, detail=t("errors.page_not_found"))

    if body.is_toc:
        await chunks_repo.delete_by_page(book_id, page_num)

    from app.services.book_structure_service import mark_structure_dirty

    new_offset = await pages_repo.sync_content_page_offset(book_id)
    await mark_structure_dirty(
        session,
        book_id,
        last_updated=datetime.now(timezone.utc),
        updated_by=current_user.email,
    )

    await session.commit()
    try:
        await cache_service.delete(f"book:{book_id}")
        await cache_service.delete_pattern(f"book:{book_id}:*")
    except Exception:
        pass
    await _enqueue_structure_job_best_effort(book_id)
    return {"status": "ok", "isToc": body.is_toc, "contentPageOffset": new_offset}


@router.post(
    "/{book_id}/pages/{page_num}/set-start-page",
    response_model=SetStartPageResponse,
)
async def set_start_page(
    book_id: str,
    page_num: int,
    body: Optional[SetStartPageRequest] = Body(default=None),
    current_user: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
) -> SetStartPageResponse:
    """Mark physical `page_num` as content Page 1, backfill `content_page_number`, and re-queue structure analysis."""
    books_repo = BooksRepository(session)
    pages_repo = PagesRepository(session)

    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    total_pages = int(book.total_pages or 0)
    if page_num < 1 or (total_pages > 0 and page_num > total_pages):
        raise HTTPException(status_code=400, detail=t("errors.page_not_found"))

    raw_start_cp = getattr(body, "start_content_page", None)
    start_content_page = (
        max(1, int(raw_start_cp))
        if isinstance(raw_start_cp, int) and not isinstance(raw_start_cp, bool)
        else 1
    )
    if start_content_page == 1:
        content_page_map = await pages_repo.set_manual_content_pages(book_id, page_num)
    else:
        content_page_map = await pages_repo.set_manual_content_pages(
            book_id, page_num, start_content_page=start_content_page
        )
    new_offset = max(0, page_num - start_content_page)
    now = datetime.now(timezone.utc)

    from app.services.book_structure_service import structure_dirty_values

    await books_repo.update_one(
        book_id,
        **structure_dirty_values(
            content_page_offset=new_offset,
            last_updated=now,
            updated_by=current_user.email,
        ),
    )
    await session.commit()

    await cache_service.delete(f"book:{book_id}")
    await cache_service.delete_pattern(f"book:{book_id}:*")
    await _enqueue_structure_job_best_effort(book_id)

    return SetStartPageResponse(
        status="ok",
        content_page_offset=new_offset,
        content_page_map=content_page_map,
    )


@router.post("/admin/bulk-reset-incomplete-ocr")
async def bulk_reset_incomplete_ocr(
    include_error: bool = Query(
        False, description="Also reset books with status='error'"
    ),
    current_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    """Bulk reset OCR milestones for all books that haven't completed OCR.

    Finds all books where ocr_milestone != 'succeeded' and resets them so the
    OCR scanner picks them up again. Use this to recover from stuck/stale state
    on production when the worker was down or jobs crashed.

    Set include_error=true to also reset books already marked status='error'.
    """
    status_filter = [
        BookDB.ocr_milestone.notin_([BOOK_MILESTONE_COMPLETE, PAGE_MILESTONE_SUCCEEDED])
    ]
    if not include_error:
        status_filter.append(BookDB.status.notin_(["ready", "error"]))

    book_ids_result = await session.execute(select(BookDB.id).where(*status_filter))
    book_ids = [row[0] for row in book_ids_result.fetchall()]

    if not book_ids:
        return {"status": "no_books_found", "books_reset": 0, "pages_reset": 0}

    now = datetime.now(timezone.utc)

    pages_result = await session.execute(
        update(Page)
        .where(Page.book_id.in_(book_ids))
        .values(
            ocr_milestone=PAGE_MILESTONE_IDLE,
            chunking_milestone=PAGE_MILESTONE_IDLE,
            embedding_milestone=PAGE_MILESTONE_IDLE,
            spell_check_milestone=PAGE_MILESTONE_IDLE,
            retry_count=0,
            is_indexed=False,
            last_updated=now,
            updated_by=current_user.email,
        )
        .returning(Page.id)
    )
    pages_reset = len(pages_result.fetchall())

    from app.services.book_structure_service import mark_structure_dirty

    await mark_structure_dirty(
        session,
        book_ids,
        ocr_milestone=PAGE_MILESTONE_IDLE,
        chunking_milestone=PAGE_MILESTONE_IDLE,
        embedding_milestone=PAGE_MILESTONE_IDLE,
        spell_check_milestone=PAGE_MILESTONE_IDLE,
        status="pending",
        pipeline_step=PIPELINE_STEP_OCR,
        last_updated=now,
        updated_by=current_user.email,
    )
    await session.commit()

    await cache_service.delete_pattern("book:*")
    await cache_service.delete_pattern("rag:search:*")
    await cache_service.delete_pattern("rag:summary_search:*")

    return {
        "status": "bulk_reset_started",
        "books_reset": len(book_ids),
        "pages_reset": pages_reset,
        "message": f"OCR milestones reset for {len(book_ids)} books ({pages_reset} pages). Scanner will reprocess.",
    }


@router.post("/")
async def create_book(
    book: Book,
    current_user: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
):
    """Create or upsert book with SQLAlchemy"""
    books_repo = BooksRepository(session)
    pages_repo = PagesRepository(session)

    book_dict = book.model_dump()
    book_id = book_dict.get("id")

    # Remove fields we don't want to store
    book_dict.pop("upload_date", None)
    book_dict.pop("content", None)
    book_dict.pop("pipeline_stats", None)
    book_dict.pop("page_stats", None)
    book_dict.pop("completed_count", None)
    book_dict.pop("has_summary", None)
    book_dict.pop("has_graph", None)
    pages_input = book_dict.pop("pages", []) or []

    # Ensure only valid column names for the Book model are passed
    if hasattr(BookDB, "__table__") and hasattr(BookDB.__table__, "columns"):
        valid_columns = set(BookDB.__table__.columns.keys())
        book_dict = {k: v for k, v in book_dict.items() if k in valid_columns}

    # Sync pages if they exist
    if pages_input:
        for r in pages_input:
            page_text = normalize_markdown(r.get("text") or "")
            page_text = normalize_uyghur_chars(page_text)
            page_data = {
                "book_id": book_id,
                "page_number": r.get("page_number"),
                "text": page_text,
                "status": r.get("status", "ocr_done"),
                "updated_by": current_user.email,
            }
            # Use repository upsert method
            await pages_repo.upsert(page_data)

    # Check if book exists
    existing_book = await books_repo.get(book_id)

    if existing_book:
        # Update existing book
        book_dict["updated_by"] = current_user.email
        book_dict["last_updated"] = datetime.now(timezone.utc)
        await books_repo.update_one(book_id, **book_dict)
    else:
        # Create new book
        book_dict["created_by"] = current_user.email
        book_dict["updated_by"] = current_user.email
        book_dict["upload_date"] = datetime.now(timezone.utc)
        book_dict["last_updated"] = datetime.now(timezone.utc)
        await books_repo.create(**book_dict)

    # Set pages with text to structure/idle so the structure/chunking scanner picks them up
    if pages_input:
        await session.execute(
            update(Page)
            .where(and_(Page.book_id == book_id, Page.text.isnot(None)))
            .values(
                pipeline_step="structure",
                milestone="idle",
                last_updated=datetime.now(timezone.utc),
                updated_by=current_user.email,
            )
        )
        from app.services.book_structure_service import structure_dirty_values

        await books_repo.update_one(
            book_id,
            **structure_dirty_values(),
        )

    await session.commit()

    # Invalidate cache
    await cache_service.delete(f"book:{book_id}")
    await cache_service.bump_namespace_version("books:list")
    await cache_service.bump_namespace_version("category")

    return {"status": "success"}


@router.put("/{book_id}")
async def update_book_details(
    book_id: str,
    book_update: dict,
    current_user: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
):
    """Update book details with SQLAlchemy"""
    books_repo = BooksRepository(session)
    PagesRepository(session)

    # Verify book exists
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    # Convert all camelCase keys to snake_case
    book_update = convert_dict_keys_to_snake(book_update)

    # Remove fields we don't want to update
    book_update.pop("upload_date", None)
    book_update.pop("content", None)

    pages_updated_in_put = False
    if "pages" in book_update:
        for result in book_update.get("pages") or []:
            if "text" in result:
                result["text"] = normalize_markdown(result.get("text") or "")

            # Sync to pages collection
            if "pageNumber" in result or "page_number" in result:
                page_number = result.get("pageNumber") or result.get("page_number")
                new_text = result.get("text")
                if new_text is not None:
                    pages_updated_in_put = True

                # Only update v2 state if text actually changed (kick off re-chunking)
                content_page_number = result.get("contentPageNumber") or result.get(
                    "content_page_number"
                )
                await session.execute(
                    text("""
                        UPDATE pages
                        SET text = COALESCE(:text, text),
                            content_page_number = COALESCE(:content_page_number, content_page_number),
                            status = COALESCE(:status, status),
                            is_indexed = CASE
                                WHEN :text IS NOT NULL AND text IS DISTINCT FROM :text
                                THEN FALSE
                                ELSE is_indexed
                            END,
                            pipeline_step = CASE
                                WHEN :text IS NOT NULL AND text IS DISTINCT FROM :text
                                THEN 'structure'
                                ELSE pipeline_step
                            END,
                            milestone = CASE
                                WHEN :text IS NOT NULL AND text IS DISTINCT FROM :text
                                THEN 'idle'
                                ELSE milestone
                            END,
                            spell_check_milestone = CASE
                                WHEN :text IS NOT NULL AND text IS DISTINCT FROM :text
                                THEN 'idle'
                                ELSE spell_check_milestone
                            END,
                            last_updated = :last_updated,
                            updated_by = :updated_by
                        WHERE book_id = :book_id AND page_number = :page_number
                    """),
                    {
                        "book_id": book_id,
                        "page_number": page_number,
                        "content_page_number": content_page_number,
                        "text": normalize_uyghur_chars(new_text)
                        if new_text is not None
                        else None,
                        "status": result.get("status"),
                        "last_updated": datetime.now(timezone.utc),
                        "updated_by": current_user.email,
                    },
                )
    if pages_updated_in_put:
        from app.services.book_structure_service import structure_dirty_values

        book_update.update(structure_dirty_values())
    elif (
        "title" in book_update
        and isinstance(book_update.get("title"), str)
        and isinstance(getattr(book, "title", None), str)
        and book_update["title"].strip() != book.title.strip()
        and getattr(book, "ocr_milestone", None)
        in (BOOK_MILESTONE_COMPLETE, PAGE_MILESTONE_SUCCEEDED)
    ):
        from app.services.book_structure_service import (
            preserve_active_chunking_claim,
            structure_dirty_values,
        )

        book_update.update(
            structure_dirty_values(
                chunking_milestone=BOOK_MILESTONE_IDLE,
                chunking_retry_count=0,
                chunking_claimed_at=preserve_active_chunking_claim(),
                embedding_milestone=BOOK_MILESTONE_IDLE,
                embedding_retry_count=0,
                embedding_claimed_at=None,
            )
        )

    # Remove pages from book_update (already processed above)
    book_update.pop("pages", None)

    # Remove id field to avoid conflict with book_id parameter
    book_update.pop("id", None)

    # Remove computed/read-only fields (already in snake_case after conversion)
    read_only_fields = [
        "upload_date",
        "created_by",
        "completed_count",
        "last_error",
        "pipeline_stats",
        "page_stats",
        "has_summary",
        "has_graph",
    ]
    for field in read_only_fields:
        book_update.pop(field, None)

    # An editor marking an errored book public is an explicit signal that the
    # book is actually usable — clear the terminal error state so it behaves
    # like a normal ready book (visible to guests, included in RAG scope)
    # instead of silently staying hidden despite the visibility change.
    if book_update.get("visibility") == "public" and book.status == "error":
        book_update["status"] = "ready"
        book_update["pipeline_step"] = "ready"
        log_json(
            logger,
            logging.INFO,
            "Book status overridden to ready on public visibility change",
            book_id=book_id,
            updated_by=current_user.email,
        )

    # Set system fields
    book_update["last_updated"] = datetime.now(timezone.utc)
    book_update["updated_by"] = current_user.email

    # Normalize cover_url to relative path if it contains covers/
    if "cover_url" in book_update and book_update["cover_url"]:
        import re

        match = re.search(r"covers/([^/?#]+)", book_update["cover_url"])
        if match:
            book_update["cover_url"] = f"covers/{match.group(1)}"

    # Normalize categories: invisible characters, quotes, known spelling
    # variants (app.utils.categories, mirrored by migration 099), duplicates.
    if "categories" in book_update and isinstance(book_update["categories"], list):
        book_update["categories"] = normalize_categories(book_update["categories"])

    # Clear stale English metadata when Uyghur title/author changes without an explicit override
    if "title" in book_update and "title_en" not in book_update:
        new_title = (
            (book_update.get("title") or "").strip()
            if isinstance(book_update.get("title"), str)
            else ""
        )
        old_title = (getattr(book, "title", None) or "").strip()
        if new_title != old_title:
            book_update["title_en"] = None
    if "author" in book_update and "author_en" not in book_update:
        new_author = (
            (book_update.get("author") or "").strip()
            if isinstance(book_update.get("author"), str)
            else ""
        )
        old_author = (getattr(book, "author", None) or "").strip()
        if new_author != old_author:
            book_update["author_en"] = None

    # Ensure only valid column names for the Book model are passed to update
    if hasattr(BookDB, "__table__") and hasattr(BookDB.__table__, "columns"):
        valid_columns = set(BookDB.__table__.columns.keys()) - {"id"}
        book_update = {k: v for k, v in book_update.items() if k in valid_columns}

    await books_repo.update_one(book_id, **book_update)
    await session.commit()

    # Invalidate cache
    await cache_service.delete(f"book:{book_id}")
    await cache_service.bump_namespace_version("books:list")
    if "categories" in book_update:
        await cache_service.bump_namespace_version("category")

    return {"status": "updated", "modified": True}


@router.get("/{book_id}/summary")
async def get_book_summary(
    book_id: str,
    current_user: Optional[User] = Depends(get_current_user_optional),
    session: AsyncSession = Depends(get_session),
):
    """Return the AI-generated semantic summary for a book.

    Allows guest access for public books.
    """
    from app.db.repositories.book_summaries_repository import BookSummariesRepository
    from app.db.repositories.books_repository import BooksRepository

    # Check if book exists and is accessible to current user
    books_repo = BooksRepository(session)
    book_obj = await books_repo.get(book_id)
    if not book_obj:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    # Check access permission for non-staff users
    if not _can_staff_access_book(current_user):
        # Guest and reader access: only allow if book is public and ready
        book_status = getattr(book_obj, "status", None)
        book_visibility = getattr(book_obj, "visibility", "public")
        if book_status != "ready" or book_visibility not in ("public", None):
            if not current_user:
                raise HTTPException(
                    status_code=401, detail=t("errors.authentication_required")
                )
            raise HTTPException(status_code=403, detail=t("errors.unauthorized_access"))

    summaries_repo = BookSummariesRepository(session)
    summary = await summaries_repo.get_by_book_id(book_id)
    if not summary:
        raise HTTPException(status_code=404, detail=t("errors.book_summary_not_found"))
    from app.services.library_showcase_service import clean_book_summary

    return {
        "summary": clean_book_summary(summary.summary),
        "summary_en": (getattr(summary, "summary_en", None) or "").strip() or None,
        "generated_at": summary.generated_at,
    }


@router.get("/{book_id}/qa/{eval_id}", response_model=BookStoredAnswerResponse)
async def get_book_stored_answer(
    book_id: str,
    eval_id: int,
    current_user: Optional[User] = Depends(get_current_user_optional),
    session: AsyncSession = Depends(get_session),
):
    """Return a stored RAG Q&A pair for a book's discovery question.

    Allows guest access for public, ready books.
    """
    from app.db.models import RAGEvaluation
    from app.utils.citation_fixer import fix_malformed_citations

    books_repo = BooksRepository(session)
    book_obj = await books_repo.get(book_id)
    if not book_obj:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    if not _can_staff_access_book(current_user):
        book_status = getattr(book_obj, "status", None)
        book_visibility = getattr(book_obj, "visibility", "public")
        if book_status != "ready" or book_visibility not in ("public", None):
            if not current_user:
                raise HTTPException(
                    status_code=401, detail=t("errors.authentication_required")
                )
            raise HTTPException(status_code=403, detail=t("errors.unauthorized_access"))

    stmt = select(RAGEvaluation).where(
        and_(
            RAGEvaluation.id == eval_id,
            RAGEvaluation.book_id == book_id,
        )
    )
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None or not row.answer or not row.answer.strip():
        raise HTTPException(status_code=404, detail="Stored answer not found")

    return BookStoredAnswerResponse(
        eval_id=row.id,
        question=row.question,
        answer=fix_malformed_citations(row.answer),
        cost=ChatCostInfo(
            input_tokens=int(row.input_tokens or 0),
            output_tokens=int(row.output_tokens or 0),
            cost_usd=(float(row.cost_usd) if row.cost_usd is not None else 0.0),
        ),
    )


@router.delete("/{book_id}")
async def delete_book(
    book_id: str,
    current_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    """Delete book with SQLAlchemy"""
    books_repo = BooksRepository(session)
    pages_repo = PagesRepository(session)

    # Get book record to access original filename
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    # Delete local PDF file (if exists)
    file_path = settings.uploads_dir / f"{book_id}.pdf"
    if file_path.exists():
        os.remove(file_path)

    # Delete from GCS storage
    try:
        # Delete standardized PDF file
        await storage.delete_file(f"uploads/{book_id}.pdf")
        logger.info(f"Deleted standardized file from GCS: uploads/{book_id}.pdf")

        # Delete original file if it had a non-standard name
        if book.file_name and book.file_name != f"{book_id}.pdf":
            await storage.delete_file(f"uploads/{book.file_name}")
            logger.info(f"Deleted original file from GCS: uploads/{book.file_name}")

        # Delete cover file
        await storage.delete_file(f"covers/{book_id}.jpg")
        logger.info(f"Deleted cover from GCS: covers/{book_id}.jpg")

    except Exception as e:
        # Log but don't fail the deletion if GCS cleanup fails
        logger.warning(f"Failed to delete some GCS files for book {book_id}: {str(e)}")

    # Delete associated pages first
    await pages_repo.delete_by_book(book_id)

    # Delete book from database
    deleted = await books_repo.delete_one(book_id)
    await session.commit()

    if deleted:
        # Invalidate cache
        await cache_service.delete(f"book:{book_id}")
        await cache_service.bump_namespace_version("books:list")
        await cache_service.bump_namespace_version("category")
        await cache_service.delete_pattern(f"rag:search:{book_id}:*")
        await cache_service.delete_pattern("rag:summary_search:*")
        return {"status": "deleted"}
    raise HTTPException(status_code=404, detail=t("errors.book_not_found"))


@router.post("/{book_id}/cover")
async def update_book_cover(
    book_id: str,
    file: UploadFile = File(...),
    current_user: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
):
    """Update book cover by book ID with SQLAlchemy and storage service"""
    books_repo = BooksRepository(session)
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    try:
        cover_url = await process_cover_upload(file, book_id)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Failed to process cover for book {book_id}: {exc}")
        raise HTTPException(
            status_code=500, detail=t("errors.image_process_failed", error=str(exc))
        )

    await books_repo.update_one(
        book_id,
        cover_url=cover_url,
        last_updated=datetime.now(timezone.utc),
        updated_by=current_user.email,
    )
    await session.commit()

    return {
        "status": "success",
        "bookId": book_id,
        "coverUrl": f"{storage.get_public_url(cover_url)}?v={int(datetime.now(timezone.utc).timestamp())}",
    }


@router.post("/{book_id}/download-ticket")
async def get_download_ticket(
    book_id: str,
    current_user: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
):
    """
    Generate a high-speed download ticket or signed URL for downloading the book.
    Returns a direct GCS signed URL if available, or a short-lived ticket URL.
    """
    books_repo = BooksRepository(session)
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    ext = f".{book.file_type}"
    remote_path = f"uploads/{book_id}{ext}"
    if not storage.exists(remote_path) and book.file_name:
        remote_path = f"uploads/{book.file_name}"

    if not storage.exists(remote_path):
        raise HTTPException(
            status_code=404, detail=t("errors.file_not_found_in_storage")
        )

    download_name = book.file_name or f"{book.title or book_id}{ext}"
    if not download_name.lower().endswith(ext):
        download_name += ext

    # 1. Try direct GCS signed URL (if production / GCS configured)
    signed_url = storage.generate_signed_url(
        remote_path=remote_path,
        expiration_seconds=900,
        download_filename=download_name,
    )
    if signed_url:
        return {"download_url": signed_url}

    # 2. Local storage or fallback: generate short-lived ticket
    token = create_download_token(current_user, book_id, expire_seconds=120)
    return {"download_url": f"/api/books/{book_id}/download?ticket={token}"}


@router.get("/{book_id}/download")
async def download_book(
    book_id: str,
    ticket: Optional[str] = Query(None),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    session: AsyncSession = Depends(get_session),
):
    """Download the original book file (PDF or DOCX) from storage."""
    from fastapi.responses import FileResponse, StreamingResponse, RedirectResponse

    # Authenticate via either short-lived download ticket or Bearer credentials
    if ticket:
        try:
            payload = decode_jwt(ticket, expected_type="download")
            if payload.get("book_id") != book_id:
                raise HTTPException(status_code=403, detail="Invalid download ticket")
            user_role = payload.get("role")
            allowed_roles = (
                UserRole.ADMIN.value
                if hasattr(UserRole.ADMIN, "value")
                else str(UserRole.ADMIN),
                UserRole.EDITOR.value
                if hasattr(UserRole.EDITOR, "value")
                else str(UserRole.EDITOR),
            )
            if user_role not in allowed_roles:
                raise HTTPException(status_code=403, detail="Insufficient permissions")
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(
                status_code=401, detail="Invalid or expired download ticket"
            )
    else:
        # Require editor via Bearer token
        if not credentials:
            raise HTTPException(status_code=401, detail="Not authenticated")
        user = await get_current_user_optional(credentials, session)
        if not user:
            raise HTTPException(status_code=401, detail="Invalid credentials")
        if user.role not in (UserRole.ADMIN, UserRole.EDITOR):
            raise HTTPException(status_code=403, detail="Insufficient permissions")

    books_repo = BooksRepository(session)
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail=t("errors.book_not_found"))

    # Determine remote path (standardized or original)
    ext = f".{book.file_type}"
    remote_path = f"uploads/{book_id}{ext}"

    # Check if standardized path exists, fallback to original file_name
    if not storage.exists(remote_path) and book.file_name:
        remote_path = f"uploads/{book.file_name}"

    if not storage.exists(remote_path):
        raise HTTPException(
            status_code=404, detail=t("errors.file_not_found_in_storage")
        )

    download_name = book.file_name or f"{book.title or book_id}{ext}"
    if not download_name.lower().endswith(ext):
        download_name += ext

    from urllib.parse import quote

    safe_fallback = "".join(c if ord(c) < 128 else "_" for c in download_name)
    encoded_filename = quote(download_name)
    content_disposition = (
        f"attachment; filename=\"{safe_fallback}\"; filename*=UTF-8''{encoded_filename}"
    )

    # 1. If GCS signed URL is available, redirect directly
    signed_url = storage.generate_signed_url(
        remote_path=remote_path,
        expiration_seconds=900,
        download_filename=download_name,
    )
    if signed_url:
        return RedirectResponse(signed_url, status_code=307)

    media_type = (
        "application/pdf"
        if book.file_type == "pdf"
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )

    # 2. If stored locally, use FileResponse for zero-copy kernel sendfile & Content-Length
    local_path = storage.get_local_path(remote_path)
    if local_path and local_path.is_file():
        return FileResponse(
            path=str(local_path),
            media_type=media_type,
            filename=safe_fallback,
            headers={"Content-Disposition": content_disposition},
        )

    # 3. Fallback streaming: read in 1 MB chunks (never line-by-line) and provide Content-Length if known
    try:
        stream = storage.get_stream(remote_path)
        file_size = storage.get_size(remote_path)

        def iter_file():
            chunk_size = 1024 * 1024  # 1 MB blocks
            try:
                while chunk := stream.read(chunk_size):
                    yield chunk
            finally:
                if hasattr(stream, "close"):
                    stream.close()

        headers = {"Content-Disposition": content_disposition}
        if file_size:
            headers["Content-Length"] = str(file_size)

        return StreamingResponse(
            iter_file(),
            media_type=media_type,
            headers=headers,
        )
    except Exception as exc:
        logger.error(f"Failed to download book {book_id}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))
