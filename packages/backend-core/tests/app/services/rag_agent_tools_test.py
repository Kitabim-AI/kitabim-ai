import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from app.services.rag.agent.tools import _run_get_book_author, _run_get_book_summary
from app.db.repositories.books_repository import BooksRepository
from app.db.repositories.book_summaries_repository import BookSummariesRepository


@pytest.fixture(autouse=True)
def _all_book_ids_exist():
    """Global-chat tools validate book_ids against `books` (_resolve_book_scope).
    Tests here use made-up IDs on a mocked session, so treat every ID as
    existing by default; tests about unknown IDs patch find_existing_ids
    themselves (the inner patch wins)."""

    async def _identity(self, book_ids):
        return {str(b) for b in book_ids}

    with patch.object(BooksRepository, "find_existing_ids", _identity):
        yield


class FakeBook:
    def __init__(self, id, title, author, volume):
        self.id = id
        self.title = title
        self.author = author
        self.volume = volume


@pytest.mark.asyncio
async def test_get_book_summary_expands_partial_ids_to_all_sister_volumes():
    """The LLM may under-comply with the 'pass all volumes' docstring guidance
    (observed in production with gemini-3.1-flash-lite: 6 sister volumes found,
    only 5 passed to get_book_summary). The server must not trust the LLM's
    book_ids list alone — it must expand any book_id to its full sister-volume
    set via the DB, independent of what the LLM decided to send."""
    ctx = MagicMock()
    ctx.session = AsyncMock()

    all_volumes = [
        FakeBook(f"book-{i}", "باھادىرنامە", "Author X", i) for i in range(1, 7)
    ]

    async def fake_find_sister_volumes(self, book_id):
        return all_volumes

    async def fake_get_summaries_for_books(self, book_ids, text_filter=None):
        return [
            {
                "book_id": bid,
                "summary": "s",
                "title": "باھادىرنامە",
                "author": "Author X",
                "volume": i,
            }
            for i, bid in enumerate(book_ids, start=1)
        ]

    with (
        patch.object(BooksRepository, "find_sister_volumes", fake_find_sister_volumes),
        patch.object(
            BookSummariesRepository,
            "get_summaries_for_books",
            fake_get_summaries_for_books,
        ),
    ):
        # LLM only passed 5 of the 6 sister volumes it discovered.
        result = await _run_get_book_summary(
            {"book_ids": ["book-1", "book-2", "book-3", "book-4", "book-5"]}, ctx
        )

    returned_ids = {s["book_id"] for s in result["summaries"]}
    assert returned_ids == {f"book-{i}" for i in range(1, 7)}


@pytest.mark.asyncio
async def test_get_book_summary_does_not_expand_unrelated_books():
    """Books with no sister volumes (find_sister_volumes returns just themselves)
    must not be expanded to unrelated books."""
    ctx = MagicMock()
    ctx.session = AsyncMock()

    async def fake_find_sister_volumes(self, book_id):
        return [FakeBook(book_id, f"Title of {book_id}", "Some Author", None)]

    async def fake_get_summaries_for_books(self, book_ids, text_filter=None):
        return [
            {
                "book_id": bid,
                "summary": "s",
                "title": f"Title of {bid}",
                "author": "Some Author",
                "volume": None,
            }
            for bid in book_ids
        ]

    with (
        patch.object(BooksRepository, "find_sister_volumes", fake_find_sister_volumes),
        patch.object(
            BookSummariesRepository,
            "get_summaries_for_books",
            fake_get_summaries_for_books,
        ),
    ):
        result = await _run_get_book_summary(
            {"book_ids": ["book-a", "book-b", "book-c"]}, ctx
        )

    returned_ids = {s["book_id"] for s in result["summaries"]}
    assert returned_ids == {"book-a", "book-b", "book-c"}


@pytest.mark.asyncio
async def test_get_book_author_falls_back_to_current_book_on_deictic_reference():
    """ "Who is the author of this book?" names no title, so the strict title
    match in the DB finds nothing. In reader mode ("this book" / "بۇ كىتاب"),
    the tool must answer with the book the user is currently reading instead
    of reporting no match."""
    ctx = MagicMock()
    ctx.session = AsyncMock()
    ctx.is_global = False
    ctx.book = FakeBook("book-1", "ئانا يۇرت", "زوردۇن سابىر", None)
    ctx.character_categories = []

    async def fake_find_author_by_title_in_question(self, question, categories=None):
        return None

    with patch.object(
        BooksRepository,
        "find_author_by_title_in_question",
        fake_find_author_by_title_in_question,
    ):
        result = await _run_get_book_author(
            {"question": "who is the author of this book"}, ctx
        )

    assert result["title"] == "ئانا يۇرت"
    assert result["author"] == "زوردۇن سابىر"


@pytest.mark.asyncio
async def test_get_book_author_falls_back_on_uyghur_deictic_reference():
    ctx = MagicMock()
    ctx.session = AsyncMock()
    ctx.is_global = False
    ctx.book = FakeBook("book-1", "ئانا يۇرت", "زوردۇن سابىر", None)
    ctx.character_categories = []

    async def fake_find_author_by_title_in_question(self, question, categories=None):
        return None

    with patch.object(
        BooksRepository,
        "find_author_by_title_in_question",
        fake_find_author_by_title_in_question,
    ):
        result = await _run_get_book_author(
            {"question": "بۇ كىتابنىڭ ئاپتورى كىم؟"}, ctx
        )

    assert result["title"] == "ئانا يۇرت"
    assert result["author"] == "زوردۇن سابىر"


@pytest.mark.asyncio
async def test_get_book_author_no_fallback_when_naming_unmatched_title():
    """A question that names a specific (but unmatched) title must NOT fall
    back to the current book — that would misattribute authorship."""
    ctx = MagicMock()
    ctx.session = AsyncMock()
    ctx.is_global = False
    ctx.book = FakeBook("book-1", "ئانا يۇرت", "زوردۇن سابىر", None)
    ctx.character_categories = []

    async def fake_find_author_by_title_in_question(self, question, categories=None):
        return None

    with patch.object(
        BooksRepository,
        "find_author_by_title_in_question",
        fake_find_author_by_title_in_question,
    ):
        result = await _run_get_book_author(
            {"question": "who wrote 'The Art of War'"}, ctx
        )

    assert result["title"] is None
    assert result["author"] is None


