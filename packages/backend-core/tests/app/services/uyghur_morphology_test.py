import pytest
from app.services.uyghur_morphology import (
    analyze_uyghur_word,
    extract_verified_lemmas,
    is_word_verified_by_lexicon,
)

BASE_LEXICON = {
    # `ئاپتور` (rounded back stem)
    "ئاپتور",
    "ئاپتورلار",
    "ئاپتورى",
    "ئاپتورۇم",
    "ئاپتورغا",
    "ئاپتوردا",
    "ئاپتورلۇق",
    "ئاپتورسىز",
    # `كىتاب` (final-devoiced `ب` loanword)
    "كىتاب",
    "كىتابلار",
    "كىتابى",
    "كىتابتا",
    "كىتابقا",
    # `مەكتەپ` (polysyllabic raising `ە -> ى`)
    "مەكتەپ",
    "مەكتەپلەر",
    "مەكتىپى",
    "مەكتەپتە",
    # `گەپ` (monosyllabic raising `ە -> ې`)
    "گەپ",
    "گەپلەر",
    "گېپى",
    "گېپىم",
    # `سان` (fixed-stress monosyllable, plus homophone `سېنى` "you")
    "سان",
    "سانلار",
    "سانى",
    "سانىم",
    "سەن",
    "سەنلەر",
    "سېنى",
    "سېنىدە",
    # `قول` / `كۆز` (rounded monosyllables)
    "قول",
    "قوللار",
    "قولى",
    "قولۇم",
    "كۆز",
    "كۆزلەر",
    "كۆزى",
    "كۆزۈم",
    # `تاغ` (uvular `غ` dative dissimilation)
    "تاغ",
    "تاغلار",
    "تېغى",
    "تاغدا",
    "تاغقا",
    # `ئانا` / `ئاپەت` (vowel-final raising & underlying front harmony retention)
    "ئانا",
    "ئانىلار",
    "ئانىسى",
    "ئانام",
    "ئاپەت",
    "ئاپەتلەر",
    "ئاپىتى",
    "ئاپىتىم",
    # `كەسىپ` (second-syllable syncope)
    "كەسىپ",
    "كەسىپلەر",
    "كەسپى",
    "كەسپىم",
    # Verbs (including velar devoicing, A-class vs I-class raising, and homograph guards)
    "جازالىماق",
    "جازالىغان",
    "ئولتۇرماق",
    "ئولتۇرغان",
    "ئۆتكۈزمەك",
    "ئۆتكۈزگەن",
    "رەنجىمەك",
    "رەنجىگەن",
    "رەنجىش",
    "تەگمەك",
    "تەككەن",
    "تۇغماق",
    "تۇققان",
    "غۇدۇرىماق",
    "غۇدۇراش",
    "بارماق",
    "بارغان",
    "بېرىپ",
    "ئالماق",
    "ئالغان",
    "ئېلىپ",
    "كەلمەك",
    "كەلگەن",
    "كېلىپ",
    "ئوقۇماق",
    "ئوقۇغان",
    "ئوقۇپ",
    "ئىشلىمەك",
    "ئىشلىگەن",
    "ئىشلەش",
    "ئىشلەپ",
    "دېمەك",
    "دېگەن",
    "دەپ",
    "يۈرمەك",
    "يۈرگەن",
    "قىلماق",
    "قىلغان",
    "ئىكەن",
    "ئۇ",
    "مەن",
    # Non-verb `-ماق/-مەك` homograph guards (`ئوماق` "cute", `كۈرمەك` "wild oats")
    "ئوماق",
    "ئوغان",
    "كۈرمەك",
    # Possessed homograph guard (`ئاش -> ئېشىڭ / ئېشىڭلار`)
    "ئاش",
    "ئېشى",
    "ئېشىم",
    "ئېشىڭ",
    "ئېشىڭلار",
}


