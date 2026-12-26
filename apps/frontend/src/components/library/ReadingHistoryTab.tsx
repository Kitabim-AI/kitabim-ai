import React, { useState, useEffect, useMemo, useRef } from 'react';
import { Search, X, BookOpen, Clock } from 'lucide-react';
import { Book, ReadingProgressEntry } from '@shared/types';
import { useAuth } from '../../hooks/useAuth';
import { useI18n } from '../../i18n/I18nContext';
import { isLtrLanguage } from '../../i18n/i18n';
import { convertUyghurForDisplay, isConvertedUyghurScript } from '../../utils/uyghurScript';
import { PersistenceService } from '../../services/persistenceService';
import { GuestAuthWall } from '../reader/GuestAuthWall';

interface ReadingHistoryTabProps {
  onOpenBook: (bookId: string, pageNumber?: number) => void;
  onCountChange?: (count: number) => void;
  onBrowseBooks?: () => void;
  booksPool?: Book[];
  items?: ReadingProgressEntry[];
  isLoading?: boolean;
}

export const ReadingHistoryTab: React.FC<ReadingHistoryTabProps> = ({
  onOpenBook,
  onCountChange,
  onBrowseBooks,
  booksPool = [],
  items: itemsProp,
  isLoading: isLoadingProp,
}) => {
  const { t, language, dir } = useI18n();
  const effectiveDir = dir ?? (isLtrLanguage(language) ? 'ltr' : 'rtl');
  const { isAuthenticated } = useAuth();

  const isControlled = itemsProp !== undefined;
  const [localItems, setLocalItems] = useState<ReadingProgressEntry[]>([]);
  const [failedImages, setFailedImages] = useState<Set<string>>(new Set());
  const [localIsLoading, setLocalIsLoading] = useState<boolean>(!isControlled);
  const [query, setQuery] = useState<string>('');
  const searchInputRef = useRef<HTMLInputElement>(null);

  const items = isControlled ? itemsProp : localItems;
  const isLoading = isControlled ? Boolean(isLoadingProp) : localIsLoading;

  useEffect(() => {
    if (!isAuthenticated) return;
    searchInputRef.current?.focus();
    const timer = window.setTimeout(() => {
      if (
        !document.activeElement ||
        document.activeElement === document.body ||
        document.activeElement === document.documentElement
      ) {
        searchInputRef.current?.focus();
      }
    }, 50);
    return () => window.clearTimeout(timer);
  }, [isAuthenticated]);

  const booksById = useMemo(() => {
    const map = new Map<string, Book>();
    for (const b of booksPool) {
      map.set(b.id, b);
    }
    return map;
  }, [booksPool]);

  useEffect(() => {
    if (isControlled) return;
    if (!isAuthenticated) {
      setLocalIsLoading(false);
      return;
    }

    let isMounted = true;
    const fetchProgress = async () => {
      setLocalIsLoading(true);
      try {
        const progressList = await PersistenceService.listReadingProgress();
        if (!isMounted) return;
        setLocalItems(progressList);
      } catch (err) {
        console.error('Failed to load reading progress', err);
      } finally {
        if (isMounted) setLocalIsLoading(false);
      }
    };

    fetchProgress();
    return () => {
      isMounted = false;
    };
  }, [isControlled, isAuthenticated]);

  useEffect(() => {
    onCountChange?.(items.length);
  }, [items.length, onCountChange]);

  const filteredItems = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return items;
    return items.filter((item) => {
      const matched = booksById.get(item.bookId);
      const ug = (item.bookTitle || matched?.title || '').toLowerCase();
      const en = (item.bookTitleEn || matched?.titleEn || '').toLowerCase();
      return ug.includes(q) || en.includes(q);
    });
  }, [items, query, booksById]);

  if (!isAuthenticated) {
    return <GuestAuthWall />;
  }

  const formatRelativeDate = (dateStr: string) => {
    try {
      const d = new Date(dateStr);
      return d.toLocaleDateString();
    } catch {
      return '';
    }
  };

  return (
    <div className="space-y-6 sm:space-y-8 animate-fade-in" dir={effectiveDir}>
      {/* Search Header */}
      <div className="flex flex-col-reverse md:flex-row items-center justify-between w-full gap-3 md:gap-4">
        <div className="relative flex-1 lg:flex-none lg:w-[40%] group w-full">
          <div className="absolute inset-y-0 start-4 md:start-5 flex items-center pointer-events-none text-[#0369a1] dark:text-[#38bdf8] transition-colors z-10 font-bold">
            <Search size={18} strokeWidth={3} className="md:w-5 md:h-5" />
          </div>
          <input
            ref={searchInputRef}
            type="text"
            autoFocus
            aria-label={t('library.readingHistory.searchPlaceholder')}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t('library.readingHistory.searchPlaceholder')}
            className={`w-full ps-11 md:ps-14 py-2.5 md:py-3 bg-white dark:bg-slate-900 border-2 border-[#0369a1]/10 dark:border-[#38bdf8]/10 rounded-2xl uyghur-text outline-none focus:border-[#0369a1] dark:focus:border-[#38bdf8] text-slate-800 dark:text-slate-100 transition-all shadow-sm placeholder:text-slate-400 dark:placeholder:text-slate-500 text-base md:pe-14 ${
              query ? 'pe-11' : 'pe-4'
            }`}
            dir={effectiveDir}
          />
          {query && (
            <div className="absolute inset-y-0 end-3 md:end-4 flex items-center gap-1 md:gap-2 z-10">
              <button
                type="button"
                onClick={() => {
                  setQuery('');
                  searchInputRef.current?.focus();
                }}
                aria-label={t('common.clear')}
                title={t('common.clear')}
                className="p-1.5 md:p-2 text-slate-300 dark:text-slate-500 hover:text-red-500 dark:hover:text-red-400 transition-colors cursor-pointer"
              >
                <X strokeWidth={2.5} className="w-4 h-4 md:w-5 md:h-5" />
              </button>
            </div>
          )}
        </div>
      </div>

      {/* Loading Skeleton */}
      {isLoading && (
        <div className="w-full grid grid-cols-2 sm:grid-cols-[repeat(auto-fill,minmax(212px,1fr))] gap-x-3 sm:gap-x-5 gap-y-6 sm:gap-y-9 justify-items-center">
          {Array.from({ length: 6 }).map((_, idx) => (
            <div
              key={idx}
              className="w-full max-w-[232px] h-[265px] sm:h-[365px] bg-white/40 dark:bg-slate-900/40 rounded-2xl sm:rounded-[24px] animate-pulse border border-[#0369a1]/10 dark:border-[#38bdf8]/10"
            />
          ))}
        </div>
      )}

      {/* Empty State */}
      {!isLoading && filteredItems.length === 0 && (
        <div className="text-center py-16 px-4 bg-white/60 dark:bg-slate-900/40 backdrop-blur-md rounded-3xl border border-slate-200/80 dark:border-slate-800 max-w-lg mx-auto shadow-sm">
          <div className="w-16 h-16 rounded-2xl bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 flex items-center justify-center mx-auto mb-4 text-[#0369a1] dark:text-[#38bdf8]">
            <BookOpen size={32} strokeWidth={1.75} />
          </div>
          <h3 className="text-lg font-bold text-slate-800 dark:text-slate-100 uyghur-text mb-2">
            {t('library.readingHistory.empty')}
          </h3>
          <p className="text-sm text-slate-500 dark:text-slate-400 uyghur-text mb-6">
            {t('library.readingHistory.emptyHint')}
          </p>
          {onBrowseBooks && (
            <button
              onClick={onBrowseBooks}
              className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950 font-semibold text-sm shadow-sm hover:opacity-95 transition-all"
            >
              <span className="uyghur-text">{t('library.readingHistory.browseBooks')}</span>
            </button>
          )}
        </div>
      )}

      {/* Books Grid — same card & cover size as Library / Discovery */}
      {!isLoading && filteredItems.length > 0 && (
        <div className="w-full grid grid-cols-2 sm:grid-cols-[repeat(auto-fill,minmax(212px,1fr))] gap-x-3 sm:gap-x-5 gap-y-6 sm:gap-y-9 justify-items-center">
          {filteredItems.map((item) => {
            const matchedBook = booksById.get(item.bookId);
            const titleEn = (matchedBook?.titleEn || item.bookTitleEn || '').trim();
            const authorEn = (matchedBook?.authorEn || item.bookAuthorEn || '').trim();
            const showingEnglishTitle = language === 'en' && Boolean(titleEn);
            const isConverted = isConvertedUyghurScript(language);
            const rawDisplayTitle = showingEnglishTitle
              ? titleEn
              : item.bookTitle || matchedBook?.title || '';
            const displayTitle = isConverted && rawDisplayTitle
              ? convertUyghurForDisplay(rawDisplayTitle, language, { titleCase: true })
              : rawDisplayTitle;
            const showingEnglishAuthor = language === 'en' && Boolean(authorEn);
            const rawAuthor = showingEnglishAuthor
              ? authorEn
              : matchedBook?.author || item.bookAuthor || '';
            const trimmedAuthor =
              rawAuthor && rawAuthor.trim() && rawAuthor.trim() !== 'Unknown Author'
                ? rawAuthor.trim()
                : '';
            const displayAuthor = isConverted && trimmedAuthor
              ? convertUyghurForDisplay(trimmedAuthor, language, { titleCase: true })
              : trimmedAuthor;
            const showCoverImg =
              Boolean(item.bookCoverUrl) && !failedImages.has(item.bookId);

            return (
              <div
                key={item.bookId}
                role="button"
                tabIndex={0}
                onClick={() => onOpenBook(item.bookId, item.pageNumber)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    onOpenBook(item.bookId, item.pageNumber);
                  }
                }}
                className="group relative w-full max-w-[232px] bg-white/80 dark:bg-slate-900/60 backdrop-blur-xl rounded-2xl sm:rounded-[24px] p-2.5 sm:p-4 cursor-pointer transition-all duration-300 border border-[#0369a1]/10 dark:border-[#38bdf8]/10 hover:border-[#0369a1]/35 dark:hover:border-[#38bdf8]/40 hover:-translate-y-1.5 hover:shadow-[0_12px_24px_rgba(3,105,161,0.12)] dark:hover:shadow-[0_12px_24px_rgba(56,189,248,0.16)] active:-translate-y-2 shadow-md flex flex-col justify-between"
              >
                <div>
                  {/* Book Cover — identical aspect-[5/7] & inset padding as BookCard / Discovery */}
                  <div className="relative w-full aspect-[5/7] mb-2.5 sm:mb-4 rounded-lg sm:rounded-xl overflow-hidden shadow-lg transition-transform duration-300 group-hover:scale-[1.03] group-hover:shadow-xl bg-slate-900">
                    {showCoverImg ? (
                      <img
                        src={item.bookCoverUrl!}
                        alt={displayTitle}
                        className="absolute inset-0 w-full h-full object-cover"
                        loading="lazy"
                        onError={() =>
                          setFailedImages((prev) => new Set(prev).add(item.bookId))
                        }
                      />
                    ) : (
                      <div className="absolute inset-0 bg-gradient-to-br from-[#FFD54F] via-[#FF9800] to-[#F06292] flex items-center justify-center">
                        <div
                          className="absolute inset-0 opacity-20"
                          style={{
                            backgroundImage:
                              'repeating-linear-gradient(45deg, transparent, transparent 20px, rgba(255,255,255,0.1) 20px, rgba(255,255,255,0.1) 40px)',
                          }}
                        />
                        <span className="text-4xl sm:text-5xl drop-shadow-lg">📖</span>
                      </div>
                    )}

                    {/* Last Page Pill Overlay */}
                    {item.pageNumber && (
                      <div className={`absolute top-2 end-2 z-20 px-2 py-0.5 rounded-lg bg-slate-950/80 backdrop-blur-md text-white text-[10px] sm:text-[11px] font-bold border border-white/10 shadow-sm ${isLtrLanguage(language) ? '' : 'uyghur-text'}`}>
                        {t('library.readingHistory.lastReadPage', { page: item.pageNumber })}
                      </div>
                    )}
                  </div>

                  {/* Book Title */}
                  <h3
                    dir={showingEnglishTitle || isConvertedUyghurScript(language) ? 'ltr' : 'rtl'}
                    className={`text-start font-bold text-[#1a1a1a] dark:text-slate-100 text-xs sm:text-base leading-snug line-clamp-2 min-h-[2.25rem] sm:min-h-[2.85rem] ${showingEnglishTitle || isConvertedUyghurScript(language) ? '' : 'uyghur-text'}`}
                    title={displayTitle}
                  >
                    {displayTitle}
                  </h3>
                </div>

                {/* Footer Metadata */}
                <div className="flex items-center justify-between text-[10px] sm:text-xs pt-2 mt-2 border-t border-[#0369a1]/5 dark:border-[#38bdf8]/10">
                  <div className={`text-[#0369a1] dark:text-[#38bdf8] font-medium truncate max-w-[55%] ${showingEnglishAuthor || isConvertedUyghurScript(language) ? '' : 'uyghur-text'}`}>
                    {displayAuthor}
                  </div>
                  <div className="flex items-center gap-1.5 text-[#64748b] dark:text-slate-400 shrink-0 font-medium">
                    <Clock size={12} />
                    <span>{formatRelativeDate(item.updatedAt)}</span>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
