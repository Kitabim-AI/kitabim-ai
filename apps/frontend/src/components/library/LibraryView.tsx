import {
  Book,
  Bookmark,
  CuratedCollectionItem,
  LibraryCategoryCount,
  LibraryShowcaseResponse,
  ReadingProgressEntry,
} from '@shared/types';
import {
  ArrowLeft,
  ArrowRight,
  BookMarked,
  BookOpen,
  Check,
  History,
  LayoutGrid,
  LibraryBig,
  RefreshCw,
  Search,
  Sparkles,
  X,
} from 'lucide-react';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useAppContext } from '../../context/AppContext';
import { getCategoryLabel } from '../../constants/categories';
import { useNotification } from '../../context/NotificationContext';
import { useAuth } from '../../hooks/useAuth';
import { useI18n } from '../../i18n/I18nContext';
import { isLtrLanguage } from '../../i18n/i18n';
import { inputToUey, isConvertedUyghurScript } from '../../utils/uyghurScript';
import { PersistenceService } from '../../services/persistenceService';
import { BookCard } from './BookCard';
import { BookmarksTab } from './BookmarksTab';
import { BookPreviewModal } from './BookPreviewModal';
import { CategoryBrowserModal } from './CategoryBrowserModal';
import { LibraryDiscoverView } from './LibraryDiscoverView';
import { ReadingHistoryTab } from './ReadingHistoryTab';

