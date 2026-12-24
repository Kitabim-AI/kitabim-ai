import enTranslations from '../locales/en.json';
import ugTranslations from '../locales/ug.json';
import ulyTranslations from '../locales/uly.json';

export type Language = 'ug' | 'en' | 'uly';

export const translations = {
  ug: ugTranslations,
  en: enTranslations,
  uly: ulyTranslations,
};

export const defaultLanguage: Language = 'ug';

export function isLtrLanguage(lang: Language | string): boolean {
  return lang === 'en' || lang === 'uly';
}

/** Standard BCP-47 lang attribute for the HTML document / content elements. */
export function toHtmlLang(lang: Language | string): string {
  if (lang === 'uly') return 'ug-Latn';
  if (lang === 'en') return 'en';
  return 'ug';
}

export function getNestedTranslation(obj: any, path: string): string {
  return path.split('.').reduce((current, key) => current?.[key], obj) || path;
}