@pytest.mark.asyncio
async def test_get_book_author_no_fallback_in_global_mode():
    """In global (library-wide) chat there is no "current book" to fall back
    to, even if the question uses deictic phrasing."""
    ctx = MagicMock()
    ctx.session = AsyncMock()
    ctx.is_global = True
    ctx.book = None
    ctx.character_categories = []

    async def fake_find_author_by_title_in_question(self, question, categories=None):
        return None

    with patch.object(
        BooksRepository,
        "find_author_by_title_in_question",
        fake_find_author_by_title_in_question,
    ):
        result = await _run_get_book_author(
            {"question": "who is the author of this book"}, ctx
        )

    assert result["title"] is None
    assert result["author"] is None


@pytest.mark.asyncio
async def test_search_quran_returns_surah_metadata():
    from app.services.rag.agent.tools import _run_search_quran

    ctx = MagicMock()

    # Mock Quran row
    fake_verse = MagicMock()
    fake_verse.surah = 2
    fake_verse.surah_name_ug = "بەقەرە"
    fake_verse.surah_name_en = "Al-Baqara"
    fake_verse.surah_name_ar = "البقرة"
    fake_verse.ayah = 1
    fake_verse.text_ar = "الم"
    fake_verse.text_ug = "ئەلىف، لام، مىم"
    fake_verse.text_en = "Alif, Lam, Meem"

    # Mock SQL execution results
    # 1. Main query for verses
    mock_verses_result = MagicMock()
    mock_verses_result.scalars.return_value.all.return_value = [fake_verse]

    # 2. Metadata query (max ayah and names)
    mock_meta_row = MagicMock()
    mock_meta_row.surah = 2
    mock_meta_row.total_ayahs = 286
    mock_meta_row.surah_name_ug = "بەقەرە"
    mock_meta_row.surah_name_en = "Al-Baqara"
    mock_meta_row.surah_name_ar = "البقرة"

    mock_meta_result = MagicMock()
    mock_meta_result.all.return_value = [mock_meta_row]

    # Mock session
    session = AsyncMock()
    # First execute call is for verses, second execute call is for metadata
    session.execute.side_effect = [mock_verses_result, mock_meta_result]

    # Mock async context manager for db_session.async_session_factory
    mock_factory = MagicMock()
    mock_factory.return_value.__aenter__.return_value = session

    with patch("app.db.session.async_session_factory", mock_factory):
        result = await _run_search_quran({"surah": 2, "ayah": 1}, ctx)

    # Check return fields
    assert "entries" in result
    assert "context" in result
    assert "surah_metadata" in result

    # Check entries
    assert len(result["entries"]) == 1
    assert result["entries"][0]["surah"] == 2
    assert result["entries"][0]["ayah"] == 1

    # Check surah_metadata dictionary
    assert "2" in result["surah_metadata"]
    assert result["surah_metadata"]["2"]["total_ayahs"] == 286
    assert result["surah_metadata"]["2"]["name_ug"] == "بەقەرە"

    # Check context text structure (should include metadata block)
    assert "[Quran Surah Metadata - Surah 2: بەقەرە (Al-Baqara)]" in result["context"]
    assert "Total Verses (Ayahs): 286" in result["context"]
    assert (
        "[Source: Holy Quran, Surah: 2 - بەقەرە (Al-Baqara), Ayah: 1]"
        in result["context"]
    )


@pytest.mark.asyncio
async def test_get_book_summary_falls_back_to_current_book_in_reader_mode():
    """When book_ids is omitted or empty in reader mode (ctx.is_global=False),
    get_book_summary must fall back to using ctx.book_id."""
    from app.services.rag.agent.tools import _run_get_book_summary

    ctx = MagicMock()
    ctx.session = AsyncMock()
    ctx.is_global = False
    ctx.book_id = "book-123"

    async def fake_find_sister_volumes(self, book_id):
        return [FakeBook("book-123", "ئانا يۇرت", "زوردۇن سابىر", None)]

    async def fake_get_summaries_for_books(self, book_ids, text_filter=None):
        return [
            {
                "book_id": "book-123",
                "summary": "This is the summary of Ana Yurt.",
                "title": "ئانا يۇرت",
                "author": "زوردۇن سابىر",
                "volume": None,
            }
        ]

    with (
        patch.object(BooksRepository, "find_sister_volumes", fake_find_sister_volumes),
        patch.object(
            BookSummariesRepository,
            "get_summaries_for_books",
            fake_get_summaries_for_books,
        ),
    ):
        # Empty args passed
        result = await _run_get_book_summary({}, ctx)

    assert len(result["summaries"]) == 1
    assert result["summaries"][0]["book_id"] == "book-123"
    assert "This is the summary of Ana Yurt." in result["context"]


@pytest.mark.asyncio
async def test_get_sister_volumes_falls_back_to_current_book_in_reader_mode():
    """When book_id is omitted or empty in reader mode, get_sister_volumes must fall back to ctx.book_id."""
    from app.services.rag.agent.tools import _run_get_sister_volumes

    ctx = MagicMock()
    ctx.session = AsyncMock()
    ctx.is_global = False
    ctx.book_id = "book-123"

    async def fake_find_sister_volumes(self, book_id):
        return [FakeBook("book-123", "ئانا يۇرت", "زوردۇن سابىر", 1)]

    with patch.object(BooksRepository, "find_sister_volumes", fake_find_sister_volumes):
        result = await _run_get_sister_volumes({}, ctx)

    assert result["book_ids"] == ["book-123"]
    assert "ئانا يۇرت" in result["context"]


@pytest.mark.asyncio
async def test_get_book_summary_falls_back_to_intro_excerpt_when_precomputed_summary_missing():
    """When a book does not have a precomputed BookSummary record in DB,
    get_book_summary must fall back to reading the first pages / intro excerpt."""
    from app.services.rag.agent.tools import _run_get_book_summary
    from app.db.repositories.pages_repository import PagesRepository

    ctx = MagicMock()
    ctx.session = AsyncMock()
    ctx.is_global = False
    ctx.book_id = "book-456"

    async def fake_find_sister_volumes(self, book_id):
        return [FakeBook("book-456", "كەچكەن كۈنلەر", "ئاپتور Y", None)]

    async def fake_get_summaries_for_books(self, book_ids, text_filter=None):
        return []  # No summary in DB

    async def fake_get_book(self, book_id):
        return FakeBook("book-456", "كەچكەن كۈنلەر", "ئاپتور Y", None)

    fake_page = MagicMock()
    fake_page.text = "بۇ كىتابنىڭ كىرىش سۆزى..."

    async def fake_find_by_book(self, book_id, skip=0, limit=3):
        return [fake_page]

    with (
        patch.object(BooksRepository, "find_sister_volumes", fake_find_sister_volumes),
        patch.object(BooksRepository, "get", fake_get_book),
        patch.object(
            BookSummariesRepository,
            "get_summaries_for_books",
            fake_get_summaries_for_books,
        ),
        patch.object(PagesRepository, "find_first_pages_with_text", fake_find_by_book),
    ):
        result = await _run_get_book_summary({"book_ids": ["book-456"]}, ctx)

    assert "INTRO EXCERPT" in result["context"]
    assert "كەچكەن كۈنلەر" in result["context"]
    assert "بۇ كىتابنىڭ كىرىش سۆزى..." in result["context"]


