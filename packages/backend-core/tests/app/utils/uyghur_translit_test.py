"""Tests for standard 2008 ULY transliteration parity with frontend."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.utils.uyghur_translit import uey_to_uly, uly_to_uey

FIXTURE_PATH = (
    Path(__file__).resolve().parents[2] / "fixtures" / "uyghur_translit_cases.json"
)


def _load_cases() -> list[dict]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", _load_cases())
def test_uey_to_uly_golden_cases(case: dict) -> None:
    preserve_arabic = case.get("preserve_arabic", True)
    assert uey_to_uly(case["uey"], preserve_arabic=preserve_arabic) == case["uly"]
    if "uly_sentence" in case:
        assert (
            uey_to_uly(
                case["uey"],
                sentence_case=True,
                preserve_arabic=preserve_arabic,
            )
            == case["uly_sentence"]
        )


def test_uly_to_uey_roundtrip_and_aliases() -> None:
    assert uly_to_uey("muamile") == "مۇئامىلە"
    assert uly_to_uey("mu'amile") == "مۇئامىلە"
    assert uly_to_uey("saet") == "سائەت"
    assert uly_to_uey("aile") == "ئائىلە"
    assert uly_to_uey("qur'an") == "قۇرئان"
    assert uly_to_uey("qur\u2019an") == "قۇرئان"
    assert uly_to_uey("wijdan'gha") == "ۋىجدانغا"
    assert uly_to_uey("kérek") == "كېرەك"
    assert uly_to_uey("kërek") == "كېرەك"
    assert uly_to_uey("Zérekchaq") == "زېرەكچاق"
