import { Language } from './i18n';

const LOCALE_PREFIX_RE = /^\/(en|uly|cyr)(\/|$)/i;

/** Returns 'en', 'uly', or 'cyr' if pathname starts with a locale prefix, otherwise null. */
export function getLocaleFromPath(pathname: string): 'en' | 'uly' | 'cyr' | null {
  const match = pathname.match(LOCALE_PREFIX_RE);
  if (!match) return null;
  const code = match[1].toLowerCase();
  return code === 'en' || code === 'uly' || code === 'cyr' ? code : null;
}

/** Strips a leading '/en', '/uly', or '/cyr' segment from pathname, preserving a leading '/'. */
export function stripLocalePrefix(pathname: string): string {
  if (!LOCALE_PREFIX_RE.test(pathname)) return pathname || '/';
  const stripped = pathname.replace(/^\/(en|uly|cyr)(?=\/|$)/i, '');
  return stripped.startsWith('/') ? stripped : `/${stripped}`;
}

/** Applies or removes the locale prefix ('/en', '/uly', or '/cyr') for the given language. */
export function withLocalePrefix(pathname: string, lang: Language): string {
  const base = stripLocalePrefix(pathname || '/');
  if (lang === 'en' || lang === 'uly' || lang === 'cyr') {
    return base === '/' ? `/${lang}/` : `/${lang}${base}`;
  }
  return base;
}