@pytest.mark.asyncio
async def test_search_chunks_falls_back_to_current_book_in_reader_mode():
    """When in reader mode (ctx.is_global=False) and the LLM omits book_ids,
    search_chunks must scope the search to [ctx.book_id] instead of doing a global search."""
    from app.services.rag.agent.tools import _run_search_chunks

    ctx = MagicMock()
    ctx.session = AsyncMock()
    ctx.is_global = False
    ctx.book_id = "book-789"

    async def fake_embed_query(query, ctx):
        return [0.1] * 3072

    searched_book_ids = None

    async def fake_vector_search(ctx, book_ids, query_vector=None, keywords=None):
        nonlocal searched_book_ids
        searched_book_ids = book_ids
        return [{"text": "matching chunk", "score": 0.8}]

    with (
        patch("app.services.rag.agent.tools.embed_query", fake_embed_query),
        patch("app.services.rag.agent.tools.vector_search", fake_vector_search),
    ):
        # Empty book_ids passed
        result = await _run_search_chunks({"query": "some search query"}, ctx)

    assert searched_book_ids == ["book-789"]
    assert len(result) == 1


@pytest.mark.asyncio
async def test_get_book_summary_intro_fallback_when_initial_pages_are_empty():
    """When initial pages (cover/blank pages) have empty text, get_book_summary must
    use find_first_pages_with_text to retrieve pages with actual content."""
    from app.db.repositories.pages_repository import PagesRepository

    ctx = MagicMock()
    ctx.session = AsyncMock()

    async def fake_find_sister_volumes(self, book_id):
        return [FakeBook("book-empty-cover", "Cover Book", "Author Z", None)]

    async def fake_get_summaries_for_books(self, book_ids, text_filter=None):
        return []  # No summary in DB

    async def fake_get_book(self, book_id):
        return FakeBook("book-empty-cover", "Cover Book", "Author Z", None)

    fake_text_page = MagicMock()
    fake_text_page.text = "بۇ كىتابنىڭ نەق مەزمۇنى..."

    async def fake_find_first_pages_with_text(self, book_id, limit=5):
        return [fake_text_page]

    with (
        patch.object(BooksRepository, "find_sister_volumes", fake_find_sister_volumes),
        patch.object(BooksRepository, "get", fake_get_book),
        patch.object(
            BookSummariesRepository,
            "get_summaries_for_books",
            fake_get_summaries_for_books,
        ),
        patch.object(
            PagesRepository,
            "find_first_pages_with_text",
            fake_find_first_pages_with_text,
        ),
    ):
        result = await _run_get_book_summary({"book_ids": ["book-empty-cover"]}, ctx)

    assert "INTRO EXCERPT" in result["context"]
    assert "Cover Book" in result["context"]
    assert "بۇ كىتابنىڭ نەق مەزمۇنى..." in result["context"]


@pytest.mark.asyncio
async def test_vector_search_falls_back_to_threshold_zero_when_scoped_search_returns_zero_hits():
    """When a scoped search (book_ids provided) returns 0 results above threshold,
    vector_search must retry similarity_search with threshold=0.0 to return top matches."""
    from app.services.rag.retrieval import vector_search

    ctx = MagicMock()
    ctx.session = AsyncMock()
    ctx.query_vector = [0.1] * 3072
    ctx.character_categories = []
    ctx.is_global = False

    chunks_repo_mock = AsyncMock()
    # First call with threshold=0.35 returns [], second call with threshold=0.0 returns a chunk
    chunks_repo_mock.similarity_search.side_effect = [
        [],
        [
            {
                "text": "scoped chunk fallback",
                "similarity": 0.25,
                "page_number": 1,
                "title": "Scoped Title",
                "volume": None,
                "author": "Author S",
                "book_id": "book-scoped-1",
            }
        ],
    ]

    mock_config_repo = AsyncMock()
    mock_config_repo.get_value = AsyncMock(return_value="false")

    with (
        patch("app.core.providers.get_vector_store", return_value=chunks_repo_mock),
        patch("app.services.cache_service.cache_service.get", return_value=None),
        patch("app.services.cache_service.cache_service.set", return_value=None),
        patch(
            "app.db.repositories.system_configs_repository.SystemConfigsRepository",
            return_value=mock_config_repo,
        ),
    ):
        results = await vector_search(ctx, book_ids=["book-scoped-1"])

    assert len(results) == 1
    assert results[0]["text"] == "scoped chunk fallback"
    assert chunks_repo_mock.similarity_search.call_count == 2
    # Verify second call used threshold=0.0
    second_call_kwargs = chunks_repo_mock.similarity_search.call_args_list[1].kwargs
    assert second_call_kwargs["threshold"] == 0.0


@pytest.mark.asyncio
async def test_search_quran_uses_rag_top_k():
    from app.services.rag.agent.tools import _run_search_quran

    ctx = MagicMock()

    mock_verses_result = MagicMock()
    mock_verses_result.scalars.return_value.all.return_value = []

    mock_meta_result = MagicMock()
    mock_meta_result.all.return_value = []

    session = AsyncMock()
    session.execute.side_effect = [mock_verses_result, mock_meta_result]

    mock_factory = MagicMock()
    mock_factory.return_value.__aenter__.return_value = session

    mock_config_repo = AsyncMock()
    mock_config_repo.get_value = AsyncMock(return_value="15")

    with (
        patch("app.db.session.async_session_factory", mock_factory),
        patch(
            "app.db.repositories.system_configs_repository.SystemConfigsRepository",
            return_value=mock_config_repo,
        ),
        patch(
            "app.services.rag.retrieval.embed_query",
            side_effect=Exception("No embed in test"),
        ),
    ):
        await _run_search_quran({"q": "ئاللاھ"}, ctx)

    # Check that system_configs_repository was queried for rag_top_k
    mock_config_repo.get_value.assert_called_with("rag_vector_top_k", "25")


