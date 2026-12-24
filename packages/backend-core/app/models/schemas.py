from __future__ import annotations

from datetime import datetime
from typing import List, Literal, Optional, Dict
from pydantic import BaseModel, ConfigDict, Field, field_validator


def to_camel(string: str) -> str:
    """
    Convert snake_case to camelCase.

    Used by Pydantic's alias_generator to automatically convert
    SQLAlchemy model fields (snake_case) to API response fields (camelCase).

    This eliminates the need for manual conversion in postgres_helpers.py.
    """
    components = string.split("_")
    return components[0] + "".join(x.title() for x in components[1:])


class ErrorEvent(BaseModel):
    ts: datetime
    kind: str
    message: str
    context: Optional[dict] = None


class ExtractionResult(BaseModel):
    """Page extraction result with automatic camelCase conversion"""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    page_number: int  # DB: page_number, API: pageNumber
    content_page_number: Optional[str] = (
        None  # DB: content_page_number, API: contentPageNumber
    )
    content_page_number_manual: bool = (
        False  # DB: content_page_number_manual, API: contentPageNumberManual
    )
    detected_page_number: Optional[int] = (
        None  # DB: detected_page_number, API: detectedPageNumber
    )
    display_page_number: Optional[str] = (
        None  # Property: display_page_number, API: displayPageNumber
    )
    text: Optional[str] = None
    status: str
    error: Optional[str] = None
    last_updated: Optional[datetime] = None  # DB: last_updated, API: lastUpdated
    pipeline_step: Optional[str] = None  # DB: pipeline_step, API: pipelineStep
    milestone: Optional[str] = None  # DB: milestone, API: milestone
    is_toc: bool = False  # API: isToc


class PageTocUpdate(BaseModel):
    """Request body for manually marking/unmarking a page as ToC"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    is_toc: bool  # API: isToc


class OcrPageInput(BaseModel):
    """One page's pre-OCR'd content, for POST /books/upload-ocrd."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    page_number: int  # API: pageNumber
    text: str
    is_toc: bool = False  # API: isToc
    detected_page_number: Optional[int] = None  # API: detectedPageNumber
    skipped: bool = False

    @field_validator("text", mode="after")
    @classmethod
    def strip_null_bytes(cls, v: str) -> str:
        return v.replace("\x00", "") if v else ""


class SetStartPageRequest(BaseModel):
    """Request body for marking a page as content Page 1."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    start_content_page: Optional[int] = 1


class SetStartPageResponse(BaseModel):
    """Response after marking a page as content Page 1."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    status: str = "ok"
    content_page_offset: int
    content_page_map: Dict[str, int] = Field(default_factory=dict)


class RefreshTokenRequest(BaseModel):
    """Optional JSON body for POST /api/auth/refresh used by CLI clients."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    refresh_token: Optional[str] = None


class ReplaceOcrPageItem(BaseModel):
    """One page entry in a bulk OCR replacement payload."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    page_number: int
    text: str = ""
    is_toc: Optional[bool] = None
    detected_page_number: Optional[int] = None
    skipped: bool = False

    @field_validator("text", mode="after")
    @classmethod
    def strip_null_bytes(cls, v: str) -> str:
        return v.replace("\x00", "") if v else ""


class ReplaceOcrRequest(BaseModel):
    """Request body for POST /api/books/{book_id}/replace-ocr."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    ocr_version: str = "surya-2.5-v2"
    pages: List[ReplaceOcrPageItem]
    force_overwrite_manual: bool = False
    expected_ocr_version: Optional[str] = None
    worker_id: Optional[str] = None
    force_lease_override: bool = False


ReplaceBookOcrRequest = ReplaceOcrRequest


class BookLeaseRequest(BaseModel):
    """Request body for POST /api/books/{book_id}/lease."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    worker_id: str
    purpose: str = "ocr"
    ttl_seconds: Optional[int] = None


class BookLeaseResponse(BaseModel):
    """Response body for POST /api/books/{book_id}/lease."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    status: str = "leased"
    book_id: str
    worker_id: str
    purpose: str
    expires_in: int


class ReplaceOcrResponse(BaseModel):
    """Response body for POST /api/books/{book_id}/replace-ocr."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    status: str = "ok"
    book_id: str
    ocr_version: str
    pages_updated: int
    pages_unchanged: int
    pages_skipped: int = 0
    backup_uri: Optional[str] = None


ReplaceBookOcrResponse = ReplaceOcrResponse


class BackfillCandidateOut(BaseModel):
    """Single candidate book entry for local Surya v2 backfill."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    id: str
    title: str
    author: str
    volume: Optional[int] = None
    total_pages: int
    status: str
    ocr_version: Optional[str] = None
    upload_date: Optional[str] = None


class BackfillCandidatesResponse(BaseModel):
    """Response for GET /api/books/backfill-candidates."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    pending_index_books: int
    candidates: List[BackfillCandidateOut]


