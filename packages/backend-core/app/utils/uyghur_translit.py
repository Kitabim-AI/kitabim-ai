"""Standard 2008 Uyghur Latin Yëziqi (ULY) transliteration engine.

Mirrors ``apps/frontend/src/utils/uyghurTranslit.ts``.
Reference: https://en.wikipedia.org/wiki/Uyghur_Latin_alphabet (Jan 2008 revision).

Rules:
- ``ې`` -> ``ë`` (2008 standard; legacy ``é`` accepted on input).
- Word-initial hamza (``ئ`` + vowel): dropped.
- Medial hamza (``ئ`` + vowel): ASCII ``'`` (matches BGN/PCGN 2023 & UKIJ:
  ``mu'amile``, ``sa'et``, ``a'ile``, ``qur'an``, ``mes'ul``).
  ``uly_to_uey()`` still restores ``ئ`` between adjacent vowels without ``'`` on input.
- Digraph disambiguation: ``n'g``, ``n'gh``, ``s'h``, ``z'h``.
- Preserves diacriticized Arabic/Quranic runs, URLs, markdown links/ref targets,
  HTML tags, ``{{placeholders}}``, and ``[CRLF]`` markers.
"""

from __future__ import annotations

import re

from app.utils.text import normalize_uyghur_chars

UYGHUR_VOWELS = frozenset("اەېىوۇۆۈ")
LATIN_VOWELS = frozenset("aeëioöuü")

_ARABIC_SCRIPT_RE = re.compile(
    r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]"
)
_ARABIC_DIACRITIC_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")
_ARABIC_ONLY_LETTERS_RE = re.compile(r"[ثذصضطظع]")

_CHAR_MAP: dict[str, str] = {
    "ا": "a",
    "ە": "e",
    "ب": "b",
    "پ": "p",
    "ت": "t",
    "ج": "j",
    "چ": "ch",
    "خ": "x",
    "د": "d",
    "ر": "r",
    "ز": "z",
    "ژ": "zh",
    "س": "s",
    "ش": "sh",
    "غ": "gh",
    "ف": "f",
    "ق": "q",
    "ك": "k",
    "گ": "g",
    "ڭ": "ng",
    "ل": "l",
    "م": "m",
    "ن": "n",
    "ھ": "h",
    "و": "o",
    "ۇ": "u",
    "ۆ": "ö",
    "ۈ": "ü",
    "ۋ": "w",
    "ې": "ë",
    "ى": "i",
    "ي": "y",
    # Punctuation
    "،": ",",
    "؛": ";",
    "؟": "?",
    "«": "\u201c",
    "»": "\u201d",
    "‹": "\u2018",
    "›": "\u2019",
    # Eastern Arabic-Indic digits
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
    # Extended Arabic-Indic digits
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

_REVERSE_SINGLE_MAP: dict[str, str] = {
    "a": "ا",
    "e": "ە",
    "b": "ب",
    "p": "پ",
    "t": "ت",
    "j": "ج",
    "x": "خ",
    "d": "د",
    "r": "ر",
    "z": "ز",
    "s": "س",
    "f": "ف",
    "q": "ق",
    "k": "ك",
    "g": "گ",
    "l": "ل",
    "m": "م",
    "n": "ن",
    "h": "ھ",
    "o": "و",
    "u": "ۇ",
    "ö": "ۆ",
    "ü": "ۈ",
    "w": "ۋ",
    "ë": "ې",
    "i": "ى",
    "y": "ي",
    "v": "ۋ",
    "c": "چ",
}

_REVERSE_DIGRAPH_MAP: dict[str, str] = {
    "ch": "چ",
    "sh": "ش",
    "gh": "غ",
    "ng": "ڭ",
    "zh": "ژ",
}

_PROTECTED_TOKEN_RE = re.compile(
    r"(\{\{[^}]+\}\}|\[CRLF\]|\(ref:[^)]*\)|https?://[^\s)>\"']+|`[^`]*`|<\/?[a-zA-Z][^>]*>)"
)
_LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)]+)\)")
_TOKEN_SPLIT_RE = re.compile(r"(\s+|[()«»\"'„“”‘’.,:;!?،؛؟\[\]{}]+)")
_SENTENCE_CAP_RE = re.compile(
    r"(^|[.!?]\s+|[.!?][\u201d\"’\])]\s+|^\s*[-*•]\s+|\n+\s*)([a-zëöü])"
)
_WORD_RE = re.compile(r"([A-Za-zËÖÜëöü']+)")
_LOWERCASE_WORDS = frozenset({"we", "bilen", "üchün", "hemde", "ya", "yaki"})


def _is_uyghur_char(ch: str) -> bool:
    return (
        ch == "ئ"
        or ch in UYGHUR_VOWELS
        or (ch in _CHAR_MAP and bool(_ARABIC_SCRIPT_RE.match(ch)))
    )