def test_strip_hypothetical_questions():
    from app.services.rag.agent.tools import _strip_hypothetical_questions

    sample_summary = (
        "1. تۈرى: رومان\n\n"
        "2. ئومومى بايان: بۇ بىر مەشھۇر رومان.\n\n"
        "6. تىپىك سوئاللار (Hypothetical Queries):\n"
        "1) بۇ كىتابتا كىم بار؟\n"
        "2) ئاساسى تېمىسى نېمە؟\n\n"
        "7. ئاچقۇچلۇق سۆزلەر (Keywords): تارىخ، رومان"
    )

    cleaned = _strip_hypothetical_questions(sample_summary)
    assert "6. تىپىك سوئاللار" not in cleaned
    assert "بۇ كىتابتا كىم بار؟" not in cleaned
    assert "1. تۈرى: رومان" in cleaned
    assert "2. ئومومى بايان: بۇ بىر مەشھۇر رومان." in cleaned
    assert "7. ئاچقۇچلۇق سۆزلەر (Keywords): تارىخ، رومان" in cleaned


def test_extract_book_ids():
    from app.services.rag.agent.tools import _extract_book_ids

    assert _extract_book_ids({"book_ids": "2ccc5b69363c"}) == ["2ccc5b69363c"]
    assert _extract_book_ids({"book_id": "2ccc5b69363c"}) == ["2ccc5b69363c"]
    assert _extract_book_ids({"book_ids": ["book-1", "book-2"]}) == ["book-1", "book-2"]
    assert _extract_book_ids({}) is None
    assert _extract_book_ids({"book_ids": []}) == []


@pytest.mark.asyncio
async def test_get_book_summary_handles_single_string_and_singular_book_id():
    from app.services.rag.agent.tools import _run_get_book_summary

    ctx = MagicMock()
    ctx.session = AsyncMock()

    async def fake_find_sister_volumes(self, book_id):
        return []

    async def fake_get_summaries_for_books(self, book_ids, text_filter=None):
        return [
            {
                "book_id": bid,
                "summary": "Summary text for " + bid,
                "title": "Test Title",
                "author": "Author",
                "volume": 1,
            }
            for bid in book_ids
        ]

    with (
        patch.object(BooksRepository, "find_sister_volumes", fake_find_sister_volumes),
        patch.object(
            BookSummariesRepository,
            "get_summaries_for_books",
            fake_get_summaries_for_books,
        ),
    ):
        res_string = await _run_get_book_summary({"book_ids": "2ccc5b69363c"}, ctx)
        assert len(res_string["summaries"]) == 1
        assert res_string["summaries"][0]["book_id"] == "2ccc5b69363c"

        res_singular = await _run_get_book_summary({"book_id": "2ccc5b69363c"}, ctx)
        assert len(res_singular["summaries"]) == 1
        assert res_singular["summaries"][0]["book_id"] == "2ccc5b69363c"


@pytest.mark.asyncio
async def test_search_chunks_context_switch_triggers_on_partial_overlap():
    """The reactive context-switch fallback must trigger on any overlap with
    ctx.context_book_ids, not just an exact set match — the LLM often carries over
    a subset/superset of the prior turn's book_ids (e.g. sister-volume expansion)
    while still fundamentally reusing stale context."""
    from app.services.rag.agent.tools import _run_search_chunks

    ctx = MagicMock()
    ctx.session = AsyncMock()
    ctx.is_global = True
    ctx.book_id = None
    ctx.context_book_ids = ["book-1", "book-2"]
    ctx.character_categories = []

    async def fake_embed_query(query, ctx):
        return [0.1] * 3072

    call_book_ids = []

    async def fake_vector_search(ctx, book_ids, query_vector=None):
        call_book_ids.append(book_ids)
        if book_ids == ["book-1"]:
            return [{"text": "weak match", "score": 0.5, "book_id": "book-1"}]
        if book_ids == ["book-9"]:
            return [{"text": "strong match", "score": 0.9, "book_id": "book-9"}]
        return []

    async def fake_search_books_by_summary(args, ctx):
        return ["book-9"]

    with (
        patch("app.services.rag.agent.tools.embed_query", fake_embed_query),
        patch("app.services.rag.agent.tools.vector_search", fake_vector_search),
        patch(
            "app.services.rag.agent.tools._run_search_books_by_summary",
            fake_search_books_by_summary,
        ),
    ):
        result = await _run_search_chunks(
            {"query": "some query", "book_ids": ["book-1"]}, ctx
        )

    assert call_book_ids == [["book-1"], ["book-9"]]
    assert result == [
        {"text": "weak match", "score": 0.5, "book_id": "book-1"},
        {"text": "strong match", "score": 0.9, "book_id": "book-9"},
    ]


@pytest.mark.asyncio
async def test_search_chunks_context_switch_not_triggered_when_score_is_strong():
    """A strong scoped-search score must not trigger the broadening fallback,
    even though book_ids overlaps with ctx.context_book_ids."""
    from app.services.rag.agent.tools import _run_search_chunks

    ctx = MagicMock()
    ctx.session = AsyncMock()
    ctx.is_global = True
    ctx.book_id = None
    ctx.context_book_ids = ["book-1"]
    ctx.character_categories = []

    async def fake_embed_query(query, ctx):
        return [0.1] * 3072

    summary_called = False

    async def fake_vector_search(ctx, book_ids, query_vector=None):
        return [{"text": "good match", "score": 0.85, "book_id": "book-1"}]

    async def fake_search_books_by_summary(args, ctx):
        nonlocal summary_called
        summary_called = True
        return ["book-9"]

    with (
        patch("app.services.rag.agent.tools.embed_query", fake_embed_query),
        patch("app.services.rag.agent.tools.vector_search", fake_vector_search),
        patch(
            "app.services.rag.agent.tools._run_search_books_by_summary",
            fake_search_books_by_summary,
        ),
    ):
        result = await _run_search_chunks(
            {"query": "some query", "book_ids": ["book-1"]}, ctx
        )

    assert summary_called is False
    assert result == [{"text": "good match", "score": 0.85, "book_id": "book-1"}]