@pytest.mark.parametrize(
    "valid_word",
    [
        # Core inflections, possessives, cases on `ئاپتور`
        "ئاپتورۇمنىڭ",
        "ئاپتورۇڭغا",
        "ئاپتورىڭىزنىڭ",
        "ئاپتورۇڭلارغا",
        "ئاپتورىمىزدىن",
        "ئاپتورلىرىمنىڭ",
        "ئاپتورلىرىڭىزغا",
        "ئاپتورلىرىڭلاردىن",
        # Relational `-دىكى` & Substantive Genitive `-نىڭكى`
        "ئاپتورۇمدىكى",
        "ئاپتوردىكىلەرنىڭ",
        "ئاپتورىڭىزنىڭكىگە",
        "ئاپتورلىرىمىزنىڭكىلەردىن",
        # Clitics (`-مۇ`, `-لا`, `-غۇ`, `-چۇ`) with open-syllable raising
        "ئاپتوردىلا",
        "ئاپتوردىغۇ",
        "ئاپتوردىچۇ",
        "ئاپتورۇمغىمۇ",
        # Copulas & Evidentials
        "ئاپتورمەن",
        "ئاپتوركەنسىز",
        "ئاپتورىمىزدۇر",
        "ئاپتورلىرىكەن",
        # Derivational `-لۇق`, `-سىزلىق`, `-چە`, `-چىلىك`
        "ئاپتورلۇقۇمنىڭ",
        "ئاپتورلۇقىمىزغا",
        "ئاپتورلۇققىمۇ",
        "ئاپتورسىزلىقتىن",
        "ئاپتورلارچە",
        "ئاپتورچىلىك",
        # Vowel raising, rounding/unrounding, syncope, devoicing, verb participles
        "كىتابلىرىمىزغا",
        "مەكتىپىمىزدىكى",
        "گېپىمىزدىكى",
        "قولىمىزغا",
        "كۆزىڭىزنىڭ",
        "تاغقىچە",
        "ئانىلىرىمىزغا",
        "ئاناڭلارنىڭ",
        "ئاپىتىمگە",
        "كەسپىمىزگە",
        "جازالىغانلىرىمنى",
        "ئولتۇرمىغانلىرىنى",
        "ئاپتوردىكىچە",
        "ئۆتكۈزمەڭلەر",
        "رەنجىمەڭلەر",
        # Literary verb paradigms: velar devoicing, converbs, finite tenses, nominalizations
        "تەككەندەك",
        "تەككەنلىكىنى",
        "تەككەچكە",
        "تۇققانلىرىمىزغا",
        "غۇدۇراپتۇ",
        "غۇدۇرىدى",
        "غۇدۇرىغىنىچە",
        "بارىدۇ",
        "بارىدىغانلار",
        "باراتتى",
        "بېرىپتۇ",
        "بېرىۋاتقان",
        "ئالىدۇ",
        "ئالاتتۇق",
        "ئېلىۋاتىدۇ",
        "ئېلىۋالغان",
        "كېلىدۇ",
        "كېلىدىغانلىقىنى",
        "كېلەتتى",
        "كېلىۋاتقانلارغا",
        "كەلدۇق",
        "كەلگەنلىكىنى",
        "كەلگۈچە",
        "كەلسىمۇ",
        "ئوقۇپلا",
        "ئوقۇۋاتقانلىرىمىز",
        "ئوقۇغۇدەك",
        "ئوقۇشىمىزغا",
        "ئىشلەۋاتقان",
        "ئىشلەيدىغان",
        "ئىشلەيتتى",
        "رەنجىپ",
        "دېدى",
        "دەيدىغان",
        "قىلىدىغان",
        "قىلماستىن",
        "قىلماسلىقىمىز",
        "يۈرىدىغان",
        # Closed-class pronouns & evidential copulas
        "ئىكەندۇق",
        "ئاپتوركەندۇق",
        "ئۇنىڭغىمۇ",
        "ماڭىلا",
    ],
)
def test_accepts_valid_uyghur_extended_forms(valid_word: str):
    reqs = analyze_uyghur_word(valid_word)
    assert is_word_verified_by_lexicon(
        reqs, BASE_LEXICON
    ), f"Should accept {valid_word}"


