import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.db.models import BatchSummaryJob, Book
from app.services.batch_summary_service import (
    poll_and_process_batch_summary_jobs,
    submit_batch_summary_job,
)


def _make_scalars_result(rows):
    res = MagicMock()
    scalars = MagicMock()
    scalars.all.return_value = rows
    res.scalars.return_value = scalars
    return res


@pytest.mark.asyncio
async def test_submit_batch_summary_job_bundles_books_and_skips_in_flight():
    mock_session = AsyncMock()
    mock_session.add = MagicMock()
    mock_session.commit = AsyncMock()

    active_job = MagicMock(spec=BatchSummaryJob)
    active_job.book_ids = ["book_in_flight"]

    book_a = MagicMock(spec=Book)
    book_a.id = "book_a"
    book_a.title = "ئانا يۇرت"
    book_a.author = "زوردۇن سابىر"
    book_a.volume = 1

    book_b = MagicMock(spec=Book)
    book_b.id = "book_b"
    book_b.title = "ئىز"
    book_b.author = "ئابدۇرېھىم ئۆتكۈر"
    book_b.volume = None

    async def _fake_execute(stmt, *args, **kwargs):
        sql = str(stmt).lower()
        if "from batch_summary_jobs" in sql:
            return _make_scalars_result([active_job])
        if "from books" in sql:
            res = MagicMock()
            # First book lookup -> book_a, second -> book_b
            res.scalar_one_or_none.side_effect = None
            if not hasattr(_fake_execute, "book_idx"):
                _fake_execute.book_idx = 0
            b = [book_a, book_b][_fake_execute.book_idx]
            _fake_execute.book_idx += 1
            res.scalar_one_or_none.return_value = b
            return res
        if "from pages" in sql:
            res = MagicMock()
            res.fetchall.return_value = [("بىرىنچى بەت تېكىستى.",), ("ئىككىنچى بەت.",)]
            return res
        return MagicMock()

    mock_session.execute.side_effect = _fake_execute

    with (
        patch(
            "app.services.batch_summary_service.SystemConfigsRepository"
        ) as mock_cfg_cls,
        patch("app.services.batch_summary_service.storage") as mock_storage,
        patch("app.services.batch_summary_service._get_genai_client") as mock_client_fn,
    ):
        mock_cfg = AsyncMock()
        mock_cfg.get_value.side_effect = lambda key, default=None: {
            "summary_gemini_model": "models/gemini-3.7-flash",
            "summary_max_chars": "3000000",
        }.get(key, default)
        mock_cfg_cls.return_value = mock_cfg

        mock_storage.upload_bytes = AsyncMock()
        mock_storage.get_gs_uri.return_value = (
            "gs://bucket/batch_summary/inputs/job1.jsonl"
        )

        mock_client = MagicMock()
        mock_uploaded = MagicMock()
        mock_uploaded.name = "files/summary_req_123"
        mock_client.files.upload.return_value = mock_uploaded

        mock_batch = MagicMock()
        mock_batch.name = "batches/summary_999"
        mock_client.batches.create.return_value = mock_batch
        mock_client_fn.return_value = mock_client

        jobs = await submit_batch_summary_job(
            mock_session, ["book_in_flight", "book_a", "book_b", "book_a"]
        )

        assert len(jobs) == 1
        job = jobs[0]
        assert job.book_ids == ["book_a", "book_b"]
        assert job.total_books == 2
        assert job.status == "submitted"
        assert job.gemini_batch_id == "batches/summary_999"

        mock_storage.upload_bytes.assert_called_once()
        mock_client.files.upload.assert_called_once()
        mock_client.batches.create.assert_called_once_with(
            model="gemini-3.7-flash",
            src="files/summary_req_123",
        )

        jsonl_bytes = mock_storage.upload_bytes.call_args.args[0]
        lines = [json.loads(ln) for ln in jsonl_bytes.decode("utf-8").splitlines()]
        assert len(lines) == 2
        assert lines[0]["custom_id"] == "book_book_a"
        assert lines[0]["key"] == "book_book_a"
        assert (
            "ئانا يۇرت (Volume 1)"
            in lines[0]["request"]["contents"][0]["parts"][0]["text"]
        )
        assert lines[1]["custom_id"] == "book_book_b"