@pytest.mark.asyncio
async def test_search_chunks_context_switch_not_triggered_without_overlap():
    """A fresh, explicitly-discovered book_id with no overlap with
    ctx.context_book_ids must not invoke the context-switch fallback, regardless
    of score — there is nothing 'stale' to detect here."""
    from app.services.rag.agent.tools import _run_search_chunks

    ctx = MagicMock()
    ctx.session = AsyncMock()
    ctx.is_global = True
    ctx.book_id = None
    ctx.context_book_ids = ["book-1"]
    ctx.character_categories = []

    async def fake_embed_query(query, ctx):
        return [0.1] * 3072

    summary_called = False

    async def fake_vector_search(ctx, book_ids, query_vector=None):
        return [{"text": "weak match", "score": 0.4, "book_id": "book-42"}]

    async def fake_search_books_by_summary(args, ctx):
        nonlocal summary_called
        summary_called = True
        return ["book-9"]

    with (
        patch("app.services.rag.agent.tools.embed_query", fake_embed_query),
        patch("app.services.rag.agent.tools.vector_search", fake_vector_search),
        patch(
            "app.services.rag.agent.tools._run_search_books_by_summary",
            fake_search_books_by_summary,
        ),
    ):
        result = await _run_search_chunks(
            {"query": "some query", "book_ids": ["book-42"]}, ctx
        )

    assert summary_called is False
    assert result == [{"text": "weak match", "score": 0.4, "book_id": "book-42"}]


@pytest.mark.asyncio
async def test_search_keyword_phrase_tool_dispatches_to_retrieval():
    from app.services.rag.agent.tools import _dispatch_tool_with_retry

    ctx = MagicMock()
    ctx.session = AsyncMock()
    ctx.is_global = True
    ctx.book_id = None
    mock_results = [
        {"book_id": "b1", "page_number": 5, "text": "matched text", "rank": 0.8}
    ]

    with patch(
        "app.services.rag.agent.tools.agent_keyword_search", new_callable=AsyncMock
    ) as mock_search:
        mock_search.return_value = mock_results
        result = await _dispatch_tool_with_retry(
            "search_keyword_phrase",
            {"phrase": "ھوزۇرۇم", "book_ids": ["b1"]},
            ctx,
        )

    assert result["ok"] is True
    assert result["found_count"] == 1
    assert result["chunks"] == mock_results
    mock_search.assert_awaited_once_with(ctx, "ھوزۇرۇم", ["b1"])


def _ctx_for_context_switch(summary_narrowing_enabled: bool):
    ctx = MagicMock()
    ctx.session = AsyncMock()
    ctx.is_global = True
    ctx.book_id = None
    ctx.context_book_ids = ["old-book"]
    ctx.summary_narrowing_enabled = summary_narrowing_enabled
    return ctx


@pytest.mark.asyncio
async def test_context_switch_direct_mode_broadens_to_whole_library():
    from app.services.rag.agent import tools as agent_tools
    from app.db.repositories.system_configs_repository import SystemConfigsRepository

    ctx = _ctx_for_context_switch(summary_narrowing_enabled=False)
    calls = []

    async def fake_vector_search(ctx_, book_ids, query_vector=None):
        calls.append(book_ids)
        if book_ids == ["old-book"]:
            return [
                {
                    "book_id": "old-book",
                    "page_number": 1,
                    "chunk_index": 0,
                    "score": 0.30,
                }
            ]
        return [
            {"book_id": "new-book", "page_number": 9, "chunk_index": 0, "score": 0.80}
        ]

    summary_mock = AsyncMock(return_value=["should-not-be-used"])
    with (
        patch.object(agent_tools, "embed_query", AsyncMock(return_value=[0.1])),
        patch.object(agent_tools, "vector_search", fake_vector_search),
        patch.object(agent_tools, "graph_entity_lookup", AsyncMock(return_value=[])),
        patch.object(agent_tools, "_run_search_books_by_summary", summary_mock),
        patch.object(
            SystemConfigsRepository, "get_value", AsyncMock(return_value="10")
        ),
    ):
        results = await agent_tools._run_search_chunks(
            {"query": "q", "book_ids": ["old-book"]}, ctx
        )

    summary_mock.assert_not_awaited()
    assert calls == [["old-book"], None]
    assert {r["book_id"] for r in results} == {"old-book", "new-book"}


@pytest.mark.asyncio
async def test_context_switch_legacy_mode_still_uses_summary_rediscovery():
    from app.services.rag.agent import tools as agent_tools
    from app.db.repositories.system_configs_repository import SystemConfigsRepository

    ctx = _ctx_for_context_switch(summary_narrowing_enabled=True)
    calls = []

    async def fake_vector_search(ctx_, book_ids, query_vector=None):
        calls.append(book_ids)
        return [
            {"book_id": "old-book", "page_number": 1, "chunk_index": 0, "score": 0.30}
        ]

    summary_mock = AsyncMock(return_value=["summary-book"])
    with (
        patch.object(agent_tools, "embed_query", AsyncMock(return_value=[0.1])),
        patch.object(agent_tools, "vector_search", fake_vector_search),
        patch.object(agent_tools, "graph_entity_lookup", AsyncMock(return_value=[])),
        patch.object(agent_tools, "_run_search_books_by_summary", summary_mock),
        patch.object(
            SystemConfigsRepository, "get_value", AsyncMock(return_value="10")
        ),
    ):
        await agent_tools._run_search_chunks(
            {"query": "q", "book_ids": ["old-book"]}, ctx
        )

    summary_mock.assert_awaited_once()
    assert calls == [["old-book"], ["summary-book"]]


# ── Reader-mode scope clamp: reader chat may only touch the current book and
# its sister volumes, whatever book_ids the agent passes. ────────────────────


def _reader_ctx(book_id="cur"):
    ctx = MagicMock()
    ctx.session = AsyncMock()
    ctx.is_global = False
    ctx.book_id = book_id
    ctx.context_book_ids = [book_id]
    ctx.summary_narrowing_enabled = False
    return ctx


async def _fake_sisters(self, book_id):
    return [FakeBook("cur", "T", "A", 1), FakeBook("sis", "T", "A", 2)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "requested, expected",
    [
        (None, ["cur"]),
        ([], ["cur"]),
        (["other"], ["cur"]),
        (["sis"], ["sis"]),
        (["cur", "other", "sis"], ["cur", "sis"]),
    ],
)
async def test_clamp_reader_scope(requested, expected):
    from app.services.rag.agent.tools import _clamp_reader_scope

    with patch.object(BooksRepository, "find_sister_volumes", _fake_sisters):
        assert await _clamp_reader_scope(requested, _reader_ctx()) == expected


