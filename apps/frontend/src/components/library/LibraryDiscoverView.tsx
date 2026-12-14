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
import React, { useEffect, useMemo, useState } from 'react';
import { useAuth } from '../../hooks/useAuth';
import { useI18n } from '../../i18n/I18nContext';
import { PersistenceService } from '../../services/persistenceService';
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

export const LibraryDiscoverView: React.FC<LibraryDiscoverViewProps> = ({
  bookmarkedIds,
  onToggleBookmark,
  onOpenBook,
  onOpenPreview,
  onAskBook,
  onSelectCategory,
  onSelectCollection,
  onShowcaseLoaded,
}) => {
  const { t, language } = useI18n();
  const { isAuthenticated } = useAuth();
  const isRtl = language !== 'en';
  const ForwardArrow = isRtl ? ArrowLeft : ArrowRight;

  const [showcase, setShowcase] = useState<LibraryShowcaseResponse | null>(null);
  const [progressItems, setProgressItems] = useState<ReadingProgressEntry[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [heroIndex, setHeroIndex] = useState(0);
  const [isHeroPaused, setIsHeroPaused] = useState(false);
  const [isHeroInteracting, setIsHeroInteracting] = useState(false);

  const featuredCount = showcase?.featured.length ?? 0;

  // Auto-rotate Hero Spotlight carousel every 7s (respects reduced motion, hover, focus, and Pause button)
  useEffect(() => {
    if (featuredCount <= 1 || isHeroPaused || isHeroInteracting) return;
    if (
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    ) {
      return;
    }

    const timer = window.setInterval(() => {
      setHeroIndex((prev) => (prev + 1) % featuredCount);
    }, 7000);

    return () => window.clearInterval(timer);
  }, [featuredCount, isHeroPaused, isHeroInteracting]);

  useEffect(() => {
    let mounted = true;
    setIsLoading(true);

    const showcasePromise = PersistenceService.getLibraryShowcase();
    const progressPromise = isAuthenticated
      ? PersistenceService.listReadingProgress().catch(() => [])
      : Promise.resolve([]);

    Promise.all([showcasePromise, progressPromise])
      .then(([sc, prog]) => {
        if (!mounted) return;
        setShowcase(sc);
        setProgressItems(prog || []);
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
        if (mounted) setIsLoading(false);
      });

    return () => {
      mounted = false;
    };
  }, [isAuthenticated]);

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
    const titleWithVolume =
      book.volume !== null && book.volume !== undefined
        ? `${book.title} (${t('book.volume', { volume: book.volume })})`
        : book.title;
    const displayAuthor =
      book.author && book.author.trim() && book.author.trim() !== 'Unknown Author'
        ? book.author.trim()
        : '';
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
            className="font-bold text-xs sm:text-base text-[#1a1a1a] dark:text-slate-100 line-clamp-2 min-h-[2.25rem] sm:min-h-[2.85rem] leading-snug uyghur-text"
            title={titleWithVolume}
          >
            {titleWithVolume}
          </h3>
        </div>

        <div className="flex items-center justify-between text-[10px] sm:text-xs pt-2 mt-2 border-t border-[#0369a1]/5 dark:border-[#38bdf8]/10">
          <div className="text-[#0369a1] dark:text-[#38bdf8] font-medium truncate max-w-[58%] uyghur-text">
            {displayAuthor}
          </div>
          <div className="flex items-center gap-2 text-[#64748b] dark:text-slate-400 shrink-0 font-medium">
            {(book.readCount ?? 0) > 0 && (
              <span className="inline-flex items-center gap-1">
                <Eye size={12} />
                {formatCompactCount(book.readCount)}
              </span>
            )}
            <span className="uyghur-text">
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
  const heroBook = activeFeatured?.book;
  const [heroC1, heroC2, heroC3] = heroBook
    ? getBookPalette(heroBook.id)
    : ['#0f172a', '#0369a1', '#f59e0b'];
  const heroRank = heroBook
    ? showcase.mostViewed.findIndex((b) => b.id === heroBook.id) + 1
    : 0;
  const heroBookmarked = heroBook ? bookmarkedIds.has(heroBook.id) : false;

  return (
    <div className="space-y-9 sm:space-y-12">
      {/* 1. HERO SPOTLIGHT BILLBOARD */}
      {heroBook && (
        <section
          aria-roledescription="carousel"
          aria-label={t('library.showcase.featuredBadge')}
          onMouseEnter={() => setIsHeroInteracting(true)}
          onMouseLeave={() => setIsHeroInteracting(false)}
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

          <div className="relative z-10 grid grid-cols-1 lg:grid-cols-12 gap-5 sm:gap-8 p-4 sm:p-8 lg:p-11 items-center">
            <div className="lg:col-span-7 xl:col-span-8 space-y-3.5 sm:space-y-4">
              {/* Mobile/Tablet: Cover + Identity side-by-side at top; Desktop: Full-width identity block */}
              <div className="flex items-start gap-3.5 sm:gap-5 lg:block">
                <div
                  onClick={() => onOpenPreview(heroBook)}
                  className="lg:hidden w-[132px] sm:w-[164px] aspect-[5/7] shrink-0 cursor-pointer"
                >
                  <LibraryBookCover
                    book={heroBook}
                    priority
                    className="w-full h-full rounded-lg sm:rounded-xl shadow-2xl"
                  />
                </div>

                <div className="flex-1 min-w-0 space-y-2 lg:space-y-3">
                  {/* Spotlight Rank Badge (only when book is in Top 10 Most Viewed) */}
                  {heroRank > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
                      <span className="inline-flex items-center px-2.5 sm:px-3 py-0.5 sm:py-1 rounded-full text-[11px] sm:text-xs font-semibold bg-white/15 text-amber-200 border border-white/15 uyghur-text">
                        {t('library.showcase.topRankBadge', { rank: heroRank })}
                      </span>
                    </div>
                  )}

                  {/* Title */}
                  <h1 className="text-xl sm:text-3xl lg:text-[42px] font-bold text-white leading-snug lg:leading-tight line-clamp-2 uyghur-text">
                    {heroBook.volume !== null && heroBook.volume !== undefined
                      ? `${heroBook.title} (${t('book.volume', { volume: heroBook.volume })})`
                      : heroBook.title}
                  </h1>

                  {/* Author & Reading Stats */}
                  <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs sm:text-sm text-slate-200/90 uyghur-text">
                    {heroBook.author && heroBook.author !== 'Unknown Author' && (
                      <span className="font-semibold text-amber-300">{heroBook.author}</span>
                    )}
                    <span className="text-white/35" aria-hidden="true">•</span>
                    <span>{t('book.pagesCount', { count: heroBook.totalPages || 0 })}</span>
                    {(heroBook.readCount ?? 0) > 0 && (
                      <>
                        <span className="text-white/35" aria-hidden="true">•</span>
                        <span>
                          {t('library.showcase.viewsCount', {
                            count: formatCompactCount(heroBook.readCount),
                          })}
                        </span>
                      </>
                    )}
                  </div>

                  {/* Category Pills */}
                  {(heroBook.categories || []).length > 0 && (
                    <div className="flex flex-wrap gap-1.5 pt-0.5">
                      {(heroBook.categories || []).slice(0, 3).map((cat) => (
                        <button
                          key={cat}
                          type="button"
                          onClick={() => onSelectCategory(cat)}
                          className="px-2.5 py-0.5 rounded-lg bg-white/15 hover:bg-white/25 border border-white/15 text-white/95 text-[11px] sm:text-xs font-medium cursor-pointer transition-colors uyghur-text"
                        >
                          {cat}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </div>

              {/* Editorial AI Overview Synopsis */}
              {activeFeatured.synopsis && (
                <p className="text-xs sm:text-base text-slate-200/90 max-w-2xl leading-relaxed line-clamp-2 uyghur-text">
                  {activeFeatured.synopsis}
                </p>
              )}

              {/* Sample Reader Question Chip */}
              {activeFeatured.sampleQuestion && (
                <button
                  type="button"
                  onClick={() =>
                    onAskBook(
                      heroBook,
                      activeFeatured.sampleQuestion || '',
                      activeFeatured.sampleEvalId
                    )
                  }
                  className="inline-flex items-center gap-2 px-3 sm:px-3.5 py-2 rounded-xl sm:rounded-2xl text-xs sm:text-sm text-sky-100 bg-sky-500/15 hover:bg-sky-500/25 border border-sky-300/25 transition-all cursor-pointer w-full sm:w-auto max-w-full text-start uyghur-text"
                >
                  <span className="shrink-0 px-1.5 sm:px-2 py-0.5 rounded-md sm:rounded-lg bg-sky-400/20 text-sky-200 font-bold text-[10px] sm:text-[11px]">
                    AI
                  </span>
                  <span className="truncate flex-1">{activeFeatured.sampleQuestion}</span>
                  <ForwardArrow size={14} className="shrink-0 text-sky-300" />
                </button>
              )}

              {/* Hero CTAs — Balanced 2-row grid on mobile, inline row on sm+ */}
              <div className="flex flex-col sm:flex-row sm:flex-wrap sm:items-center gap-2 sm:gap-3 pt-1">
                <div className="flex items-center gap-2 sm:contents">
                  <button
                    type="button"
                    onClick={() => onOpenBook(heroBook)}
                    className="flex-1 sm:flex-initial justify-center px-5 sm:px-6 py-2.5 sm:py-3 rounded-xl sm:rounded-2xl bg-white text-slate-950 font-bold text-sm sm:text-base inline-flex items-center gap-2 cursor-pointer hover:scale-[1.02] active:scale-95 transition-all shadow-lg"
                  >
                    <BookOpen size={17} strokeWidth={2.4} />
                    <span className="uyghur-text">{t('library.showcase.readNow')}</span>
                  </button>

                  {isAuthenticated && (
                    <button
                      type="button"
                      onClick={() => onToggleBookmark(heroBook)}
                      aria-label={t('library.showcase.addBookmark')}
                      title={t('library.showcase.addBookmark')}
                      className={`sm:order-last w-11 h-11 sm:w-12 sm:h-12 shrink-0 rounded-xl sm:rounded-2xl flex items-center justify-center border backdrop-blur-md cursor-pointer transition-all ${
                        heroBookmarked
                          ? 'bg-amber-400/25 border-amber-300/50 text-amber-300'
                          : 'bg-white/10 border-white/20 text-white hover:bg-white/20'
                      }`}
                    >
                      <BookmarkIcon size={18} className={heroBookmarked ? 'fill-current' : ''} />
                    </button>
                  )}
                </div>

                <div className="grid grid-cols-2 gap-2 sm:contents">
                  <button
                    type="button"
                    onClick={() => onAskBook(heroBook)}
                    className="justify-center px-3 sm:px-5 py-2.5 sm:py-3 rounded-xl sm:rounded-2xl font-semibold text-xs sm:text-base text-white bg-sky-500/25 hover:bg-sky-500/35 border border-sky-300/35 backdrop-blur-md inline-flex items-center gap-1.5 sm:gap-2 cursor-pointer transition-all"
                  >
                    <Bot size={16} className="sm:w-[18px] sm:h-[18px] shrink-0" />
                    <span className="truncate uyghur-text">{t('library.showcase.askAi')}</span>
                  </button>

                  <button
                    type="button"
                    onClick={() => onOpenPreview(heroBook)}
                    className="justify-center px-3 sm:px-5 py-2.5 sm:py-3 rounded-xl sm:rounded-2xl font-semibold text-xs sm:text-base text-white bg-white/12 hover:bg-white/20 border border-white/20 backdrop-blur-md inline-flex items-center gap-1.5 sm:gap-2 cursor-pointer transition-all"
                  >
                    <Sparkles size={16} className="sm:w-[18px] sm:h-[18px] shrink-0" />
                    <span className="truncate uyghur-text">{t('library.showcase.moreInfo')}</span>
                  </button>
                </div>
              </div>

              {/* Hero Spotlight Slide Markers + Pause/Play Control — Anchored at bottom */}
              {showcase.featured.length > 1 && (
                <div
                  className="flex items-center justify-center lg:justify-start gap-2 pt-2.5 sm:pt-2 border-t border-white/10 lg:border-t-0"
                  role="group"
                >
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
                  <div className="flex items-center gap-1.5">
                    {showcase.featured.map((item, idx) => {
                      const active = idx === heroIndex;
                      return (
                        <button
                          key={item.book.id}
                          type="button"
                          aria-current={active ? 'true' : 'false'}
                          aria-label={item.book.title}
                          onClick={() => setHeroIndex(idx)}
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
              )}
            </div>

            {/* Desktop Spotlight Book Cover */}
            <div className="hidden lg:flex lg:col-span-5 xl:col-span-4 justify-end">
              <div
                onClick={() => onOpenPreview(heroBook)}
                className="w-[230px] xl:w-[240px] aspect-[5/7] cursor-pointer transition-transform duration-500 hover:scale-105"
              >
                <LibraryBookCover book={heroBook} priority className="w-full h-full rounded-2xl" />
              </div>
            </div>
          </div>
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
            const titleWithVolume =
              bookVolume !== null && bookVolume !== undefined && prog.bookTitle
                ? `${prog.bookTitle} (${t('book.volume', { volume: bookVolume })})`
                : prog.bookTitle || matchedBook?.title || '';
            const pct =
              totalPages > 0
                ? Math.min(100, Math.max(2, Math.round((prog.pageNumber / totalPages) * 100)))
                : null;
            const syntheticBook: Book = matchedBook || ({
              id: prog.bookId,
              title: prog.bookTitle || '',
              author: prog.bookAuthor || '',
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
                    <div className="absolute top-2 end-2 z-20 px-2 py-0.5 rounded-lg bg-slate-950/80 backdrop-blur-md text-white text-[10px] sm:text-[11px] font-bold border border-white/10 uyghur-text">
                      {t('library.readingHistory.lastReadPage', { page: prog.pageNumber })}
                    </div>
                  </LibraryBookCover>

                  <h3 className="font-bold text-xs sm:text-base text-[#1a1a1a] dark:text-slate-100 line-clamp-2 min-h-[2.25rem] sm:min-h-[2.75rem] leading-snug uyghur-text">
                    {titleWithVolume}
                  </h3>
                </div>

                <div className="space-y-2 pt-2 mt-2 border-t border-[#0369a1]/5 dark:border-[#38bdf8]/10">
                  {pct !== null && (
                    <div className="space-y-1">
                      <p className="text-[10px] sm:text-xs text-slate-500 dark:text-slate-400 truncate uyghur-text">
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
                    <span className="uyghur-text">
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
              aria-label={`#${idx + 1}: ${book.title}`}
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
                <h3 className="font-bold text-xs sm:text-sm text-[#1a1a1a] dark:text-slate-100 line-clamp-1 px-0.5 uyghur-text">
                  {book.volume !== null && book.volume !== undefined
                    ? `${book.title} (${t('book.volume', { volume: book.volume })})`
                    : book.title}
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
                        aria-label={`${t('library.showcase.readNow')}: ${item.book.title}`}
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

                  <h3 className="font-bold text-xs sm:text-base text-[#1a1a1a] dark:text-slate-100 line-clamp-1 uyghur-text">
                    {item.book.title}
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
                    className="flex items-center w-full text-start p-2.5 rounded-xl text-[11px] sm:text-xs bg-[#0369a1]/6 dark:bg-[#38bdf8]/10 hover:bg-[#0369a1]/14 dark:hover:bg-[#38bdf8]/20 border border-[#0369a1]/12 dark:border-[#38bdf8]/18 hover:border-[#0369a1]/35 dark:hover:border-[#38bdf8]/40 text-slate-800 dark:text-slate-100 min-h-[2.75rem] transition-all cursor-pointer uyghur-text"
                  >
                    <span className="w-full min-w-0 leading-relaxed line-clamp-2 break-words">
                      {item.question}
                    </span>
                  </button>

                  {/* Action 2: Click Ask Zérekchaq -> open clean Reader Chat input for user's own question */}
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onAskBook(item.book);
                    }}
                    className="w-full py-1.5 px-2.5 rounded-xl bg-sky-500/12 dark:bg-sky-500/20 hover:bg-sky-500/20 dark:hover:bg-sky-500/30 border border-sky-500/20 dark:border-sky-400/25 flex items-center justify-between gap-1.5 text-[11px] sm:text-xs font-bold text-[#0369a1] dark:text-sky-300 cursor-pointer transition-colors uyghur-text"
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
            return (
              <article
                key={col.id}
                role="group"
                aria-roledescription="slide"
                aria-label={col.title}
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
                    className="font-bold text-base sm:text-xl leading-snug line-clamp-1 uyghur-text"
                    title={col.title}
                  >
                    {col.title}
                  </h3>
                  {col.subtitle && (
                    <p className="text-xs text-slate-200/85 truncate uyghur-text">
                      {col.subtitle}
                    </p>
                  )}
                  <div className="pt-2 mt-1 border-t border-white/15 flex items-center justify-between text-xs font-bold text-amber-300 uyghur-text">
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
      {showcase.categoryRows.map((row) => (
        <LibraryShelfCarousel
          key={row.category}
          title={row.category}
          subtitle={t('library.showcase.categoryRowSub', {
            category: row.category,
            count: row.totalCount,
          })}
          itemCount={row.books.length}
          onSeeAll={() => onSelectCategory(row.category)}
        >
          {row.books.map((book, idx) =>
            renderStandardCard(book, idx, row.books.length)
          )}
        </LibraryShelfCarousel>
      ))}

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
