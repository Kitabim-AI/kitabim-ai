import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import React from 'react';
import cases from '../../../../../packages/backend-core/tests/fixtures/uyghur_translit_cases.json';
import ugTranslations from '../../locales/ug.json';
import ulyTranslations from '../../locales/uly.json';
import { getLocaleFromPath, stripLocalePrefix, withLocalePrefix } from '../../i18n/localePath';
import { toHtmlLang, isLtrLanguage } from '../../i18n/i18n';
import { getBookDisplayAuthor, getBookDisplayTitle } from '../../utils/bookLocalization';
import { getCategoryLabel } from '../../constants/categories';
import { getAlphabetLabel } from '../../utils/uyghurAlphabet';
import { formatQuranAyahUly } from '../../utils/quranUtils';
import { formatShareSource } from '../../utils/shareText';
import { ueyToUly, ueyToUlyMarkdown, ulyToUey } from '../../utils/uyghurTranslit';
import { MarkdownContent } from '../../components/common/MarkdownContent';

function flattenKeys(obj: Record<string, any>, prefix = ''): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(obj)) {
    const key = prefix ? `${prefix}.${k}` : k;
    if (v && typeof v === 'object' && !Array.isArray(v)) {
      Object.assign(out, flattenKeys(v, key));
    } else if (typeof v === 'string') {
      out[key] = v;
    }
  }
  return out;
}

describe('ULY transliteration (2008 Wikipedia standard)', () => {
  it.each(cases)('converts UEY to ULY: $uey', (tc: any) => {
    const output = tc.markdown
      ? ueyToUlyMarkdown(tc.uey, { sentenceCase: false, preserveArabic: true })
      : ueyToUly(tc.uey, { preserveArabic: tc.preserve_arabic !== false });
    expect(output).toBe(tc.uly);

    if (tc.uly_sentence) {
      expect(ueyToUly(tc.uey, { sentenceCase: true })).toBe(tc.uly_sentence);
    }
  });

  it('emits apostrophe for medial hamza and tolerates omitted apostrophe on input', () => {
    expect(ueyToUly('مۇئامىلە')).toBe("mu'amile");
    expect(ulyToUey('muamile')).toBe('مۇئامىلە');
    expect(ulyToUey("mu'amile")).toBe('مۇئامىلە');

    expect(ueyToUly('سائەت')).toBe("sa'et");
    expect(ulyToUey('saet')).toBe('سائەت');

    expect(ueyToUly('ئائىلە')).toBe("a'ile");
    expect(ulyToUey('aile')).toBe('ئائىلە');
  });

  it('handles consonant+hamza+vowel, digraph breaks, legacy é, and curly quotes', () => {
    expect(ueyToUly('قۇرئان')).toBe("qur'an");
    expect(ulyToUey("qur'an")).toBe('قۇرئان');
    expect(ulyToUey('qur\u2019an')).toBe('قۇرئان');

    expect(ueyToUly('«لېيىغان بۇلاق» ناملىق كىتاب.', { sentenceCase: true })).toBe('“Lëyighan bulaq” namliq kitab.');

    expect(ueyToUly('ۋىجدانغا')).toBe("wijdan'gha");
    expect(ulyToUey("wijdan'gha")).toBe('ۋىجدانغا');

    expect(ulyToUey('kérek')).toBe('كېرەك');
    expect(ulyToUey('kërek')).toBe('كېرەك');
    expect(ulyToUey('Zérekchaq')).toBe('زېرەكچاق');
  });

  it('preserves fenced code blocks and ref targets in markdown', () => {
    const md = 'تەپسىلات: [بەت](ref:abc-1:12)\n```js\nconst x = "ق";\n```';
    const out = ueyToUlyMarkdown(md, { sentenceCase: true });
    expect(out).toContain('[bet](ref:abc-1:12)');
    expect(out).toContain('const x = "ق";');
  });
});

