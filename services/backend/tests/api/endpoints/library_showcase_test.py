import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

BACKEND_DIR = str(Path(__file__).resolve().parents[3])
BACKEND_CORE_DIR = str(
    Path(__file__).resolve().parents[5] / "packages" / "backend-core"
)


def setup_paths():
    for m in list(sys.modules.keys()):
        if m == "api" or m.startswith("api."):
            del sys.modules[m]
    for p in [BACKEND_CORE_DIR, BACKEND_DIR]:
        if p in sys.path:
            sys.path.remove(p)
        sys.path.insert(0, p)


def test_extract_book_synopsis_parses_overview_section_and_skips_boilerplate():
    setup_paths()
    from app.services.library_showcase_service import extract_book_synopsis

    structured_summary = """مەزكۇر كىتاب ئۇيغۇر ئېلېكترونلۇق كۇتۇپخانىسىنىڭ سېمانتىك ئىزدەش سىستېمىسى ئۈچۈن تۆۋەندىكىدەك ئىندېكسلاندى:

**1. تۈرى (Domain):**
تارىخ (History) | ئەدەبىيات-سەنئەت

**2. ئومۇمى بايان (Overview):**
«تارىخى رەشىدىي» ئوتتۇرا ئاسىيا ۋە سەئىدىيە خانلىقى تارىخىغا ئائىت **ئەڭ مۇھىم** بىرىنچى قول مەنبەدۇر.

**3. ئاساسلىق تېمىلار:**
- سۇلتان سەئىدخان دەۋرى
"""
    synopsis = extract_book_synopsis(structured_summary)
    assert "سېمانتىك ئىزدەش" not in synopsis
    assert "«تارىخى رەشىدىي»" in synopsis
    assert "**" not in synopsis
    assert "ئەڭ مۇھىم" in synopsis


def test_extract_book_synopsis_handles_colonless_overview_and_skips_domain_line():
    setup_paths()
    from app.services.library_showcase_service import extract_book_synopsis

    colonless_summary = """مەزمۇن جەھەتتىن ئىزدەشكە ئەلالاشتۇرۇلغان ئۇچۇرلار تۆۋەندىكىچە:

**1. تۈرى (Domain)**
تارىخىي رومان | داستان-رومان | ئەدەبىيات-سەنئەت

**2. ئومومى بايان (Overview)**
«ئىز» رومانى 20-ئەسىرنىڭ باشلىرىدىكى ئۇيغۇر تارىخىنىڭ بۇرۇلۇش نۇقتىسى بولغان قۇمۇل دېھقانلار قوزغىلىڭىنى تەسۋىرلەيدۇ.

**3. ئاساسلىق تېمىلار**
- قۇمۇل قوزغىلىڭى
"""
    synopsis = extract_book_synopsis(colonless_summary)
    assert "تارىخىي رومان | داستان-رومان" not in synopsis
    assert "ئىزدەشكە ئەلالاشتۇرۇلغان" not in synopsis
    assert "«ئىز» رومانى" in synopsis


def test_strip_domain_section_removes_legacy_domain_and_renumbers():
    setup_paths()
    from app.core.prompts import BOOK_SUMMARY_PROMPT
    from app.services.library_showcase_service import (
        extract_book_synopsis,
        strip_domain_section,
    )

    assert "تۈرى (Domain)" not in BOOK_SUMMARY_PROMPT

    legacy = """1. تۈرى (Domain)
داستان-رومان (fiction/novel)، تارىخ (history)
---
2. ئومۇمىي بايان (Overview)
«ئانا يۇرت» رومانى تارىخىي ئەسەردۇر.

3. ئاساسلىق تېمىلار:
- ئازادلىق كۈرىشى"""
    stripped = strip_domain_section(legacy)
    assert "تۈرى (Domain)" not in stripped
    assert "داستان-رومان" not in stripped
    assert "1. ئومۇمىي بايان (Overview)" in stripped
    assert "2. ئاساسلىق تېمىلار:" in stripped
    assert "«ئانا يۇرت»" in extract_book_synopsis(stripped)


