import { Book } from '@shared/types';
import {
  Bookmark as BookmarkIcon,
  BookOpen,
  Clock,
  Eye,
  HardDrive,
  Loader2,
  Share2,
  Sparkles,
  X,
} from 'lucide-react';
import React, { useEffect, useId, useRef, useState } from 'react';
import { getCategoryLabel } from '../../constants/categories';
import { useAuth } from '../../hooks/useAuth';
import { useI18n } from '../../i18n/I18nContext';
import { isLtrLanguage, toHtmlLang } from '../../i18n/i18n';
import { convertUyghurForDisplay, isConvertedUyghurScript } from '../../utils/uyghurScript';
import { PersistenceService } from '../../services/persistenceService';
import { getBookDisplayAuthor, getBookDisplayTitle } from '../../utils/bookLocalization';
import { ShareModal } from '../share/ShareModal';
import { getBookPalette, LibraryBookCover } from './LibraryBookCover';

interface BookPreviewModalProps {
  book: Book | null;
  isBookmarked?: boolean;
  onToggleBookmark?: (book: Book) => void;
  onClose: () => void;
  onReadBook: (book: Book) => void;
}

const parseBold = (str: string): React.ReactNode[] =>
  str.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    part.startsWith('**') && part.endsWith('**') ? (
      <strong key={i} className="font-bold text-[#1a1a1a] dark:text-slate-100">
        {part.slice(2, -2)}
      </strong>
    ) : (
      part
    )
  );

