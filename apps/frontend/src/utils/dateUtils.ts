import type { Language } from '../i18n/i18n';

/**
 * Formats an ISO timestamp for UI display without leaking English month/meridiem
 * labels ("Nov", "PM") when the active UI language is Uyghur ('ug').
 */
export function formatLocalizedDateTime(
  iso: string,
  language: Language = 'ug'
): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) {
    return iso;
  }

  if (language === 'en') {
    return d.toLocaleDateString('en-US', {
      year: 'numeric',
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  }

  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
