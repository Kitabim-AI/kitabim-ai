import pytest
from unittest.mock import AsyncMock, MagicMock, patch, ANY
from services.worker.jobs.summary_job import summary_job
from app.db.models import Book, Page


@pytest.mark.asyncio
async def test_summary_job_success():
    ctx = {"redis": AsyncMock(), "worker_id": "test_worker"}
    book_id = "test-book"

    # Mock DB Session
    mock_session = AsyncMock()
    mock_session.execute = AsyncMock()
    mock_session.commit = AsyncMock()
    mock_session.add = MagicMock()

    # Mock book model
    mock_book = MagicMock(spec=Book)
    mock_book.id = book_id
    mock_book.title = "Test Book"
    mock_book.author = "Test Author"

    # Mock Page model
    mock_page = MagicMock(spec=Page)
    mock_page.text = "Sample page text."
    mock_page.page_number = 1

    # Mock session execute results
    mock_result_book = MagicMock()
    mock_result_book.scalar_one_or_none.return_value = mock_book

    mock_result_pages = MagicMock()
    mock_result_pages.fetchall.return_value = [(mock_page.text,)]

    async def mock_execute(stmt, *args, **kwargs):
        stmt_str = str(stmt).lower()
        if "from books" in stmt_str:
            return mock_result_book
        elif "from pages" in stmt_str:
            return mock_result_pages
        else:
            return MagicMock()

    mock_session.execute.side_effect = mock_execute

    with (
        patch("app.db.session.async_session_factory") as mock_session_factory,
        patch(
            "services.worker.jobs.summary_job.SystemConfigsRepository.get_value",
            new_callable=AsyncMock,
        ) as mock_get_value,
        patch(
            "services.worker.jobs.summary_job.build_text_chain"
        ) as mock_build_text_chain,
        patch(
            "services.worker.jobs.summary_job.GeminiEmbeddings",
            spec=True,
        ) as mock_embeddings_cls,
        patch(
            "services.worker.jobs.summary_job.BookSummariesRepository",
            spec=True,
        ) as mock_repo_cls,
    ):
        mock_session_factory.return_value.__aenter__.return_value = mock_session

        # Mock system configs
        mock_get_value.side_effect = lambda key, default=None: {
            "rag_gemini_chat_model": "gemini-2.0-flash",
            "embed_gemini_model": "text-embedding-004",
        }.get(key, default)

        # Mock build_text_chain & ainvoke
        mock_chain = AsyncMock()
        mock_chain.ainvoke.return_value = "This is a summary."
        mock_build_text_chain.return_value = mock_chain

        # Mock embeddings
        mock_embed_instance = AsyncMock()
        mock_embed_instance.aembed_documents.return_value = [[0.1, 0.2, 0.3]]
        mock_embeddings_cls.return_value = mock_embed_instance

        # Mock repo
        mock_repo = AsyncMock()
        mock_repo_cls.return_value = mock_repo

        # Run job
        await summary_job(ctx, book_id)

        # Verify build_text_chain was called with correct model
        mock_build_text_chain.assert_called_once_with(
            ANY,  # prompt template
            "gemini-2.0-flash",
            run_name="summary_chain",
        )

        # Verify ainvoke was called with config and timeout_config_key
        mock_chain.ainvoke.assert_called_once_with(
            {
                "title": "Test Book",
                "author": "Test Author",
                "text": "Sample page text.",
            },
            config=ANY,
            timeout_config_key="gemini_summary_timeout",
        )

        # Verify repo upsert
        mock_repo.upsert.assert_called_once_with(
            book_id=book_id,
            summary="This is a summary.",
            embedding=[0.1, 0.2, 0.3],
        )
        mock_session.commit.assert_called_once()