@pytest.mark.asyncio
async def test_submit_batch_summary_job_force_supersedes_existing_single_book_job():
    mock_session = AsyncMock()
    mock_session.add = MagicMock()
    mock_session.flush = AsyncMock()
    mock_session.commit = AsyncMock()

    old_job = MagicMock(spec=BatchSummaryJob)
    old_job.id = "old_job_1"
    old_job.gemini_batch_id = "batches/old_111"
    old_job.book_ids = ["book_a"]
    old_job.status = "running"

    book_a = MagicMock(spec=Book)
    book_a.id = "book_a"
    book_a.title = "Test Book"
    book_a.author = "Author"
    book_a.volume = None

    async def _fake_execute(stmt, *args, **kwargs):
        sql = str(stmt).lower()
        if "from batch_summary_jobs" in sql:
            return _make_scalars_result([old_job])
        if "from books" in sql:
            res = MagicMock()
            res.scalar_one_or_none.return_value = book_a
            return res
        if "from pages" in sql:
            res = MagicMock()
            res.fetchall.return_value = [("Sample text.",)]
            return res
        return MagicMock()

    mock_session.execute.side_effect = _fake_execute

    with (
        patch(
            "app.services.batch_summary_service.SystemConfigsRepository"
        ) as mock_cfg_cls,
        patch("app.services.batch_summary_service.storage") as mock_storage,
        patch("app.services.batch_summary_service._get_genai_client") as mock_client_fn,
    ):
        mock_cfg = AsyncMock()
        mock_cfg.get_value.side_effect = lambda key, default=None: {
            "summary_gemini_model": "gemini-3.7-flash",
        }.get(key, default)
        mock_cfg_cls.return_value = mock_cfg

        mock_storage.upload_bytes = AsyncMock()
        mock_storage.get_gs_uri.return_value = "gs://bucket/in.jsonl"

        mock_client = MagicMock()
        mock_client.files.upload.return_value = MagicMock(name="files/f1")
        mock_client.batches.create.return_value = MagicMock(name="batches/new_222")
        mock_client.batches.create.return_value.name = "batches/new_222"
        mock_client_fn.return_value = mock_client

        jobs = await submit_batch_summary_job(mock_session, ["book_a"], force=True)

        assert old_job.status == "cancelled"
        mock_client.batches.cancel.assert_called_once_with(name="batches/old_111")
        assert len(jobs) == 1
        assert jobs[0].gemini_batch_id == "batches/new_222"


@pytest.mark.asyncio
async def test_poll_and_process_batch_summary_jobs_succeeded_cleans_embeds_and_upserts():
    mock_session = AsyncMock()
    mock_session.commit = AsyncMock()

    job = MagicMock(spec=BatchSummaryJob)
    job.id = "job_ok"
    job.gemini_batch_id = "batches/sum_ok"
    job.book_ids = ["book_1", "book_2"]
    job.status = "running"
    job.created_at = datetime.now(timezone.utc) - timedelta(minutes=15)
    job.gcs_output_uri = None

    mock_session.execute.return_value = _make_scalars_result([job])

    output_lines = [
        json.dumps(
            {
                "key": "book_book_1",
                "response": {
                    "candidates": [
                        {
                            "finishReason": "STOP",
                            "content": {
                                "parts": [
                                    {"thought": True, "text": "internal thought"},
                                    {
                                        "text": (
                                            "تۆۋەندىكىسى سېمانتىك ئىزدەش ئۈچۈن خۇلاسە:\n\n"
                                            "1. ئومۇمىي بايان (Overview):\nبىرىنچى كىتاب خۇلاسىسى."
                                        )
                                    },
                                ]
                            },
                        }
                    ]
                },
            }
        ),
        json.dumps(
            {
                "custom_id": "book_book_2",
                "response": {
                    "candidates": [
                        {
                            "finishReason": "STOP",
                            "content": {
                                "parts": [
                                    {
                                        "text": "1. ئومۇمىي بايان:\nئىككىنچى كىتاب خۇلاسىسى."
                                    }
                                ]
                            },
                        }
                    ]
                },
            }
        ),
    ]
    jsonl_payload = "\n".join(output_lines).encode("utf-8")

    with (
        patch(
            "app.services.batch_summary_service.SystemConfigsRepository"
        ) as mock_cfg_cls,
        patch("app.services.batch_summary_service._get_genai_client") as mock_client_fn,
        patch("app.services.batch_summary_service.GeminiEmbeddings") as mock_embed_cls,
        patch(
            "app.services.batch_summary_service.BookSummariesRepository"
        ) as mock_repo_cls,
        patch("app.services.batch_summary_service.cache_service") as mock_cache,
    ):
        mock_cfg = AsyncMock()
        mock_cfg.get_value.side_effect = lambda key, default=None: {
            "summary_batch_timeout_hours": "24",
            "embed_gemini_model": "gemini-embedding-2",
        }.get(key, default)
        mock_cfg_cls.return_value = mock_cfg

        mock_client = MagicMock()
        batch_info = MagicMock()
        batch_info.state = "JOB_STATE_SUCCEEDED"
        batch_info.dest = MagicMock(file_name="files/out_123", gcs_uri=None)
        mock_client.batches.get.return_value = batch_info
        mock_client.files.download.return_value = jsonl_payload
        mock_client_fn.return_value = mock_client

        mock_embed_inst = AsyncMock()
        mock_embed_inst.aembed_documents.return_value = [[0.1, 0.2], [0.3, 0.4]]
        mock_embed_cls.return_value = mock_embed_inst

        mock_repo = AsyncMock()
        mock_repo_cls.return_value = mock_repo
        mock_cache.delete_pattern = AsyncMock()

        processed = await poll_and_process_batch_summary_jobs(mock_session)

        assert processed == 1
        assert job.status == "succeeded"
        assert job.processed_books == 2
        assert job.gcs_output_uri == "files/out_123"

        mock_embed_inst.aembed_documents.assert_called_once_with(
            [
                "1. ئومۇمىي بايان:\nبىرىنچى كىتاب خۇلاسىسى.",
                "1. ئومۇمىي بايان:\nئىككىنچى كىتاب خۇلاسىسى.",
            ]
        )
        assert mock_repo.upsert.await_count == 2
        mock_repo.upsert.assert_any_await(
            book_id="book_1",
            summary="1. ئومۇمىي بايان:\nبىرىنچى كىتاب خۇلاسىسى.",
            embedding=[0.1, 0.2],
        )
        mock_repo.upsert.assert_any_await(
            book_id="book_2",
            summary="1. ئومۇمىي بايان:\nئىككىنچى كىتاب خۇلاسىسى.",
            embedding=[0.3, 0.4],
        )
        mock_cache.delete_pattern.assert_awaited_once_with("rag:summary_search:*")