@pytest.mark.asyncio
async def test_clamp_reader_scope_skips_db_when_only_current_book():
    from app.services.rag.agent.tools import _clamp_reader_scope

    sisters = AsyncMock()
    with patch.object(BooksRepository, "find_sister_volumes", sisters):
        assert await _clamp_reader_scope(["cur"], _reader_ctx()) == ["cur"]
    sisters.assert_not_awaited()


@pytest.mark.asyncio
async def test_clamp_reader_scope_leaves_global_chat_untouched():
    from app.services.rag.agent.tools import _clamp_reader_scope

    ctx = _reader_ctx()
    ctx.is_global = True
    ctx.book_id = None
    assert await _clamp_reader_scope([], ctx) == []
    assert await _clamp_reader_scope(None, ctx) is None
    assert await _clamp_reader_scope(["any"], ctx) == ["any"]


@pytest.mark.asyncio
async def test_reader_search_chunks_cannot_escape_to_whole_library():
    from app.services.rag.agent import tools as agent_tools
    from app.db.repositories.system_configs_repository import SystemConfigsRepository

    calls = []

    async def fake_vector_search(ctx_, book_ids, query_vector=None):
        calls.append(book_ids)
        return []

    with (
        patch.object(agent_tools, "embed_query", AsyncMock(return_value=[0.1])),
        patch.object(agent_tools, "vector_search", fake_vector_search),
        patch.object(agent_tools, "graph_entity_lookup", AsyncMock(return_value=[])),
        patch.object(BooksRepository, "find_sister_volumes", _fake_sisters),
        patch.object(
            SystemConfigsRepository, "get_value", AsyncMock(return_value="10")
        ),
    ):
        await agent_tools._run_search_chunks(
            {"query": "q", "book_ids": []}, _reader_ctx()
        )
        await agent_tools._run_search_chunks(
            {"query": "q", "book_ids": ["other"]}, _reader_ctx()
        )

    # Each current-book search is paired with a sister-volume search; nothing
    # ever widens to the whole library (None / []) or to an unrelated book.
    assert calls == [["cur"], ["sis"], ["cur"], ["sis"]]


@pytest.mark.asyncio
async def test_reader_search_chunks_appends_top_sister_volume_chunks():
    """The answer may live in another volume of the same work (a character dies
    in volume 4 while the reader has volume 1 open): reader chat searches the
    current volume and adds the best sister-volume chunks after its results."""
    from app.services.rag.agent import tools as agent_tools
    from app.services.rag.agent.config import READER_SISTER_VOLUME_CHUNKS

    sister_chunks = [
        {"book_id": "sis", "volume": 2, "page": p, "text": f"s{p}", "score": s}
        for p, s in enumerate([0.5, 0.9, 0.7, 0.6, 0.8, 0.4, 0.3])
    ]

    async def fake_vector_search(ctx_, book_ids, query_vector=None):
        if book_ids == ["cur"]:
            return [{"book_id": "cur", "volume": 1, "page": 1, "score": 0.6}]
        return sister_chunks

    with (
        patch.object(agent_tools, "embed_query", AsyncMock(return_value=[0.1])),
        patch.object(agent_tools, "vector_search", fake_vector_search),
        patch.object(agent_tools, "graph_entity_lookup", AsyncMock(return_value=[])),
        patch.object(BooksRepository, "find_sister_volumes", _fake_sisters),
    ):
        results = await agent_tools._run_search_chunks(
            {"query": "q", "book_ids": ["cur"]}, _reader_ctx()
        )

    assert results[0]["book_id"] == "cur"
    added = results[1:]
    assert len(added) == READER_SISTER_VOLUME_CHUNKS
    assert [c["score"] for c in added] == sorted(
        (c["score"] for c in sister_chunks), reverse=True
    )[:READER_SISTER_VOLUME_CHUNKS]


@pytest.mark.asyncio
async def test_reader_search_chunks_no_sister_search_when_agent_targets_sister():
    """When the agent already scoped the search to a sister volume (user asked
    about another volume), no extra sister search is added."""
    from app.services.rag.agent import tools as agent_tools

    calls = []

    async def fake_vector_search(ctx_, book_ids, query_vector=None):
        calls.append(book_ids)
        return []

    with (
        patch.object(agent_tools, "embed_query", AsyncMock(return_value=[0.1])),
        patch.object(agent_tools, "vector_search", fake_vector_search),
        patch.object(agent_tools, "graph_entity_lookup", AsyncMock(return_value=[])),
        patch.object(BooksRepository, "find_sister_volumes", _fake_sisters),
    ):
        await agent_tools._run_search_chunks(
            {"query": "q", "book_ids": ["sis"]}, _reader_ctx()
        )

    assert calls == [["sis"]]


@pytest.mark.asyncio
async def test_reader_search_chunks_single_volume_book_skips_sister_search():
    from app.services.rag.agent import tools as agent_tools

    calls = []

    async def fake_vector_search(ctx_, book_ids, query_vector=None):
        calls.append(book_ids)
        return [{"book_id": "cur", "score": 0.7}]

    async def only_current(self, book_id):
        return [FakeBook("cur", "T", "A", None)]

    with (
        patch.object(agent_tools, "embed_query", AsyncMock(return_value=[0.1])),
        patch.object(agent_tools, "vector_search", fake_vector_search),
        patch.object(agent_tools, "graph_entity_lookup", AsyncMock(return_value=[])),
        patch.object(BooksRepository, "find_sister_volumes", only_current),
    ):
        results = await agent_tools._run_search_chunks({"query": "q"}, _reader_ctx())

    assert calls == [["cur"]]
    assert len(results) == 1


@pytest.mark.asyncio
async def test_reader_search_chunks_sister_lookup_failure_keeps_current_results():
    from app.services.rag.agent import tools as agent_tools

    async def fake_vector_search(ctx_, book_ids, query_vector=None):
        return [{"book_id": "cur", "score": 0.7}]

    with (
        patch.object(agent_tools, "embed_query", AsyncMock(return_value=[0.1])),
        patch.object(agent_tools, "vector_search", fake_vector_search),
        patch.object(agent_tools, "graph_entity_lookup", AsyncMock(return_value=[])),
        patch.object(
            BooksRepository,
            "find_sister_volumes",
            AsyncMock(side_effect=RuntimeError("db down")),
        ),
    ):
        results = await agent_tools._run_search_chunks({"query": "q"}, _reader_ctx())

    assert results == [{"book_id": "cur", "score": 0.7}]


