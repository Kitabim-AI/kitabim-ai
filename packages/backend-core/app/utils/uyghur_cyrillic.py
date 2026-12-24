"""Authentic Uyghur Cyrillic (USY / ug-Cyrl) transliteration engine.

Mirrors ``apps/frontend/src/utils/uyghurCyrillic.ts``.
Rules grounded in official Central Asian Uyghur Cyrillic orthography:
- 32-letter core mapping (``ج`` -> ``җ`` vs ``ژ`` -> ``ж``).
- Iotated vowels: ``يا`` -> ``я``, ``يۇ`` -> ``ю``; keep ``يې`` -> ``йе``, ``يە`` -> ``йә``, ``يو`` -> ``йо``.
- Word-initial hamza (``ئ`` + vowel): dropped.
- Vowel + ``ئ`` + vowel: omit hard sign (``муамилә``, ``саәт``, ``аилә``, ``муәллим``, ``қаидә``).
- Consonant + ``ئ`` + vowel: hard sign ``ъ`` (``қуръан``, ``мәсъул``, ``сүръәт``, ``җәмъий``).
- Keeps ``«»``; converts ``،؛؟`` and Eastern Arabic-Indic digits ``٠-٩``.
"""

from __future__ import annotations

import re

from app.utils.text import normalize_uyghur_chars

UYGHUR_VOWELS = frozenset("اەېىوۇۆۈ")
CYR_VOWELS = frozenset("аәеэиоөуү")

_ARABIC_SCRIPT_RE = re.compile(
    r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]"
)
_ARABIC_DIACRITIC_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")
_ARABIC_ONLY_LETTERS_RE = re.compile(r"[ثذصضطظع]")

_CYR_CHAR_MAP: dict[str, str] = {
    "ا": "а",
    "ە": "ә",
    "ب": "б",
    "پ": "п",
    "ت": "т",
    "ج": "җ",
    "چ": "ч",
    "خ": "х",
    "د": "д",
    "ر": "р",
    "ز": "з",
    "ژ": "ж",
    "س": "с",
    "ش": "ш",
    "غ": "ғ",
    "ف": "ф",
    "ق": "қ",
    "ك": "к",
    "گ": "г",
    "ڭ": "ң",
    "ل": "л",
    "م": "м",
    "ن": "н",
    "ھ": "һ",
    "و": "о",
    "ۇ": "у",
    "ۆ": "ө",
    "ۈ": "ү",
    "ۋ": "в",
    "ې": "е",
    "ى": "и",
    "ي": "й",
    "،": ",",
    "؛": ";",
    "؟": "?",
    "٠": "0",
    "١": "1",
    "٢": "2",
    "٣": "3",
    "٤": "4",
    "٥": "5",
    "٦": "6",
    "٧": "7",
    "٨": "8",
    "٩": "9",
    "۰": "0",
    "۱": "1",
    "۲": "2",
    "۳": "3",
    "۴": "4",
    "۵": "5",
    "۶": "6",
    "۷": "7",
    "۸": "8",
    "۹": "9",
}

_REVERSE_CYR_MAP: dict[str, str] = {
    "а": "ا",
    "ә": "ە",
    "б": "ب",
    "п": "پ",
    "т": "ت",
    "җ": "ج",
    "ч": "چ",
    "х": "خ",
    "д": "د",
    "р": "ر",
    "з": "ز",
    "ж": "ژ",
    "с": "س",
    "ш": "ش",
    "ғ": "غ",
    "ф": "ف",
    "қ": "ق",
    "к": "ك",
    "г": "گ",
    "ң": "ڭ",
    "л": "ل",
    "м": "م",
    "н": "ن",
    "һ": "ھ",
    "о": "و",
    "у": "ۇ",
    "ө": "ۆ",
    "ү": "ۈ",
    "в": "ۋ",
    "е": "ې",
    "э": "ە",
    "и": "ى",
    "й": "ي",
}

_PROTECTED_TOKEN_RE = re.compile(
    r"(\{\{[^}]+\}\}|\[CRLF\]|\(ref:[^)]*\)|https?://[^\s)>\"']+|`[^`]*`|<\/?[a-zA-Z][^>]*>)"
)
_LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)]+)\)")
_TOKEN_SPLIT_RE = re.compile(r"(\s+|[()«»\"'„“”‘’.,:;!?،؛؟\[\]{}]+)")
_SENTENCE_CAP_RE = re.compile(
    r"(^|[.!?]\s+|[.!?][\u201d\"’\])]\s+|^\s*[-*•]\s+|\n+\s*)([\u201c\"'«(\[]*)([a-zëöüа-яәғҗқңөүһё])"
)
_WORD_RE = re.compile(r"([A-Za-zА-Яа-яӘәҒғҖҗҚқҢңӨөҮүҺһЁё]+)")
_LOWERCASE_WORDS = frozenset({"вә", "билән", "үчүн", "һәмдә", "я", "яки"})


def _is_uyghur_char(ch: str) -> bool:
    return (
        ch == "ئ"
        or ch in UYGHUR_VOWELS
        or (ch in _CYR_CHAR_MAP and bool(_ARABIC_SCRIPT_RE.match(ch)))
    )


def _is_arabic_word(word: str) -> bool:
    if not _ARABIC_SCRIPT_RE.search(word):
        return False
    return bool(
        _ARABIC_DIACRITIC_RE.search(word) or _ARABIC_ONLY_LETTERS_RE.search(word)
    )