@pytest.mark.asyncio
async def test_poll_and_process_batch_summary_jobs_timeout_increments_retry():
    executed_sql: list[str] = []
    mock_session = AsyncMock()
    mock_session.commit = AsyncMock()

    job = MagicMock(spec=BatchSummaryJob)
    job.id = "job_stale"
    job.gemini_batch_id = "batches/sum_stale"
    job.book_ids = ["book_1"]
    job.status = "submitted"
    job.created_at = datetime.now(timezone.utc) - timedelta(hours=30)

    async def _fake_execute(stmt, *args, **kwargs):
        sql = str(stmt)
        executed_sql.append(sql)
        if "FROM batch_summary_jobs" in sql:
            return _make_scalars_result([job])
        return MagicMock()

    mock_session.execute.side_effect = _fake_execute

    with (
        patch(
            "app.services.batch_summary_service.SystemConfigsRepository"
        ) as mock_cfg_cls,
        patch("app.services.batch_summary_service._get_genai_client") as mock_client_fn,
    ):
        mock_cfg = AsyncMock()
        mock_cfg.get_value.return_value = "24"
        mock_cfg_cls.return_value = mock_cfg

        processed = await poll_and_process_batch_summary_jobs(mock_session)

        assert processed == 1
        assert job.status == "failed"
        assert "timed out" in (job.error or "")
        mock_client_fn.return_value.batches.get.assert_not_called()
        assert any("summary_retry_count" in s for s in executed_sql)