@pytest.mark.asyncio
async def test_reader_keyword_phrase_cannot_escape_to_whole_library():
    from app.services.rag.agent import tools as agent_tools

    keyword = AsyncMock(return_value=[])
    with (
        patch.object(agent_tools, "agent_keyword_search", keyword),
        patch.object(BooksRepository, "find_sister_volumes", _fake_sisters),
    ):
        await agent_tools._run_search_keyword_phrase(
            {"phrase": "x", "book_ids": []}, _reader_ctx()
        )
        await agent_tools._run_search_keyword_phrase(
            {"phrase": "x", "book_ids": ["other", "sis"]}, _reader_ctx()
        )

    assert [c.args[2] for c in keyword.await_args_list] == [["cur"], ["sis"]]


@pytest.mark.asyncio
async def test_reader_get_book_summary_ignores_unrelated_books():
    captured = {}

    async def fake_get_summaries_for_books(self, book_ids, text_filter=None):
        captured["ids"] = list(book_ids)
        return []

    pages_patch = patch(
        "app.db.repositories.pages_repository.PagesRepository.find_first_pages_with_text",
        AsyncMock(return_value=[]),
    )
    with (
        patch.object(BooksRepository, "find_sister_volumes", _fake_sisters),
        patch.object(
            BookSummariesRepository,
            "get_summaries_for_books",
            fake_get_summaries_for_books,
        ),
        pages_patch,
    ):
        await _run_get_book_summary({"book_ids": ["other"]}, _reader_ctx())

    assert set(captured["ids"]) == {"cur", "sis"}


# ── Global chat: book IDs the agent invented (e.g. after a catalog result) must
# not silently scope a search down to zero results. ──────────────────────────


def _global_ctx():
    ctx = MagicMock()
    ctx.session = AsyncMock()
    ctx.is_global = True
    ctx.book_id = None
    ctx.context_book_ids = []
    ctx.summary_narrowing_enabled = False
    return ctx


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "requested, known, expected",
    [
        (None, set(), None),
        ([], set(), []),
        (["real", "fake"], {"real"}, ["real"]),
        (["fake"], set(), None),
        (["قۇتادغۇبىلىك"], set(), None),
    ],
)
async def test_resolve_book_scope_global_drops_unknown_ids(requested, known, expected):
    from app.services.rag.agent.tools import _resolve_book_scope

    async def fake_find_existing_ids(self, ids):
        return {i for i in ids if i in known}

    with patch.object(BooksRepository, "find_existing_ids", fake_find_existing_ids):
        assert await _resolve_book_scope(requested, _global_ctx()) == expected


@pytest.mark.asyncio
async def test_global_search_chunks_with_invented_id_searches_whole_library():
    from app.services.rag.agent import tools as agent_tools
    from app.db.repositories.system_configs_repository import SystemConfigsRepository

    calls = []

    async def fake_vector_search(ctx_, book_ids, query_vector=None):
        calls.append(book_ids)
        return []

    with (
        patch.object(agent_tools, "embed_query", AsyncMock(return_value=[0.1])),
        patch.object(agent_tools, "vector_search", fake_vector_search),
        patch.object(agent_tools, "graph_entity_lookup", AsyncMock(return_value=[])),
        patch.object(
            BooksRepository, "find_existing_ids", AsyncMock(return_value=set())
        ),
        patch.object(
            SystemConfigsRepository, "get_value", AsyncMock(return_value="10")
        ),
    ):
        await agent_tools._run_search_chunks(
            {"query": "q", "book_ids": ["invented-id"]}, _global_ctx()
        )

    assert calls == [None]


# ── One-word title filter: keep distinctive one-word titles (e.g. قۇتادغۇبىلىك),
# drop everyday words (e.g. ھايات) that match by accident. ─────────────────────

_LONG_QUESTION = "قۇتادغۇبىلىكتە قىز پەرزەنت ھەققىدە قانداق سەلبى مەزمۇنلار بار؟"


def _title_ctx():
    ctx = _global_ctx()
    res = MagicMock()
    res.fetchall.return_value = []
    ctx.session.execute = AsyncMock(return_value=res)
    return ctx


@pytest.mark.asyncio
@pytest.mark.parametrize("is_common, expected_count", [(False, 1), (True, 0)])
async def test_one_word_title_kept_unless_common(is_common, expected_count):
    from app.services.rag.agent import tools as agent_tools

    book = {"id": "kb1", "title": "قۇتادغۇبىلىك", "author": "A", "volume": None}
    with (
        patch.object(
            agent_tools,
            "find_books_by_title_in_question",
            AsyncMock(return_value=[book]),
        ),
        patch.object(
            agent_tools, "_title_is_common_word", AsyncMock(return_value=is_common)
        ),
    ):
        result = await agent_tools._run_find_books_by_title(
            {"question": _LONG_QUESTION}, _title_ctx()
        )

    assert len(result) == expected_count


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mentioning, total, expected",
    [
        (89, 633, False),
        (308, 633, True),
        (159, 633, True),
        (158, 633, False),
        (0, 0, True),
    ],
)
async def test_title_is_common_word_uses_book_share(mentioning, total, expected):
    from app.services.rag.agent import tools as agent_tools
    from app.db.repositories.pages_repository import PagesRepository

    with (
        patch.object(agent_tools.cache_service, "get", AsyncMock(return_value=None)),
        patch.object(agent_tools.cache_service, "set", AsyncMock()),
        patch.object(
            PagesRepository,
            "count_books_mentioning",
            AsyncMock(return_value=mentioning),
        ),
        patch.object(
            PagesRepository, "count_books_with_text", AsyncMock(return_value=total)
        ),
        patch("app.db.session.async_session_factory", MagicMock()),
    ):
        assert await agent_tools._title_is_common_word("word") is expected


@pytest.mark.asyncio
async def test_title_is_common_word_treats_lookup_failure_as_common():
    from app.services.rag.agent import tools as agent_tools
    from app.db.repositories.pages_repository import PagesRepository

    with (
        patch.object(agent_tools.cache_service, "get", AsyncMock(return_value=None)),
        patch.object(
            PagesRepository,
            "count_books_mentioning",
            AsyncMock(side_effect=TimeoutError("statement timeout")),
        ),
        patch.object(
            PagesRepository, "count_books_with_text", AsyncMock(return_value=633)
        ),
        patch("app.db.session.async_session_factory", MagicMock()),
    ):
        assert await agent_tools._title_is_common_word("word") is True