@pytest.mark.asyncio
async def test_summary_job_prefers_dedicated_summary_gemini_model_and_cleans_output():
    ctx = {"redis": AsyncMock(), "worker_id": "test_worker"}
    book_id = "test-book-vol2"

    mock_session = AsyncMock()
    mock_session.commit = AsyncMock()
    mock_session.add = MagicMock()

    mock_book = MagicMock(spec=Book)
    mock_book.id = book_id
    mock_book.title = "ئانا يۇرت"
    mock_book.author = "زوردۇن سابىر"
    mock_book.volume = 2

    mock_result_book = MagicMock()
    mock_result_book.scalar_one_or_none.return_value = mock_book

    mock_result_pages = MagicMock()
    mock_result_pages.fetchall.return_value = [("بەتلەردىكى تېكىست.",)]

    async def mock_execute(stmt, *args, **kwargs):
        stmt_str = str(stmt).lower()
        if "from books" in stmt_str:
            return mock_result_book
        if "from pages" in stmt_str:
            return mock_result_pages
        return MagicMock()

    mock_session.execute.side_effect = mock_execute

    with (
        patch("app.db.session.async_session_factory") as mock_session_factory,
        patch(
            "services.worker.jobs.summary_job.SystemConfigsRepository.get_value",
            new_callable=AsyncMock,
        ) as mock_get_value,
        patch(
            "services.worker.jobs.summary_job.build_text_chain"
        ) as mock_build_text_chain,
        patch(
            "services.worker.jobs.summary_job.GeminiEmbeddings",
            spec=True,
        ) as mock_embeddings_cls,
        patch(
            "services.worker.jobs.summary_job.BookSummariesRepository",
            spec=True,
        ) as mock_repo_cls,
    ):
        mock_session_factory.return_value.__aenter__.return_value = mock_session
        mock_get_value.side_effect = lambda key, default=None: {
            "summary_gemini_model": "gemini-3.7-flash",
            "rag_gemini_chat_model": "gemini-3.1-flash-lite",
            "embed_gemini_model": "gemini-embedding-2",
        }.get(key, default)

        mock_chain = AsyncMock()
        mock_chain.ainvoke.return_value = (
            "تۆۋەندىكىسى سېمانتىك ئىزدەش ئۈچۈن خۇلاسە:\n\n"
            "1. ئومۇمىي بايان (Overview):\nبۇ تارىخىي رومان.\n\n"
            "5. ئاچقۇچلۇق سۆزلەر (Keywords):\nتارىخ، رومان"
        )
        mock_build_text_chain.return_value = mock_chain

        mock_embed_instance = AsyncMock()
        mock_embed_instance.aembed_documents.return_value = [[0.5, 0.6]]
        mock_embeddings_cls.return_value = mock_embed_instance

        mock_repo = AsyncMock()
        mock_repo_cls.return_value = mock_repo

        await summary_job(ctx, book_id)

        mock_build_text_chain.assert_called_once_with(
            ANY,
            "gemini-3.7-flash",
            run_name="summary_chain",
        )
        mock_chain.ainvoke.assert_called_once_with(
            {
                "title": "ئانا يۇرت (Volume 2)",
                "author": "زوردۇن سابىر",
                "text": "بەتلەردىكى تېكىست.",
            },
            config=ANY,
            timeout_config_key="gemini_summary_timeout",
        )
        expected_clean = "1. ئومۇمىي بايان:\nبۇ تارىخىي رومان."
        mock_embed_instance.aembed_documents.assert_called_once_with([expected_clean])
        mock_repo.upsert.assert_called_once_with(
            book_id=book_id,
            summary=expected_clean,
            embedding=[0.5, 0.6],
        )


