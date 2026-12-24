/**
 * Unified Uyghur script dispatcher across UEY ('ug'), ULY ('uly'), and Cyrillic ('cyr').
 * Centralizes display transliteration and input→UEY reverse conversion so components
 * don't duplicate per-script branching.
 */

import { ueyToCyr, ueyToCyrMarkdown, cyrToUey } from './uyghurCyrillic';
import { ueyToUly, ueyToUlyMarkdown, ulyToUey, UeyToUlyOptions } from './uyghurTranslit';

export type ConvertedUyghurScript = 'uly' | 'cyr';

/** True when active UI language displays canonical UEY data transliterated into another script. */
export function isConvertedUyghurScript(language: string): language is ConvertedUyghurScript {
  return language === 'uly' || language === 'cyr';
}

/** True when an HTML lang attribute requests transliterated Markdown rendering. */
export function isConvertedHtmlLang(lang?: string): boolean {
  return lang === 'ug-Latn' || lang === 'ug-Cyrl';
}

/** Convert canonical UEY text for UI display according to active language. */
export function convertUyghurForDisplay(
  text: string | null | undefined,
  language: string,
  options?: UeyToUlyOptions
): string {
  if (!text) return '';
  if (language === 'uly') return ueyToUly(text, options);
  if (language === 'cyr') return ueyToCyr(text, options);
  return text;
}

/** Convert canonical UEY Markdown for UI display according to active language / HTML lang. */
export function convertUyghurMarkdownForDisplay(
  content: string,
  langOrScript: string,
  options?: UeyToUlyOptions
): string {
  if (!content) return '';
  if (langOrScript === 'uly' || langOrScript === 'ug-Latn') {
    return ueyToUlyMarkdown(content, options);
  }
  if (langOrScript === 'cyr' || langOrScript === 'ug-Cyrl') {
    return ueyToCyrMarkdown(content, options);
  }
  return content;
}

/** Convert user input typed in ULY or Cyrillic back to canonical UEY for search/RAG. */
export function inputToUey(text: string, language: string): string {
  if (!text) return '';
  if (language === 'uly') return ulyToUey(text);
  if (language === 'cyr') return cyrToUey(text);
  return text;
}

/** Localized short page badge (e.g., '5-bet', '5-бәт', '5-بەت'). */
export function formatShortPageBadge(page: number | string, language: string): string {
  if (language === 'uly') return `${page}-bet`;
  if (language === 'cyr') return `${page}-бәт`;
  if (language === 'en') return `p. ${page}`;
  return `${page}-بەت`;
}

/** Localized comma separator for inline lists (synonyms, citations). */
export function getScriptListSeparator(language: string): string {
  return language === 'ug' ? '، ' : ', ';
}
