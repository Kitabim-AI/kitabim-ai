import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.book_metadata_translation_service import (
    _parse_translation_array,
    translate_missing_book_metadata,
)


def test_parse_translation_array_validates_indices_and_strips_values():
    keys = ["ئىز", "ئويغانغان زېمىن"]
    raw = json.dumps(
        [
            {"id": 0, "title_en": "  Footprints  "},
            {"id": 1, "title_en": "   "},
            {"id": 99, "title_en": "Out of range"},
            {"id": True, "title_en": "Bool ignored"},
        ],
        ensure_ascii=False,
    )
    assert _parse_translation_array(raw, keys, "title_en") == {"ئىز": "Footprints"}


@pytest.mark.asyncio
async def test_translate_missing_book_metadata_noop_when_none_missing():
    mock_session = AsyncMock()
    res = MagicMock()
    res.fetchall.return_value = []
    mock_session.execute.return_value = res

    with patch(
        "app.services.book_metadata_translation_service._get_genai_client"
    ) as mock_client_fn:
        out = await translate_missing_book_metadata(mock_session)

    assert out == {"titles_updated": 0, "authors_updated": 0}
    mock_client_fn.assert_not_called()


@pytest.mark.asyncio
async def test_translate_missing_book_metadata_translates_and_updates():
    mock_session = AsyncMock()
    mock_session.commit = AsyncMock()

    select_res = MagicMock()
    select_res.fetchall.return_value = [
        ("b1", "ئىز", None, "ئابدۇرېھىم ئۆتكۈر", None, "Historical novel about Kumul."),
        ("b2", "ئىز", "", "", None, None),
    ]
    update_res = MagicMock()
    update_res.rowcount = 1
    mock_session.execute.side_effect = [select_res, update_res, update_res]

    title_resp = MagicMock()
    title_resp.text = json.dumps([{"id": 0, "title_en": "Footprints"}])
    author_resp = MagicMock()
    author_resp.text = json.dumps([{"id": 0, "author_en": "Abdurehim Ötkür"}])

    mock_client = MagicMock()
    mock_client.aio.models.generate_content = AsyncMock(
        side_effect=[title_resp, author_resp]
    )

    with (
        patch(
            "app.services.book_metadata_translation_service.SystemConfigsRepository"
        ) as mock_cfg_cls,
        patch(
            "app.services.book_metadata_translation_service._get_genai_client",
            return_value=mock_client,
        ),
        patch(
            "app.services.book_metadata_translation_service.cache_service.delete",
            new_callable=AsyncMock,
        ) as mock_cache_del,
        patch(
            "app.services.book_metadata_translation_service.cache_service.bump_namespace_version",
            new_callable=AsyncMock,
        ) as mock_bump,
    ):
        mock_cfg = AsyncMock()
        mock_cfg.get_value.return_value = "gemini-4-carbon"
        mock_cfg_cls.return_value = mock_cfg

        out = await translate_missing_book_metadata(mock_session, limit=25)

    assert out == {"titles_updated": 1, "authors_updated": 1}
    assert mock_client.aio.models.generate_content.await_count == 2
    mock_session.commit.assert_awaited_once()
    assert mock_cache_del.await_count == 2
    mock_bump.assert_awaited_once_with("books:list")