describe('ULY locale files & routing', () => {
  it('has 100% key and placeholder parity between ug.json and uly.json with no stray Arabic script', () => {
    const ugFlat = flattenKeys(ugTranslations as any);
    const ulyFlat = flattenKeys(ulyTranslations as any);
    expect(Object.keys(ulyFlat).sort()).toEqual(Object.keys(ugFlat).sort());

    const phRe = /\{\{[^}]+\}\}/g;
    const arRe = /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]/;
    for (const key of Object.keys(ugFlat)) {
      const ugPh = (ugFlat[key].match(phRe) || []).sort();
      const ulyPh = (ulyFlat[key].match(phRe) || []).sort();
      expect(ulyPh, `Placeholder mismatch at ${key}`).toEqual(ugPh);
      expect(arRe.test(ulyFlat[key]), `Arabic char leaked at ${key}: ${ulyFlat[key]}`).toBe(false);
    }
  });

  it('handles /uly/ subpath routing helpers and BCP-47 lang mapping', () => {
    expect(getLocaleFromPath('/uly')).toBe('uly');
    expect(getLocaleFromPath('/uly/')).toBe('uly');
    expect(getLocaleFromPath('/uly/library/all-books')).toBe('uly');
    expect(stripLocalePrefix('/uly/chat')).toBe('/chat');
    expect(withLocalePrefix('/', 'uly')).toBe('/uly/');
    expect(withLocalePrefix('/library', 'uly')).toBe('/uly/library');
    expect(withLocalePrefix('/en/library', 'uly')).toBe('/uly/library');
    expect(withLocalePrefix('/uly/library', 'en')).toBe('/en/library');
    expect(withLocalePrefix('/uly/library', 'ug')).toBe('/library');
    expect(withLocalePrefix('/uly/', 'ug')).toBe('/');

    expect(isLtrLanguage('uly')).toBe(true);
    expect(isLtrLanguage('en')).toBe(true);
    expect(isLtrLanguage('ug')).toBe(false);
    expect(toHtmlLang('uly')).toBe('ug-Latn');
    expect(toHtmlLang('en')).toBe('en');
    expect(toHtmlLang('ug')).toBe('ug');
  });
});

describe('ULY localization helpers & MarkdownContent', () => {
  it('formats book titles, authors, categories, alphabet labels, Quran, and share source', () => {
    const book = { title: 'ئۇيغۇر تارىخى', author: 'ئابدۇللا قادىرى' };
    expect(getBookDisplayTitle(book, 'uly')).toBe('Uyghur Tarixi');
    expect(getBookDisplayAuthor(book, 'uly')).toBe('Abdulla Qadiri');
    expect(getCategoryLabel('ئۇيغۇر ئەدەبىياتى', 'uly')).toBe('Uyghur Edebiyati');
    expect(getAlphabetLabel('ئې', 'uly')).toBe('Ë');
    expect(getAlphabetLabel('چ', 'uly')).toBe('Ch');
    expect(formatQuranAyahUly('ھەممە ئادەم (1)')).toBe('Hemme adem.');
    expect(
      formatShareSource({
        bookTitle: 'Uyghur Tarixi',
        bookAuthor: 'Abdulla Qadiri',
        pageNumber: 5,
        language: 'uly',
      })
    ).toBe('— “Uyghur Tarixi” (Abdulla Qadiri), 5-bet');
  });

  it('renders MarkdownContent in ULY while preserving Arabic Quranic text', () => {
    render(
      <MarkdownContent
        content="بىسمىللاھ: بِسْمِ اللَّهِ الرَّحْمَٰنِ الرَّحِيمِ"
        dir="ltr"
        lang="ug-Latn"
        transliterateToUly
      />
    );
    expect(screen.getByText(/Bismillah:/)).toBeTruthy();
    expect(screen.getByText(/بِسْمِ اللَّهِ الرَّحْمَٰنِ الرَّحِيمِ/)).toBeTruthy();
  });
});
