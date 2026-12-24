import { Language } from './i18n';

const LOCALE_PREFIX_RE = /^\/(en|uly)(\/|$)/i;

/** Returns 'en' or 'uly' if pathname starts with '/en' or '/uly', otherwise null. */
export function getLocaleFromPath(pathname: string): 'en' | 'uly' | null {
  const match = pathname.match(LOCALE_PREFIX_RE);
  if (!match) return null;
  const code = match[1].toLowerCase();
  return code === 'en' || code === 'uly' ? code : null;
}

/** Strips a leading '/en' or '/uly' segment from pathname, preserving a leading '/'. */
export function stripLocalePrefix(pathname: string): string {
  if (!LOCALE_PREFIX_RE.test(pathname)) return pathname || '/';
  const stripped = pathname.replace(/^\/(en|uly)(?=\/|$)/i, '');
  return stripped.startsWith('/') ? stripped : `/${stripped}`;
}

/** Applies or removes the locale prefix ('/en' or '/uly') for the given language. */
export function withLocalePrefix(pathname: string, lang: Language): string {
  const base = stripLocalePrefix(pathname || '/');
  if (lang === 'en' || lang === 'uly') {
    return base === '/' ? `/${lang}/` : `/${lang}${base}`;
  }
  return base;
}