@pytest.mark.asyncio
async def test_poll_and_process_batch_summary_jobs_partial_failure_ingests_valid_and_retries_failed():
    mock_session = AsyncMock()
    mock_session.commit = AsyncMock()

    job = MagicMock(spec=BatchSummaryJob)
    job.id = "job_partial"
    job.gemini_batch_id = "batches/sum_partial"
    job.book_ids = ["book_ok", "book_blocked"]
    job.status = "running"
    job.created_at = datetime.now(timezone.utc) - timedelta(minutes=10)
    job.gcs_output_uri = None

    mock_session.execute.return_value = _make_scalars_result([job])

    output_lines = [
        json.dumps(
            {
                "key": "book_book_ok",
                "response": {
                    "candidates": [
                        {
                            "finishReason": "STOP",
                            "content": {
                                "parts": [
                                    {
                                        "text": "1. ئومۇمىي بايان:\nتەپسىلىي خۇلاسە تېكىستى."
                                    }
                                ]
                            },
                        }
                    ]
                },
            }
        ),
        json.dumps(
            {
                "key": "book_book_blocked",
                "response": {
                    "candidates": [
                        {
                            "finishReason": "SAFETY",
                            "content": {"parts": []},
                        }
                    ]
                },
            }
        ),
    ]
    jsonl_payload = "\n".join(output_lines).encode("utf-8")

    with (
        patch(
            "app.services.batch_summary_service.SystemConfigsRepository"
        ) as mock_cfg_cls,
        patch("app.services.batch_summary_service._get_genai_client") as mock_client_fn,
        patch("app.services.batch_summary_service.GeminiEmbeddings") as mock_embed_cls,
        patch(
            "app.services.batch_summary_service.BookSummariesRepository"
        ) as mock_repo_cls,
        patch("app.services.batch_summary_service.cache_service") as mock_cache,
    ):
        mock_cfg = AsyncMock()
        mock_cfg.get_value.side_effect = lambda key, default=None: {
            "summary_batch_timeout_hours": "24",
            "embed_gemini_model": "gemini-embedding-2",
        }.get(key, default)
        mock_cfg_cls.return_value = mock_cfg

        mock_client = MagicMock()
        batch_info = MagicMock()
        batch_info.state = "JOB_STATE_SUCCEEDED"
        batch_info.dest = MagicMock(file_name="files/out_partial", gcs_uri=None)
        mock_client.batches.get.return_value = batch_info
        mock_client.files.download.return_value = jsonl_payload
        mock_client_fn.return_value = mock_client

        mock_embed_inst = AsyncMock()
        mock_embed_inst.aembed_documents.return_value = [[0.9, 0.8]]
        mock_embed_cls.return_value = mock_embed_inst

        mock_repo = AsyncMock()
        mock_repo_cls.return_value = mock_repo
        mock_cache.delete_pattern = AsyncMock()

        processed = await poll_and_process_batch_summary_jobs(mock_session)

        assert processed == 1
        assert job.status == "succeeded"
        assert job.processed_books == 1
        assert "1/2 book(s) failed" in (job.error or "")
        mock_repo.upsert.assert_awaited_once_with(
            book_id="book_ok",
            summary="1. ئومۇمىي بايان:\nتەپسىلىي خۇلاسە تېكىستى.",
            embedding=[0.9, 0.8],
        )


@pytest.mark.asyncio
async def test_submit_batch_summary_job_force_trims_multi_book_in_flight_job():
    mock_session = AsyncMock()
    mock_session.add = MagicMock()
    mock_session.flush = AsyncMock()
    mock_session.commit = AsyncMock()

    multi_job = MagicMock(spec=BatchSummaryJob)
    multi_job.id = "multi_job_1"
    multi_job.gemini_batch_id = "batches/multi_111"
    multi_job.book_ids = ["book_a", "book_b"]
    multi_job.total_books = 2
    multi_job.status = "running"

    book_a = MagicMock(spec=Book)
    book_a.id = "book_a"
    book_a.title = "Test Book"
    book_a.author = "Author"
    book_a.volume = None

    async def _fake_execute(stmt, *args, **kwargs):
        sql = str(stmt).lower()
        if "from batch_summary_jobs" in sql:
            return _make_scalars_result([multi_job])
        if "from books" in sql:
            res = MagicMock()
            res.scalar_one_or_none.return_value = book_a
            return res
        if "from pages" in sql:
            res = MagicMock()
            res.fetchall.return_value = [("Sample text.",)]
            return res
        return MagicMock()

    mock_session.execute.side_effect = _fake_execute

    with (
        patch(
            "app.services.batch_summary_service.SystemConfigsRepository"
        ) as mock_cfg_cls,
        patch("app.services.batch_summary_service.storage") as mock_storage,
        patch("app.services.batch_summary_service._get_genai_client") as mock_client_fn,
    ):
        mock_cfg = AsyncMock()
        mock_cfg.get_value.return_value = "gemini-3.7-flash"
        mock_cfg_cls.return_value = mock_cfg

        mock_storage.upload_bytes = AsyncMock()
        mock_storage.get_gs_uri.return_value = "gs://bucket/in.jsonl"

        mock_client = MagicMock()
        mock_client.files.upload.return_value = MagicMock(name="files/f1")
        mock_client.batches.create.return_value = MagicMock()
        mock_client.batches.create.return_value.name = "batches/new_333"
        mock_client_fn.return_value = mock_client

        jobs = await submit_batch_summary_job(mock_session, ["book_a"], force=True)

        # Multi-book job stays running for book_b; book_a is removed without cancelling the whole batch
        assert multi_job.status == "running"
        assert multi_job.book_ids == ["book_b"]
        assert multi_job.total_books == 1
        mock_client.batches.cancel.assert_not_called()
        assert len(jobs) == 1
        assert jobs[0].book_ids == ["book_a"]


