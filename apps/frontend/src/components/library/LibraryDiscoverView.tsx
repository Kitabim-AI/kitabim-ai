import {
  Book,
  CuratedCollectionItem,
  LibraryCategoryCount,
  LibraryShowcaseResponse,
  ReadingProgressEntry,
} from '@shared/types';
import {
  ArrowLeft,
  ArrowRight,
  Bookmark as BookmarkIcon,
  BookOpen,
  Bot,
  Eye,
  LibraryBig,
  Pause,
  Play,
  Sparkles,
} from 'lucide-react';
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { getCategoryLabel } from '../../constants/categories';
import { useAuth } from '../../hooks/useAuth';
import { useI18n } from '../../i18n/I18nContext';
import { isLtrLanguage } from '../../i18n/i18n';
import { convertUyghurForDisplay, isConvertedUyghurScript } from '../../utils/uyghurScript';
import { PersistenceService } from '../../services/persistenceService';
import { getBookDisplayAuthor, getBookDisplayTitle } from '../../utils/bookLocalization';
import { getBookPalette, LibraryBookCover } from './LibraryBookCover';
import { LibraryShelfCarousel } from './LibraryShelfCarousel';

interface LibraryDiscoverViewProps {
  bookmarkedIds: Set<string>;
  onToggleBookmark: (book: Book) => void;
  onOpenBook: (book: Book | { id: string }, pageNumber?: number) => void;
  onOpenPreview: (book: Book) => void;
  onAskBook: (book: Book, question?: string, evalId?: number | null) => void;
  onSelectCategory: (category: string) => void;
  onSelectCollection: (collection: CuratedCollectionItem) => void;
  onShowcaseLoaded?: (categories: LibraryCategoryCount[], allPool: Book[]) => void;
  showcase?: LibraryShowcaseResponse | null;
  isShowcaseLoading?: boolean;
  progressItems?: ReadingProgressEntry[];
}

const COLLECTION_GRADIENTS = [
  'linear-gradient(135deg, #0f172a 0%, #1e3a8a 55%, #b45309 100%)',
  'linear-gradient(135deg, #3b0764 0%, #7c2d12 60%, #d97706 100%)',
  'linear-gradient(135deg, #064e3b 0%, #0f766e 60%, #0369a1 100%)',
  'linear-gradient(135deg, #1e1b4b 0%, #4338ca 55%, #0284c7 100%)',
];