@pytest.mark.asyncio
async def test_title_is_common_word_uses_cache():
    from app.services.rag.agent import tools as agent_tools
    from app.db.repositories.pages_repository import PagesRepository

    mentioning = AsyncMock()

    async def fake_get(key):
        return 633 if key.endswith(":total") else 89

    with (
        patch.object(agent_tools.cache_service, "get", fake_get),
        patch.object(PagesRepository, "count_books_mentioning", mentioning),
    ):
        assert await agent_tools._title_is_common_word("قۇتادغۇبىلىك") is False
    mentioning.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "question",
    [
        "ئابدۇرېھىم ئۆتكۈرنىڭ «ئىز» ناملىق رومانى",
        "ئابدۇرېھىم ئ\u200dۆتكۈرنىڭ «ئىز» ناملىق رومانىنىڭ باشلىنىشىدىكى شېئىرنىڭ تولۇق تېكىستى نېمە؟",
        "«ئىز» دا قانداق ۋەقەلەر بولىدۇ؟",
        "ئىز رومانىنىڭ باشلىنىشىدىكى شېئىر قايسى؟",
    ],
)
async def test_explicitly_signaled_common_one_word_title_not_dropped(question):
    """Common single-word titles like 'ئىز' must NOT be dropped when explicitly
    signaled via quotes, a strong title indicator, or the book's author."""
    from app.services.rag.agent import tools as agent_tools

    book = {
        "id": "5c60c5a06848",
        "title": "ئىز",
        "author": "ئابدۇرېھىم ئۆتكۈر",
        "volume": None,
    }
    common_check = AsyncMock(return_value=True)
    with (
        patch.object(
            agent_tools,
            "find_books_by_title_in_question",
            AsyncMock(return_value=[book]),
        ),
        patch.object(agent_tools, "_title_is_common_word", common_check),
    ):
        result = await agent_tools._run_find_books_by_title(
            {"question": question}, _title_ctx()
        )

    assert len(result) == 1
    assert result[0]["id"] == "5c60c5a06848"
    common_check.assert_not_awaited()


@pytest.mark.asyncio
async def test_find_books_by_title_fuzzy_fallback_handles_filler_suffix_and_zwj():
    """Fallback matching in _run_find_books_by_title ignores bibliographic filler
    words (ناملىق، رومانى), matches suffixed Uyghur author/title tokens (ئۆتكۈرنىڭ),
    strips ZWJ, and does not falsely match prefix collisions like 'ئىزدىنىش'."""
    from app.services.rag.agent import tools as agent_tools

    ctx = _global_ctx()
    res = MagicMock()
    res.fetchall.return_value = [
        ("5c60c5a06848", "ئىز", "ئابدۇرېھىم ئۆتكۈر", None),
        ("376a0059097a", "ئويغانغان زېمىن", "ئابدۇرېھىم ئۆتكۈر", 1),
        ("b9323a069c0e", "ئىزدىنىش", "زوردۇن سابىر", 1),
        ("b508dd2437c9", "قانلىق ئىز", "مۇھەممەتئېلى ھېلىم", None),
    ]
    ctx.session.execute = AsyncMock(return_value=res)

    with patch.object(
        agent_tools, "find_books_by_title_in_question", AsyncMock(return_value=None)
    ):
        result = await agent_tools._run_find_books_by_title(
            {"question": "ئابدۇرېھىم ئ\u200dۆتكۈرنىڭ «ئىز» ناملىق رومانى"}, ctx
        )

    assert [b["id"] for b in result] == ["5c60c5a06848"]


@pytest.mark.asyncio
async def test_execute_and_record_tool_returns_compact_digest_and_records_full_observation():
    """ADK receives a compact, non-duplicated digest while ctx.tool_observations
    preserves the full payload for context grading and answer synthesis."""
    from app.services.rag.agent.tools import (
        _compact_tool_response_for_agent,
        _execute_and_record_tool,
    )

    ctx = MagicMock()
    ctx.tool_observations = []
    tool_ctx = MagicMock()
    tool_ctx.state = {"query_context": ctx, "observations": []}

    big_summary = "ئۇزۇن مەزمۇن " * 500
    full_summary_res = {
        "ok": True,
        "found_count": 1,
        "context": f"[BookID: b1, Book: قىيامەت, SUMMARY]\n{big_summary}",
        "summaries": [
            {
                "book_id": "b1",
                "title": "قىيامەت",
                "author": "چىنگىز ئايتماتوۋ",
                "volume": None,
                "summary": big_summary,
            }
        ],
    }

    with patch(
        "app.services.rag.agent.tools._dispatch_tool_with_retry",
        AsyncMock(return_value=full_summary_res),
    ):
        agent_digest = await _execute_and_record_tool(
            tool_ctx, "get_book_summary", {"book_ids": ["b1"]}
        )

    # ADK gets compact metadata + short preview (no 2x full summary duplication)
    assert agent_digest["ok"] is True
    assert agent_digest["found_count"] == 1
    assert agent_digest["books"] == [
        {
            "book_id": "b1",
            "title": "قىيامەت",
            "author": "چىنگىز ئايتماتوۋ",
            "volume": None,
        }
    ]
    assert len(agent_digest["summary_preview"]) <= 400
    assert "summaries" not in agent_digest
    assert "context" not in agent_digest

    # Full payload is preserved verbatim on ctx.tool_observations for Answer Agent
    assert len(ctx.tool_observations) == 1
    assert ctx.tool_observations[0]["tool"] == "get_book_summary"
    assert ctx.tool_observations[0]["result"] is full_summary_res

    # Chunk search compaction keeps found_count, top_score, matched_books, and top 8 snippets
    chunks_res = {
        "ok": True,
        "found_count": 12,
        "chunks": [
            {
                "book_id": f"book-{i % 2}",
                "title": "ئانا يۇرت",
                "author": "زوردۇن سابىر",
                "volume": 1,
                "page": i + 1,
                "score": round(0.8 - i * 0.02, 4),
                "text": "پ" * 1500,
            }
            for i in range(12)
        ],
    }
    chunk_digest = _compact_tool_response_for_agent("search_chunks", chunks_res)
    assert chunk_digest["found_count"] == 12
    assert chunk_digest["top_score"] == 0.8
    assert chunk_digest["saturated"] is True
    assert len(chunk_digest["matched_books"]) == 2
    assert len(chunk_digest["top_passages_preview"]) == 8
    assert all(
        len(p["snippet"]) == 350 for p in chunk_digest["top_passages_preview"][:5]
    )
    assert all(
        len(p["snippet"]) == 180 for p in chunk_digest["top_passages_preview"][5:]
    )