def test_clean_book_summary_strips_retired_sections_preambles_and_trims_entities():
    setup_paths()
    from app.core.prompts import BOOK_SUMMARY_PROMPT
    from app.services.library_showcase_service import clean_book_summary

    assert "1. ئومۇمىي بايان:" in BOOK_SUMMARY_PROMPT
    assert "2. تەپسىلىي مەزمۇنى:" in BOOK_SUMMARY_PROMPT
    assert "3. ئاساسلىق ئىدىيە ۋە تېمىلار:" in BOOK_SUMMARY_PROMPT
    assert "4. مۇھىم شەخسلەر:" in BOOK_SUMMARY_PROMPT
    assert "مەزمۇن دائىرىسى" not in BOOK_SUMMARY_PROMPT
    assert "ئاچقۇچلۇق سۆزلەر" not in BOOK_SUMMARY_PROMPT

    legacy_full = """مۇتەخەسسىس كۇتۇپخانىچى بولۇش سۈپىتىم بىلەن، سېمانتىك ئىزدەش ئۈچۈن خۇلاسە تۆۋەندىكىچە:

**1. تۈرى (Domain):**
داستان-رومان (fiction/novel) | مائارىپ

**2. ئومومى بايان (Overview):**
«مېھرىگىياھ» رومانى تاغلىق رايون مائارىپى ھەققىدىكى چوڭقۇر ئەسەردۇر.

**3. ئاساسلىق ئۇقۇم ۋە تېمىلار (Concepts & Themes):**
- **مائارىپ پىداكارلىقى:** چەت رايونلاردىكى ئوقۇتقۇچىلارنىڭ مەسئۇلىيىتى.

**4. شەخسلەر، ئورۇنلار، تەشكىلاتلار ۋە ۋەقەلەر (Entities):**
- **شەخسلەر (People):** سەلىم (باش قەھرىمان)، گۈلنار (سەلىمنىڭ سۆيگۈنى).
- **ئورۇنلار (Places):** قاراقغۇ تاغ، ناھىيە بازىرى.
- **تەشكىلاتلار ۋە ۋەقەلەر (Organizations & Events):** مائارىپ ئىدارىسى.

**5. مەزمون دائىرىسى (Topic Coverage):**
بۇ روماندا مائارىپ تېمىسى تەكرار بايان قىلىنغان.

**6. ئاچقۇچلۇق سۆزلەر (Keywords):**
مائارىپ، تاغ، مۇئەللىم"""

    cleaned = clean_book_summary(legacy_full)
    assert "كۇتۇپخانىچى" not in cleaned
    assert "تۈرى" not in cleaned
    assert "(Overview)" not in cleaned
    assert "ئورۇنلار" not in cleaned
    assert "تەشكىلاتلار ۋە ۋەقەلەر" not in cleaned
    assert "مەزمون دائىرىسى" not in cleaned
    assert "ئاچقۇچلۇق سۆزلەر" not in cleaned
    assert "**1. ئومومى بايان:**" in cleaned
    assert "**2. ئاساسلىق ئۇقۇم ۋە تېمىلار:**" in cleaned
    assert "**3. مۇھىم شەخسلەر:**" in cleaned
    assert "سەلىم (باش قەھرىمان)" in cleaned


def test_extract_book_synopsis_plain_text_fallback():
    setup_paths()
    from app.services.library_showcase_service import extract_book_synopsis

    plain = (
        "بۇ ئەسەردە قەشقەرنىڭ قەدىمكى بىناكارلىق سەنئىتى ۋە مەدەنىيىتى بايان قىلىنىدۇ."
    )
    assert extract_book_synopsis(plain) == plain
    assert extract_book_synopsis("") == ""
    assert extract_book_synopsis(None) == ""


@pytest.mark.asyncio
async def test_build_library_showcase_populates_all_shelves():
    setup_paths()
    from app.db.models import Book as BookDB
    from app.services.library_showcase_service import build_library_showcase

    now = datetime.now(timezone.utc)
    books = [
        BookDB(
            id="b1",
            content_hash="h1",
            title="ئانا يۇرت",
            author="زوردۇن سابىر",
            volume=1,
            total_pages=520,
            status="ready",
            visibility="public",
            categories=["رومان", "تارىخىي رومان"],
            read_count=450,
            cover_url="covers/b1.jpg",
            upload_date=now,
            last_updated=now,
            graph_milestone="complete",
        ),
        BookDB(
            id="b2",
            content_hash="h2",
            title="ئانا يۇرت",
            author="زوردۇن سابىر",
            volume=2,
            total_pages=540,
            status="ready",
            visibility="public",
            categories=["رومان", "تارىخىي رومان"],
            read_count=310,
            cover_url="covers/b2.jpg",
            upload_date=now,
            last_updated=now,
            graph_milestone="idle",
        ),
        BookDB(
            id="b3",
            content_hash="h3",
            title="ئەتەبەتۇل ھەقائىق",
            author="ئەھمەد يۈكنەكىي",
            volume=None,
            total_pages=142,
            status="ready",
            visibility="public",
            categories=["رومان"],
            read_count=190,
            cover_url="covers/b3.jpg",
            upload_date=now,
            last_updated=now,
            graph_milestone="idle",
        ),
    ]

    mock_count_row = MagicMock(total=3, total_ready=3)
    mock_count_res = MagicMock()
    mock_count_res.fetchone.return_value = mock_count_row

    mock_books_res = MagicMock()
    mock_books_res.scalars.return_value.all.return_value = books

    mock_sum_ids_res = MagicMock()
    mock_sum_ids_res.fetchall.return_value = [("b1",), ("b3",)]

    mock_eval_row = MagicMock(
        id=42,
        book_id="b1",
        question="«ئانا يۇرت» رومانىدا قايسى تارىخىي دەۋر تەسۋىرلەنگەن؟",
        is_first_turn=True,
        faithfulness_score=0.95,
        show_on_homepage=True,
        ts=now,
        has_answer=True,
    )
    mock_eval_res = MagicMock()
    mock_eval_res.fetchall.return_value = [mock_eval_row]

    mock_featured_sum_res = MagicMock()
    mock_featured_sum_res.fetchall.return_value = [
        (
            "b1",
            "**2. ئومۇمى بايان (Overview):**\nبۇ چوڭ ھەجىملىك تارىخىي رومان ئىلى ۋادىسىنى تەسۋىرلەيدۇ.",
        ),
    ]

    session = AsyncMock()
    session.execute = AsyncMock(
        side_effect=[
            mock_count_res,
            mock_books_res,
            mock_sum_ids_res,
            mock_eval_res,
            mock_featured_sum_res,
        ]
    )

    with patch("app.services.library_showcase_service.storage") as mock_storage:
        mock_storage.get_public_url.side_effect = (
            lambda p: f"https://cdn.example.com/{p}"
        )
        showcase = await build_library_showcase(session, is_staff=False)

    assert showcase.total_books == 3
    assert showcase.total_ready == 3
    assert showcase.most_viewed[0].id == "b1"
    assert showcase.featured[0].book.id == "b1"
    assert "ئىلى ۋادىسىنى" in showcase.featured[0].synopsis
    assert showcase.featured[0].sample_eval_id == 42
    assert showcase.trending_in_ai[0].book.id == "b1"
    assert showcase.trending_in_ai[0].eval_id == 42
    assert any(
        c.kind == "series" and c.title == "ئانا يۇرت" for c in showcase.collections
    )
    assert any(
        r.category == "رومان" and r.total_count == 3 for r in showcase.category_rows
    )
    assert [q.id for q in showcase.quick_reads] == ["b3"]