def _is_arabic_word(word: str) -> bool:
    if not _ARABIC_SCRIPT_RE.search(word):
        return False
    return bool(
        _ARABIC_DIACRITIC_RE.search(word) or _ARABIC_ONLY_LETTERS_RE.search(word)
    )


def _transliterate_plain_chars(text: str) -> str:
    out: list[str] = []
    n = len(text)
    for i, ch in enumerate(text):
        prev = text[i - 1] if i > 0 else ""
        nxt = text[i + 1] if i + 1 < n else ""

        if ch == "ئ":
            prev_is_uyghur_letter = prev != "" and _is_uyghur_char(prev) and prev != "ئ"
            next_is_vowel = nxt != "" and nxt in UYGHUR_VOWELS

            if not prev_is_uyghur_letter:
                continue
            if next_is_vowel:
                out.append("'")
                continue
            continue

        mapped = _CHAR_MAP.get(ch)
        if mapped is not None:
            if ch == "ن" and nxt in ("گ", "غ"):
                out.append("n'")
                continue
            if ch == "س" and nxt == "ھ":
                out.append("s'")
                continue
            if ch == "ز" and nxt == "ھ":
                out.append("z'")
                continue
            out.append(mapped)
        else:
            out.append(ch)
    return "".join(out)


def _transliterate_segment(segment: str, preserve_arabic: bool = True) -> str:
    if not segment:
        return ""
    if preserve_arabic and (
        _ARABIC_DIACRITIC_RE.search(segment) or _ARABIC_ONLY_LETTERS_RE.search(segment)
    ):
        tokens = _TOKEN_SPLIT_RE.split(segment)
        return "".join(
            tok
            if (not tok or _is_arabic_word(tok))
            else _transliterate_plain_chars(tok)
            for tok in tokens
        )
    return _transliterate_plain_chars(segment)


def capitalize_sentences(text: str) -> str:
    if not text:
        return ""
    return _SENTENCE_CAP_RE.sub(lambda m: m.group(1) + m.group(2).upper(), text)


def to_title_case_uly(text: str) -> str:
    if not text:
        return ""
    is_first = True

    def _cap(match: re.Match[str]) -> str:
        nonlocal is_first
        word = match.group(1)
        lower = word.lower()
        if (
            len(word) >= 2
            and word == word.upper()
            and any("A" <= c <= "Z" for c in word)
        ):
            is_first = False
            return word
        if not is_first and lower in _LOWERCASE_WORDS:
            return lower
        is_first = False
        return word[0].upper() + word[1:]

    return _WORD_RE.sub(_cap, text)


def uey_to_uly(
    text: str,
    *,
    sentence_case: bool = False,
    title_case: bool = False,
    preserve_arabic: bool = True,
) -> str:
    """Convert Uyghur Arabic script (UEY) text to standard 2008 ULY."""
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
                    lambda m: f"[{_transliterate_segment(m.group(1), preserve_arabic)}]({m.group(2)})",
                    part,
                )
            )
        else:
            out_parts.append(_transliterate_segment(part, preserve_arabic))

    result = "".join(out_parts)
    if title_case:
        return to_title_case_uly(result)
    if sentence_case:
        return capitalize_sentences(result)
    return result


def uly_to_uey(text: str) -> str:
    """Convert standard ULY (including legacy ``é`` and curly apostrophes) to UEY."""
    if not text or _ARABIC_SCRIPT_RE.search(text):
        return text or ""

    normalized = (
        re.sub(r"[\u2018\u2019\u02BC`]", "'", text)
        .replace("É", "ë")
        .replace("é", "ë")
        .lower()
    )

    out: list[str] = []
    prev_was_letter = False
    prev_was_vowel = False
    i = 0
    n = len(normalized)

    while i < n:
        ch = normalized[i]
        nxt = normalized[i + 1] if i + 1 < n else ""

        if ch == "'":
            if nxt in LATIN_VOWELS:
                out.append("ئ")
                prev_was_letter = True
                prev_was_vowel = False
            i += 1
            continue

        two = ch + nxt if i + 1 < n else ""
        digraph = _REVERSE_DIGRAPH_MAP.get(two)
        if digraph:
            out.append(digraph)
            prev_was_letter = True
            prev_was_vowel = False
            i += 2
            continue

        if ch in LATIN_VOWELS:
            if (not prev_was_letter or prev_was_vowel) and (not out or out[-1] != "ئ"):
                out.append("ئ")
            out.append(_REVERSE_SINGLE_MAP[ch])
            prev_was_letter = True
            prev_was_vowel = True
            i += 1
            continue

        mapped = _REVERSE_SINGLE_MAP.get(ch)
        if mapped:
            out.append(mapped)
            prev_was_letter = True
            prev_was_vowel = False
            i += 1
            continue

        out.append(ch)
        prev_was_letter = False
        prev_was_vowel = False
        i += 1

    return "".join(out)