export const LibraryView: React.FC = () => {
  const {
    sortedBooks: books,
    totalBooks,
    isLoading: isInitialLoading,
    isLoadingMoreShelf: isLoadingMore,
    hasMoreShelf: hasMore,
    bookActions,
    chat,
    loaderRef,
    loadMoreShelf: loadMore,
    activeTab,
    setActiveTab,
    searchQuery = '',
    setSearchQuery,
    selectedCategory = '',
    setSelectedCategory,
    librarySort = { sortBy: 'uploadDate', order: -1 as const },
    setLibrarySort,
    setReaderInitialMobileTab,
    isGlobalSearchOpen = false,
  } = useAppContext();

  const { t, language } = useI18n();
  const { addNotification } = useNotification();
  const { isAuthenticated, isLoading: authLoading } = useAuth();
  const dir = isLtrLanguage(language) ? 'ltr' : 'rtl';
  const BackArrow = language === 'en' ? ArrowLeft : ArrowRight;

  const [readingCount, setReadingCount] = useState<number | null>(null);
  const [bookmarksCount, setBookmarksCount] = useState<number | null>(null);
  const [bookmarksList, setBookmarksList] = useState<Bookmark[]>([]);
  const [isBookmarksLoading, setIsBookmarksLoading] = useState(false);
  const [readingProgress, setReadingProgress] = useState<ReadingProgressEntry[]>([]);
  const [isProgressLoading, setIsProgressLoading] = useState(false);
  const [showcase, setShowcase] = useState<LibraryShowcaseResponse | null>(null);
  const [isShowcaseLoading, setIsShowcaseLoading] = useState(false);
  const [fallbackCategories, setFallbackCategories] = useState<LibraryCategoryCount[]>([]);
  const [isCategoryModalOpen, setIsCategoryModalOpen] = useState(false);
  const [isSortDropdownOpen, setIsSortDropdownOpen] = useState(false);
  const sortDropdownRef = useRef<HTMLDivElement>(null);
  const filterInputRef = useRef<HTMLInputElement>(null);
  const [localFilterInput, setLocalFilterInput] = useState<string>(searchQuery);

  const fetchedShowcaseAuthRef = useRef<boolean | null>(null);
  const fetchedProgressAuthRef = useRef<boolean | null>(null);

  // Preview Modal state (AI Summary)
  const [previewBook, setPreviewBook] = useState<Book | null>(null);

  const categories = useMemo(
    () => (showcase && showcase.categories.length > 0 ? showcase.categories : fallbackCategories),
    [showcase, fallbackCategories]
  );

  const showcasePool = useMemo(() => {
    if (!showcase) return [];
    const map = new Map<string, Book>();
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
    return Array.from(map.values());
  }, [showcase]);

  const bookmarkedBookMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const bm of bookmarksList) {
      if (!map.has(bm.bookId)) {
        map.set(bm.bookId, bm.id);
      }
    }
    return map;
  }, [bookmarksList]);

  const isProtectedLibraryTab =
    activeTab === 'reading' || activeTab === 'bookmarks' || activeTab === 'reading-bookmarks';
  const isReadingActive = isAuthenticated && activeTab === 'reading';
  const isBookmarksActive =
    isAuthenticated && (activeTab === 'bookmarks' || activeTab === 'reading-bookmarks');
  const isAllBooksActive = activeTab === 'all-books';
  const isDiscoverActive =
    !isReadingActive &&
    !isBookmarksActive &&
    !isAllBooksActive &&
    !(authLoading && isProtectedLibraryTab);

  useEffect(() => {
    if (!authLoading && !isAuthenticated && isProtectedLibraryTab) {
      setActiveTab('discover');
    }
  }, [authLoading, isAuthenticated, isProtectedLibraryTab, setActiveTab]);

  // Focus the library search input by default on page refresh (/library/all-books) and tab activation
  useEffect(() => {
    if (!isAllBooksActive || !setSearchQuery || isCategoryModalOpen || previewBook || isGlobalSearchOpen) {
      return;
    }
    filterInputRef.current?.focus();
    const timer = window.setTimeout(() => {
      if (
        !document.activeElement ||
        document.activeElement === document.body ||
        document.activeElement === document.documentElement
      ) {
        filterInputRef.current?.focus();
      }
    }, 50);
    return () => window.clearTimeout(timer);
    // Intentionally omit modal states from deps so closing a modal restores trigger focus naturally
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isAllBooksActive, setSearchQuery]);

  // Sync local search box with context searchQuery (avoid overwriting ULY input on round-trip)
  useEffect(() => {
    const expectedApi = isConvertedUyghurScript(language) ? inputToUey(localFilterInput.trim(), language) : localFilterInput.trim();
    if ((searchQuery || '') !== expectedApi) {
      setLocalFilterInput(searchQuery || '');
    }
  }, [searchQuery]);

  // Debounce library text filter into context searchQuery
  useEffect(() => {
    if (!setSearchQuery) return;
    const trimmed = localFilterInput.trim();
    const apiQuery = isConvertedUyghurScript(language) ? inputToUey(trimmed, language) : trimmed;
    if (apiQuery === (searchQuery || '')) return;
    const timer = window.setTimeout(() => {
      if (apiQuery.length === 0 || apiQuery.length >= 3) {
        setSearchQuery(apiQuery);
      }
    }, 300);
    return () => window.clearTimeout(timer);
  }, [localFilterInput, searchQuery, setSearchQuery, language]);

  // Load user's existing bookmarks once per auth session and share across tabs
  useEffect(() => {
    if (!isAuthenticated || typeof PersistenceService.listBookmarks !== 'function') {
      setBookmarksList([]);
      setIsBookmarksLoading(false);
      return;
    }
    let mounted = true;
    setIsBookmarksLoading(true);
    PersistenceService.listBookmarks()
      .then((list) => {
        if (!mounted) return;
        setBookmarksList(list || []);
      })
      .catch(() => {
        if (mounted) setBookmarksList([]);
      })
      .finally(() => {
        if (mounted) setIsBookmarksLoading(false);
      });
    return () => {
      mounted = false;
    };
  }, [isAuthenticated]);

  // Fetch Library Showcase once when Discover tab is visited (cached across tab switches)
  useEffect(() => {
    if (!isDiscoverActive) return;
    if (fetchedShowcaseAuthRef.current === isAuthenticated) return;

    let mounted = true;
    setIsShowcaseLoading(true);
    PersistenceService.getLibraryShowcase()
      .then((sc) => {
        if (!mounted) return;
        fetchedShowcaseAuthRef.current = isAuthenticated;
        setShowcase(sc);
      })
      .catch(() => {
        if (!mounted) return;
        fetchedShowcaseAuthRef.current = isAuthenticated;
        setShowcase(null);
      })
      .finally(() => {
        if (mounted) setIsShowcaseLoading(false);
      });
    return () => {
      mounted = false;
    };
  }, [isDiscoverActive, isAuthenticated]);

  // Fetch Reading Progress once when first needed and share across Discover, Reading History & Bookmarks
  useEffect(() => {
    if (!isAuthenticated || typeof PersistenceService.listReadingProgress !== 'function') {
      setReadingProgress([]);
      setIsProgressLoading(false);
      fetchedProgressAuthRef.current = null;
      return;
    }
    if (!isDiscoverActive && !isReadingActive && !isBookmarksActive) return;
    if (fetchedProgressAuthRef.current === isAuthenticated) return;

    let mounted = true;
    setIsProgressLoading(true);
    PersistenceService.listReadingProgress()
      .then((prog) => {
        if (!mounted) return;
        fetchedProgressAuthRef.current = isAuthenticated;
        setReadingProgress(prog || []);
      })
      .catch(() => {
        if (!mounted) return;
        fetchedProgressAuthRef.current = isAuthenticated;
        setReadingProgress([]);
      })
      .finally(() => {
        if (mounted) setIsProgressLoading(false);
      });
    return () => {
      mounted = false;
    };
  }, [isAuthenticated, isDiscoverActive, isReadingActive, isBookmarksActive]);

  // Fallback category fetch when landing directly on /library/all-books
  useEffect(() => {
    if (
      categories.length > 0 ||
      !isAllBooksActive ||
      typeof PersistenceService.getTopCategories !== 'function'
    ) {
      return;
    }
    PersistenceService.getTopCategories(200, 'count')
      .then((names) => {
        if (names && names.length > 0) {
          setFallbackCategories((prev) =>
            prev.length > 0 ? prev : names.map((name) => ({ name, count: 0 }))
          );
        }
      })
      .catch(() => {});
  }, [isAllBooksActive, categories.length]);

  // Infinite scroll observer for the full All Books list view
  useEffect(() => {
    if (!isAllBooksActive || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (
          entries[0].isIntersecting &&
          !isInitialLoading &&
          hasMore &&
          !isLoadingMore &&
          books.length > 0
        ) {
          loadMore();
        }
      },
      { threshold: 0.1, rootMargin: '1200px' }
    );

    if (loaderRef.current) observer.observe(loaderRef.current);
    return () => observer.disconnect();
  }, [isAllBooksActive, hasMore, isLoadingMore, loadMore, loaderRef, isInitialLoading, books.length]);

  const handleToggleBookBookmark = useCallback(
    async (book: Book) => {
      if (!isAuthenticated) return;
      const existingId = bookmarkedBookMap.get(book.id);
      try {
        if (existingId) {
          await PersistenceService.deleteBookmark(existingId);
          setBookmarksList((prev) => prev.filter((bm) => bm.id !== existingId));
        } else {
          const created = await PersistenceService.createBookmark(book.id, 1, book.title);
          setBookmarksList((prev) => [created, ...prev]);
        }
      } catch (err) {
        console.error('Bookmark toggle failed', err);
        addNotification(t('common.error'), 'error');
      }
    },
    [isAuthenticated, bookmarkedBookMap, addNotification, t]
  );

  const handleOpenPreview = useCallback((book: Book) => {
    setPreviewBook(book);
  }, []);

  const handleSelectCategoryFromDiscover = useCallback(
    (cat: string) => {
      setSelectedCategory?.(cat);
      setActiveTab('all-books');
      document.querySelector('main')?.scrollTo({ top: 0, behavior: 'smooth' });
    },
    [setSelectedCategory, setActiveTab]
  );

  const handleSelectCollectionFromDiscover = useCallback(
    (collection: CuratedCollectionItem) => {
      setSelectedCategory?.('');
      setLocalFilterInput(collection.filterQuery);
      setSearchQuery?.(collection.filterQuery);
      setActiveTab('all-books');
      document.querySelector('main')?.scrollTo({ top: 0, behavior: 'smooth' });
    },
    [setSelectedCategory, setSearchQuery, setActiveTab]
  );

  const handleBookmarksChange = useCallback(
    (updater: (prev: Bookmark[]) => Bookmark[]) => {
      setBookmarksList((prev) => updater(prev));
    },
    []
  );

  const handleAskBook = useCallback(
    async (book: Book, question: string = '', evalId?: number | null) => {
      setReaderInitialMobileTab?.('chat');
      const trimmedQuestion = question.trim();

      if (!trimmedQuestion) {
        chat?.setChatInput?.('');
        bookActions?.openReader?.(book);
        return;
      }

      if (typeof evalId === 'number') {
        const stored = await PersistenceService.getBookStoredAnswer(book.id, evalId);
        if (stored?.answer) {
          chat?.setChatInput?.('');
          const initialMessages = [
            {
              role: 'user' as const,
              text: stored.question || trimmedQuestion,
            },
            {
              role: 'model' as const,
              text: stored.answer,
              evalId: stored.evalId ?? evalId,
              characterId: chat?.selectedCharacterId,
              cost: stored.cost ?? undefined,
            },
          ];
          await bookActions?.openReader?.(book, undefined, undefined, initialMessages);
          return;
        }
      }

      if (chat?.prepareSampleQuestion) {
        chat.prepareSampleQuestion(trimmedQuestion, typeof evalId === 'number' ? evalId : undefined);
      } else if (chat?.setChatInput) {
        chat.setChatInput(trimmedQuestion);
      }
      bookActions?.openReader?.(book);
    },
    [chat, bookActions, setReaderInitialMobileTab]
  );

  const currentSortValue = `${librarySort.sortBy}:${librarySort.order}`;
  const sortOptions = [
    { value: 'uploadDate:-1', label: t('library.showcase.sortNewest') },
    { value: 'readCount:-1', label: t('library.showcase.sortMostViewed') },
    { value: 'totalPages:1', label: t('library.showcase.sortShortest') },
    { value: 'title:1', label: t('library.showcase.sortTitle') },
  ];
  const activeSortLabel =
    sortOptions.find((opt) => opt.value === currentSortValue)?.label ||
    sortOptions[0].label;

  const handleSortChange = (val: string) => {
    if (!setLibrarySort) return;
    const [sortBy, orderStr] = val.split(':');
    setLibrarySort({ sortBy, order: orderStr === '1' ? 1 : -1 });
  };

  useEffect(() => {
    if (!isSortDropdownOpen) return;
    const handleClickOutside = (event: MouseEvent) => {
      if (sortDropdownRef.current && !sortDropdownRef.current.contains(event.target as Node)) {
        setIsSortDropdownOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setIsSortDropdownOpen(false);
    };
    document.addEventListener('mousedown', handleClickOutside);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [isSortDropdownOpen]);

  const libraryTabs = [
    { key: 'discover' as const, label: t('library.tabs.discover'), icon: Sparkles },
    { key: 'all-books' as const, label: t('library.tabs.allBooks'), icon: LibraryBig },
    ...(isAuthenticated
      ? [
          {
            key: 'reading' as const,
            label: t('library.tabs.reading'),
            icon: History,
          },
          {
            key: 'bookmarks' as const,
            label: t('library.tabs.bookmarks'),
            icon: BookMarked,
          },
        ]
      : []),
  ];

  const bookmarkedIdsSet = useMemo(
    () => new Set(bookmarkedBookMap.keys()),
    [bookmarkedBookMap]
  );
  const displayTotalBooks = isDiscoverActive
    ? showcase?.totalBooks ?? (totalBooks || books.length)
    : totalBooks ?? books.length;
  const isTotalBadgeLoading = isDiscoverActive
    ? isShowcaseLoading && !showcase && !totalBooks
    : isInitialLoading && totalBooks === 0;
  const hasActiveAllBooksFilter = Boolean(selectedCategory || (searchQuery && searchQuery.trim()));

  return (
    <div className="w-full min-w-0 space-y-6 sm:space-y-8 px-4 sm:px-6 md:px-0 py-4 sm:py-6" dir={dir}>
      {/* Top Tab Bar with Count Badge */}
      <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-2.5 sm:gap-3 sm:border-b sm:border-slate-200 sm:dark:border-slate-800 pb-0">
        <div className="flex items-end gap-1.5 overflow-x-auto [scrollbar-width:none] border-b border-slate-200 dark:border-slate-800 sm:border-b-0 min-w-0">
          {libraryTabs.map(({ key, label, icon: Icon }) => {
            const isSelected =
              key === 'reading'
                ? isReadingActive
                : key === 'bookmarks'
                ? isBookmarksActive
                : key === 'all-books'
                ? isAllBooksActive
                : isDiscoverActive;

            return (
              <button
                key={key}
                type="button"
                onClick={() => setActiveTab(key)}
                title={label}
                aria-label={label}
                className={`flex items-center gap-1.5 sm:gap-2 px-3 sm:px-5 py-2.5 sm:py-3 text-xs sm:text-sm font-semibold rounded-t-xl transition-all duration-200 active:scale-95 whitespace-nowrap cursor-pointer ${
                  isSelected
                    ? 'bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950 shadow-sm'
                    : 'bg-white/80 dark:bg-slate-900/60 text-slate-600 dark:text-slate-400 border border-b-0 border-slate-200 dark:border-slate-800 hover:bg-slate-50 dark:hover:bg-slate-800/80 hover:text-[#0369a1] dark:hover:text-[#38bdf8]'
                }`}
              >
                <Icon size={16} strokeWidth={2.2} className="shrink-0" />
                <span className={`uyghur-text mt-[2px] ${isSelected ? 'inline' : 'hidden sm:inline'}`}>
                  {label}
                </span>
              </button>
            );
          })}
        </div>

        {/* Category Picker Trigger + Count Badge */}
        <div className="sm:mb-2 shrink-0 flex items-center justify-between sm:justify-end gap-2">
          {(isDiscoverActive || isAllBooksActive) && categories.length > 0 && (
            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => setIsCategoryModalOpen(true)}
                className={`inline-flex items-center gap-1.5 md:gap-2 px-3 md:px-3.5 py-1.5 rounded-xl text-xs md:text-[14px] font-normal border-2 transition-all active:scale-95 cursor-pointer shadow-sm uyghur-text ${
                  selectedCategory || isCategoryModalOpen
                    ? 'bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8] border-[#0369a1] dark:border-[#38bdf8]'
                    : 'bg-[#0369a1]/5 dark:bg-[#38bdf8]/5 text-[#0369a1] dark:text-[#38bdf8] border-[#0369a1]/25 dark:border-[#38bdf8]/25 hover:border-[#0369a1] dark:hover:border-[#38bdf8]'
                }`}
              >
                <LayoutGrid size={14} strokeWidth={2.2} className="shrink-0" />
                <span className="max-w-[120px] sm:max-w-[180px] truncate">
                  {selectedCategory ? getCategoryLabel(selectedCategory, language) : t('library.showcase.filterByCategory')}
                </span>
                {!selectedCategory && (
                  <span className="hidden sm:inline text-[11px] opacity-75">
                    ({categories.length})
                  </span>
                )}
                <svg
                  width="8"
                  height="8"
                  viewBox="0 0 12 12"
                  fill="currentColor"
                  className="md:w-[10px] md:h-[10px] shrink-0"
                >
                  <path d="M6 8L2 4h8L6 8z" />
                </svg>
              </button>

              {selectedCategory && (
                <button
                  type="button"
                  onClick={() => setSelectedCategory?.('')}
                  aria-label={t('common.clear')}
                  title={t('common.clear')}
                  className="w-8 h-8 rounded-xl flex items-center justify-center bg-slate-200/70 dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:text-red-500 dark:hover:text-red-400 cursor-pointer transition-colors"
                >
                  <X size={14} strokeWidth={2.5} />
                </button>
              )}
            </div>
          )}

          <div className="flex items-center gap-2 px-3 sm:px-4 py-1.5 bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8] rounded-2xl border border-[#0369a1]/10 dark:border-[#38bdf8]/10 shadow-sm">
            {isReadingActive ? (
              <>
                <History size={14} className="sm:w-4 sm:h-4" strokeWidth={2.5} />
                <span className="text-xs sm:text-sm font-normal uppercase">
                  {readingCount === null ? (
                    <RefreshCw size={12} className="animate-spin" />
                  ) : (
                    `${readingCount} ${t('home.totalBooks')}`
                  )}
                </span>
              </>
            ) : isBookmarksActive ? (
              <>
                <BookMarked size={14} className="sm:w-4 sm:h-4" strokeWidth={2.5} />
                <span className="text-xs sm:text-sm font-normal uppercase">
                  {bookmarksCount === null ? (
                    <RefreshCw size={12} className="animate-spin" />
                  ) : (
                    `${bookmarksCount} ${t('library.readingBookmarks.bookmarksCount')}`
                  )}
                </span>
              </>
            ) : (
              <>
                <BookOpen size={14} className="sm:w-4 sm:h-4" strokeWidth={2.5} />
                <span className="text-xs sm:text-sm font-normal uppercase">
                  {isTotalBadgeLoading ? (
                    <RefreshCw size={12} className="animate-spin" />
                  ) : (
                    `${displayTotalBooks} ${t('home.totalBooks')}`
                  )}
                </span>
              </>
            )}
          </div>
        </div>
      </div>

      {/* TAB 1: NETFLIX-STYLE DISCOVER VIEW */}
      {isDiscoverActive && (
        <LibraryDiscoverView
          bookmarkedIds={bookmarkedIdsSet}
          onToggleBookmark={handleToggleBookBookmark}
          onOpenBook={(book, page) => {
            setReaderInitialMobileTab?.('reader');
            bookActions.openReader(book, page);
          }}
          onOpenPreview={handleOpenPreview}
          onAskBook={handleAskBook}
          onSelectCategory={handleSelectCategoryFromDiscover}
          onSelectCollection={handleSelectCollectionFromDiscover}
          showcase={showcase}
          isShowcaseLoading={isShowcaseLoading}
          progressItems={readingProgress}
        />
      )}

      {/* TAB 2: FULL LIST VIEW ("All Books" — preserved & enhanced with filter + sort) */}
      {isAllBooksActive && (
        <>
          {/* Filter & Sort Toolbar */}
          <div className="flex flex-col-reverse md:flex-row items-center justify-between w-full gap-3 md:gap-4">
            <div className="flex items-center gap-2.5 flex-1 lg:flex-none lg:w-[44%] w-full">
              {hasActiveAllBooksFilter && (
                <button
                  type="button"
                  onClick={() => {
                    setSelectedCategory?.('');
                    setLocalFilterInput('');
                    setSearchQuery?.('');
                    setActiveTab('discover');
                  }}
                  className="px-3.5 py-2.5 md:py-3 rounded-2xl text-xs sm:text-sm font-normal inline-flex items-center gap-1.5 bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8] border-2 border-[#0369a1]/20 dark:border-[#38bdf8]/20 hover:border-[#0369a1] dark:hover:border-[#38bdf8] cursor-pointer shrink-0 transition-all uyghur-text"
                >
                  <BackArrow size={15} />
                  <span>{t('library.showcase.backToDiscover')}</span>
                </button>
              )}

              {setSearchQuery && (
                <div className="relative flex-1 group w-full">
                  <div className="absolute inset-y-0 start-4 md:start-5 flex items-center pointer-events-none text-[#0369a1] dark:text-[#38bdf8] transition-colors z-10 font-bold">
                    <Search size={18} strokeWidth={3} className="md:w-5 md:h-5" />
                  </div>
                  <input
                    ref={filterInputRef}
                    type="text"
                    autoFocus
                    aria-label={t('library.showcase.searchInLibrary')}
                    value={localFilterInput}
                    onChange={(e) => setLocalFilterInput(e.target.value)}
                    placeholder={t('library.showcase.searchInLibrary')}
                    className={`w-full ps-11 md:ps-14 py-2.5 md:py-3 bg-white dark:bg-slate-900 border-2 border-[#0369a1]/10 dark:border-[#38bdf8]/10 rounded-2xl uyghur-text outline-none focus:border-[#0369a1] dark:focus:border-[#38bdf8] text-slate-800 dark:text-slate-100 transition-all shadow-sm placeholder:text-slate-400 dark:placeholder:text-slate-500 text-base md:pe-14 ${
                      localFilterInput ? 'pe-11' : 'pe-4'
                    }`}
                  />
                  {localFilterInput && (
                    <div className="absolute inset-y-0 end-3 md:end-4 flex items-center gap-1 md:gap-2 z-10">
                      <button
                        type="button"
                        onClick={() => {
                          setLocalFilterInput('');
                          setSearchQuery('');
                          filterInputRef.current?.focus();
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
              )}
            </div>

            {setLibrarySort && (
              <div className="flex items-center gap-2 text-xs md:text-[14px] text-slate-600 dark:text-slate-300 shrink-0 self-end md:self-auto uyghur-text">
                <span>{t('library.showcase.sortBy')}</span>
                <div ref={sortDropdownRef} className="relative">
                  <button
                    type="button"
                    onClick={() => setIsSortDropdownOpen((prev) => !prev)}
                    aria-haspopup="listbox"
                    aria-expanded={isSortDropdownOpen}
                    className={`inline-flex items-center gap-1.5 md:gap-2 px-3 md:px-3.5 py-2 bg-[#0369a1]/5 dark:bg-[#38bdf8]/5 text-[#0369a1] dark:text-[#38bdf8] rounded-xl text-[12px] md:text-[14px] font-normal transition-all active:scale-95 border-2 border-[#0369a1] dark:border-[#38bdf8] shadow-sm cursor-pointer`}
                  >
                    <span>{activeSortLabel}</span>
                    <svg
                      width="8"
                      height="8"
                      viewBox="0 0 12 12"
                      fill="currentColor"
                      className={`md:w-[10px] md:h-[10px] transition-transform duration-200 ${
                        isSortDropdownOpen ? 'rotate-180' : ''
                      }`}
                    >
                      <path d="M6 8L2 4h8L6 8z" />
                    </svg>
                  </button>

                  {isSortDropdownOpen && (
                    <div
                      role="listbox"
                      className="absolute top-full end-0 mt-2 w-52 bg-white/95 dark:bg-slate-900/95 backdrop-blur-xl glass-panel shadow-2xl z-[100] overflow-hidden py-2 border border-[#0369a1]/10 dark:border-[#38bdf8]/15"
                      style={{ borderRadius: '16px' }}
                    >
                      {sortOptions.map((opt) => {
                        const isSelected = opt.value === currentSortValue;
                        return (
                          <button
                            key={opt.value}
                            type="button"
                            role="option"
                            aria-selected={isSelected}
                            onClick={() => {
                              handleSortChange(opt.value);
                              setIsSortDropdownOpen(false);
                            }}
                            className={`w-full flex items-center justify-between px-5 py-3 text-[14px] font-normal uyghur-text transition-all cursor-pointer ${
                              isSelected
                                ? 'bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8]'
                                : 'text-[#1a1a1a] dark:text-slate-200 hover:bg-[#0369a1]/5 dark:hover:bg-[#38bdf8]/10'
                            }`}
                          >
                            <span>{opt.label}</span>
                            {isSelected && <Check size={14} strokeWidth={3} />}
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>

          {/* Full List Grid Section */}
          <div className="w-full grid grid-cols-2 sm:grid-cols-[repeat(auto-fill,minmax(212px,1fr))] gap-x-3 sm:gap-x-5 gap-y-6 sm:gap-y-9 justify-items-center">
            {books.map((book) => (
              <BookCard key={book.id} book={book} onClick={handleOpenPreview} />
            ))}

            {isInitialLoading && books.length === 0 && (
              <div className="col-span-full py-40 w-full flex flex-col items-center justify-center">
                <div className="relative mb-6">
                  <div className="w-16 h-16 border-4 border-[#0369a1]/10 border-t-[#0369a1] dark:border-t-[#38bdf8] rounded-full animate-spin"></div>
                  <div className="absolute inset-0 flex items-center justify-center text-[#0369a1] dark:text-[#38bdf8]">
                    <LibraryBig className="w-8 h-8 animate-pulse" />
                  </div>
                </div>
                <h3 className="text-xl font-normal text-[#1a1a1a] dark:text-slate-100">
                  {t('common.loading')}
                </h3>
              </div>
            )}

            {books.length === 0 && !isInitialLoading && !isLoadingMore && (
              <div className="col-span-full py-40 w-full flex flex-col items-center justify-center glass-panel rounded-[48px]">
                <div className="p-10 bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 rounded-[48px] mb-8 relative">
                  <LibraryBig
                    className="w-24 h-24 text-[#0369a1] dark:text-[#38bdf8]"
                    strokeWidth={1.5}
                  />
                </div>
                <h4 className="text-xl sm:text-2xl md:text-3xl font-black text-[#1a1a1a] dark:text-slate-100 mb-4 uyghur-text">
                  {t(hasActiveAllBooksFilter ? 'library.noResults.title' : 'library.empty.title')}
                </h4>
                <p className="text-[#94a3b8] dark:text-slate-400 font-bold text-base sm:text-lg max-w-md text-center uyghur-text">
                  {t(
                    hasActiveAllBooksFilter ? 'library.noResults.message' : 'library.empty.message'
                  )}
                </p>
              </div>
            )}
          </div>

          {/* Infinite Scroll Trigger & State */}
          <div ref={loaderRef as any} className="h-64 flex flex-col items-center justify-center gap-6">
            {isLoadingMore && !isInitialLoading ? (
              <div className="flex flex-col items-center gap-5 animate-fade-in">
                <div className="w-12 h-12 border-4 border-[#0369a1]/10 border-t-[#0369a1] dark:border-t-[#38bdf8] rounded-full animate-spin"></div>
                <span className="text-xs font-black text-[#0369a1] dark:text-[#38bdf8] uppercase animate-pulse">
                  {t('common.loadingMore')}
                </span>
              </div>
            ) : (
              !hasMore &&
              books.length > 0 && (
                <div className="flex flex-col items-center gap-4 opacity-30">
                  <div className="w-16 h-[1px] bg-[#94a3b8] dark:bg-slate-700" />
                  <p className="text-xs font-black text-[#94a3b8] dark:text-slate-500 uppercase">
                    {t('common.endOfList')}
                  </p>
                  <div className="w-16 h-[2px] bg-[#94a3b8] dark:bg-slate-700" />
                </div>
              )
            )}
          </div>
        </>
      )}

      {/* TAB 3: READING HISTORY */}
      {isReadingActive && (
        <ReadingHistoryTab
          onOpenBook={(bookId, pageNumber) => bookActions.openReader({ id: bookId }, pageNumber)}
          onCountChange={setReadingCount}
          onBrowseBooks={() => setActiveTab('discover')}
          booksPool={showcasePool.length > 0 ? showcasePool : books}
          items={readingProgress}
          isLoading={isProgressLoading}
        />
      )}

      {/* TAB 4: BOOKMARKS */}
      {isBookmarksActive && (
        <BookmarksTab
          onOpenBook={(bookId, pageNumber) => bookActions.openReader({ id: bookId }, pageNumber)}
          onOpenBookmark={(bookId, pageNumber, quoteText) =>
            bookActions.openReader({ id: bookId }, pageNumber, quoteText)
          }
          onCountChange={setBookmarksCount}
          bookmarksList={bookmarksList}
          progressList={readingProgress}
          isLoading={isBookmarksLoading}
          onBookmarksChange={handleBookmarksChange}
        />
      )}

      {/* Searchable Multi-Column Category Browser Modal */}
      <CategoryBrowserModal
        isOpen={isCategoryModalOpen}
        categories={categories}
        selectedCategory={selectedCategory}
        onSelectCategory={(cat) => {
          setSelectedCategory?.(cat);
          if (cat && isDiscoverActive) {
            setActiveTab('all-books');
          }
        }}
        onClose={() => setIsCategoryModalOpen(false)}
      />

      {/* AI Book Summary Preview Modal */}
      <BookPreviewModal
        book={previewBook}
        isBookmarked={previewBook ? bookmarkedIdsSet.has(previewBook.id) : false}
        onToggleBookmark={handleToggleBookBookmark}
        onClose={() => setPreviewBook(null)}
        onReadBook={(book) => {
          setReaderInitialMobileTab?.('reader');
          bookActions.openReader(book);
        }}
      />
    </div>
  );
};
export default LibraryView;
