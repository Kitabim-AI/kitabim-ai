"""Unit tests for English UI and cross-lingual chat behavior."""

from __future__ import annotations

import pytest

from app.services.chat.answer_prompts import build_answer_instructions
from app.services.chat.exact_phrase import summarize_page_hits_as_text
from app.services.chat.orchestrator import (
    _format_catalog_answer,
    _format_short_work_answer,
)
from app.services.rag.short_work_intent import detect_short_work_intent
from app.services.rag.toc_lookup_service import ShortWorkMatch
from app.utils.tts_text import prepare_answer_for_tts


def test_build_answer_instructions_english_mode():
    prompt = build_answer_instructions(
        is_global=True,
        response_lang="en",
    )
    assert "strictly in clear, natural English" in prompt
    assert "**Source:**" in prompt
    assert "Respond ONLY in professional, grammatically standard Uyghur" not in prompt
    assert "Vol. 1, p. 25" in prompt


def test_build_answer_instructions_english_strict_mode():
    prompt = build_answer_instructions(
        strict_no_answer=True,
        response_lang="en",
    )
    assert "strictly in clear, natural English" in prompt
    assert "No answer found" in prompt
    assert "**Source:**" in prompt


def test_build_answer_instructions_uyghur_mode_unchanged():
    prompt = build_answer_instructions(
        is_global=True,
        response_lang="ug",
    )
    assert "Respond ONLY in professional, grammatically standard Uyghur" in prompt
    assert "**مەنبە:**" in prompt


def test_format_short_work_answer_english_labels():
    match = ShortWorkMatch(
        book_id="book-1",
        book_title="ئانا يۇرت",
        book_author="زوردۇن سابىر",
        title="ئانا ۋەتەن",
        text="بىرىنچى مىسرا\nئىككىنچى مىسرا",
        start_page=10,
        end_page=11,
        content_start_page=8,
        content_end_page=9,
        truncated=False,
        other_matches=[],
    )
    out = _format_short_work_answer(match, lang="en")
    assert "**Source:**" in out
    assert "pp. 8–9" in out
    assert "(ref:book-1:10,11)" in out
    assert "> بىرىنچى مىسرا" in out


def test_format_catalog_answer_english_labels():
    author_out = _format_catalog_answer(
        {
            "subtype": "author_of",
            "book": {"title": "ئانا يۇرت", "author": "زوردۇن سابىر"},
        },
        lang="en",
    )
    assert "**Source:** ئانا يۇرت (زوردۇن سابىر)" in author_out
    assert "The author of" in author_out

    list_out = _format_catalog_answer(
        {
            "subtype": "books_by",
            "books": [
                {
                    "title": "ئانا يۇرت",
                    "author": "زوردۇن سابىر",
                    "volume": 1,
                    "total_pages": 320,
                }
            ],
        },
        lang="en",
    )
    assert "Books by **زوردۇن سابىر**" in list_out
    assert "Volume 1" in list_out
    assert "320 pages" in list_out


def test_detect_short_work_intent_english():
    intent = detect_short_work_intent('Show me the poem "Ana Weten"')
    assert intent.applies is True
    assert intent.title == "Ana Weten"
    assert intent.is_verbatim_request is True

    auth = detect_short_work_intent('Who wrote "Ana Yurt"?')
    assert auth.applies is False


def test_summarize_page_hits_english():
    text = summarize_page_hits_as_text(
        [{"title": "ئانا يۇرت", "page_number": 42}],
        phrase="ئىبارە",
        lang="en",
    )
    assert "Found this phrase on 1 page(s):" in text
    assert "page 42" in text


def test_tts_text_table_delimiter_by_language():
    en_spoken, _ = prepare_answer_for_tts("| Author | Year |\n| Zordun | 1990 |")
    assert "Author, Year" in en_spoken
    assert "،" not in en_spoken

    ug_spoken, _ = prepare_answer_for_tts("| ئاپتور | يىل |\n| زوردۇن | 1990 |")
    assert "ئاپتور، يىل" in ug_spoken


@pytest.mark.parametrize("lang", ["en", "ug"])
def test_build_answer_instructions_reader_volume_example(lang):
    prompt = build_answer_instructions(
        is_global=False,
        current_book_id="book-1",
        current_volume=1,
        response_lang=lang,
    )
    if lang == "en":
        assert "'Vol. 4'" in prompt
    else:
        assert "'4-توم'" in prompt