@pytest.mark.asyncio
async def test_get_library_showcase_uses_cache():
    setup_paths()
    from api.endpoints.books_router import get_library_showcase

    cached_payload = {
        "totalBooks": 10,
        "totalReady": 10,
        "categories": [{"name": "تارىخ", "count": 5}],
        "featured": [],
        "mostViewed": [],
        "recentlyAdded": [],
        "trendingInAi": [],
        "collections": [],
        "categoryRows": [],
        "quickReads": [],
    }

    with patch("api.endpoints.books_router.cache_service") as mock_cache:
        mock_cache.get_namespace_version = AsyncMock(return_value="v1")
        mock_cache.get = AsyncMock(return_value=cached_payload)
        res = await get_library_showcase(current_user=None, session=AsyncMock())

    assert res.total_books == 10
    assert res.categories[0].name == "تارىخ"


@pytest.mark.asyncio
async def test_get_book_stored_answer_returns_formatted_qa():
    setup_paths()
    from api.endpoints.books_router import get_book_stored_answer

    book = SimpleNamespace(id="b1", status="ready", visibility="public")
    eval_row = SimpleNamespace(
        id=42,
        book_id="b1",
        question="بۇ كىتاب نېمە ھەققىدە؟",
        answer="بۇ كىتاب تارىخىي رومان [12-بەت].",
        input_tokens=120,
        output_tokens=80,
        cost_usd=0.002,
    )

    session = AsyncMock()
    eval_result = MagicMock()
    eval_result.scalar_one_or_none.return_value = eval_row
    session.execute = AsyncMock(return_value=eval_result)

    with patch("api.endpoints.books_router.BooksRepository") as mock_books_repo_cls:
        mock_books_repo_cls.return_value.get = AsyncMock(return_value=book)
        res = await get_book_stored_answer(
            book_id="b1", eval_id=42, current_user=None, session=session
        )

    assert res.eval_id == 42
    assert res.question == "بۇ كىتاب نېمە ھەققىدە؟"
    assert "تارىخىي رومان" in res.answer
    assert res.cost is not None
    assert res.cost.input_tokens == 120
    assert res.cost.output_tokens == 80


@pytest.mark.asyncio
async def test_get_book_stored_answer_404_when_missing():
    setup_paths()
    from fastapi import HTTPException
    from api.endpoints.books_router import get_book_stored_answer

    book = SimpleNamespace(id="b1", status="ready", visibility="public")
    session = AsyncMock()
    eval_result = MagicMock()
    eval_result.scalar_one_or_none.return_value = None
    session.execute = AsyncMock(return_value=eval_result)

    with patch("api.endpoints.books_router.BooksRepository") as mock_books_repo_cls:
        mock_books_repo_cls.return_value.get = AsyncMock(return_value=book)
        with pytest.raises(HTTPException) as exc_info:
            await get_book_stored_answer(
                book_id="b1", eval_id=999, current_user=None, session=session
            )

    assert exc_info.value.status_code == 404
