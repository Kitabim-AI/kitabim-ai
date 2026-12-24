import type { Book } from '@shared/types';

type LocalizableBook = Pick<Partial<Book>, 'title' | 'author' | 'titleEn' | 'authorEn'> & {
  title_en?: string | null;
  author_en?: string | null;
};

export function getBookDisplayTitle(
  book: LocalizableBook | null | undefined,
  language: string
): string {
  if (!book) return '';
  if (language === 'en') {
    const en = (book.titleEn ?? book.title_en ?? '').trim();
    if (en) return en;
  }
  return book.title || '';
}

export function getBookDisplayAuthor(
  book: LocalizableBook | null | undefined,
  language: string
): string {
  if (!book) return '';
  if (language === 'en') {
    const en = (book.authorEn ?? book.author_en ?? '').trim();
    if (en) return en;
  }
  return book.author || '';
}
