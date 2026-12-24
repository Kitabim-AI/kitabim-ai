import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import React from 'react';
import cases from '../../../../../packages/backend-core/tests/fixtures/uyghur_cyrillic_cases.json';
import ugTranslations from '../../locales/ug.json';
import cyrTranslations from '../../locales/cyr.json';
import { getLocaleFromPath, stripLocalePrefix, withLocalePrefix } from '../../i18n/localePath';
import { toHtmlLang, isLtrLanguage } from '../../i18n/i18n';
import { getBookDisplayAuthor, getBookDisplayTitle } from '../../utils/bookLocalization';
import { getCategoryLabel } from '../../constants/categories';
import { getAlphabetLabel } from '../../utils/uyghurAlphabet';
import { formatQuranAyahCyr, formatQuranAyahForLanguage } from '../../utils/quranUtils';
import { formatShareSource } from '../../utils/shareText';
import { cyrToUey, ueyToCyr, ueyToCyrMarkdown } from '../../utils/uyghurCyrillic';
import {
  convertUyghurForDisplay,
  formatShortPageBadge,
  getScriptListSeparator,
  inputToUey,
  isConvertedHtmlLang,
  isConvertedUyghurScript,
} from '../../utils/uyghurScript';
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

describe('Uyghur Cyrillic transliteration', () => {
  it.each(cases)('converts UEY to Cyrillic: $uey', (tc: any) => {
    const output = tc.markdown
      ? ueyToCyrMarkdown(tc.uey, { sentenceCase: false, preserveArabic: true })
      : ueyToCyr(tc.uey, { preserveArabic: tc.preserve_arabic !== false });
    expect(output).toBe(tc.cyr);

    if (tc.cyr_sentence) {
      expect(ueyToCyr(tc.uey, { sentenceCase: true })).toBe(tc.cyr_sentence);
    }
  });

  it('round-trips Cyrillic to UEY including omitted and explicit hard sign', () => {
    expect(cyrToUey('муамилә')).toBe('مۇئامىلە');
    expect(cyrToUey('муъамилә')).toBe('مۇئامىلە');
    expect(cyrToUey('саәт')).toBe('سائەت');
    expect(cyrToUey('аилә')).toBe('ئائىلە');
    expect(cyrToUey('қуръан')).toBe('قۇرئان');
    expect(cyrToUey('мәсъул')).toBe('مەسئۇل');
    expect(cyrToUey('Зерәкчақ')).toBe('زېرەكچاق');
    expect(cyrToUey('яхши')).toBe('ياخشى');
    expect(cyrToUey('юрт')).toBe('يۇرت');
    expect(cyrToUey('елим')).toBe('ئېلىم');
    expect(cyrToUey('йезиқ')).toBe('يېزىق');
    expect(cyrToUey('йәкшәнбә')).toBe('يەكشەنبە');
    expect(cyrToUey('йол')).toBe('يول');
    expect(cyrToUey('журнал')).toBe('ژۇرنال');
    expect(cyrToUey('җәмъий')).toBe('جەمئىي');
  });

  it('preserves fenced code blocks and ref targets in markdown', () => {
    const md = 'تەپسىلات: [بەت](ref:abc-1:12)\n```js\nconst x = "ق";\n```';
    const out = ueyToCyrMarkdown(md, { sentenceCase: true });
    expect(out).toContain('[бәт](ref:abc-1:12)');
    expect(out).toContain('const x = "ق";');
  });

  it('capitalizes after opening guillemet quote', () => {
    expect(ueyToCyr('«киتابىم» ناملىق ئەسەر.', { sentenceCase: true })).toBe(
      '«Китабим» намлиқ әсәр.'
    );
  });
});

