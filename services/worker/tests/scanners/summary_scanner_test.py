from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from services.worker.scanners.summary_scanner import run_summary_scanner


def test_summary_scanner_basic():
    """Basic unit test scaffold for summary_scanner."""
    assert True


@pytest.mark.asyncio
async def test_summary_scanner_submits_batch_job_when_batch_enabled():
    mock_redis = AsyncMock()
    ctx = {"redis": mock_redis}

    captured_sql: list[str] = []
    mock_session = AsyncMock()

    async def _fake_execute(stmt, *args, **kwargs):
        captured_sql.append(str(stmt))
        res = MagicMock()
        res.fetchall.return_value = [("book_1",), ("book_2",)]
        return res

    mock_session.execute.side_effect = _fake_execute

    with (
        patch(
            "services.worker.scanners.summary_scanner.db_session.async_session_factory"
        ) as mock_sf,
        patch(
            "services.worker.scanners.summary_scanner.SystemConfigsRepository"
        ) as mock_cfg_cls,
        patch(
            "services.worker.scanners.summary_scanner.get_active_batch_summary_book_ids",
            new_callable=AsyncMock,
            return_value={"book_in_flight"},
        ),
        patch(
            "services.worker.scanners.summary_scanner.submit_batch_summary_job",
            new_callable=AsyncMock,
            return_value=[MagicMock()],
        ) as mock_submit_batch,
    ):
        mock_sf.return_value.__aenter__.return_value = mock_session

        mock_cfg = AsyncMock()
        mock_cfg.get_value.side_effect = lambda key, default=None: {
            "summary_scanner_batch_size": "5",
            "summary_batch_enabled": "true",
            "summary_batch_max_retry_count": "3",
        }.get(key, default)
        mock_cfg_cls.return_value = mock_cfg

        await run_summary_scanner(ctx)

        assert len(captured_sql) == 1
        assert "books.summary_retry_count <" in captured_sql[0]
        assert "books.id NOT IN" in captured_sql[0]
        assert "book_summaries.embedding IS NULL" in captured_sql[0]
        assert "book_summaries.summary ~" in captured_sql[0]
        mock_submit_batch.assert_awaited_once_with(mock_session, ["book_1", "book_2"])
        mock_redis.enqueue_job.assert_not_called()


@pytest.mark.asyncio
async def test_summary_scanner_enqueues_online_jobs_when_batch_disabled():
    mock_redis = AsyncMock()
    mock_redis.enqueue_job.return_value = MagicMock()
    ctx = {"redis": mock_redis}

    mock_session = AsyncMock()
    res = MagicMock()
    res.fetchall.return_value = [("book_1",)]
    mock_session.execute.return_value = res

    with (
        patch(
            "services.worker.scanners.summary_scanner.db_session.async_session_factory"
        ) as mock_sf,
        patch(
            "services.worker.scanners.summary_scanner.SystemConfigsRepository"
        ) as mock_cfg_cls,
        patch(
            "services.worker.scanners.summary_scanner.get_active_batch_summary_book_ids",
            new_callable=AsyncMock,
            return_value=set(),
        ),
        patch(
            "services.worker.scanners.summary_scanner.submit_batch_summary_job",
            new_callable=AsyncMock,
        ) as mock_submit_batch,
    ):
        mock_sf.return_value.__aenter__.return_value = mock_session

        mock_cfg = AsyncMock()
        mock_cfg.get_value.side_effect = lambda key, default=None: {
            "summary_scanner_batch_size": "5",
            "summary_batch_enabled": "false",
            "summary_batch_max_retry_count": "3",
        }.get(key, default)
        mock_cfg_cls.return_value = mock_cfg

        await run_summary_scanner(ctx)

        mock_submit_batch.assert_not_called()
        mock_redis.enqueue_job.assert_awaited_once_with(
            "summary_job", book_id="book_1", _job_id="summary:book_1"
        )


@pytest.mark.asyncio
async def test_summary_scanner_auto_translates_metadata_when_editor_enabled():
    mock_redis = AsyncMock()
    ctx = {"redis": mock_redis}

    mock_session = AsyncMock()
    res = MagicMock()
    res.fetchall.return_value = []
    mock_session.execute.return_value = res

    with (
        patch(
            "services.worker.scanners.summary_scanner.db_session.async_session_factory"
        ) as mock_sf,
        patch(
            "services.worker.scanners.summary_scanner.SystemConfigsRepository"
        ) as mock_cfg_cls,
        patch(
            "services.worker.scanners.summary_scanner.get_active_batch_summary_book_ids",
            new_callable=AsyncMock,
            return_value=set(),
        ),
        patch(
            "services.worker.scanners.summary_scanner.translate_missing_book_metadata",
            new_callable=AsyncMock,
            return_value={"titles_updated": 1, "authors_updated": 1},
        ) as mock_translate_meta,
    ):
        mock_sf.return_value.__aenter__.return_value = mock_session

        mock_cfg = AsyncMock()
        mock_cfg.get_value.side_effect = lambda key, default=None: {
            "summary_scanner_batch_size": "5",
            "summary_batch_enabled": "true",
            "summary_editor_enabled": "true",
            "summary_batch_max_retry_count": "3",
        }.get(key, default)
        mock_cfg_cls.return_value = mock_cfg

        await run_summary_scanner(ctx)

        mock_translate_meta.assert_awaited_once_with(mock_session)