@pytest.mark.parametrize(
    "invalid_word",
    [
        "كىتابلېرى",  # Wrong polysyllabic `ې` instead of `ى`
        "كىتابدا",  # Wrong voiced `-دا` after final-devoiced `ب`
        "كىتابغا",  # Wrong voiced `-غا` after final-devoiced `ب`
        "تاغغا",  # Missing uvular dissimilation `غ+غ -> غق`
        "ئاپتورۇمىز",  # Missing disyllabic unrounding on `-ىمىز`
        "قولۇمىز",  # Missing disyllabic unrounding on `-ىمىز`
        "كۆزۈڭىز",  # Missing disyllabic unrounding on `-ىڭىز`
        "ئاپتورلەر",  # Wrong front harmony on back stem
        "ئاپتورداغۇ",  # Missing open-syllable raising before `-غۇ`
        "مەكتەپى",  # Missing polysyllabic vowel raising
        "ئانالار",  # Missing vowel-final open-syllable raising
        "ئاپىتىمغا",  # Lost underlying front harmony of `ئاپەت`
        "سېنىمدىكى",  # Fixed-stress `سان` / pronoun `سەن` collision
        "ئاپتورلىرىكىزغا",  # OCR `ك` for `ڭ`
        "ئېشىڭلىرىنى",  # Cannot attach plural `-لىرى` after 2sg possessive `-ڭ`
        # Literary verb Imla violations & homograph guards
        "قىلدىغان",  # Missing linking `ى` before `-دىغان`
        "يۈرۈدىغان",  # Wrong rounded `ۈ` instead of `ى` before `-دىغان`
        "ئولتۇرغىدەك",  # Wrong unrounded `ى` instead of `-غۇدەك`
        "قىلىۋاتقانكەن",  # Missing linking `ى` in `-ۋاتقانىكەن`
        "كەلگەنلىگىنى",  # Pre-1985 old-Imla `-لىگى` instead of `-لىكى`
        "ئېلىدۇ",  # Monosyllabic back `ئالماق` keeps `ا` (`ئالىدۇ`) before `-ىدۇ`
        "ئېلاتتى",  # Monosyllabic back `ئالماق` keeps `ا` (`ئالاتتى`) before `-اتتى`
        "بارىپ",  # Monosyllabic back `بارماق` must raise `ا -> ې` (`بېرىپ`) before `-ىپ`
        "كەلىدۇ",  # Monosyllabic front `كەلمەك` must raise `ە -> ې` (`كېلىدۇ`)
        "ئىشلىپ",  # Underlying `ە`-final `ئىشلىمەك` keeps `ە` (`ئىشلەپ`) before `-پ`
        "ئىشلىۋاتقان",  # Underlying `ە`-final `ئىشلىمەك` keeps `ە` (`ئىشلەۋاتقان`)
        "ئوماي",  # Adjective `ئوماق` ("cute") must not parse as `ئو + ماي`
        "كۈرۈپ",  # Noun `كۈرمەك` ("wild oats") must not validate OCR typo for `كۆرۈپ`
    ],
)
def test_rejects_misspelled_uyghur_forms(invalid_word: str):
    reqs = analyze_uyghur_word(invalid_word)
    assert not is_word_verified_by_lexicon(
        reqs, BASE_LEXICON
    ), f"Should reject {invalid_word}"


def test_extract_verified_lemmas_resolves_verbs_nouns_and_pronouns():
    assert "تەگمەك" in extract_verified_lemmas("تەككەندەك", BASE_LEXICON)
    assert "ئوقۇماق" in extract_verified_lemmas("ئوقۇۋاتقانلىرىمىز", BASE_LEXICON)
    assert "ئاپتور" in extract_verified_lemmas("ئاپتورلىرىمىزنىڭ", BASE_LEXICON)
    assert "ئۇ" in extract_verified_lemmas("ئۇنىڭغا", BASE_LEXICON)
    assert "ئىكەن" in extract_verified_lemmas("ئىكەندۇق", BASE_LEXICON)