def test_is_latest_book_summary_format_distinguishes_latest_and_legacy_formats():
    from app.services.library_showcase_service import is_latest_book_summary_format

    latest_4_sec = (
        "1. ئومۇمىي بايان:\nبۇ تارىخىي رومان.\n\n"
        "2. تەپسىلىي مەزمۇنى:\nئەسەرنىڭ تولۇق ۋەقەلىكى.\n\n"
        "3. ئاساسلىق ئىدىيە ۋە تېمىلار:\n- **ۋەتەنپەرۋەرلىك:** چوڭقۇر تەسۋىرلەنگەن.\n\n"
        "4. مۇھىم شەخسلەر:\n- **سادىر پالۋان:** باش قەھرىمان."
    )
    latest_3_sec_no_people = (
        "1. ئومۇمىي بايان:\nئىلمىي ئەسەر.\n\n"
        "2. تەپسىلىي مەزمۇنى:\nبابلار بويىچە مەزمۇنى.\n\n"
        "3. ئاساسلىق ئىدىلەر ۋە تېمىلار:\n- **ئىلىم-پەن:** ئاساسىي نۇقتا."
    )
    legacy_7_sec = (
        "1. تۈرى (Domain):\nتارىخ\n\n"
        "2. ئومومى بايان (Overview):\nقىسقىچە مەزمۇن.\n\n"
        "3. ئاساسلىق ئۇقۇم ۋە تېمىلار (Concepts & Themes):\nتارىخ\n\n"
        "7. ئاچقۇچلۇق سۆزلەر (Keywords):\nتارىخ"
    )
    legacy_cleaned = (
        "1. ئومۇمىي بايان:\nقىسقىچە مەزمۇن.\n\n"
        "2. ئاساسلىق ئۇقۇم ۋە تېمىلار:\nتېمىلار.\n\n"
        "3. مۇھىم شەخسلەر:\nشەخسلەر."
    )

    assert is_latest_book_summary_format(latest_4_sec) is True
    assert is_latest_book_summary_format(latest_3_sec_no_people) is True
    assert is_latest_book_summary_format(legacy_7_sec) is False
    assert is_latest_book_summary_format(legacy_cleaned) is False
    assert is_latest_book_summary_format("Plain unstructured prose summary.") is False
    assert is_latest_book_summary_format("") is False
    assert is_latest_book_summary_format(None) is False