function formatCompactCount(n: number): string {
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`;
  return String(n);
}

interface HeroSynopsisWithLinkProps {
  synopsis: string;
  moreLabel: string;
  onOpenSummary: () => void;
  isEnglish?: boolean;
  isUiEnglish?: boolean;
}

const HeroSynopsisWithLink: React.FC<HeroSynopsisWithLinkProps> = ({
  synopsis,
  moreLabel,
  onOpenSummary,
  isEnglish = false,
  isUiEnglish = false,
}) => {
  const paraRef = useRef<HTMLParagraphElement>(null);
  const textRef = useRef<HTMLSpanElement>(null);
  const lastWidthRef = useRef<number>(0);
  const [displayText, setDisplayText] = useState<string>(() => {
    const clean = synopsis.trim();
    return clean ? `${clean} ` : '';
  });

  const fitToThreeLines = useCallback(() => {
    const p = paraRef.current;
    const span = textRef.current;
    const cleanText = synopsis.trim();
    if (!cleanText) {
      setDisplayText('');
      return;
    }

    const fullCandidate = `${cleanText} `;
    if (!p || !span || p.clientWidth === 0) {
      setDisplayText(fullCandidate);
      return;
    }

    lastWidthRef.current = p.clientWidth;

    // Measure exact 1-line block height in the current font and viewport
    span.textContent = '';
    const oneLineHeight = p.getBoundingClientRect().height;
    if (oneLineHeight <= 0) {
      span.textContent = fullCandidate;
      setDisplayText(fullCandidate);
      return;
    }

    const maxThreeLinesHeight = oneLineHeight * 3.35;

    // If full synopsis + inline link already fits within 3 lines, keep as-is
    span.textContent = fullCandidate;
    if (p.getBoundingClientRect().height <= maxThreeLinesHeight) {
      setDisplayText(fullCandidate);
      return;
    }

    // Binary search largest word prefix so "prefix… " + link lands cleanly at end of line 3
    const stripped = cleanText.replace(/…+$/, '').trim();
    const words = stripped.split(/\s+/);
    let low = 1;
    let high = words.length;
    let best = 0;

    while (low <= high) {
      const mid = (low + high) >> 1;
      span.textContent = `${words.slice(0, mid).join(' ')}… `;
      if (p.getBoundingClientRect().height <= maxThreeLinesHeight) {
        best = mid;
        low = mid + 1;
      } else {
        high = mid - 1;
      }
    }

    let finalText: string;
    if (best > 0) {
      finalText = `${words.slice(0, best).join(' ')}… `;
    } else {
      let cLow = 1;
      let cHigh = stripped.length;
      let cBest = 1;
      while (cLow <= cHigh) {
        const cMid = (cLow + cHigh) >> 1;
        span.textContent = `${stripped.slice(0, cMid)}… `;
        if (p.getBoundingClientRect().height <= maxThreeLinesHeight) {
          cBest = cMid;
          cLow = cMid + 1;
        } else {
          cHigh = cMid - 1;
        }
      }
      finalText = `${stripped.slice(0, cBest)}… `;
    }

    span.textContent = finalText;
    setDisplayText(finalText);
  }, [synopsis, moreLabel]);

  useLayoutEffect(() => {
    fitToThreeLines();
  }, [fitToThreeLines]);

  useEffect(() => {
    const p = paraRef.current;
    if (!p) return;

    let ro: ResizeObserver | null = null;
    if (typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(() => {
        if (Math.abs(p.clientWidth - lastWidthRef.current) > 0.5) {
          fitToThreeLines();
        }
      });
      ro.observe(p);
    }

    let cancelled = false;
    if (typeof document !== 'undefined' && document.fonts?.ready) {
      document.fonts.ready
        .then(() => {
          if (!cancelled) fitToThreeLines();
        })
        .catch(() => {});
    }

    return () => {
      cancelled = true;
      ro?.disconnect();
    };
  }, [fitToThreeLines]);

  return (
    <p
      ref={paraRef}
      dir={isEnglish ? 'ltr' : 'rtl'}
      lang={isEnglish ? 'en' : 'ug'}
      onClick={onOpenSummary}
      className={`text-xs sm:text-base text-slate-200/90 hover:text-white max-w-2xl leading-relaxed cursor-pointer transition-colors ${isEnglish ? '' : 'uyghur-text'}`}
    >
      {synopsis.trim() && <span ref={textRef}>{displayText}</span>}
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          onOpenSummary();
        }}
        className={`inline p-0 m-0 bg-transparent border-0 text-[length:inherit] leading-[inherit] font-semibold text-amber-300 hover:text-amber-200 underline decoration-amber-300/70 hover:decoration-amber-200 underline-offset-4 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-amber-300 rounded-sm cursor-pointer transition-colors whitespace-nowrap ${isUiEnglish ? '' : 'uyghur-text'}`}
      >
        {moreLabel}
      </button>
    </p>
  );
};

export const LibraryDiscoverView: React.FC<LibraryDiscoverViewProps> = ({
  bookmarkedIds,
  onToggleBookmark,
  onOpenBook,
  onOpenPreview,
  onAskBook,
  onSelectCategory,
  onSelectCollection,
  onShowcaseLoaded,
  showcase: showcaseProp,
  isShowcaseLoading: isShowcaseLoadingProp,
  progressItems: progressItemsProp,
}) => {
  const { t, language } = useI18n();
  const { isAuthenticated } = useAuth();
  const isRtl = !isLtrLanguage(language);
  const ForwardArrow = isRtl ? ArrowLeft : ArrowRight;

  const isShowcaseControlled = showcaseProp !== undefined;
  const isProgressControlled = progressItemsProp !== undefined;

  const [localShowcase, setLocalShowcase] = useState<LibraryShowcaseResponse | null>(null);
  const [localProgressItems, setLocalProgressItems] = useState<ReadingProgressEntry[]>([]);
  const [localIsLoading, setLocalIsLoading] = useState(!isShowcaseControlled);

  const showcase = isShowcaseControlled ? showcaseProp : localShowcase;
  const progressItems = isProgressControlled ? progressItemsProp : localProgressItems;
  const isLoading = isShowcaseControlled ? Boolean(isShowcaseLoadingProp) : localIsLoading;
  // Track position inside extendedSlides:
  // when featuredCount <= 1: 0
  // when featuredCount > 1: [Clone(N-1), Slide_0, ..., Slide_(N-1), Clone(0)] -> starts at 1 (Slide_0)
  const [heroTrackPos, setHeroTrackPos] = useState(1);
  const [isHeroAnimating, setIsHeroAnimating] = useState(false);
  const [heroDragOffset, setHeroDragOffset] = useState(0);
  const [isHeroPaused, setIsHeroPaused] = useState(false);
  const [isHeroInteracting, setIsHeroInteracting] = useState(false);
  const [heroLiveStatus, setHeroLiveStatus] = useState('');
  const [isMobileHero, setIsMobileHero] = useState<boolean>(() => {
    if (typeof window === 'undefined') return false;
    if (typeof window.matchMedia === 'function') {
      return window.matchMedia('(max-width: 767px), (pointer: coarse)').matches;
    }
    return window.innerWidth < 768;
  });

  const heroTrackRef = useRef<HTMLDivElement>(null);
  const heroTrackPosRef = useRef(1);
  heroTrackPosRef.current = heroTrackPos;
  const heroAnnouncedIdxRef = useRef(0);
  const suppressHeroClickRef = useRef(false);
  const heroStepRafRef = useRef<number | null>(null);
  const heroGestureRef = useRef<{
    startX: number;
    startY: number;
    lastX: number;
    lastY: number;
    startTime: number;
    axis: 'x' | 'y' | null;
    pointerId?: number;
  } | null>(null);

  const featuredCount = showcase?.featured.length ?? 0;
  const heroIndex =
    featuredCount <= 1
      ? 0
      : (((heroTrackPos - 1) % featuredCount) + featuredCount) % featuredCount;

  // Detect mobile / coarse-pointer viewports so auto-play is disabled on mobile devices
  useEffect(() => {
    if (typeof window === 'undefined') return;
    if (typeof window.matchMedia === 'function') {
      const mq = window.matchMedia('(max-width: 767px), (pointer: coarse)');
      const update = () => setIsMobileHero(mq.matches);
      update();
      if (typeof mq.addEventListener === 'function') {
        mq.addEventListener('change', update);
        return () => mq.removeEventListener('change', update);
      }
      return undefined;
    }
    const onResize = () => setIsMobileHero(window.innerWidth < 768);
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  // Reset track position cleanly when showcase featured list loads or changes length
  useEffect(() => {
    setIsHeroAnimating(false);
    setHeroDragOffset(0);
    setHeroTrackPos(1);
  }, [featuredCount]);

  // Announce active slide changes for assistive tech
  useEffect(() => {
    if (featuredCount <= 1) return;
    if (heroIndex !== heroAnnouncedIdxRef.current) {
      heroAnnouncedIdxRef.current = heroIndex;
      setHeroLiveStatus(
        t('library.showcase.slidePosition', {
          current: heroIndex + 1,
          total: featuredCount,
        })
      );
    }
  }, [heroIndex, featuredCount, t]);

  // Fallback silent clone reset (0 -> N, N+1 -> 1) when transitionend does not fire (e.g. reduced motion / background tab / tests)
  useEffect(() => {
    if (featuredCount <= 1) return;
    if (heroTrackPos !== 0 && heroTrackPos !== featuredCount + 1) return;
    const timer = window.setTimeout(() => {
      setIsHeroAnimating(false);
      setHeroTrackPos((pos) =>
        pos === 0 ? featuredCount : pos === featuredCount + 1 ? 1 : pos
      );
    }, 400);
    return () => window.clearTimeout(timer);
  }, [heroTrackPos, featuredCount]);

  useEffect(() => {
    return () => {
      if (heroStepRafRef.current !== null) {
        cancelAnimationFrame(heroStepRafRef.current);
      }
    };
  }, []);

  const prefersReducedMotion = useCallback(() => {
    return (
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    );
  }, []);

  const stepHeroSlide = useCallback(
    (step: 1 | -1) => {
      if (featuredCount <= 1) return;
      const animate = !prefersReducedMotion();
      const pos = heroTrackPosRef.current;

      // If still sitting on a boundary clone from a rapid previous swipe, normalize first then animate
      if (pos <= 0 || pos >= featuredCount + 1) {
        const norm = pos <= 0 ? featuredCount : 1;
        setIsHeroAnimating(false);
        setHeroTrackPos(norm);
        if (!animate) {
          const next = norm + step;
          setHeroTrackPos(next <= 0 ? featuredCount : next >= featuredCount + 1 ? 1 : next);
          return;
        }
        if (heroStepRafRef.current !== null) {
          cancelAnimationFrame(heroStepRafRef.current);
        }
        heroStepRafRef.current = requestAnimationFrame(() => {
          heroStepRafRef.current = requestAnimationFrame(() => {
            heroStepRafRef.current = null;
            setIsHeroAnimating(true);
            setHeroTrackPos(norm + step);
          });
        });
        return;
      }

      if (!animate) {
        const next = pos + step;
        setIsHeroAnimating(false);
        setHeroTrackPos(next <= 0 ? featuredCount : next >= featuredCount + 1 ? 1 : next);
        return;
      }

      setIsHeroAnimating(true);
      setHeroTrackPos(pos + step);
    },
    [featuredCount, prefersReducedMotion]
  );

  const goToHeroDot = useCallback(
    (dotIdx: number) => {
      if (featuredCount <= 1) return;
      const clamped = ((dotIdx % featuredCount) + featuredCount) % featuredCount;
      const targetPos = clamped + 1;
      const pos = heroTrackPosRef.current;
      const animate = !prefersReducedMotion();

      if (pos <= 0 || pos >= featuredCount + 1) {
        const norm = pos <= 0 ? featuredCount : 1;
        setIsHeroAnimating(false);
        setHeroTrackPos(norm);
        if (norm === targetPos) return;
        if (!animate) {
          setHeroTrackPos(targetPos);
          return;
        }
        if (heroStepRafRef.current !== null) {
          cancelAnimationFrame(heroStepRafRef.current);
        }
        heroStepRafRef.current = requestAnimationFrame(() => {
          heroStepRafRef.current = requestAnimationFrame(() => {
            heroStepRafRef.current = null;
            setIsHeroAnimating(true);
            setHeroTrackPos(targetPos);
          });
        });
        return;
      }

      setIsHeroAnimating(animate);
      setHeroTrackPos(targetPos);
    },
    [featuredCount, prefersReducedMotion]
  );

  const handleHeroTransitionEnd = useCallback(
    (e: React.TransitionEvent<HTMLDivElement>) => {
      if (e.target !== e.currentTarget || featuredCount <= 1) return;
      setIsHeroAnimating(false);
      setHeroTrackPos((pos) =>
        pos === 0 ? featuredCount : pos === featuredCount + 1 ? 1 : pos
      );
    },
    [featuredCount]
  );

  // Auto-rotate Hero Spotlight carousel every 7s on desktop only (disabled on mobile / touch devices)
  useEffect(() => {
    if (featuredCount <= 1 || isMobileHero || isHeroPaused || isHeroInteracting) return;
    if (prefersReducedMotion()) return;

    const timer = window.setInterval(() => {
      stepHeroSlide(1);
    }, 7000);

    return () => window.clearInterval(timer);
  }, [featuredCount, isMobileHero, isHeroPaused, isHeroInteracting, prefersReducedMotion, stepHeroSlide]);

  useEffect(() => {
    if (isShowcaseControlled) return;
    let mounted = true;
    setLocalIsLoading(true);

    PersistenceService.getLibraryShowcase()
      .then((sc) => {
        if (!mounted) return;
        setLocalShowcase(sc);
        if (sc && onShowcaseLoaded) {
          const map = new Map<string, Book>();
          for (const f of sc.featured) map.set(f.book.id, f.book);
          for (const b of sc.mostViewed) map.set(b.id, b);
          for (const b of sc.recentlyAdded) map.set(b.id, b);
          for (const b of sc.quickReads) map.set(b.id, b);
          for (const item of sc.trendingInAi) map.set(item.book.id, item.book);
          for (const col of sc.collections) {
            for (const b of col.previewBooks) map.set(b.id, b);
          }
          for (const row of sc.categoryRows) {
            for (const b of row.books) map.set(b.id, b);
          }
          onShowcaseLoaded(sc.categories, Array.from(map.values()));
        }
      })
      .finally(() => {
        if (mounted) setLocalIsLoading(false);
      });

    return () => {
      mounted = false;
    };
  }, [isShowcaseControlled, isAuthenticated]);

  useEffect(() => {
    if (isProgressControlled) return;
    if (!isAuthenticated) {
      setLocalProgressItems([]);
      return;
    }
    let mounted = true;
    PersistenceService.listReadingProgress()
      .then((prog) => {
        if (!mounted) return;
        setLocalProgressItems(prog || []);
      })
      .catch(() => {
        if (mounted) setLocalProgressItems([]);
      });

    return () => {
      mounted = false;
    };
  }, [isProgressControlled, isAuthenticated]);

  const booksLookup = useMemo(() => {
    const map = new Map<string, Book>();
    if (!showcase) return map;
    for (const f of showcase.featured) map.set(f.book.id, f.book);
    for (const b of showcase.mostViewed) map.set(b.id, b);
    for (const b of showcase.recentlyAdded) map.set(b.id, b);
    for (const b of showcase.quickReads) map.set(b.id, b);
    for (const item of showcase.trendingInAi) map.set(item.book.id, item.book);
    for (const col of showcase.collections) {
      for (const b of col.previewBooks) map.set(b.id, b);
    }
    for (const row of showcase.categoryRows) {
      for (const b of row.books) map.set(b.id, b);
    }
    return map;
  }, [showcase]);

  const formatAddedBadge = (uploadDate: Date | string) => {
    const dt = uploadDate instanceof Date ? uploadDate : new Date(uploadDate);
    if (Number.isNaN(dt.getTime())) return t('library.showcase.newBadge');
    const diffDays = Math.max(0, Math.floor((Date.now() - dt.getTime()) / 86400000));
    if (diffDays === 0) return t('library.showcase.addedToday');
    if (diffDays === 1) return t('library.showcase.addedYesterday');
    if (diffDays <= 14) return t('library.showcase.addedDaysAgo', { days: diffDays });
    return t('library.showcase.newBadge');
  };

  const renderStandardCard = (
    book: Book,
    idx: number,
    total: number,
    options?: { showAddedBadge?: boolean; showReadTime?: boolean }
  ) => {
    const displayTitle = getBookDisplayTitle(book, language);
    const titleWithVolume =
      book.volume !== null && book.volume !== undefined
        ? `${displayTitle} (${t('book.volume', { volume: book.volume })})`
        : displayTitle;
    const rawDisplayAuthor = getBookDisplayAuthor(book, language).trim();
    const displayAuthor =
      rawDisplayAuthor && rawDisplayAuthor !== 'Unknown Author' ? rawDisplayAuthor : '';
    const isSaved = bookmarkedIds.has(book.id);
    const estHours = Math.max(1, Math.round(((book.totalPages || 60) / 65) * 2) / 2);

    return (
      <article
        key={book.id}
        role="group"
        aria-roledescription="slide"
        aria-label={t('library.showcase.slidePosition', { current: idx + 1, total })}
        onClick={() => onOpenPreview(book)}
        className="group scroll-snap-align-start shrink-0 w-[calc((100%-12px)/2)] max-w-[232px] sm:max-w-none sm:w-[218px] lg:w-[232px] bg-white/80 dark:bg-slate-900/60 backdrop-blur-xl rounded-2xl sm:rounded-[24px] p-2.5 sm:p-4 border border-[#0369a1]/10 dark:border-[#38bdf8]/10 hover:border-[#0369a1]/35 dark:hover:border-[#38bdf8]/40 hover:-translate-y-1.5 hover:shadow-[0_12px_24px_rgba(3,105,161,0.12)] dark:hover:shadow-[0_12px_24px_rgba(56,189,248,0.16)] shadow-md transition-all duration-300 cursor-pointer flex flex-col justify-between"
        style={{ scrollSnapAlign: 'start' }}
      >
        <div>
          <LibraryBookCover
            book={book}
            className="w-full aspect-[5/7] mb-2.5 sm:mb-4 rounded-lg sm:rounded-xl group-hover:scale-[1.03] group-hover:shadow-xl transition-all duration-300"
          >
            {options?.showAddedBadge && (
              <div className="absolute top-2 end-2 z-20 px-2.5 py-0.5 rounded-full text-[10px] sm:text-[11px] font-bold text-white shadow-md bg-gradient-to-r from-amber-500 to-orange-600 uyghur-text">
                {formatAddedBadge(book.uploadDate)}
              </div>
            )}
            {options?.showReadTime && (
              <div className="absolute top-2 start-2 z-20 px-2 py-0.5 rounded-lg text-[10px] sm:text-[11px] font-semibold bg-slate-950/80 text-sky-300 border border-sky-400/25 backdrop-blur-sm uyghur-text">
                {t('library.showcase.readTimeHours', { hours: estHours })}
              </div>
            )}

            {/* Hover Quick-Action Bar */}
            <div className="absolute inset-x-2 bottom-2 z-20 flex items-center justify-between gap-1 p-1.5 rounded-xl bg-slate-950/85 backdrop-blur-md border border-white/15 opacity-0 translate-y-1.5 group-hover:opacity-100 group-hover:translate-y-0 group-focus-within:opacity-100 group-focus-within:translate-y-0 transition-all duration-200">
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onOpenBook(book);
                }}
                aria-label={`${t('library.showcase.readNow')}: ${titleWithVolume}`}
                className="flex-1 h-7 sm:h-8 rounded-lg bg-white text-slate-950 text-[11px] sm:text-xs font-bold flex items-center justify-center gap-1 cursor-pointer hover:bg-sky-100 transition-colors"
              >
                <BookOpen size={12} strokeWidth={2.4} className="shrink-0" />
                <span className="truncate uyghur-text">{t('library.showcase.readNow')}</span>
              </button>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onAskBook(book);
                }}
                title={t('library.showcase.askAi')}
                aria-label={t('library.showcase.askAi')}
                className="w-7 h-7 sm:w-8 sm:h-8 rounded-lg bg-sky-500/25 text-sky-300 hover:bg-sky-500/40 flex items-center justify-center cursor-pointer transition-colors"
              >
                <Bot size={14} />
              </button>
              {isAuthenticated && (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onToggleBookmark(book);
                  }}
                  title={t('library.showcase.addBookmark')}
                  aria-label={t('library.showcase.addBookmark')}
                  className={`w-7 h-7 sm:w-8 sm:h-8 rounded-lg bg-white/10 hover:bg-white/20 flex items-center justify-center cursor-pointer transition-colors ${
                    isSaved ? 'text-amber-400' : 'text-white'
                  }`}
                >
                  <BookmarkIcon size={14} className={isSaved ? 'fill-current' : ''} />
                </button>
              )}
            </div>
          </LibraryBookCover>

          <h3
            className={`font-bold text-xs sm:text-base text-[#1a1a1a] dark:text-slate-100 line-clamp-2 min-h-[2.25rem] sm:min-h-[2.85rem] leading-snug ${isConvertedUyghurScript(language) || (language === 'en' && book.titleEn) ? '' : 'uyghur-text'}`}
            title={titleWithVolume}
          >
            {titleWithVolume}
          </h3>
        </div>

        <div className="flex items-center justify-between text-[10px] sm:text-xs pt-2 mt-2 border-t border-[#0369a1]/5 dark:border-[#38bdf8]/10">
          <div className={`text-[#0369a1] dark:text-[#38bdf8] font-medium truncate max-w-[58%] ${isConvertedUyghurScript(language) || (language === 'en' && book.authorEn) ? '' : 'uyghur-text'}`}>
            {displayAuthor}
          </div>
          <div className="flex items-center gap-2 text-[#64748b] dark:text-slate-400 shrink-0 font-medium">
            {(book.readCount ?? 0) > 0 && (
              <span className="inline-flex items-center gap-1">
                <Eye size={12} />
                {formatCompactCount(book.readCount)}
              </span>
            )}
            <span className={language === 'en' ? '' : 'uyghur-text'}>
              {t('book.pagesCount', { count: book.totalPages || 0 })}
            </span>
          </div>
        </div>
      </article>
    );
  };

  if (isLoading) {
    return (
      <div className="space-y-8 animate-pulse">
        <div className="h-[320px] sm:h-[380px] rounded-[32px] bg-white/50 dark:bg-slate-900/50 border border-[#0369a1]/10 dark:border-[#38bdf8]/10" />
        {[1, 2, 3].map((row) => (
          <div key={row} className="space-y-3">
            <div className="h-7 w-56 rounded-xl bg-white/50 dark:bg-slate-900/50" />
            <div className="flex gap-3 sm:gap-5 overflow-hidden">
              {[1, 2, 3, 4, 5, 6].map((c) => (
                <div
                  key={c}
                  className="w-[calc((100%-12px)/2)] max-w-[232px] sm:max-w-none sm:w-[218px] lg:w-[232px] h-[285px] sm:h-[365px] shrink-0 rounded-2xl sm:rounded-[24px] bg-white/40 dark:bg-slate-900/40"
                />
              ))}
            </div>
          </div>
        ))}
      </div>
    );
  }

  if (!showcase || (showcase.mostViewed.length === 0 && showcase.recentlyAdded.length === 0)) {
    return (
      <div className="py-32 w-full flex flex-col items-center justify-center glass-panel rounded-[40px]">
        <div className="p-8 bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 rounded-[36px] mb-6">
          <LibraryBig className="w-20 h-20 text-[#0369a1] dark:text-[#38bdf8]" strokeWidth={1.5} />
        </div>
        <h3 className="text-xl sm:text-2xl font-bold text-[#1a1a1a] dark:text-slate-100 mb-2 uyghur-text">
          {t('library.empty.title')}
        </h3>
        <p className="text-sm sm:text-base text-slate-400 max-w-md text-center uyghur-text">
          {t('library.empty.message')}
        </p>
      </div>
    );
  }

  const activeFeatured = showcase.featured[heroIndex] || showcase.featured[0];
  const activeHeroBook = activeFeatured?.book;
  const [heroC1, heroC2, heroC3] = activeHeroBook
    ? getBookPalette(activeHeroBook.id)
    : ['#0f172a', '#0369a1', '#f59e0b'];

  const extendedHeroSlides =
    showcase.featured.length > 1
      ? [
          {
            item: showcase.featured[showcase.featured.length - 1],
            realIdx: showcase.featured.length - 1,
            key: `clone-prev-${showcase.featured[showcase.featured.length - 1].book.id}`,
            isClone: true,
          },
          ...showcase.featured.map((item, idx) => ({
            item,
            realIdx: idx,
            key: item.book.id,
            isClone: false,
          })),
          {
            item: showcase.featured[0],
            realIdx: 0,
            key: `clone-next-${showcase.featured[0].book.id}`,
            isClone: true,
          },
        ]
      : showcase.featured.map((item, idx) => ({
          item,
          realIdx: idx,
          key: item.book.id,
          isClone: false,
        }));

  const heroBasePercent =
    showcase.featured.length > 1 ? (isRtl ? 1 : -1) * heroTrackPos * 100 : 0;

  return (
    <div className="w-full min-w-0 space-y-9 sm:space-y-12">
      {/* 1. HERO SPOTLIGHT BILLBOARD */}
      {activeHeroBook && (
        <section
          aria-roledescription="carousel"
          aria-label={t('library.showcase.featuredBadge')}
          onMouseEnter={() => setIsHeroInteracting(true)}
          onMouseLeave={() => setIsHeroInteracting(false)}
          onClickCapture={(e) => {
            if (suppressHeroClickRef.current) {
              suppressHeroClickRef.current = false;
              e.preventDefault();
              e.stopPropagation();
            }
          }}
          onTouchStart={(e) => {
            if (featuredCount <= 1) return;
            const touch = e.touches[0];
            if (!touch) return;
            setIsHeroInteracting(true);
            const pos = heroTrackPosRef.current;
            if (pos <= 0 || pos >= featuredCount + 1) {
              setIsHeroAnimating(false);
              setHeroTrackPos(pos <= 0 ? featuredCount : 1);
            }
            heroGestureRef.current = {
              startX: touch.clientX,
              startY: touch.clientY,
              lastX: touch.clientX,
              lastY: touch.clientY,
              startTime: Date.now(),
              axis: null,
            };
          }}
          onTouchMove={(e) => {
            const g = heroGestureRef.current;
            const touch = e.touches[0];
            if (!g || !touch || featuredCount <= 1) return;
            g.lastX = touch.clientX;
            g.lastY = touch.clientY;
            const dx = touch.clientX - g.startX;
            const dy = touch.clientY - g.startY;

            if (g.axis === null) {
              if (Math.abs(dx) < 6 && Math.abs(dy) < 6) return;
              g.axis = Math.abs(dx) >= Math.abs(dy) ? 'x' : 'y';
              if (g.axis === 'x') {
                setIsHeroAnimating(false);
              }
            }

            if (g.axis === 'x') {
              setHeroDragOffset(dx);
            }
          }}
          onTouchEnd={(e) => {
            setIsHeroInteracting(false);
            const g = heroGestureRef.current;
            heroGestureRef.current = null;
            if (!g || featuredCount <= 1) return;

            const endTouch = e.changedTouches[0];
            const dx = (endTouch ? endTouch.clientX : g.lastX) - g.startX;
            const dy = (endTouch ? endTouch.clientY : g.lastY) - g.startY;
            const isHorizontal =
              g.axis === 'x' ||
              (g.axis === null && Math.abs(dx) >= 32 && Math.abs(dx) > Math.abs(dy) * 1.2);

            if (!isHorizontal) {
              if (heroDragOffset !== 0) {
                setHeroDragOffset(0);
                setIsHeroAnimating(true);
              }
              return;
            }

            const elapsed = Math.max(1, Date.now() - g.startTime);
            const velocity = Math.abs(dx) / elapsed;
            const shouldAdvance =
              Math.abs(dx) >= 32 || (Math.abs(dx) >= 12 && velocity >= 0.22);

            setHeroDragOffset(0);
            if (shouldAdvance && dx !== 0) {
              const step: 1 | -1 = isRtl ? (dx > 0 ? 1 : -1) : (dx < 0 ? 1 : -1);
              stepHeroSlide(step);
            } else {
              setIsHeroAnimating(true);
            }
          }}
          onTouchCancel={() => {
            heroGestureRef.current = null;
            setHeroDragOffset(0);
            setIsHeroAnimating(true);
            setIsHeroInteracting(false);
          }}
          onPointerDown={(e) => {
            if (e.pointerType !== 'mouse' || e.button !== 0 || featuredCount <= 1) return;
            const pos = heroTrackPosRef.current;
            if (pos <= 0 || pos >= featuredCount + 1) {
              setIsHeroAnimating(false);
              setHeroTrackPos(pos <= 0 ? featuredCount : 1);
            }
            heroGestureRef.current = {
              startX: e.clientX,
              startY: e.clientY,
              lastX: e.clientX,
              lastY: e.clientY,
              startTime: Date.now(),
              axis: null,
              pointerId: e.pointerId,
            };
          }}
          onPointerMove={(e) => {
            const g = heroGestureRef.current;
            if (!g || g.pointerId !== e.pointerId || featuredCount <= 1) return;
            g.lastX = e.clientX;
            g.lastY = e.clientY;
            const dx = e.clientX - g.startX;
            const dy = e.clientY - g.startY;

            if (g.axis === null) {
              if (Math.abs(dx) < 8 || Math.abs(dx) <= Math.abs(dy)) return;
              g.axis = 'x';
              suppressHeroClickRef.current = true;
              setIsHeroAnimating(false);
              if (typeof e.currentTarget.setPointerCapture === 'function') {
                try {
                  e.currentTarget.setPointerCapture(e.pointerId);
                } catch {
                  // Ignore synthetic pointer events
                }
              }
            }

            if (g.axis === 'x') {
              setHeroDragOffset(dx);
            }
          }}
          onPointerUp={(e) => {
            const g = heroGestureRef.current;
            if (!g || g.pointerId !== e.pointerId) return;
            heroGestureRef.current = null;
            if (g.axis === 'x') {
              if (typeof e.currentTarget.releasePointerCapture === 'function') {
                try {
                  if (e.currentTarget.hasPointerCapture?.(e.pointerId)) {
                    e.currentTarget.releasePointerCapture(e.pointerId);
                  }
                } catch {
                  // Ignore
                }
              }
              const dx = e.clientX - g.startX;
              const elapsed = Math.max(1, Date.now() - g.startTime);
              const velocity = Math.abs(dx) / elapsed;
              const shouldAdvance =
                Math.abs(dx) >= 40 || (Math.abs(dx) >= 14 && velocity >= 0.25);

              setHeroDragOffset(0);
              if (shouldAdvance && dx !== 0) {
                const step: 1 | -1 = isRtl ? (dx > 0 ? 1 : -1) : (dx < 0 ? 1 : -1);
                stepHeroSlide(step);
              } else {
                setIsHeroAnimating(true);
              }
              window.setTimeout(() => {
                suppressHeroClickRef.current = false;
              }, 80);
            }
          }}
          onPointerCancel={(e) => {
            const g = heroGestureRef.current;
            if (!g || g.pointerId !== e.pointerId) return;
            heroGestureRef.current = null;
            setHeroDragOffset(0);
            setIsHeroAnimating(true);
            suppressHeroClickRef.current = false;
          }}
          onFocus={() => setIsHeroInteracting(true)}
          onBlur={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
              setIsHeroInteracting(false);
            }
          }}
          className="relative rounded-[28px] sm:rounded-[34px] overflow-hidden border border-[#0369a1]/25 dark:border-[#38bdf8]/30 shadow-xl"
        >
          <div
            className="absolute inset-0 transition-all duration-700"
            style={{
              background: `radial-gradient(circle at 80% 30%, ${heroC3}38 0%, transparent 45%), linear-gradient(125deg, #060b18 8%, ${heroC1}f0 55%, ${heroC2}dc 100%)`,
            }}
          />
          <div
            className="absolute inset-0 opacity-15 pointer-events-none"
            style={{
              backgroundImage:
                'radial-gradient(circle at 2px 2px, rgba(255,255,255,0.28) 1px, transparent 0)',
              backgroundSize: '26px 26px',
            }}
          />

          {/* Zero-Resistance GPU-Translated Infinite Hero Slides Track */}
          <div className="relative z-10 w-full overflow-hidden">
            <div
              ref={heroTrackRef}
              role="group"
              aria-label={t('library.showcase.featuredBadge')}
              onTransitionEnd={handleHeroTransitionEnd}
              style={{
                transform: `translate3d(calc(${heroBasePercent}% + ${heroDragOffset}px), 0, 0)`,
                transition: isHeroAnimating
                  ? 'transform 360ms cubic-bezier(0.22, 1, 0.36, 1)'
                  : 'none',
              }}
              className="hero-spotlight-track flex w-full"
            >
              {extendedHeroSlides.map(({ item: featuredItem, realIdx, key, isClone }) => {
                const heroBook = featuredItem.book;
                const heroRank =
                  showcase.mostViewed.findIndex((b) => b.id === heroBook.id) + 1;
                const heroBookmarked = bookmarkedIds.has(heroBook.id);

                return (
                  <div
                    key={key}
                    role={isClone ? undefined : 'group'}
                    aria-roledescription={isClone ? undefined : 'slide'}
                    aria-label={
                      isClone
                        ? undefined
                        : t('library.showcase.slidePosition', {
                            current: realIdx + 1,
                            total: showcase.featured.length,
                          })
                    }
                    aria-hidden={isClone ? 'true' : undefined}
                    inert={isClone || undefined}
                    className={`w-full min-w-full shrink-0 grid grid-cols-1 lg:grid-cols-12 gap-5 sm:gap-8 px-4 pt-4 sm:px-8 sm:pt-8 lg:px-11 lg:pt-11 items-center ${
                      isClone ? 'pointer-events-none select-none ' : ''
                    }${
                      showcase.featured.length > 1
                        ? 'pb-3 sm:pb-4 lg:pb-5'
                        : 'pb-4 sm:pb-8 lg:pb-11'
                    }`}
                  >
                    <div className="lg:col-span-7 xl:col-span-8 space-y-3.5 sm:space-y-4 min-w-0">
                      {/* Mobile/Tablet: Cover + Identity side-by-side at top; Desktop: Full-width identity block */}
                      <div className="flex items-start gap-3 sm:gap-5 lg:block">
                        <div
                          onClick={() => onOpenPreview(heroBook)}
                          className="lg:hidden w-[116px] sm:w-[164px] aspect-[5/7] shrink-0 cursor-pointer"
                        >
                          <LibraryBookCover
                            book={heroBook}
                            priority={!isClone && realIdx === 0}
                            className="w-full h-full rounded-lg sm:rounded-xl shadow-2xl"
                          />
                        </div>

                      <div className="flex-1 min-w-0 space-y-1.5 sm:space-y-2.5 lg:space-y-3">
                        {/* Spotlight Rank Badge (only when book is in Top 10 Most Viewed) */}
                        {heroRank > 0 && (
                          <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
                            <span className="inline-flex items-center px-2.5 sm:px-3 py-0.5 sm:py-1 rounded-full text-[11px] sm:text-xs font-semibold bg-white/15 text-amber-200 border border-white/15 uyghur-text">
                              {t('library.showcase.topRankBadge', { rank: heroRank })}
                            </span>
                          </div>
                        )}

                        {/* Title */}
                        <h1 className={`text-lg sm:text-3xl lg:text-[42px] font-bold text-white leading-snug lg:leading-tight line-clamp-2 ${isConvertedUyghurScript(language) || (language === 'en' && heroBook.titleEn) ? '' : 'uyghur-text'}`}>
                          {(() => {
                            const ht = getBookDisplayTitle(heroBook, language);
                            return heroBook.volume !== null && heroBook.volume !== undefined
                              ? `${ht} (${t('book.volume', { volume: heroBook.volume })})`
                              : ht;
                          })()}
                        </h1>

                        {/* Author, Reading Stats & Category Pills on the same line (wraps cleanly on mobile) */}
                        <div className={`flex flex-wrap items-center gap-x-2 sm:gap-x-2.5 gap-y-1.5 text-xs sm:text-sm text-slate-200/90 ${language === 'en' ? '' : 'uyghur-text'}`}>
                          {(() => {
                            const ha = getBookDisplayAuthor(heroBook, language).trim();
                            return ha && ha !== 'Unknown Author' ? (
                              <>
                                <span className="font-semibold text-amber-300">
                                  {ha}
                                </span>
                                <span className="text-white/35" aria-hidden="true">
                                  •
                                </span>
                              </>
                            ) : null;
                          })()}
                          <span>
                            {t('book.pagesCount', { count: heroBook.totalPages || 0 })}
                          </span>
                          {(heroBook.readCount ?? 0) > 0 && (
                            <>
                              <span className="text-white/35" aria-hidden="true">
                                •
                              </span>
                              <span>
                                {t('library.showcase.viewsCount', {
                                  count: formatCompactCount(heroBook.readCount),
                                })}
                              </span>
                            </>
                          )}
                          {(heroBook.categories || []).slice(0, 3).map((cat) => (
                            <button
                              key={cat}
                              type="button"
                              onClick={() => onSelectCategory(cat)}
                              className={`px-2 sm:px-2.5 py-0.5 rounded-lg bg-white/15 hover:bg-white/25 border border-white/15 text-white/95 text-[11px] sm:text-xs font-medium cursor-pointer transition-colors max-w-full truncate ${language === 'en' ? '' : 'uyghur-text'}`}
                            >
                              {getCategoryLabel(cat, language)}
                            </button>
                          ))}
                        </div>
                      </div>
                    </div>

                    {/* Editorial AI Overview Synopsis (3 lines) with inline Book Summary link */}
                    {(() => {
                      const useEnglishSynopsis =
                        language === 'en' && Boolean(featuredItem.synopsisEn?.trim());
                      const isUly = isConvertedUyghurScript(language);
                      const rawSynopsis = useEnglishSynopsis
                        ? featuredItem.synopsisEn!.trim()
                        : featuredItem.synopsis || '';
                      const displaySynopsis = isUly && rawSynopsis
                        ? convertUyghurForDisplay(rawSynopsis, language, { sentenceCase: true })
                        : rawSynopsis;
                      if (!displaySynopsis && heroBook.hasSummary === false) return null;
                      return (
                        <HeroSynopsisWithLink
                          synopsis={displaySynopsis}
                          isEnglish={useEnglishSynopsis || isUly}
                          isUiEnglish={isLtrLanguage(language)}
                          moreLabel={
                            displaySynopsis.trim()
                              ? t('library.showcase.moreInfo')
                              : t('library.showcase.modalSummaryTab')
                          }
                          onOpenSummary={() => onOpenPreview(heroBook)}
                        />
                      );
                    })()}

                    {/* Sample Reader Question Chip */}
                    {featuredItem.sampleQuestion && (
                      <button
                        type="button"
                        onClick={() =>
                          onAskBook(
                            heroBook,
                            featuredItem.sampleQuestion || '',
                            featuredItem.sampleEvalId
                          )
                        }
                        className={`inline-flex items-center gap-2 px-3 sm:px-3.5 py-2 rounded-xl sm:rounded-2xl text-xs sm:text-sm text-sky-100 bg-sky-500/15 hover:bg-sky-500/25 border border-sky-300/25 transition-all cursor-pointer w-full sm:w-auto max-w-full text-start ${isLtrLanguage(language) ? '' : 'uyghur-text'}`}
                      >
                        <span className="shrink-0 px-1.5 sm:px-2 py-0.5 rounded-md sm:rounded-lg bg-sky-400/20 text-sky-200 font-bold text-[10px] sm:text-[11px]">
                          AI
                        </span>
                        <span className="truncate flex-1">
                          {isConvertedUyghurScript(language)
                            ? convertUyghurForDisplay(featuredItem.sampleQuestion, language, { sentenceCase: true })
                            : featuredItem.sampleQuestion}
                        </span>
                        <ForwardArrow size={14} className="shrink-0 text-sky-300" />
                      </button>
                    )}

                    {/* Hero CTAs — Balanced 2-row layout on mobile when authenticated, inline row on sm+ */}
                    <div
                      className={
                        isAuthenticated
                          ? 'flex flex-col sm:flex-row sm:flex-wrap sm:items-center gap-2 sm:gap-3 pt-1'
                          : 'flex flex-wrap items-center gap-2 sm:gap-3 pt-1'
                      }
                    >
                      <button
                        type="button"
                        onClick={() => onOpenBook(heroBook)}
                        className={`${
                          isAuthenticated ? 'w-full sm:w-auto' : 'shrink-0'
                        } justify-center px-4 sm:px-6 py-2.5 sm:py-3 rounded-xl sm:rounded-2xl bg-white text-slate-950 font-bold text-xs sm:text-base inline-flex items-center gap-1.5 sm:gap-2 cursor-pointer hover:scale-[1.02] active:scale-95 transition-all shadow-lg`}
                      >
                        <BookOpen
                          size={16}
                          strokeWidth={2.4}
                          className="sm:w-[17px] sm:h-[17px] shrink-0"
                        />
                        <span className="uyghur-text">
                          {t('library.showcase.readNow')}
                        </span>
                      </button>

                      <div
                        className={
                          isAuthenticated
                            ? 'grid grid-cols-2 gap-2 sm:contents'
                            : 'contents'
                        }
                      >
                        <button
                          type="button"
                          onClick={() => onAskBook(heroBook)}
                          className={`${
                            isAuthenticated ? '' : 'flex-1 sm:flex-initial'
                          } min-w-0 justify-center px-3 sm:px-5 py-2.5 sm:py-3 rounded-xl sm:rounded-2xl font-semibold text-xs sm:text-base text-white bg-sky-500/25 hover:bg-sky-500/35 border border-sky-300/35 backdrop-blur-md inline-flex items-center gap-1.5 sm:gap-2 cursor-pointer transition-all`}
                        >
                          <Bot
                            size={16}
                            className="sm:w-[18px] sm:h-[18px] shrink-0"
                          />
                          <span className="truncate uyghur-text">
                            {t('library.showcase.askAi')}
                          </span>
                        </button>

                        {isAuthenticated && (
                          <button
                            type="button"
                            onClick={() => onToggleBookmark(heroBook)}
                            className={`min-w-0 justify-center px-3 sm:px-5 py-2.5 sm:py-3 rounded-xl sm:rounded-2xl font-semibold text-xs sm:text-base border backdrop-blur-md inline-flex items-center gap-1.5 sm:gap-2 cursor-pointer transition-all ${
                              heroBookmarked
                                ? 'bg-amber-400/25 border-amber-300/50 text-amber-300'
                                : 'bg-white/10 border-white/20 text-white hover:bg-white/20'
                            }`}
                          >
                            <BookmarkIcon
                              size={16}
                              className={`sm:w-[18px] sm:h-[18px] shrink-0 ${
                                heroBookmarked ? 'fill-current' : ''
                              }`}
                            />
                            <span className="truncate uyghur-text">
                              {heroBookmarked
                                ? t('library.showcase.bookmarked')
                                : t('library.showcase.addBookmark')}
                            </span>
                          </button>
                        )}
                      </div>
                    </div>
                  </div>

                  {/* Desktop Spotlight Book Cover */}
                  <div className="hidden lg:flex lg:col-span-5 xl:col-span-4 justify-end">
                    <div
                      onClick={() => onOpenPreview(heroBook)}
                      className="w-[230px] xl:w-[240px] aspect-[5/7] cursor-pointer transition-transform duration-500 hover:scale-105"
                    >
                      <LibraryBookCover
                        book={heroBook}
                        priority={!isClone && realIdx === 0}
                        className="w-full h-full rounded-2xl"
                      />
                    </div>
                  </div>
                </div>
              );
            })}
            </div>
          </div>

          {/* Hero Spotlight Slide Markers + Desktop Pause/Play Control — Stationary bottom bar */}
          {showcase.featured.length > 1 && (
            <div className="relative z-10 px-4 pb-4 sm:px-8 sm:pb-7 lg:px-11 lg:pb-9">
              <div
                className="flex items-center justify-center lg:justify-start gap-2 pt-2.5 sm:pt-2 border-t border-white/10 lg:border-t-0"
                role="group"
              >
                {!isMobileHero && (
                  <button
                    type="button"
                    onClick={() => setIsHeroPaused((prev) => !prev)}
                    aria-label={
                      isHeroPaused
                        ? t('library.showcase.playCarousel')
                        : t('library.showcase.pauseCarousel')
                    }
                    title={
                      isHeroPaused
                        ? t('library.showcase.playCarousel')
                        : t('library.showcase.pauseCarousel')
                    }
                    className="w-7 h-7 rounded-full bg-white/12 hover:bg-white/25 border border-white/20 text-white flex items-center justify-center cursor-pointer transition-colors shrink-0"
                  >
                    {isHeroPaused ? (
                      <Play size={12} className="fill-current" />
                    ) : (
                      <Pause size={12} className="fill-current" />
                    )}
                  </button>
                )}
                <div className="flex items-center gap-1.5">
                  {showcase.featured.map((item, idx) => {
                    const active = idx === heroIndex;
                    return (
                      <button
                        key={item.book.id}
                        type="button"
                        aria-current={active ? 'true' : 'false'}
                        aria-label={getBookDisplayTitle(item.book, language)}
                        onClick={() => goToHeroDot(idx)}
                        className="h-6 px-1 flex items-center cursor-pointer"
                      >
                        <span
                          className={`block rounded-full transition-all duration-300 ${
                            active
                              ? 'w-9 h-2.5 bg-amber-400 ring-2 ring-white/60'
                              : 'w-2.5 h-2.5 bg-white/40 hover:bg-white/70'
                          }`}
                        />
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>
          )}

          <p className="sr-only" role="status" aria-live="polite">
            {heroLiveStatus}
          </p>
        </section>
      )}

      {/* 2. CONTINUE READING SWIMLANE */}
      {isAuthenticated && progressItems.length > 0 && (
        <LibraryShelfCarousel
          title={t('library.showcase.continueReadingTitle')}
          subtitle={t('library.showcase.continueReadingSub')}
          itemCount={progressItems.length}
        >
          {progressItems.slice(0, 12).map((prog, idx) => {
            const matchedBook = booksLookup.get(prog.bookId);
            const totalPages = matchedBook?.totalPages || prog.bookTotalPages || 0;
            const bookVolume = matchedBook?.volume ?? prog.bookVolume ?? null;
            const titleEn = (matchedBook?.titleEn || prog.bookTitleEn || '').trim();
            const authorEn = (matchedBook?.authorEn || prog.bookAuthorEn || '').trim();
            const showingEnglishTitle = language === 'en' && Boolean(titleEn);
            const isConverted = isConvertedUyghurScript(language);
            const rawBaseTitle = showingEnglishTitle
              ? titleEn
              : prog.bookTitle || matchedBook?.title || '';
            const baseTitle = isConverted && rawBaseTitle
              ? convertUyghurForDisplay(rawBaseTitle, language, { titleCase: true })
              : rawBaseTitle;
            const titleWithVolume =
              bookVolume !== null && bookVolume !== undefined && baseTitle
                ? `${baseTitle} (${t('book.volume', { volume: bookVolume })})`
                : baseTitle;
            const pct =
              totalPages > 0
                ? Math.min(100, Math.max(2, Math.round((prog.pageNumber / totalPages) * 100)))
                : null;
            const syntheticBook: Book = matchedBook || ({
              id: prog.bookId,
              title: prog.bookTitle || '',
              titleEn: titleEn || null,
              author: prog.bookAuthor || '',
              authorEn: authorEn || null,
              volume: bookVolume,
              coverUrl: prog.bookCoverUrl,
              categories: prog.bookCategories || [],
              totalPages,
              readCount: prog.bookReadCount ?? 0,
              pages: [],
              status: 'ready',
              uploadDate: new Date(),
              lastUpdated: new Date(),
              contentHash: '',
            } as Book);

            return (
              <article
                key={prog.bookId}
                role="group"
                aria-roledescription="slide"
                aria-label={t('library.showcase.slidePosition', {
                  current: idx + 1,
                  total: Math.min(12, progressItems.length),
                })}
                onClick={() => onOpenPreview(syntheticBook)}
                className="group shrink-0 w-[calc((100%-12px)/2)] max-w-[232px] sm:max-w-none sm:w-[218px] lg:w-[232px] bg-white/80 dark:bg-slate-900/60 backdrop-blur-xl rounded-2xl sm:rounded-[24px] p-2.5 sm:p-4 border border-[#0369a1]/10 dark:border-[#38bdf8]/10 hover:border-[#0369a1]/35 dark:hover:border-[#38bdf8]/40 flex flex-col justify-between cursor-pointer transition-all duration-300 hover:-translate-y-1.5 shadow-md"
                style={{ scrollSnapAlign: 'start' }}
              >
                <div>
                  <LibraryBookCover
                    book={syntheticBook}
                    className="w-full aspect-[5/7] mb-2.5 sm:mb-3.5 rounded-lg sm:rounded-xl group-hover:scale-[1.03] group-hover:shadow-xl transition-all duration-300"
                  >
                    <div className={`absolute top-2 end-2 z-20 px-2 py-0.5 rounded-lg bg-slate-950/80 backdrop-blur-md text-white text-[10px] sm:text-[11px] font-bold border border-white/10 ${isLtrLanguage(language) ? '' : 'uyghur-text'}`}>
                      {t('library.readingHistory.lastReadPage', { page: prog.pageNumber })}
                    </div>
                  </LibraryBookCover>

                  <h3
                    dir={showingEnglishTitle || isConverted ? 'ltr' : 'rtl'}
                    className={`font-bold text-xs sm:text-base text-[#1a1a1a] dark:text-slate-100 line-clamp-2 min-h-[2.25rem] sm:min-h-[2.75rem] leading-snug text-start ${showingEnglishTitle || isConverted ? '' : 'uyghur-text'}`}
                  >
                    {titleWithVolume}
                  </h3>
                </div>

                <div className="space-y-2 pt-2 mt-2 border-t border-[#0369a1]/5 dark:border-[#38bdf8]/10">
                  {pct !== null && (
                    <div className="space-y-1">
                      <p className={`text-[10px] sm:text-xs text-slate-500 dark:text-slate-400 truncate ${isLtrLanguage(language) ? '' : 'uyghur-text'}`}>
                        {t('library.showcase.pageProgress', {
                          current: prog.pageNumber,
                          total: totalPages,
                          pct,
                        })}
                      </p>
                      <div className="w-full h-1.5 sm:h-2 rounded-full overflow-hidden bg-slate-200 dark:bg-slate-800">
                        <div
                          className="h-full rounded-full bg-gradient-to-r from-[#0369a1] dark:from-[#38bdf8] to-amber-400"
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                    </div>
                  )}
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onOpenBook({ id: prog.bookId }, prog.pageNumber);
                    }}
                    className="w-full py-1.5 sm:py-2 px-2.5 rounded-xl bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950 text-[11px] sm:text-xs font-bold inline-flex items-center justify-center gap-1.5 cursor-pointer hover:opacity-95 transition-opacity"
                  >
                    <Play size={11} className="fill-current" />
                    <span className={isLtrLanguage(language) ? '' : 'uyghur-text'}>
                      {t('library.showcase.resumeAtPage', { page: prog.pageNumber })}
                    </span>
                  </button>
                </div>
              </article>
            );
          })}
        </LibraryShelfCarousel>
      )}

      {/* 3. TOP 10 MOST VIEWED */}
      {showcase.mostViewed.length > 0 && (
        <LibraryShelfCarousel
          title={t('library.showcase.mostViewedTitle')}
          subtitle={t('library.showcase.mostViewedSub')}
          itemCount={showcase.mostViewed.length}
        >
          {showcase.mostViewed.map((book, idx) => (
            <article
              key={book.id}
              role="group"
              aria-roledescription="slide"
              aria-label={`#${idx + 1}: ${getBookDisplayTitle(book, language)}`}
              onClick={() => onOpenPreview(book)}
              className="group shrink-0 flex items-end pt-2 cursor-pointer"
              style={{ scrollSnapAlign: 'start' }}
            >
              <span className="library-rank-num -me-4 sm:-me-5 z-0" aria-hidden="true">
                {idx + 1}
              </span>
              <div className="w-[calc((100svw-2.75rem)/2)] max-w-[206px] sm:max-w-none sm:w-[194px] lg:w-[206px] shrink-0 z-10 bg-white/80 dark:bg-slate-900/60 backdrop-blur-xl rounded-2xl sm:rounded-[24px] p-2.5 sm:p-3.5 border border-[#0369a1]/10 dark:border-[#38bdf8]/10 group-hover:border-[#0369a1]/35 dark:group-hover:border-[#38bdf8]/40 group-hover:-translate-y-1.5 shadow-md transition-all duration-300">
                <LibraryBookCover
                  book={book}
                  className="w-full aspect-[5/7] mb-2 sm:mb-3 rounded-lg sm:rounded-xl group-hover:scale-[1.03] group-hover:shadow-xl transition-all duration-300"
                >
                  <div className="absolute bottom-2 inset-x-2 z-20 px-2 py-0.5 rounded-lg bg-slate-950/75 backdrop-blur-sm text-[11px] text-amber-200 font-semibold flex items-center justify-between">
                    <span>#{idx + 1}</span>
                    <span className="inline-flex items-center gap-1">
                      <Eye size={11} />
                      {formatCompactCount(book.readCount || 0)}
                    </span>
                  </div>
                </LibraryBookCover>
                <h3 className={`font-bold text-xs sm:text-sm text-[#1a1a1a] dark:text-slate-100 line-clamp-1 px-0.5 ${isConvertedUyghurScript(language) || (language === 'en' && book.titleEn) ? '' : 'uyghur-text'}`}>
                  {(() => {
                    const bt = getBookDisplayTitle(book, language);
                    return book.volume !== null && book.volume !== undefined
                      ? `${bt} (${t('book.volume', { volume: book.volume })})`
                      : bt;
                  })()}
                </h3>
              </div>
            </article>
          ))}
        </LibraryShelfCarousel>
      )}

      {/* 4. RECENTLY ADDED */}
      {showcase.recentlyAdded.length > 0 && (
        <LibraryShelfCarousel
          title={t('library.showcase.recentlyAddedTitle')}
          subtitle={t('library.showcase.recentlyAddedSub')}
          itemCount={showcase.recentlyAdded.length}
        >
          {showcase.recentlyAdded.map((book, idx) =>
            renderStandardCard(book, idx, showcase.recentlyAdded.length, {
              showAddedBadge: true,
            })
          )}
        </LibraryShelfCarousel>
      )}

      {/* 5. TRENDING IN ZEREKCHAQ AI */}
      {showcase.trendingInAi.length > 0 && (
        <LibraryShelfCarousel
          title={t('library.showcase.aiTrendingTitle')}
          subtitle={t('library.showcase.aiTrendingSub')}
          itemCount={showcase.trendingInAi.length}
        >
          {showcase.trendingInAi.map((item, idx) => {
            const isItemSaved = bookmarkedIds.has(item.book.id);
            return (
              <article
                key={item.book.id}
                role="group"
                aria-roledescription="slide"
                aria-label={t('library.showcase.slidePosition', {
                  current: idx + 1,
                  total: showcase.trendingInAi.length,
                })}
                onClick={() => onOpenPreview(item.book)}
                className="group shrink-0 w-[calc((100%-12px)/2)] max-w-[232px] sm:max-w-none sm:w-[222px] lg:w-[236px] bg-white/80 dark:bg-slate-900/60 backdrop-blur-xl rounded-2xl sm:rounded-[24px] p-2.5 sm:p-4 border border-[#0369a1]/10 dark:border-[#38bdf8]/12 hover:border-[#0369a1]/40 dark:hover:border-[#38bdf8]/45 flex flex-col justify-between gap-2.5 cursor-pointer transition-all duration-300 hover:-translate-y-1.5 shadow-md"
                style={{ scrollSnapAlign: 'start' }}
              >
                <div>
                  <LibraryBookCover
                    book={item.book}
                    className="w-full aspect-[5/7] mb-2.5 sm:mb-3.5 rounded-lg sm:rounded-xl group-hover:scale-[1.03] group-hover:shadow-xl transition-all duration-300"
                  >
                    <div className="absolute top-2 end-2 z-20 inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-950/80 text-amber-300 border border-amber-400/30 backdrop-blur-md uyghur-text">
                      <Sparkles size={10} />
                      <span>
                        {t('library.showcase.aiQuestionsCount', {
                          count: item.questionCount,
                        })}
                      </span>
                    </div>

                    {/* Hover Quick-Action Bar — consistent with standard book cards */}
                    <div className="absolute inset-x-2 bottom-2 z-20 flex items-center justify-between gap-1 p-1.5 rounded-xl bg-slate-950/85 backdrop-blur-md border border-white/15 opacity-0 translate-y-1.5 group-hover:opacity-100 group-hover:translate-y-0 group-focus-within:opacity-100 group-focus-within:translate-y-0 transition-all duration-200">
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onOpenBook(item.book);
                        }}
                        aria-label={`${t('library.showcase.readNow')}: ${getBookDisplayTitle(item.book, language)}`}
                        className="flex-1 h-7 sm:h-8 rounded-lg bg-white text-slate-950 text-[11px] sm:text-xs font-bold flex items-center justify-center gap-1 cursor-pointer hover:bg-sky-100 transition-colors"
                      >
                        <BookOpen size={12} strokeWidth={2.4} className="shrink-0" />
                        <span className="truncate uyghur-text">{t('library.showcase.readNow')}</span>
                      </button>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onAskBook(item.book);
                        }}
                        title={t('library.showcase.askAi')}
                        aria-label={t('library.showcase.askAi')}
                        className="w-7 h-7 sm:w-8 sm:h-8 rounded-lg bg-sky-500/25 text-sky-300 hover:bg-sky-500/40 flex items-center justify-center cursor-pointer transition-colors"
                      >
                        <Bot size={14} />
                      </button>
                      {isAuthenticated && (
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            onToggleBookmark(item.book);
                          }}
                          title={t('library.showcase.addBookmark')}
                          aria-label={t('library.showcase.addBookmark')}
                          className={`w-7 h-7 sm:w-8 sm:h-8 rounded-lg bg-white/10 hover:bg-white/20 flex items-center justify-center cursor-pointer transition-colors ${
                            isItemSaved ? 'text-amber-400' : 'text-white'
                          }`}
                        >
                          <BookmarkIcon size={14} className={isItemSaved ? 'fill-current' : ''} />
                        </button>
                      )}
                    </div>
                  </LibraryBookCover>

                  <h3 className={`font-bold text-xs sm:text-base text-[#1a1a1a] dark:text-slate-100 line-clamp-1 ${isConvertedUyghurScript(language) || (language === 'en' && item.book.titleEn) ? '' : 'uyghur-text'}`}>
                    {getBookDisplayTitle(item.book, language)}
                  </h3>
                </div>

                <div className="w-full space-y-2">
                  {/* Action 1: Click question bubble -> open Reader Chat with this stored Q&A */}
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onAskBook(item.book, item.question, item.evalId);
                    }}
                    dir={isConvertedUyghurScript(language) ? 'ltr' : undefined}
                    className={`flex items-center w-full text-start p-2.5 rounded-xl text-[11px] sm:text-xs bg-[#0369a1]/6 dark:bg-[#38bdf8]/10 hover:bg-[#0369a1]/14 dark:hover:bg-[#38bdf8]/20 border border-[#0369a1]/12 dark:border-[#38bdf8]/18 hover:border-[#0369a1]/35 dark:hover:border-[#38bdf8]/40 text-slate-800 dark:text-slate-100 min-h-[2.75rem] transition-all cursor-pointer ${isConvertedUyghurScript(language) ? '' : 'uyghur-text'}`}
                  >
                    <span className="w-full min-w-0 leading-relaxed line-clamp-2 break-words">
                      {isConvertedUyghurScript(language)
                        ? convertUyghurForDisplay(item.question, language, { sentenceCase: true })
                        : item.question}
                    </span>
                  </button>

                  {/* Action 2: Click Ask Zérekchaq -> open clean Reader Chat input for user's own question */}
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onAskBook(item.book);
                    }}
                    className={`w-full py-1.5 px-2.5 rounded-xl bg-sky-500/12 dark:bg-sky-500/20 hover:bg-sky-500/20 dark:hover:bg-sky-500/30 border border-sky-500/20 dark:border-sky-400/25 flex items-center justify-between gap-1.5 text-[11px] sm:text-xs font-bold text-[#0369a1] dark:text-sky-300 cursor-pointer transition-colors ${isLtrLanguage(language) ? '' : 'uyghur-text'}`}
                  >
                    <span className="inline-flex items-center gap-1.5 min-w-0">
                      <Bot size={14} className="shrink-0" />
                      <span className="truncate">{t('library.showcase.askThisQuestion')}</span>
                    </span>
                    <ForwardArrow size={13} className="shrink-0" />
                  </button>
                </div>
              </article>
            );
          })}
        </LibraryShelfCarousel>
      )}

      {/* 6. MULTI-VOLUME SERIES & AUTHOR COLLECTIONS */}
      {showcase.collections.length > 0 && (
        <LibraryShelfCarousel
          title={t('library.showcase.collectionsTitle')}
          subtitle={t('library.showcase.collectionsSub')}
          itemCount={showcase.collections.length}
        >
          {showcase.collections.map((col, idx) => {
            const offsets = [
              '-rotate-6 translate-y-2',
              'z-10 -translate-y-1 scale-105',
              'rotate-6 translate-y-2',
            ];
            const firstBook = col.previewBooks[0];
            const colDisplayTitle =
              language === 'en' && firstBook
                ? col.kind === 'author'
                  ? (firstBook.authorEn ?? (firstBook as any).author_en ?? '').trim() || col.title
                  : (firstBook.titleEn ?? (firstBook as any).title_en ?? '').trim() || col.title
                : isConvertedUyghurScript(language)
                  ? convertUyghurForDisplay(col.title, language, { titleCase: true })
                  : col.title;
            const colDisplaySubtitle =
              language === 'en' && col.subtitle
                ? col.kind === 'author'
                  ? col.subtitle
                      .split('•')
                      .map((part) => getCategoryLabel(part.trim(), language))
                      .join(' • ')
                  : (firstBook?.authorEn ?? (firstBook as any)?.author_en ?? '').trim() || col.subtitle
                : isConvertedUyghurScript(language) && col.subtitle
                  ? col.subtitle
                      .split('•')
                      .map((part) => convertUyghurForDisplay(part.trim(), language, { titleCase: true }))
                      .join(' • ')
                  : col.subtitle;

            return (
              <article
                key={col.id}
                role="group"
                aria-roledescription="slide"
                aria-label={colDisplayTitle}
                onClick={() => onSelectCollection(col)}
                className="group shrink-0 w-[260px] sm:w-[320px] lg:w-[348px] rounded-3xl p-4 sm:p-5 text-white relative overflow-hidden cursor-pointer transition-transform hover:-translate-y-1.5 shadow-xl border border-white/15 flex flex-col justify-between gap-4"
                style={{
                  background: COLLECTION_GRADIENTS[idx % COLLECTION_GRADIENTS.length],
                  scrollSnapAlign: 'start',
                }}
              >
                <span className="absolute top-3 end-3 z-20 px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-white/15 text-amber-200 backdrop-blur-sm uyghur-text">
                  {col.kind === 'series'
                    ? t('library.showcase.seriesBadge', { count: col.totalCount })
                    : t('library.showcase.authorCollectionBadge', {
                        count: col.totalCount,
                      })}
                </span>

                {/* Large Centered Fanned Covers */}
                <div
                  className="flex items-center justify-center -space-x-6 sm:-space-x-8 pt-6 pb-2 transition-transform duration-300 group-hover:scale-[1.03]"
                  dir="ltr"
                >
                  {col.previewBooks.slice(0, 3).map((pb, pIdx) => (
                    <LibraryBookCover
                      key={pb.id}
                      book={pb}
                      className={`w-[92px] sm:w-[115px] lg:w-[126px] aspect-[5/7] rounded ${offsets[pIdx] || ''}`}
                    />
                  ))}
                </div>

                {/* Full-Width Text & Link at Bottom */}
                <div className="space-y-1.5">
                  <h3
                    className={`font-bold text-base sm:text-xl leading-snug line-clamp-1 ${isLtrLanguage(language) ? '' : 'uyghur-text'}`}
                    title={colDisplayTitle}
                  >
                    {colDisplayTitle}
                  </h3>
                  {colDisplaySubtitle && (
                    <p className={`text-xs text-slate-200/85 truncate ${isLtrLanguage(language) ? '' : 'uyghur-text'}`}>
                      {colDisplaySubtitle}
                    </p>
                  )}
                  <div className={`pt-2 mt-1 border-t border-white/15 flex items-center justify-between text-xs font-bold text-amber-300 ${isLtrLanguage(language) ? '' : 'uyghur-text'}`}>
                    <span>{t('library.showcase.exploreCollection')}</span>
                    <ForwardArrow size={14} />
                  </div>
                </div>
              </article>
            );
          })}
        </LibraryShelfCarousel>
      )}

      {/* 7. TOP CATEGORY SWIMLANES */}
      {showcase.categoryRows.map((row) => {
        const displayCategory = getCategoryLabel(row.category, language);
        return (
        <LibraryShelfCarousel
          key={row.category}
          title={displayCategory}
          subtitle={t('library.showcase.categoryRowSub', {
            category: displayCategory,
            count: row.totalCount,
          })}
          itemCount={row.books.length}
          onSeeAll={() => onSelectCategory(row.category)}
        >
          {row.books.map((book, idx) =>
            renderStandardCard(book, idx, row.books.length)
          )}
        </LibraryShelfCarousel>
        );
      })}

      {/* 8. SHORT WEEKEND READS (<= 200 PAGES) */}
      {showcase.quickReads.length > 0 && (
        <LibraryShelfCarousel
          title={t('library.showcase.quickReadsTitle')}
          subtitle={t('library.showcase.quickReadsSub')}
          itemCount={showcase.quickReads.length}
        >
          {showcase.quickReads.map((book, idx) =>
            renderStandardCard(book, idx, showcase.quickReads.length, {
              showReadTime: true,
            })
          )}
        </LibraryShelfCarousel>
      )}
    </div>
  );
};
