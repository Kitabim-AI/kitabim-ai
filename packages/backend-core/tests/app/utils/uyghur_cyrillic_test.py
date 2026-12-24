"""Tests for authentic Uyghur Cyrillic transliteration parity with frontend."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.utils.uyghur_cyrillic import cyr_to_uey, uey_to_cyr

FIXTURE_PATH = (
    Path(__file__).resolve().parents[2] / "fixtures" / "uyghur_cyrillic_cases.json"
)


def _load_cases() -> list[dict]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", _load_cases())
def test_uey_to_cyr_golden_cases(case: dict) -> None:
    preserve_arabic = case.get("preserve_arabic", True)
    assert uey_to_cyr(case["uey"], preserve_arabic=preserve_arabic) == case["cyr"]
    if "cyr_sentence" in case:
        assert (
            uey_to_cyr(
                case["uey"],
                sentence_case=True,
                preserve_arabic=preserve_arabic,
            )
            == case["cyr_sentence"]
        )


def test_cyr_to_uey_roundtrip_and_aliases() -> None:
    assert cyr_to_uey("муамилә") == "مۇئامىلە"
    assert cyr_to_uey("муъамилә") == "مۇئامىلە"
    assert cyr_to_uey("саәт") == "سائەت"
    assert cyr_to_uey("аилә") == "ئائىلە"
    assert cyr_to_uey("қуръан") == "قۇرئان"
    assert cyr_to_uey("мәсъул") == "مەسئۇل"
    assert cyr_to_uey("Зерәкчақ") == "زېرەكچاق"
    assert cyr_to_uey("яхши") == "ياخشى"
    assert cyr_to_uey("юрт") == "يۇرت"
    assert cyr_to_uey("елим") == "ئېلىم"
    assert cyr_to_uey("йезиқ") == "يېزىق"
    assert cyr_to_uey("йәкшәнбә") == "يەكشەنبە"
    assert cyr_to_uey("йол") == "يول"
    assert cyr_to_uey("журнал") == "ژۇرنال"
    assert cyr_to_uey("җәмъий") == "جەمئىي"