@pytest.mark.asyncio
async def test_submit_batch_summary_job_skips_books_already_in_latest_format():
    mock_session = AsyncMock()
    mock_session.add = MagicMock()
    mock_session.commit = AsyncMock()

    latest_summary = (
        "1. ئومۇمىي بايان:\nبىرىنچى كىتاب.\n\n"
        "2. تەپسىلىي مەزمۇنى:\nتەپسىلاتى.\n\n"
        "3. ئاساسلىق ئىدىيە ۋە تېمىلار:\n- **تېما:** چۈشەندۈرۈش."
    )
    legacy_summary = (
        "1. تۈرى (Domain):\nتارىخ\n\n" "2. ئومۇمىي بايان (Overview):\nكونا خۇلاسە."
    )

    book_legacy = MagicMock(spec=Book)
    book_legacy.id = "book_legacy"
    book_legacy.title = "Legacy Book"
    book_legacy.author = "Author"
    book_legacy.volume = None

    async def _fake_execute(stmt, *args, **kwargs):
        sql = str(stmt).lower()
        if "from batch_summary_jobs" in sql:
            return _make_scalars_result([])
        if "from book_summaries" in sql:
            res = MagicMock()
            res.fetchall.return_value = [
                ("book_latest", latest_summary),
                ("book_legacy", legacy_summary),
            ]
            return res
        if "from books" in sql:
            res = MagicMock()
            res.scalar_one_or_none.return_value = book_legacy
            return res
        if "from pages" in sql:
            res = MagicMock()
            res.fetchall.return_value = [("بەت تېكىستى.",)]
            return res
        return MagicMock()

    mock_session.execute.side_effect = _fake_execute

    with (
        patch(
            "app.services.batch_summary_service.SystemConfigsRepository"
        ) as mock_cfg_cls,
        patch("app.services.batch_summary_service.storage") as mock_storage,
        patch("app.services.batch_summary_service._get_genai_client") as mock_client_fn,
    ):
        mock_cfg = AsyncMock()
        mock_cfg.get_value.side_effect = lambda key, default=None: {
            "summary_gemini_model": "gemini-3.8-flash",
            "summary_max_chars": "3000000",
        }.get(key, default)
        mock_cfg_cls.return_value = mock_cfg

        mock_storage.upload_bytes = AsyncMock()
        mock_storage.get_gs_uri.return_value = "gs://bucket/in.jsonl"

        mock_client = MagicMock()
        mock_client.files.upload.return_value = MagicMock(name="files/f_legacy")
        mock_client.batches.create.return_value = MagicMock()
        mock_client.batches.create.return_value.name = "batches/legacy_only"
        mock_client_fn.return_value = mock_client

        jobs = await submit_batch_summary_job(
            mock_session, ["book_latest", "book_legacy"], force=False
        )

        assert len(jobs) == 1
        assert jobs[0].book_ids == ["book_legacy"]
        jsonl_bytes = mock_storage.upload_bytes.call_args.args[0]
        lines = [json.loads(ln) for ln in jsonl_bytes.decode("utf-8").splitlines()]
        assert len(lines) == 1
        assert lines[0]["custom_id"] == "book_book_legacy"


def test_build_summary_editor_response_schema_orders_ug_before_en():
    from app.services.batch_summary_service import build_summary_editor_response_schema

    schema = build_summary_editor_response_schema()
    assert list(schema.properties.keys()) == [
        "summary_ug",
        "summary_en",
        "title_en",
        "author_en",
    ]
    assert schema.property_ordering == [
        "summary_ug",
        "summary_en",
        "title_en",
        "author_en",
    ]
    assert schema.required == ["summary_ug", "summary_en"]


def test_parse_polished_summary_bundle_extracts_metadata_fields():
    from app.services.batch_summary_service import parse_polished_summary_bundle

    long_ug = "1. ئومۇمىي بايان:\n" + ("راۋان ئۇيغۇرچە خۇلاسە. " * 15)
    long_en = "1. Overview:\n" + ("Smooth polished English summary. " * 10)
    raw = json.dumps(
        {
            "summary_ug": long_ug,
            "summary_en": long_en,
            "title_en": "  Footprints  ",
            "author_en": "Unknown",
        },
        ensure_ascii=False,
    )
    ug, en, title_en, author_en = parse_polished_summary_bundle(raw)
    assert ug == long_ug.strip()
    assert en == long_en.strip()
    assert title_en == "Footprints"
    assert author_en is None


def test_parse_polished_summary_payload_handles_valid_and_fenced_json():
    from app.services.batch_summary_service import parse_polished_summary_payload

    long_ug = "1. ئومۇمىي بايان:\n" + ("راۋان ئۇيغۇرچە خۇلاسە. " * 15)
    long_en = "1. Overview:\n" + ("Smooth polished English summary. " * 10)
    fenced = (
        "```json\n"
        + json.dumps(
            {
                "summary_ug": long_ug,
                "summary_en": long_en,
            },
            ensure_ascii=False,
        )
        + "\n```"
    )
    ug, en = parse_polished_summary_payload(fenced)
    assert ug == long_ug.strip()
    assert en == long_en.strip()

    ug2, en2 = parse_polished_summary_payload(json.dumps({"summary_ug": long_ug}))
    assert ug2 == long_ug.strip()
    assert en2 is None

    # Reject placeholder ellipses and reasoning leaks
    assert parse_polished_summary_payload(
        '{"summary_ug": "...", "summary_en": "..."}'
    ) == (None, None)
    assert parse_polished_summary_payload(
        json.dumps(
            {
                "summary_ug": "...Wait no! Do not include any extra text outside of the JSON "
                + long_ug,
                "summary_en": long_en,
            }
        )
    ) == (None, long_en.strip())

    assert parse_polished_summary_payload("not json") == (None, None)