@pytest.mark.asyncio
async def test_summary_job_empty_response_does_not_touch_existing_generated_at():
    ctx = {"redis": AsyncMock(), "worker_id": "test_worker"}
    book_id = "test-book"

    executed_stmts: list[str] = []
    mock_session = AsyncMock()
    mock_session.commit = AsyncMock()
    mock_session.add = MagicMock()

    mock_book = MagicMock(spec=Book)
    mock_book.id = book_id
    mock_book.title = "Test Book"
    mock_book.author = "Test Author"

    mock_result_book = MagicMock()
    mock_result_book.scalar_one_or_none.return_value = mock_book

    mock_result_pages = MagicMock()
    mock_result_pages.fetchall.return_value = [("Sample page text.",)]

    async def mock_execute(stmt, *args, **kwargs):
        stmt_str = str(stmt).lower()
        executed_stmts.append(stmt_str)
        if "from books" in stmt_str:
            return mock_result_book
        if "from pages" in stmt_str:
            return mock_result_pages
        return MagicMock()

    mock_session.execute.side_effect = mock_execute

    with (
        patch("app.db.session.async_session_factory") as mock_session_factory,
        patch(
            "services.worker.jobs.summary_job.SystemConfigsRepository.get_value",
            new_callable=AsyncMock,
            return_value="gemini-2.0-flash",
        ),
        patch(
            "services.worker.jobs.summary_job.build_text_chain"
        ) as mock_build_text_chain,
        patch(
            "services.worker.jobs.summary_job.BookSummariesRepository",
            spec=True,
        ) as mock_repo_cls,
    ):
        mock_session_factory.return_value.__aenter__.return_value = mock_session

        mock_chain = AsyncMock()
        mock_chain.ainvoke.return_value = "   "
        mock_build_text_chain.return_value = mock_chain

        mock_repo = AsyncMock()
        mock_repo_cls.return_value = mock_repo

        await summary_job(ctx, book_id)

        mock_repo.upsert.assert_not_called()
        assert not any("update book_summaries" in s for s in executed_stmts)


@pytest.mark.asyncio
async def test_summary_job_routes_to_batch_api_when_enabled():
    ctx = {"redis": AsyncMock(), "worker_id": "test_worker"}
    book_id = "test-batch-book"

    mock_session = AsyncMock()
    mock_batch_job = MagicMock()

    with (
        patch("app.db.session.async_session_factory") as mock_session_factory,
        patch(
            "services.worker.jobs.summary_job.SystemConfigsRepository.get_value",
            new_callable=AsyncMock,
        ) as mock_get_value,
        patch(
            "services.worker.jobs.summary_job.submit_batch_summary_job",
            new_callable=AsyncMock,
            return_value=[mock_batch_job],
        ) as mock_submit_batch,
        patch(
            "services.worker.jobs.summary_job.build_text_chain"
        ) as mock_build_text_chain,
    ):
        mock_session_factory.return_value.__aenter__.return_value = mock_session
        mock_get_value.side_effect = lambda key, default=None: {
            "summary_batch_enabled": "true",
        }.get(key, default)

        await summary_job(ctx, book_id, force=True)

        mock_submit_batch.assert_awaited_once_with(mock_session, [book_id], force=True)
        mock_build_text_chain.assert_not_called()


@pytest.mark.asyncio
async def test_summary_job_skips_when_already_in_latest_format_unless_forced():
    ctx = {"redis": AsyncMock(), "worker_id": "test_worker"}
    book_id = "already-latest-book"

    latest_summary = (
        "1. ئومۇمىي بايان:\nتولۇق بايان.\n\n"
        "2. تەپسىلىي مەزمۇنى:\nتەپسىلىي ۋەقەلىك.\n\n"
        "3. ئاساسلىق ئىدىيە ۋە تېمىلار:\n- **ئىدىيە:** تەھلىل."
    )

    mock_session = AsyncMock()
    mock_existing_res = MagicMock()
    mock_existing_res.first.return_value = (
        latest_summary,
        "1. Overview:\nFull overview.",
    )
    mock_session.execute.return_value = mock_existing_res

    with (
        patch("app.db.session.async_session_factory") as mock_session_factory,
        patch(
            "services.worker.jobs.summary_job.SystemConfigsRepository.get_value",
            new_callable=AsyncMock,
            return_value="true",
        ),
        patch(
            "services.worker.jobs.summary_job.submit_batch_summary_job",
            new_callable=AsyncMock,
        ) as mock_submit_batch,
        patch(
            "services.worker.jobs.summary_job.build_text_chain"
        ) as mock_build_text_chain,
    ):
        mock_session_factory.return_value.__aenter__.return_value = mock_session

        await summary_job(ctx, book_id, force=False)

        mock_submit_batch.assert_not_called()
        mock_build_text_chain.assert_not_called()