class Book(BaseModel):
    """
    Book schema with automatic camelCase conversion from SQLAlchemy models.

    The alias_generator converts snake_case DB fields to camelCase API fields automatically.
    Example: content_hash (DB) → contentHash (API)
    """

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,  # Accept both snake_case and camelCase
        from_attributes=True,  # Enable .model_validate() from SQLAlchemy models
    )

    id: str
    content_hash: str  # DB: content_hash, API: contentHash (auto-converted)
    title: str
    title_en: Optional[str] = None
    author: str
    author_en: Optional[str] = None
    volume: Optional[int] = None
    content_page_offset: int = 0  # DB: content_page_offset, API: contentPageOffset
    total_pages: int  # DB: total_pages, API: totalPages (auto-converted)
    pages: List[ExtractionResult] = Field(default_factory=list)
    status: str
    upload_date: datetime  # DB: upload_date, API: uploadDate (auto-converted)
    last_updated: Optional[datetime] = None  # DB: last_updated, API: lastUpdated
    cover_url: Optional[str] = None  # DB: cover_url, API: coverUrl
    visibility: str = "private"
    categories: List[str] = Field(default_factory=list)
    last_error: Optional[ErrorEvent] = None  # DB: last_error, API: lastError
    read_count: int = 0  # DB: read_count, API: readCount
    file_name: Optional[str] = None  # Original uploaded filename
    file_type: Optional[str] = None  # File extension (e.g., 'pdf', 'docx')
    pipeline_step: Optional[str] = None  # DB: pipeline_step, API: pipelineStep
    pipeline_stats: Optional[Dict[str, int]] = Field(
        default_factory=dict
    )  # DB: pipeline_stats, API: pipelineStats
    has_summary: bool = False  # API: hasSummary
    has_graph: bool = False  # API: hasGraph
    ocr_version: Optional[str] = None  # DB: ocr_version, API: ocrVersion
    content_page_map: Dict[str, int] = Field(
        default_factory=dict
    )  # API: contentPageMap
    # Book-level milestones (denormalized from pages for performance)
    ocr_milestone: str = "idle"  # DB: ocr_milestone, API: ocrMilestone
    structure_milestone: str = (
        "idle"  # DB: structure_milestone, API: structureMilestone
    )
    chunking_milestone: str = "idle"  # DB: chunking_milestone, API: chunkingMilestone
    embedding_milestone: str = (
        "idle"  # DB: embedding_milestone, API: embeddingMilestone
    )
    spell_check_milestone: str = (
        "idle"  # DB: spell_check_milestone, API: spellCheckMilestone
    )
    auto_correct_milestone: str = (
        "idle"  # DB: auto_correct_milestone, API: autoCorrectMilestone
    )


class PaginatedBooks(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )
    books: List[Book]
    total: int
    total_ready: int
    page: int
    page_size: int


class ChatRequest(BaseModel):
    """Chat request with automatic camelCase conversion"""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    book_id: Optional[str] = None  # API: bookId
    question: str
    is_global: bool = False  # API: isGlobal
    conversation_id: Optional[str] = None  # API: conversationId
    history: List[dict] = []
    current_page: Optional[int] = None  # API: currentPage
    character_id: Optional[str] = None  # API: characterId
    context_book_ids: List[
        str
    ] = []  # API: contextBookIds — book IDs from the previous response, sent by frontend
    exact_phrase: bool = (
        False  # API: exactPhrase — explicit UI "Exact phrase" search mode
    )
    from_sample_question: bool = (
        False  # API: fromSampleQuestion — clicked homepage sample question
    )
    sample_eval_id: Optional[int] = (
        None  # API: sampleEvalId — RAGEvaluation.id of clicked sample question
    )

    @field_validator("question")
    @classmethod
    def validate_question(cls, v: str) -> str:
        # 1. Enforce length limit
        if len(v) > 500:
            raise ValueError("Question is too long (maximum 500 characters)")

        # 2. Allow Uyghur (Arabic or Cyrillic script) or English/Latin questions; reject blank/non-letter input
        import re

        if not re.search(
            r"[A-Za-z\u0400-\u04FF\u0600-\u06FF\uFB50-\uFDFF\uFE70-\uFEFF]", v
        ):
            raise ValueError("Question must be in Uyghur or English")

        return v


class ChatResponse(BaseModel):
    answer: str
    usage: Optional[ChatUsageStatus] = None