@pytest.mark.asyncio
async def test_submit_batch_summary_polish_job_uses_editor_model_and_stage_polish():
    from app.services.batch_summary_service import submit_batch_summary_polish_job

    mock_session = AsyncMock()
    mock_session.add = MagicMock()
    mock_session.commit = AsyncMock()

    book = MagicMock(spec=Book)
    book.id = "book_p1"
    book.title = "ئانا يۇرت"
    book.author = "زوردۇن سابىر"
    book.volume = 1

    async def _fake_execute(stmt, *args, **kwargs):
        if "from books" in str(stmt).lower():
            res = MagicMock()
            res.scalar_one_or_none.return_value = book
            return res
        return MagicMock()

    mock_session.execute.side_effect = _fake_execute

    with (
        patch(
            "app.services.batch_summary_service.SystemConfigsRepository"
        ) as mock_cfg_cls,
        patch("app.services.batch_summary_service.storage") as mock_storage,
        patch("app.services.batch_summary_service._get_genai_client") as mock_client_fn,
    ):
        mock_cfg = AsyncMock()
        mock_cfg.get_value.side_effect = lambda key, default=None: {
            "summary_editor_model": "gemini-4-carbon",
        }.get(key, default)
        mock_cfg_cls.return_value = mock_cfg

        mock_storage.upload_bytes = AsyncMock()
        mock_storage.get_gs_uri.return_value = "gs://bucket/polish/in.jsonl"

        mock_client = MagicMock()
        mock_uploaded = MagicMock()
        mock_uploaded.name = "files/polish_req_1"
        mock_client.files.upload.return_value = mock_uploaded
        mock_batch = MagicMock()
        mock_batch.name = "batches/polish_1"
        mock_client.batches.create.return_value = mock_batch
        mock_client_fn.return_value = mock_client

        jobs = await submit_batch_summary_polish_job(
            mock_session, [("book_p1", "1. ئومۇمىي بايان:\nدەسلەپكى خۇلاسە.")]
        )

        assert len(jobs) == 1
        assert jobs[0].stage == "polish"
        assert jobs[0].book_ids == ["book_p1"]
        assert mock_client.batches.create.call_args.kwargs["model"] == "gemini-4-carbon"

        jsonl_bytes = mock_storage.upload_bytes.call_args.args[0]
        entry = json.loads(jsonl_bytes.decode("utf-8"))
        gen_cfg = entry["request"]["generationConfig"]
        assert gen_cfg["responseMimeType"] == "application/json"
        assert gen_cfg["responseSchema"]["propertyOrdering"] == [
            "summary_ug",
            "summary_en",
            "title_en",
            "author_en",
        ]
        assert gen_cfg["thinkingConfig"]["thinkingLevel"] == "LOW"


@pytest.mark.asyncio
async def test_poll_draft_chains_to_polish_when_editor_enabled():
    mock_session = AsyncMock()
    mock_session.commit = AsyncMock()

    job = MagicMock(spec=BatchSummaryJob)
    job.id = "draft-job-1"
    job.gemini_batch_id = "batches/draft_1"
    job.book_ids = ["book_c1"]
    job.status = "submitted"
    job.stage = "draft"
    job.created_at = datetime.now(timezone.utc) - timedelta(minutes=10)

    mock_session.execute.return_value = _make_scalars_result([job])

    output_jsonl = json.dumps(
        {
            "custom_id": "book_book_c1",
            "response": {
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {
                            "parts": [{"text": "1. ئومۇمىي بايان:\nدەسلەپكى قوليازما."}]
                        },
                    }
                ]
            },
        },
        ensure_ascii=False,
    ).encode("utf-8")

    with (
        patch(
            "app.services.batch_summary_service.SystemConfigsRepository"
        ) as mock_cfg_cls,
        patch("app.services.batch_summary_service._get_genai_client") as mock_client_fn,
        patch(
            "app.services.batch_summary_service.submit_batch_summary_polish_job",
            new_callable=AsyncMock,
        ) as mock_submit_polish,
        patch("app.services.batch_summary_service.GeminiEmbeddings") as mock_embed_cls,
        patch(
            "app.services.batch_summary_service.BookSummariesRepository"
        ) as mock_repo_cls,
    ):
        mock_cfg = AsyncMock()
        mock_cfg.get_value.side_effect = lambda key, default=None: {
            "summary_batch_timeout_hours": "24",
            "embed_gemini_model": "gemini-embedding-2",
            "summary_editor_enabled": "true",
        }.get(key, default)
        mock_cfg_cls.return_value = mock_cfg

        mock_client = MagicMock()
        mock_info = MagicMock()
        mock_info.state = "JOB_STATE_SUCCEEDED"
        mock_info.dest = MagicMock(file_name="files/draft_out_1", gcs_uri=None)
        mock_client.batches.get.return_value = mock_info
        mock_client.files.download.return_value = output_jsonl
        mock_client_fn.return_value = mock_client

        mock_submit_polish.return_value = [MagicMock(id="polish-job-1")]

        processed = await poll_and_process_batch_summary_jobs(mock_session)

        assert processed == 1
        assert job.status == "succeeded"
        mock_submit_polish.assert_awaited_once_with(
            mock_session, [("book_c1", "1. ئومۇمىي بايان:\nدەسلەپكى قوليازما.")]
        )
        # Should NOT waste an embedding call on the unpolished draft
        mock_embed_cls.assert_not_called()
        mock_repo_cls.assert_not_called()