describe('Cyrillic locale files, routing, and script dispatcher', () => {
  it('has 100% key and placeholder parity between ug.json and cyr.json with no stray Arabic script', () => {
    const ugFlat = flattenKeys(ugTranslations as any);
    const cyrFlat = flattenKeys(cyrTranslations as any);
    expect(Object.keys(cyrFlat).sort()).toEqual(Object.keys(ugFlat).sort());

    const phRe = /\{\{[^}]+\}\}/g;
    const arRe = /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]/;
    for (const key of Object.keys(ugFlat)) {
      const ugPh = (ugFlat[key].match(phRe) || []).sort();
      const cyrPh = (cyrFlat[key].match(phRe) || []).sort();
      expect(cyrPh, `Placeholder mismatch at ${key}`).toEqual(ugPh);
      expect(arRe.test(cyrFlat[key]), `Arabic char leaked at ${key}: ${cyrFlat[key]}`).toBe(false);
    }
  });

  it('handles /cyr/ subpath routing helpers and BCP-47 lang mapping', () => {
    expect(getLocaleFromPath('/cyr')).toBe('cyr');
    expect(getLocaleFromPath('/cyr/')).toBe('cyr');
    expect(getLocaleFromPath('/cyr/library/all-books')).toBe('cyr');
    expect(stripLocalePrefix('/cyr/chat')).toBe('/chat');
    expect(withLocalePrefix('/', 'cyr')).toBe('/cyr/');
    expect(withLocalePrefix('/library', 'cyr')).toBe('/cyr/library');
    expect(withLocalePrefix('/en/library', 'cyr')).toBe('/cyr/library');
    expect(withLocalePrefix('/uly/library', 'cyr')).toBe('/cyr/library');
    expect(withLocalePrefix('/cyr/library', 'en')).toBe('/en/library');
    expect(withLocalePrefix('/cyr/library', 'uly')).toBe('/uly/library');
    expect(withLocalePrefix('/cyr/library', 'ug')).toBe('/library');
    expect(withLocalePrefix('/cyr/', 'ug')).toBe('/');

    expect(isLtrLanguage('cyr')).toBe(true);
    expect(toHtmlLang('cyr')).toBe('ug-Cyrl');
  });

  it('dispatches cleanly through uyghurScript helpers', () => {
    expect(isConvertedUyghurScript('cyr')).toBe(true);
    expect(isConvertedUyghurScript('uly')).toBe(true);
    expect(isConvertedUyghurScript('ug')).toBe(false);
    expect(isConvertedUyghurScript('en')).toBe(false);

    expect(isConvertedHtmlLang('ug-Cyrl')).toBe(true);
    expect(isConvertedHtmlLang('ug-Latn')).toBe(true);
    expect(isConvertedHtmlLang('ug')).toBe(false);

    expect(convertUyghurForDisplay('ئۇيغۇرچە', 'cyr')).toBe('уйғурчә');
    expect(inputToUey('уйғурчә', 'cyr')).toBe('ئۇيغۇرچە');
    expect(formatShortPageBadge(5, 'cyr')).toBe('5-бәт');
    expect(getScriptListSeparator('cyr')).toBe(', ');
    expect(getScriptListSeparator('ug')).toBe('، ');
  });
});

describe('Cyrillic localization helpers & MarkdownContent', () => {
  it('formats book titles, authors, categories, alphabet labels, Quran, and share source', () => {
    const book = { title: 'ئۇيغۇر تارىخى', author: 'ئابدۇللا قادىرى' };
    expect(getBookDisplayTitle(book, 'cyr')).toBe('Уйғур Тарихи');
    expect(getBookDisplayAuthor(book, 'cyr')).toBe('Абдулла Қадири');
    expect(getCategoryLabel('ئۇيغۇر ئەدەبىياتى', 'cyr')).toBe('Уйғур Әдәбияти');
    expect(getAlphabetLabel('ئې', 'cyr')).toBe('Е');
    expect(getAlphabetLabel('ج', 'cyr')).toBe('Җ');
    expect(getAlphabetLabel('ژ', 'cyr')).toBe('Ж');
    expect(formatQuranAyahCyr('ھەممە ئادەم (1)')).toBe('Һәммә адәм.');
    expect(formatQuranAyahForLanguage('ھەممە ئادەم (1)', 'cyr')).toBe('Һәммә адәм.');
    expect(
      formatShareSource({
        bookTitle: 'Уйғур Тарихи',
        bookAuthor: 'Абдулла Қадири',
        pageNumber: 5,
        language: 'cyr',
      })
    ).toBe('— «Уйғур Тарихи» (Абдулла Қадири), 5-бәт');
  });

  it('renders MarkdownContent in Cyrillic while preserving Arabic Quranic text', () => {
    render(
      <MarkdownContent
        content="بىسمىللاھ: بِسْمِ اللَّهِ الرَّحْمَٰنِ الرَّحِيمِ"
        dir="ltr"
        lang="ug-Cyrl"
      />
    );
    expect(screen.getByText(/Бисмиллаһ:/)).toBeTruthy();
    expect(screen.getByText(/بِسْمِ اللَّهِ الرَّحْمَٰنِ الرَّحِيمِ/)).toBeTruthy();
  });
});