def _transliterate_cyr_chars(text: str) -> str:
    out: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        prev = text[i - 1] if i > 0 else ""
        nxt = text[i + 1] if i + 1 < n else ""

        if ch == "ئ":
            prev_is_uyghur_letter = prev != "" and _is_uyghur_char(prev) and prev != "ئ"
            next_is_vowel = nxt != "" and nxt in UYGHUR_VOWELS

            if not prev_is_uyghur_letter:
                i += 1
                continue
            if prev in UYGHUR_VOWELS and next_is_vowel:
                i += 1
                continue
            if next_is_vowel:
                out.append("ъ")
                i += 1
                continue
            i += 1
            continue

        if ch == "ي":
            if nxt == "ا":
                out.append("я")
                i += 2
                continue
            if nxt == "ۇ":
                out.append("ю")
                i += 2
                continue

        out.append(_CYR_CHAR_MAP.get(ch, ch))
        i += 1
    return "".join(out)


def _transliterate_cyr_segment(segment: str, preserve_arabic: bool = True) -> str:
    if not segment:
        return ""
    if preserve_arabic and (
        _ARABIC_DIACRITIC_RE.search(segment) or _ARABIC_ONLY_LETTERS_RE.search(segment)
    ):
        tokens = _TOKEN_SPLIT_RE.split(segment)
        return "".join(
            tok if (not tok or _is_arabic_word(tok)) else _transliterate_cyr_chars(tok)
            for tok in tokens
        )
    return _transliterate_cyr_chars(segment)


def capitalize_sentences_cyr(text: str) -> str:
    if not text:
        return ""
    return _SENTENCE_CAP_RE.sub(
        lambda m: m.group(1) + m.group(2) + m.group(3).upper(), text
    )


def to_title_case_cyr(text: str) -> str:
    if not text:
        return ""
    is_first = True

    def _cap(match: re.Match[str]) -> str:
        nonlocal is_first
        word = match.group(1)
        lower = word.lower()
        if len(word) >= 2 and word == word.upper() and any(c.isupper() for c in word):
            is_first = False
            return word
        if not is_first and lower in _LOWERCASE_WORDS:
            return lower
        is_first = False
        return word[0].upper() + word[1:]

    return _WORD_RE.sub(_cap, text)


def uey_to_cyr(
    text: str,
    *,
    sentence_case: bool = False,
    title_case: bool = False,
    preserve_arabic: bool = True,
) -> str:
    """Convert Uyghur Arabic script (UEY) text to authentic Uyghur Cyrillic (USY)."""
    if not text or not _ARABIC_SCRIPT_RE.search(text):
        return text or ""

    normalized = normalize_uyghur_chars(text)
    parts = _PROTECTED_TOKEN_RE.split(normalized)
    out_parts: list[str] = []
    for idx, part in enumerate(parts):
        if idx % 2 == 1:
            out_parts.append(part)
        elif "](" in part:
            out_parts.append(
                _LINK_RE.sub(
                    lambda m: f"[{_transliterate_cyr_segment(m.group(1), preserve_arabic)}]({m.group(2)})",
                    part,
                )
            )
        else:
            out_parts.append(_transliterate_cyr_segment(part, preserve_arabic))

    result = "".join(out_parts)
    if title_case:
        return to_title_case_cyr(result)
    if sentence_case:
        return capitalize_sentences_cyr(result)
    return result


def cyr_to_uey(text: str) -> str:
    """Convert Uyghur Cyrillic user input back to canonical UEY."""
    if not text or _ARABIC_SCRIPT_RE.search(text):
        return text or ""

    normalized = re.sub(r"[\u2018\u2019\u02BC`']", "ъ", text).lower()
    out: list[str] = []
    prev_was_letter = False
    prev_was_vowel = False
    n = len(normalized)

    for i, ch in enumerate(normalized):
        nxt = normalized[i + 1] if i + 1 < n else ""

        if ch == "ъ":
            if nxt in CYR_VOWELS or nxt in ("я", "ю", "ё"):
                out.append("ئ")
                prev_was_letter = True
                prev_was_vowel = False
            continue
        if ch == "ь":
            continue
        if ch == "я":
            out.extend(["ي", "ا"])
            prev_was_letter = True
            prev_was_vowel = True
            continue
        if ch == "ю":
            out.extend(["ي", "ۇ"])
            prev_was_letter = True
            prev_was_vowel = True
            continue
        if ch == "ё":
            out.extend(["ي", "و"])
            prev_was_letter = True
            prev_was_vowel = True
            continue
        if ch == "щ":
            out.extend(["ش", "چ"])
            prev_was_letter = True
            prev_was_vowel = False
            continue
        if ch == "ц":
            out.extend(["ت", "س"])
            prev_was_letter = True
            prev_was_vowel = False
            continue
        if ch in CYR_VOWELS:
            if (not prev_was_letter or prev_was_vowel) and (not out or out[-1] != "ئ"):
                out.append("ئ")
            out.append(_REVERSE_CYR_MAP[ch])
            prev_was_letter = True
            prev_was_vowel = True
            continue
        mapped = _REVERSE_CYR_MAP.get(ch)
        if mapped:
            out.append(mapped)
            prev_was_letter = True
            prev_was_vowel = False
            continue

        out.append(ch)
        prev_was_letter = False
        prev_was_vowel = False

    return "".join(out)