@pytest.mark.asyncio
async def test_summary_job_online_runs_pass2_polish_and_translate_when_enabled():
    ctx = {"redis": AsyncMock(), "worker_id": "test_worker"}
    book_id = "online-polish-book"

    mock_session = AsyncMock()
    mock_session.commit = AsyncMock()

    mock_book = MagicMock(spec=Book)
    mock_book.id = book_id
    mock_book.title = "ئىز"
    mock_book.title_en = None
    mock_book.author = "ئابدۇرېھىم ئۆتكۈر"
    mock_book.author_en = None
    mock_book.volume = None

    async def mock_execute(stmt, *args, **kwargs):
        stmt_str = str(stmt).lower()
        if "from book_summaries" in stmt_str:
            res = MagicMock()
            res.first.return_value = None
            return res
        if "from books" in stmt_str:
            res = MagicMock()
            res.scalar_one_or_none.return_value = mock_book
            return res
        if "from pages" in stmt_str:
            res = MagicMock()
            res.fetchall.return_value = [("تارىخىي ۋەقەلىك.",)]
            return res
        return MagicMock()

    mock_session.execute.side_effect = mock_execute

    with (
        patch("app.db.session.async_session_factory") as mock_session_factory,
        patch(
            "services.worker.jobs.summary_job.SystemConfigsRepository.get_value",
            new_callable=AsyncMock,
        ) as mock_get_value,
        patch(
            "services.worker.jobs.summary_job.build_text_chain"
        ) as mock_build_text_chain,
        patch(
            "services.worker.jobs.summary_job.polish_and_translate_summary_online",
            new_callable=AsyncMock,
        ) as mock_polish,
        patch(
            "services.worker.jobs.summary_job.GeminiEmbeddings",
            spec=True,
        ) as mock_embeddings_cls,
        patch(
            "services.worker.jobs.summary_job.BookSummariesRepository",
            spec=True,
        ) as mock_repo_cls,
    ):
        mock_session_factory.return_value.__aenter__.return_value = mock_session
        mock_get_value.side_effect = lambda key, default=None: {
            "summary_batch_enabled": "false",
            "summary_editor_enabled": "true",
            "summary_gemini_model": "gemini-3.7-flash",
            "embed_gemini_model": "gemini-embedding-2",
        }.get(key, default)

        mock_chain = AsyncMock()
        mock_chain.ainvoke.return_value = "1. ئومۇمىي بايان:\nدەسلەپكى قوليازما."
        mock_build_text_chain.return_value = mock_chain

        mock_polish.return_value = (
            "1. ئومۇمىي بايان:\nتەھرىرلەنگەن راۋان ئۇيغۇرچە.",
            "1. Overview:\nSmooth polished English translation.",
            "Footprints",
            "Abdurehim Ötkür",
        )

        mock_embed_instance = AsyncMock()
        mock_embed_instance.aembed_documents.return_value = [[0.5, 0.6]]
        mock_embeddings_cls.return_value = mock_embed_instance

        mock_repo = AsyncMock()
        mock_repo_cls.return_value = mock_repo

        await summary_job(ctx, book_id)

        mock_polish.assert_awaited_once()
        mock_embed_instance.aembed_documents.assert_awaited_once_with(
            ["1. ئومۇمىي بايان:\nتەھرىرلەنگەن راۋان ئۇيغۇرچە."]
        )
        mock_repo.upsert.assert_called_once_with(
            book_id=book_id,
            summary="1. ئومۇمىي بايان:\nتەھرىرلەنگەن راۋان ئۇيغۇرچە.",
            summary_en="1. Overview:\nSmooth polished English translation.",
            embedding=[0.5, 0.6],
        )
        executed_sql = [
            str(call.args[0]).lower() for call in mock_session.execute.call_args_list
        ]
        assert any(
            "update books set" in sql and "title_en=" in sql and "author_en=" in sql
            for sql in executed_sql
        )
