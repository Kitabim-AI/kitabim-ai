import { Book } from '@shared/types';
import React, { useState } from 'react';
import { getCategoryLabel } from '../../constants/categories';
import { useI18n } from '../../i18n/I18nContext';
import { isLtrLanguage } from '../../i18n/i18n';
import { isConvertedUyghurScript } from '../../utils/uyghurScript';
import { getBookDisplayAuthor, getBookDisplayTitle } from '../../utils/bookLocalization';

const COVER_PALETTES: readonly [string, string, string][] = [
  ['#0f172a', '#0369a1', '#f59e0b'],
  ['#3b0764', '#6d28d9', '#fbbf24'],
  ['#7c2d12', '#c2410c', '#f59e0b'],
  ['#064e3b', '#047857', '#34d399'],
  ['#1e3a8a', '#0284c7', '#38bdf8'],
  ['#451a03', '#b45309', '#fcd34d'],
  ['#701a75', '#a21caf', '#f472b6'],
  ['#134e4a', '#0f766e', '#5eead4'],
  ['#881337', '#e11d48', '#fda4af'],
  ['#312e81', '#4f46e5', '#a5b4fc'],
];

export function getBookPalette(bookId: string): [string, string, string] {
  let hash = 0;
  for (let i = 0; i < bookId.length; i++) {
    hash = (hash * 31 + bookId.charCodeAt(i)) >>> 0;
  }
  return COVER_PALETTES[hash % COVER_PALETTES.length];
}

interface LibraryBookCoverProps {
  book: Pick<Book, 'id' | 'title' | 'author' | 'volume' | 'coverUrl' | 'categories'>;
  className?: string;
  priority?: boolean;
  children?: React.ReactNode;
}

export const LibraryBookCover: React.FC<LibraryBookCoverProps> = ({
  book,
  className = '',
  priority = false,
  children,
}) => {
  const { t, language } = useI18n();
  const isLtr = isLtrLanguage(language);
  const isUly = isConvertedUyghurScript(language);
  const [imgFailed, setImgFailed] = useState(false);
  const [c1, c2, c3] = getBookPalette(book.id || book.title || 'book');

  const showImage = Boolean(book.coverUrl) && !imgFailed;
  const displayTitle = getBookDisplayTitle(book, language);
  const primaryCategoryRaw = book.categories?.[0];
  const primaryCategory = primaryCategoryRaw
    ? getCategoryLabel(primaryCategoryRaw, language)
    : undefined;
  const rawDisplayAuthor = getBookDisplayAuthor(book, language).trim();
  const displayAuthor =
    rawDisplayAuthor && rawDisplayAuthor !== 'Unknown Author' ? rawDisplayAuthor : '';

  return (
    <div
      className={`relative overflow-hidden select-none bg-slate-900 shadow-lg ${className}`.trim()}
    >
      {showImage ? (
        <img
          src={book.coverUrl!}
          alt={getBookDisplayTitle(book, language)}
          draggable={false}
          loading={priority ? 'eager' : 'lazy'}
          fetchPriority={priority ? 'high' : 'auto'}
          onError={() => setImgFailed(true)}
          className="absolute inset-0 w-full h-full object-cover"
        />
      ) : (
        <div
          dir={isLtr ? 'ltr' : 'rtl'}
          className="absolute inset-0 flex flex-col justify-between p-3 text-white overflow-hidden"
          style={{
            background: `linear-gradient(150deg, ${c1} 0%, ${c2} 58%, ${c3} 135%)`,
          }}
        >
          <div className="absolute inset-2 rounded-lg pointer-events-none border border-amber-200/30" />
          <div className="absolute inset-3 rounded-md pointer-events-none border border-white/10" />
          <svg
            className="absolute -bottom-8 -left-8 w-32 h-32 opacity-15 pointer-events-none"
            viewBox="0 0 100 100"
            aria-hidden="true"
          >
            <polygon
              points="50,4 61,35 94,35 67,55 77,88 50,68 23,88 33,55 6,35 39,35"
              fill="none"
              stroke="white"
              strokeWidth="2"
            />
            <circle cx="50" cy="50" r="28" fill="none" stroke="white" strokeWidth="1.5" />
            <circle cx="50" cy="50" r="14" fill="none" stroke="white" strokeWidth="1.5" />
          </svg>

          <div className="relative z-10 flex items-start justify-between gap-1">
            {primaryCategory ? (
              <span className={`text-[10px] px-2 py-0.5 rounded bg-black/30 text-white/90 font-semibold truncate max-w-[65%] ${isLtr ? '' : 'uyghur-text'}`}>
                {primaryCategory}
              </span>
            ) : (
              <span />
            )}
            {book.volume !== null && book.volume !== undefined && (
              <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold bg-black/35 text-amber-200 border border-amber-300/30 shrink-0 ${isLtr ? '' : 'uyghur-text'}`}>
                {t('book.volume', { volume: book.volume })}
              </span>
            )}
          </div>

          <div className="relative z-10 my-auto py-2 text-center px-1.5">
            <div className="w-7 h-0.5 mx-auto mb-1.5 rounded-full bg-amber-200/70" />
            <div className={`font-bold text-xs sm:text-base leading-snug drop-shadow line-clamp-3 ${(isUly || (language === 'en' && book.titleEn)) ? '' : 'uyghur-text'}`}>
              {displayTitle}
            </div>
            <div className="w-7 h-0.5 mx-auto mt-1.5 rounded-full bg-amber-200/70" />
          </div>

          <div className="relative z-10 text-center">
            <div className={`text-[11px] sm:text-xs text-amber-100/95 truncate font-medium ${(isUly || (language === 'en' && book.authorEn)) ? '' : 'uyghur-text'}`}>
              {displayAuthor}
            </div>
          </div>
        </div>
      )}
      {children}
    </div>
  );
};