const renderStructuredSummary = (text: string): React.ReactNode =>
  text
    .split('\n')
    .filter((l) => l.trim())
    .map((line, i) => {
      const trimmedLine = line.trim();
      const headingMatch = trimmedLine.match(/^(#{1,6})\s+(.*)/);
      const content = headingMatch ? headingMatch[2] : trimmedLine;

      const listMatch = content.match(/^\*{0,2}(\d+)\.\s+(.*)/);
      if (listMatch) {
        const sectionNum = listMatch[1];
        const rawRest = listMatch[2].trim();
        const colonIdx = rawRest.search(/[:：]/);
        if (colonIdx !== -1 && colonIdx < 80) {
          const headerTitle = rawRest.slice(0, colonIdx).replace(/\*\*/g, '').trim();
          const inlineBody = rawRest.slice(colonIdx + 1).replace(/^\*\*+\s*/, '').trim();
          return (
            <div key={i} className="mb-4 last:mb-0 mt-5 first:mt-0">
              <h3 className="text-[#0369a1] dark:text-[#38bdf8] font-bold text-sm sm:text-base mb-1.5 flex items-center gap-2">
                <span className="w-6 h-6 rounded-lg bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 flex items-center justify-center text-xs shrink-0">
                  {sectionNum}
                </span>
                {headerTitle}
              </h3>
              {inlineBody && (
                <div className="text-slate-700 dark:text-slate-300 text-sm sm:text-base leading-relaxed ps-1">
                  {parseBold(inlineBody)}
                </div>
              )}
            </div>
          );
        }
        const strippedRest = rawRest.replace(/\*\*/g, '').trim();
        if (headingMatch || (rawRest.endsWith('**') && strippedRest.length < 80) || strippedRest.length < 55) {
          return (
            <div key={i} className="mb-2.5 last:mb-0 mt-5 first:mt-0">
              <h3 className="text-[#0369a1] dark:text-[#38bdf8] font-bold text-sm sm:text-base flex items-center gap-2">
                <span className="w-6 h-6 rounded-lg bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 flex items-center justify-center text-xs shrink-0">
                  {sectionNum}
                </span>
                {strippedRest}
              </h3>
            </div>
          );
        }
        return (
          <div key={i} className="flex gap-2.5 mb-3 text-sm sm:text-base">
            <span className="text-[#0369a1] dark:text-[#38bdf8] font-bold shrink-0">
              {sectionNum}.
            </span>
            <span className="text-slate-700 dark:text-slate-300">{parseBold(rawRest)}</span>
          </div>
        );
      }

      const bulletMatch = trimmedLine.match(/^([-*•])\s+(.*)/);
      if (bulletMatch) {
        return (
          <div key={i} className="flex gap-2.5 mb-2 ps-2 text-sm sm:text-base">
            <span className="mt-2.5 w-1.5 h-1.5 rounded-full bg-[#0369a1]/50 dark:bg-[#38bdf8]/50 shrink-0" />
            <span className="text-slate-600 dark:text-slate-300">{parseBold(bulletMatch[2])}</span>
          </div>
        );
      }

      return (
        <p key={i} className="mb-3 last:mb-0 text-slate-700 dark:text-slate-300 text-sm sm:text-base leading-relaxed">
          {parseBold(content)}
        </p>
      );
    });

export const BookPreviewModal: React.FC<BookPreviewModalProps> = ({
  book,
  isBookmarked = false,
  onToggleBookmark,
  onClose,
  onReadBook,
}) => {
  const { t, language } = useI18n();
  const { isAuthenticated } = useAuth();
  const dir = isLtrLanguage(language) ? 'ltr' : 'rtl';
  const isUly = isConvertedUyghurScript(language);
  const titleId = useId();
  const dialogRef = useRef<HTMLDialogElement>(null);

  const [summaryText, setSummaryText] = useState<string | null>(null);
  const [summaryEnText, setSummaryEnText] = useState<string | null>(null);
  const [summaryGeneratedAt, setSummaryGeneratedAt] = useState<string | null>(null);
  const [isLoadingSummary, setIsLoadingSummary] = useState(false);
  const [showShare, setShowShare] = useState(false);
  const [hydratedBook, setHydratedBook] = useState<Book | null>(null);

  const showingEnglishSummary = language === 'en' && Boolean(summaryEnText);
  const rawSummary = showingEnglishSummary ? summaryEnText : summaryText;
  const displayedSummary = isUly && rawSummary ? convertUyghurForDisplay(rawSummary, language, { sentenceCase: true }) : rawSummary;

  // Open native modal dialog and attach light-dismiss fallback where closedBy is absent
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog || !book) return;

    if (!dialog.open) {
      if (typeof dialog.showModal === 'function') {
        dialog.showModal();
      } else {
        dialog.setAttribute('open', '');
      }
    }

    const handleClose = () => {
      dialog.returnValue = '';
      onClose();
    };
    dialog.addEventListener('close', handleClose);

    // Fallback for browsers without HTMLDialogElement.prototype.closedBy
    let cleanupFallback: (() => void) | undefined;
    if (typeof HTMLDialogElement !== 'undefined' && !('closedBy' in HTMLDialogElement.prototype)) {
      const handleBackdropClick = (event: MouseEvent) => {
        if (event.target !== dialog) return;
        const rect = dialog.getBoundingClientRect();
        const isInside =
          rect.top <= event.clientY &&
          event.clientY <= rect.top + rect.height &&
          rect.left <= event.clientX &&
          event.clientX <= rect.left + rect.width;
        if (!isInside) {
          if (typeof dialog.close === 'function') dialog.close();
          else onClose();
        }
      };
      dialog.addEventListener('click', handleBackdropClick);
      cleanupFallback = () => dialog.removeEventListener('click', handleBackdropClick);
    }

    return () => {
      dialog.removeEventListener('close', handleClose);
      cleanupFallback?.();
    };
  }, [book, onClose]);

  // Fetch AI summary (and hydrate full book metadata if opened from a partial stub) when book changes
  useEffect(() => {
    if (!book) return;
    let active = true;
    setSummaryText(null);
    setSummaryEnText(null);
    setSummaryGeneratedAt(null);
    setIsLoadingSummary(true);
    setHydratedBook(null);

    const initialTotalPages = book.totalPages || (book as any).total_pages || 0;
    if (!initialTotalPages && typeof PersistenceService.getBookById === 'function') {
      PersistenceService.getBookById(book.id)
        .then((fullBook) => {
          if (active && fullBook) {
            setHydratedBook(fullBook);
          }
        })
        .catch(() => {});
    }

    PersistenceService.getBookSummary(book.id)
      .then((res) => {
        if (!active) return;
        setSummaryText(res?.summary ?? null);
        setSummaryEnText(res?.summaryEn ?? null);
        setSummaryGeneratedAt(res?.generatedAt ?? null);
      })
      .finally(() => {
        if (active) setIsLoadingSummary(false);
      });

    return () => {
      active = false;
    };
  }, [book?.id]);

  if (!book) return null;

  const displayBook = hydratedBook && hydratedBook.id === book.id ? hydratedBook : book;
  const resolvedTotalPages =
    displayBook.totalPages || (displayBook as any).total_pages || 0;
  const [c1, c2] = getBookPalette(displayBook.id);
  const rawDisplayTitle = getBookDisplayTitle(displayBook, language);
  const titleWithVolume =
    displayBook.volume !== null && displayBook.volume !== undefined
      ? `${rawDisplayTitle} (${t('book.volume', { volume: displayBook.volume })})`
      : rawDisplayTitle;
  const rawDisplayAuthor = getBookDisplayAuthor(displayBook, language).trim();
  const displayAuthor =
    rawDisplayAuthor && rawDisplayAuthor !== 'Unknown Author' ? rawDisplayAuthor : '';

  const closeDialog = () => {
    const el = dialogRef.current;
    if (el && typeof el.close === 'function' && el.open) {
      el.close();
    } else {
      onClose();
    }
  };

  return (
    <>
      <dialog
        ref={dialogRef}
        aria-labelledby={titleId}
        dir={dir}
        {...({ closedby: 'any' } as any)}
        className="book-preview-dialog p-0 w-[min(920px,calc(100vw-1rem))] sm:w-[min(920px,calc(100vw-2rem))] rounded-[20px] sm:rounded-[28px] border border-[#0369a1]/20 dark:border-[#38bdf8]/25 bg-white dark:bg-slate-950 text-[#1a1a1a] dark:text-slate-100 shadow-2xl overflow-hidden"
      >
        <div className="flex flex-col flex-1 min-h-0 overflow-y-auto sm:overflow-hidden custom-scrollbar">
          {/* Atmospheric Banner Header */}
          <div
            className="relative p-4 sm:p-7 text-white shrink-0"
            style={{
              background: `linear-gradient(135deg, #060b18 0%, ${c1} 55%, ${c2} 100%)`,
            }}
          >
            <div className="flex items-start justify-between gap-3 sm:gap-4">
              <div className="flex flex-row items-start sm:items-center gap-3.5 sm:gap-6 min-w-0 flex-1">
                <LibraryBookCover book={displayBook} className="w-20 sm:w-28 aspect-[5/7] shrink-0 rounded-md" />

                <div className="space-y-1.5 sm:space-y-2.5 min-w-0 flex-1">
                  {(displayBook.categories || []).length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5">
                      {(displayBook.categories || []).slice(0, 4).map((cat) => (
                        <span
                          key={cat}
                          className={`px-2 sm:px-2.5 py-0.5 rounded-full text-[11px] sm:text-xs bg-white/15 text-amber-200 font-semibold ${language === 'en' ? '' : 'uyghur-text'}`}
                        >
                          {getCategoryLabel(cat, language)}
                        </span>
                      ))}
                    </div>
                  )}

                  {/* Level-1 heading per modern-web-guidance dialog accessibility rule */}
                  <h1
                    id={titleId}
                    className={`text-base sm:text-2xl md:text-3xl font-bold leading-snug text-white ${language === 'en' && displayBook.titleEn ? '' : 'uyghur-text'}`}
                  >
                    {titleWithVolume}
                  </h1>

                  <div className="flex flex-wrap items-center gap-x-2.5 sm:gap-x-3 gap-y-1 text-xs sm:text-sm text-slate-200/90 uyghur-text">
                    {displayAuthor && (
                      <span className="font-semibold text-amber-300">{displayAuthor}</span>
                    )}
                    {resolvedTotalPages > 0 && (
                      <span>{t('book.pagesCount', { count: resolvedTotalPages })}</span>
                    )}
                    {(displayBook.readCount ?? 0) > 0 && (
                      <span className="inline-flex items-center gap-1">
                        <Eye size={13} />
                        {t('library.showcase.viewsCount', { count: displayBook.readCount })}
                      </span>
                    )}
                  </div>

                  {/* Desktop Actions */}
                  <div className="hidden sm:flex flex-wrap items-center gap-2.5 pt-1">
                    <button
                      type="button"
                      autoFocus
                      onClick={() => {
                        closeDialog();
                        onReadBook(displayBook);
                      }}
                      className="px-5 py-2.5 rounded-xl bg-white text-slate-950 font-bold text-sm inline-flex items-center gap-2 cursor-pointer hover:bg-sky-100 transition-colors shadow-md"
                    >
                      <BookOpen size={16} strokeWidth={2.4} />
                      <span className="uyghur-text">{t('library.showcase.readNow')}</span>
                    </button>

                    {isAuthenticated && onToggleBookmark && (
                      <button
                        type="button"
                        onClick={() => onToggleBookmark(displayBook)}
                        className={`px-4 py-2.5 rounded-xl text-sm font-semibold border inline-flex items-center gap-1.5 cursor-pointer transition-colors ${
                          isBookmarked
                            ? 'bg-amber-400/25 border-amber-300/50 text-amber-200'
                            : 'bg-white/10 border-white/25 text-white hover:bg-white/20'
                        }`}
                      >
                        <BookmarkIcon
                          size={15}
                          className={isBookmarked ? 'fill-current' : ''}
                        />
                        <span className="uyghur-text">
                          {isBookmarked
                            ? t('library.showcase.bookmarked')
                            : t('library.showcase.addBookmark')}
                        </span>
                      </button>
                    )}

                    <button
                      type="button"
                      onClick={() => setShowShare(true)}
                      title={t('share.shareBook')}
                      aria-label={t('share.shareBook')}
                      className="w-10 h-10 rounded-xl bg-white/10 hover:bg-white/20 border border-white/20 text-white flex items-center justify-center cursor-pointer transition-colors"
                    >
                      <Share2 size={16} />
                    </button>
                  </div>
                </div>
              </div>

              <form method="dialog" className="shrink-0">
                <button
                  type="submit"
                  value="close"
                  aria-label={t('common.close')}
                  title={t('common.close')}
                  className="w-9 h-9 sm:w-10 sm:h-10 rounded-xl bg-white/12 hover:bg-white/25 text-white flex items-center justify-center cursor-pointer transition-colors"
                >
                  <X size={18} />
                </button>
              </form>
            </div>

            {/* Mobile Compact Action Row */}
            <div className="flex sm:hidden items-center gap-2 pt-3.5">
              <button
                type="button"
                onClick={() => {
                  closeDialog();
                  onReadBook(displayBook);
                }}
                className="flex-1 justify-center px-4 py-2.5 rounded-xl bg-white text-slate-950 font-bold text-xs inline-flex items-center gap-1.5 cursor-pointer hover:bg-sky-100 transition-colors shadow-md"
              >
                <BookOpen size={15} strokeWidth={2.4} />
                <span className="uyghur-text">{t('library.showcase.readNow')}</span>
              </button>

              {isAuthenticated && onToggleBookmark && (
                <button
                  type="button"
                  onClick={() => onToggleBookmark(displayBook)}
                  className={`px-3.5 py-2.5 rounded-xl text-xs font-semibold border inline-flex items-center gap-1.5 cursor-pointer transition-colors shrink-0 ${
                    isBookmarked
                      ? 'bg-amber-400/25 border-amber-300/50 text-amber-200'
                      : 'bg-white/10 border-white/25 text-white hover:bg-white/20'
                  }`}
                >
                  <BookmarkIcon
                    size={14}
                    className={isBookmarked ? 'fill-current' : ''}
                  />
                  <span className="uyghur-text">
                    {isBookmarked
                      ? t('library.showcase.bookmarked')
                      : t('library.showcase.addBookmark')}
                  </span>
                </button>
              )}

              <button
                type="button"
                onClick={() => setShowShare(true)}
                title={t('share.shareBook')}
                aria-label={t('share.shareBook')}
                className="w-10 h-10 shrink-0 rounded-xl bg-white/10 hover:bg-white/20 border border-white/20 text-white flex items-center justify-center cursor-pointer transition-colors"
              >
                <Share2 size={15} />
              </button>
            </div>
          </div>

          {/* AI Summary Header (sticks to top while scrolling on mobile) */}
          <div className="sticky top-0 z-10 sm:static px-4 sm:px-7 py-2.5 sm:py-3 border-b border-slate-200 dark:border-slate-800 flex items-center gap-2 shrink-0 bg-slate-50/95 dark:bg-slate-900/95 backdrop-blur-md">
            <Sparkles size={15} className="text-[#0369a1] dark:text-[#38bdf8]" />
            <h2 className="text-xs sm:text-sm font-bold text-[#0369a1] dark:text-[#38bdf8] uyghur-text">
              {t('library.showcase.modalSummaryTab')}
            </h2>
          </div>

          {/* Modal Body — scrolls with dialog on mobile, independently on sm+ */}
          <div className="p-4 sm:p-7 sm:overflow-y-auto sm:flex-1 sm:min-h-0 custom-scrollbar">
            {isLoadingSummary ? (
              <div className="py-12 sm:py-16 flex flex-col items-center justify-center gap-4 opacity-60">
                <Loader2 size={36} className="animate-spin text-[#0369a1] dark:text-[#38bdf8]" />
                <p className="text-xs sm:text-sm text-slate-500 dark:text-slate-400 uyghur-text">
                  {t('bookCard.summary.loading')}
                </p>
              </div>
            ) : displayedSummary ? (
              <div className="space-y-4">
                <div
                  dir={showingEnglishSummary || isUly ? 'ltr' : 'rtl'}
                  lang={showingEnglishSummary ? 'en' : toHtmlLang(language)}
                  className={`p-4 sm:p-5 rounded-2xl bg-slate-50/90 dark:bg-slate-900/70 border border-[#0369a1]/10 dark:border-[#38bdf8]/10 ${showingEnglishSummary || isUly ? 'leading-[1.75] text-left' : 'uyghur-text leading-[1.95]'}`}
                >
                  {renderStructuredSummary(displayedSummary)}
                </div>
                {summaryGeneratedAt && (
                  <div className="flex items-center gap-2 text-xs text-slate-400 dark:text-slate-500">
                    <Clock size={13} />
                    <span>
                      {t('common.lastUpdated')}:{' '}
                      {new Date(summaryGeneratedAt).toLocaleDateString()}
                    </span>
                  </div>
                )}
              </div>
            ) : (
              <div className="py-12 sm:py-16 flex flex-col items-center justify-center gap-3 opacity-50 text-center">
                <HardDrive size={40} className="text-slate-400" />
                <p className="text-sm text-slate-500 dark:text-slate-400 uyghur-text">
                  {t('bookCard.summary.noSummary')}
                </p>
              </div>
            )}
          </div>
        </div>
      </dialog>

      {showShare && <ShareModal book={displayBook} onClose={() => setShowShare(false)} />}
    </>
  );
};