class ChatUsageStatus(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    usage: int
    limit: Optional[int]
    has_reached_limit: bool


class ContactSubmissionCreate(BaseModel):
    """Schema for creating a new contact submission"""

    name: str = Field(..., min_length=1, max_length=255)
    email: str = Field(..., min_length=3, max_length=255)
    interest: Literal["editor", "developer", "other"]
    message: str = Field(..., min_length=10, max_length=5000)


class ContactSubmissionPublic(BaseModel):
    """Public response schema for contact submission"""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    id: int
    status: str
    created_at: datetime  # DB: created_at, API: createdAt


class ContactSubmissionAdmin(BaseModel):
    """Admin view schema for contact submissions with all fields"""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    id: int
    name: str
    email: str
    interest: str
    message: str
    status: str
    admin_notes: Optional[str] = None  # DB: admin_notes, API: adminNotes
    reviewed_by: Optional[str] = None  # DB: reviewed_by, API: reviewedBy
    reviewed_at: Optional[datetime] = None  # DB: reviewed_at, API: reviewedAt
    created_at: datetime  # DB: created_at, API: createdAt


class ContactSubmissionUpdate(BaseModel):
    """Schema for updating status and/or admin notes of a contact submission"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    status: Optional[Literal["new", "reviewed", "contacted", "archived"]] = None
    admin_notes: Optional[str] = Field(None, max_length=5000)


class RagQuestionAdmin(BaseModel):
    """Admin view of a single RAG evaluation question row."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    id: int
    question: str
    is_global: bool
    book_id: Optional[str] = None
    book_title: Optional[str] = None
    book_title_en: Optional[str] = None
    book_author: Optional[str] = None
    book_author_en: Optional[str] = None
    user_id: Optional[str] = None
    user_display_name: Optional[str] = None
    is_first_turn: bool
    show_on_homepage: bool
    language: Optional[str] = "ug"
    user_feedback: Optional[str] = None
    ts: datetime
    eval_status: str
    faithfulness_score: Optional[float] = None
    answer_relevance_score: Optional[float] = None
    context_precision_score: Optional[float] = None
    input_tokens: Optional[int] = 0
    output_tokens: Optional[int] = 0
    cost_usd: Optional[float] = 0.0
    answer: Optional[str] = None
    retrieved_context: Optional[str] = None
    has_cached_audio: bool = False
    tts_duration_sec: Optional[float] = None


class RagQuestionsPage(BaseModel):
    """Paginated response for admin questions list."""

    items: List[RagQuestionAdmin]
    total: int
    offset: int
    limit: int


class RagQuestionToggle(BaseModel):
    """Request body for toggling show_on_homepage."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    show_on_homepage: bool


class RagQuestionToggleResponse(BaseModel):
    """Response after toggling show_on_homepage."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: int
    show_on_homepage: bool


class FeaturedQuestionItem(BaseModel):
    """Public featured sample question item shown on the homepage rotator."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    id: int
    question: str


class ChatCostInfo(BaseModel):
    """Token usage and estimated USD cost for an answer."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


class FeaturedQuestionAnswerResponse(BaseModel):
    """Cached answer lookup response for a homepage featured sample question."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    cached: bool
    eval_id: Optional[int] = None
    question: str
    answer: Optional[str] = None
    used_book_ids: List[str] = []
    cost: Optional[ChatCostInfo] = None


class ContentSearchHit(BaseModel):
    """Single page content hit for Home 'Content' search tab."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    id: str
    book_id: str
    book_title: str
    book_title_en: Optional[str] = None
    book_author: Optional[str] = None
    book_author_en: Optional[str] = None
    book_volume: Optional[int] = None
    book_cover_url: Optional[str] = None
    page_number: int
    snippet: str
    rank: Optional[float] = 0.0


class PaginatedContentHits(BaseModel):
    """Paginated response for Home 'Content' search hits."""

    hits: List[ContentSearchHit]
    total: int
    page: int
    page_size: int


class LibraryCategoryCount(BaseModel):
    """Category chip with book count for library discovery filters."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    name: str
    count: int


class FeaturedBookSpotlight(BaseModel):
    """Hero spotlight slide item on the Library Discover view."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    book: Book
    synopsis: str = ""
    synopsis_en: Optional[str] = None
    sample_question: Optional[str] = None
    sample_eval_id: Optional[int] = None


class BookStoredAnswerResponse(BaseModel):
    """Stored RAG Q&A pair for a book's discovery question."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    eval_id: int
    question: str
    answer: str
    cost: Optional[ChatCostInfo] = None


class AiTrendingBookItem(BaseModel):
    """Book paired with a representative reader RAG question and query count."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    book: Book
    question: str
    question_count: int = 1
    eval_id: Optional[int] = None


class CuratedCollectionItem(BaseModel):
    """Auto-curated multi-volume series or prolific author collection."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    id: str
    kind: str  # "series" | "author"
    title: str
    subtitle: str
    filter_query: str
    total_count: int
    preview_books: List[Book] = Field(default_factory=list)


class CategoryShelfRow(BaseModel):
    """Horizontal category swimlane row for the Library Discover view."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    category: str
    total_count: int
    books: List[Book] = Field(default_factory=list)


class LibraryShowcaseResponse(BaseModel):
    """Aggregated Netflix-style shelves for GET /api/books/library-showcase."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )

    total_books: int
    total_ready: int
    categories: List[LibraryCategoryCount] = Field(default_factory=list)
    featured: List[FeaturedBookSpotlight] = Field(default_factory=list)
    most_viewed: List[Book] = Field(default_factory=list)
    recently_added: List[Book] = Field(default_factory=list)
    trending_in_ai: List[AiTrendingBookItem] = Field(default_factory=list)
    collections: List[CuratedCollectionItem] = Field(default_factory=list)
    category_rows: List[CategoryShelfRow] = Field(default_factory=list)
    quick_reads: List[Book] = Field(default_factory=list)
