import { Language } from './i18n';

const EN_PREFIX_RE = /^\/en(\/|$)/i;

/** Returns 'en' if pathname starts with '/en' (or '/en/'), otherwise null. */
export function getLocaleFromPath(pathname: string): 'en' | null {
  return EN_PREFIX_RE.test(pathname) ? 'en' : null;
}

/** Strips a leading '/en' segment from pathname, preserving a leading '/'. */
export function stripLocalePrefix(pathname: string): string {
  if (!EN_PREFIX_RE.test(pathname)) return pathname || '/';
  const stripped = pathname.replace(/^\/en(?=\/|$)/i, '');
  return stripped.startsWith('/') ? stripped : `/${stripped}`;
}

/** Applies or removes the '/en' prefix for the given language. */
export function withLocalePrefix(pathname: string, lang: Language): string {
  const base = stripLocalePrefix(pathname || '/');
  if (lang === 'en') {
    return base === '/' ? '/en/' : `/en${base}`;
  }
  return base;
}
