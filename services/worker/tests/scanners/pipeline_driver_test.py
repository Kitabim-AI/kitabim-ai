import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def _setup_worker_paths() -> None:
    root = Path(__file__).resolve().parents[4]
    for p in (root / "packages" / "backend-core", root / "services" / "worker"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))


@pytest.mark.asyncio
async def test_pipeline_driver_retries_failed_spell_check_pages_on_ready_books():
    """Verify ready books with transient failed spell-check pages (< max_retries) are reset to idle."""
    _setup_worker_paths()
    from services.worker.scanners import pipeline_driver

    captured_sql: list[str] = []

    async def _fake_execute(stmt, *args, **kwargs):
        sql_str = str(stmt)
        captured_sql.append(sql_str)
        res = MagicMock()
        res.fetchall.return_value = []
        res.rowcount = 0
        return res

    mock_session = AsyncMock()
    mock_session.execute.side_effect = _fake_execute
    mock_session.commit = AsyncMock()

    mock_cm = AsyncMock()
    mock_cm.__aenter__.return_value = mock_session
    mock_cm.__aexit__.return_value = False

    mock_cfg = MagicMock()
    mock_cfg.get_value = AsyncMock(return_value="3")

    with (
        patch.object(
            pipeline_driver.db_session, "async_session_factory", return_value=mock_cm
        ),
        patch.object(pipeline_driver, "SystemConfigsRepository", return_value=mock_cfg),
    ):
        await pipeline_driver.run_pipeline_driver({"redis": AsyncMock()})

    # The UNION query resetting failed page milestones must NOT exclude 'ready' books on the spell_check branch
    union_sql = next(
        s for s in captured_sql if "UNION ALL" in s and "spell_check_milestone" in s
    )
    sc_branch = union_sql.split("UNION ALL")[1]
    assert "spell_check_milestone" in sc_branch
    # Only 1 status bind param ('error') on the spell_check branch rather than 2 ('ready', 'error')
    assert sc_branch.count("books.status NOT IN") == 1
    status_clause = sc_branch.split("books.status NOT IN (")[1].split(")")[0]
    assert "," not in status_clause