@pytest.mark.asyncio
async def test_poll_polish_embeds_ug_and_upserts_both_languages():
    mock_session = AsyncMock()
    mock_session.commit = AsyncMock()

    job = MagicMock(spec=BatchSummaryJob)
    job.id = "polish-job-1"
    job.gemini_batch_id = "batches/polish_1"
    job.book_ids = ["book_p1"]
    job.status = "submitted"
    job.stage = "polish"
    job.created_at = datetime.now(timezone.utc) - timedelta(minutes=10)

    mock_session.execute.return_value = _make_scalars_result([job])

    polished_ug = "1. ئومۇمىي بايان:\n" + ("تەھرىرلەنگەن ئۇيغۇرچە خۇلاسە. " * 12)
    polished_en = "1. Overview:\n" + ("Polished English summary paragraph. " * 10)
    polished_json = json.dumps(
        {
            "summary_ug": polished_ug,
            "summary_en": polished_en,
            "title_en": "Motherland",
            "author_en": "Zordun Sabir",
        },
        ensure_ascii=False,
    )
    output_jsonl = json.dumps(
        {
            "custom_id": "book_book_p1",
            "response": {
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {"parts": [{"text": polished_json}]},
                    }
                ]
            },
        },
        ensure_ascii=False,
    ).encode("utf-8")

    with (
        patch(
            "app.services.batch_summary_service.SystemConfigsRepository"
        ) as mock_cfg_cls,
        patch("app.services.batch_summary_service._get_genai_client") as mock_client_fn,
        patch("app.services.batch_summary_service.GeminiEmbeddings") as mock_embed_cls,
        patch(
            "app.services.batch_summary_service.BookSummariesRepository"
        ) as mock_repo_cls,
        patch(
            "app.services.batch_summary_service.cache_service.delete_pattern",
            new_callable=AsyncMock,
        ) as mock_cache_del,
    ):
        mock_cfg = AsyncMock()
        mock_cfg.get_value.side_effect = lambda key, default=None: {
            "summary_batch_timeout_hours": "24",
            "embed_gemini_model": "gemini-embedding-2",
        }.get(key, default)
        mock_cfg_cls.return_value = mock_cfg

        mock_client = MagicMock()
        mock_info = MagicMock()
        mock_info.state = "JOB_STATE_SUCCEEDED"
        mock_info.dest = MagicMock(file_name="files/polish_out_1", gcs_uri=None)
        mock_client.batches.get.return_value = mock_info
        mock_client.files.download.return_value = output_jsonl
        mock_client_fn.return_value = mock_client

        mock_embed = AsyncMock()
        mock_embed.aembed_documents.return_value = [[0.11, 0.22]]
        mock_embed_cls.return_value = mock_embed

        mock_repo = AsyncMock()
        mock_repo_cls.return_value = mock_repo

        processed = await poll_and_process_batch_summary_jobs(mock_session)

        assert processed == 1
        assert job.status == "succeeded"
        assert job.processed_books == 1
        mock_embed.aembed_documents.assert_awaited_once_with([polished_ug.strip()])
        mock_repo.upsert.assert_awaited_once_with(
            book_id="book_p1",
            summary=polished_ug.strip(),
            summary_en=polished_en.strip(),
            embedding=[0.11, 0.22],
        )
        # Should also persist title_en and author_en to books table
        executed_sql = [
            str(call.args[0]).lower() for call in mock_session.execute.call_args_list
        ]
        assert any(
            "update books set title_en=" in sql and "author_en=" in sql
            for sql in executed_sql
        )
        mock_cache_del.assert_awaited_once_with("rag:summary_search:*")
