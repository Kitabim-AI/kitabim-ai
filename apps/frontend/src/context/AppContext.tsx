import { Book } from '@shared/types';
import React, { createContext, ReactNode, useContext, useEffect, useRef, useState } from 'react';
import { DEFAULT_SEARCH_TAB, SearchTabKey } from '../components/library/searchTabsConfig';
import { useBookActions } from '../hooks/useBookActions';
import { useBooks } from '../hooks/useBooks';
import { useChat } from '../hooks/useChat';
import { getLocaleFromPath, stripLocalePrefix, withLocalePrefix } from '../i18n/localePath';
import { PersistenceService } from '../services/persistenceService';

type AppView = 'home' | 'library' | 'admin' | 'reader' | 'chunk-inspector' | 'global-chat' | 'join-us' | 'spell-check' | 'graph' | 'dictionary' | 'quran';
type DashboardView = Exclude<AppView, 'reader' | 'chunk-inspector'>;

interface AppContextType {
  view: AppView;
  setView: (view: AppView, updateHistory?: boolean) => void;
  previousView: DashboardView;
  setPreviousView: (view: DashboardView) => void;
  inspectorInitialPage: number | null;
  inspectorOriginView: 'reader' | 'admin';
  openChunkInspector: (book: Book, options?: { page?: number | null; from?: 'reader' | 'admin' }) => void;
  searchQuery: string;
  setSearchQuery: (query: string) => void;
  homeSearchQuery: string;
  setHomeSearchQuery: (query: string) => void;
  homeActiveTab: SearchTabKey;
  setHomeActiveTab: (tab: SearchTabKey) => void;
  homeSearchText: string;
  setHomeSearchText: (text: string) => void;
  selectedCategory: string;
  setSelectedCategory: (category: string) => void;
  librarySort: { sortBy: string; order: 1 | -1 };
  setLibrarySort: React.Dispatch<React.SetStateAction<{ sortBy: string; order: 1 | -1 }>>;
  currentPage: number | null;
  setCurrentPage: React.Dispatch<React.SetStateAction<number | null>>;
  pendingQuoteHighlight: string | null;
  setPendingQuoteHighlight: React.Dispatch<React.SetStateAction<string | null>>;
  selectedBook: Book | null;
  setSelectedBook: React.Dispatch<React.SetStateAction<Book | null>>;
  books: Book[];
  totalBooks: number;
  totalReady: number;
  sortedBooks: Book[];
  sortConfig: { key: string; direction: 'asc' | 'desc' };
  refreshLibrary: () => Promise<void>;
  isLoading: boolean;
  page: number;
  setPage: (page: number) => void;
  pageSize: number;
  setPageSize: (size: number) => void;
  modal: any;
  setModal: (modal: any) => void;
  bookActions: any;
  chat: any;
  loadMoreShelf: () => void;
  hasMoreShelf: boolean;
  isLoadingMoreShelf: boolean;
  loaderRef: React.RefObject<HTMLDivElement | null>;
  isReaderFullscreen: boolean;
  setIsReaderFullscreen: (v: boolean) => void;
  readerInitialMobileTab: 'reader' | 'chat';
  setReaderInitialMobileTab: (tab: 'reader' | 'chat') => void;
  fontSize: number;
  setFontSize: React.Dispatch<React.SetStateAction<number>>;
  activeTab: string;
  setActiveTab: (tab: string, updateHistory?: boolean) => void;
  globalSearchQuery: string;
  setGlobalSearchQuery: (query: string) => void;
  isGlobalSearchOpen: boolean;
  setIsGlobalSearchOpen: (open: boolean) => void;
  selectedCharacterId: string;
  setSelectedCharacterId: (id: string) => void;
}

const AppContext = createContext<AppContextType | undefined>(undefined);

export const ADMIN_TABS = ['books', 'users', 'questions', 'rules', 'stats', 'contacts', 'config'] as const;
export const LIBRARY_TABS = ['discover', 'all-books', 'reading', 'bookmarks'] as const;

export const AppProvider: React.FC<{ children: ReactNode }> = ({ children }) => {
  const parsePath = (path: string): {
    view: AppView,
    tab: string,
    bookId?: string,
    pageNumber?: number,
    quote?: string,
  } => {
    const parts = stripLocalePrefix(path).toLowerCase().split('/').filter(Boolean);
    const viewPortion = parts[0] || 'home';

    let view: AppView = 'home';
    let tab = 'books';
    let bookId: string | undefined;
    let pageNumber: number | undefined;
    let quote: string | undefined;

    if (viewPortion === 'library') {
      view = 'library';
      const rawTab = parts[1] === 'reading-bookmarks' ? 'bookmarks' : parts[1];
      tab = LIBRARY_TABS.includes(rawTab as any) ? rawTab : 'discover';
    }
    else if (viewPortion === 'admin') {
      view = 'admin';
      tab = ADMIN_TABS.includes(parts[1] as any) ? parts[1] : 'books';
    }
    else if (viewPortion === 'chat') view = 'global-chat';
    else if (viewPortion === 'join-us') view = 'join-us';
    else if (viewPortion === 'spell-check') view = 'spell-check';
    else if (viewPortion === 'reader') view = 'reader';
    else if (viewPortion === 'graph') view = 'graph';
    else if (viewPortion === 'dictionary') view = 'dictionary';
    else if (viewPortion === 'quran') view = 'quran';
    else if (viewPortion === 'books' && parts[1]) {
      // Deep link from social share: /books/<id> or /books/<id>/<pageNumber>?quote=<text>
      view = 'library';
      bookId = parts[1];
      if (parts[2] && /^\d+$/.test(parts[2])) {
        pageNumber = parseInt(parts[2], 10);
      }
      const quoteParam = new URLSearchParams(window.location.search).get('quote');
      if (quoteParam) quote = quoteParam;
    }

    return { view, tab, bookId, pageNumber, quote };
  };

  const initialRoute = parsePath(window.location.pathname);
  const [view, setViewInternal] = useState<AppView>(initialRoute.view);
  const [activeTab, setActiveTabInternal] = useState<string>(initialRoute.tab);
  const initialBookId = initialRoute.bookId;
  const initialPageNumber = initialRoute.pageNumber;
  const initialQuote = initialRoute.quote;
  const [previousView, setPreviousView] = useState<DashboardView>('home');
  const [inspectorInitialPage, setInspectorInitialPage] = useState<number | null>(null);
  const [inspectorOriginView, setInspectorOriginView] = useState<'reader' | 'admin'>('reader');

  const getPathFromView = (v: string, t?: string) => {
    let base: string;
    if (v === 'home') base = '/';
    else if (v === 'global-chat') base = '/chat';
    else if (v === 'admin') {
      base = t && t !== 'books' && ADMIN_TABS.includes(t as any) ? `/admin/${t}` : '/admin';
    } else if (v === 'library') {
      base = t && t !== 'discover' && LIBRARY_TABS.includes(t as any) ? `/library/${t}` : '/library';
    } else {
      base = `/${v}`;
    }
    const activeLang = getLocaleFromPath(window.location.pathname) ?? 'ug';
    return withLocalePrefix(base, activeLang);
  };

  const setView = (newView: AppView, updateHistory = true) => {
    if (newView !== view) {
      const enteringLibraryFresh = newView === 'library' && view !== 'library';
      const enteringAdminFresh = newView === 'admin' && view !== 'admin';

      let effectiveTab = activeTab;
      if (enteringLibraryFresh || (newView === 'library' && !LIBRARY_TABS.includes(activeTab as any))) {
        effectiveTab = 'discover';
      } else if (enteringAdminFresh || (newView === 'admin' && !ADMIN_TABS.includes(activeTab as any))) {
        effectiveTab = 'books';
      }

      if (updateHistory && newView !== 'reader' && newView !== 'chunk-inspector') {
        const path = getPathFromView(newView, (newView === 'admin' || newView === 'library') ? effectiveTab : undefined);
        if (window.location.pathname !== path) {
          window.history.pushState({ view: newView, tab: effectiveTab }, '', path);
        }
      }

      // Logic: Only clear search if navigating directly BETWEEN main dashboard views.
      // If we are opening/closing a sub-view (reader, chunk-inspector, chat), do NOT clear search state.
      const mainViews = ['home', 'library', 'admin', 'join-us', 'spell-check', 'graph'];
      if (mainViews.includes(view) && mainViews.includes(newView) && newView !== 'library' && newView !== 'admin') {
        setSearchQuery('');
        setHomeSearchQuery('');
        setSelectedCategory('');
        setHomeActiveTab(DEFAULT_SEARCH_TAB);
        setHomeSearchText('');
      }

      if (effectiveTab !== activeTab) {
        setActiveTabInternal(effectiveTab);
      }

      if (view !== 'reader' && view !== 'chunk-inspector' && view !== 'global-chat') {
        setPreviousView(view as DashboardView);
      }
      setViewInternal(newView);
    }
  };

  const openChunkInspector = (book: Book, options?: { page?: number | null; from?: 'reader' | 'admin' }) => {
    setSelectedBook(book);
    setInspectorInitialPage(options?.page ?? null);
    setInspectorOriginView(options?.from ?? (view === 'reader' ? 'reader' : 'admin'));
    setView('chunk-inspector');
  };

  const setActiveTab = (newTab: string, updateHistory = true) => {
    if (newTab !== activeTab) {
      if (updateHistory && (view === 'admin' || view === 'library')) {
        const path = getPathFromView(view, newTab);
        if (window.location.pathname !== path) {
          window.history.pushState({ view, tab: newTab }, '', path);
        }
      }
      setActiveTabInternal(newTab);
    }
  };

  React.useEffect(() => {
    const handlePopState = (event: PopStateEvent) => {
      const { view: nextView, tab: nextTab } = parsePath(window.location.pathname);
      setView(nextView, false);
      setActiveTab(nextTab, false);
    };

    window.addEventListener('popstate', handlePopState);
    return () => window.removeEventListener('popstate', handlePopState);
  }, [view, activeTab]);

  const [searchQuery, setSearchQuery] = useState('');
  const [globalSearchQuery, setGlobalSearchQuery] = useState('');
  const [isGlobalSearchOpen, setIsGlobalSearchOpen] = useState(false);
  const [homeSearchQuery, setHomeSearchQuery] = useState('');
  const [homeActiveTab, setHomeActiveTab] = useState<SearchTabKey>(DEFAULT_SEARCH_TAB);
  const [homeSearchText, setHomeSearchText] = useState('');
  const [selectedBook, setSelectedBook] = useState<Book | null>(null);
  const [selectedCategory, setSelectedCategory] = useState('');
  const [librarySort, setLibrarySort] = useState<{ sortBy: string; order: 1 | -1 }>({
    sortBy: 'uploadDate',
    order: -1,
  });
  const [currentPage, setCurrentPage] = useState<number | null>(null);
  const [pendingQuoteHighlight, setPendingQuoteHighlight] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [isReaderFullscreen, setIsReaderFullscreen] = useState(false);
  const [readerInitialMobileTab, setReaderInitialMobileTab] = useState<'reader' | 'chat'>('reader');
  const [fontSize, setFontSize] = useState(18);
  const loaderRef = useRef<HTMLDivElement>(null);

  // Open the reader directly when landing on a /books/<id>[/<page>][?quote=] deep
  // link (e.g. from a social share)
  useEffect(() => {
    if (!initialBookId) return;
    PersistenceService.getBookById(initialBookId).then(book => {
      if (book) {
        setSelectedBook(book);
        setViewInternal('reader');
        if (initialPageNumber) setCurrentPage(initialPageNumber);
        if (initialQuote) setPendingQuoteHighlight(initialQuote);
        const activeLang = getLocaleFromPath(window.location.pathname) ?? 'ug';
        window.history.replaceState({}, '', withLocalePrefix('/', activeLang));
      }
    });
  }, []);

  // Silently persist reading progress a couple seconds after the centered
  // page settles, and flush on unmount or tab hide so progress is never lost.
  const latestProgressRef = useRef<{ bookId: string; pageNumber: number } | null>(null);

  useEffect(() => {
    if (!selectedBook || currentPage === null) {
      latestProgressRef.current = null;
      return;
    }
    latestProgressRef.current = { bookId: selectedBook.id, pageNumber: currentPage };

    const timeoutId = window.setTimeout(() => {
      if (latestProgressRef.current && typeof PersistenceService.saveReadingProgress === 'function') {
        PersistenceService.saveReadingProgress(
          latestProgressRef.current.bookId,
          latestProgressRef.current.pageNumber
        );
      }
    }, 2000);

    return () => {
      window.clearTimeout(timeoutId);
    };
  }, [selectedBook, currentPage]);

  useEffect(() => {
    const flush = () => {
      if (latestProgressRef.current && typeof PersistenceService.saveReadingProgress === 'function') {
        PersistenceService.saveReadingProgress(
          latestProgressRef.current.bookId,
          latestProgressRef.current.pageNumber
        );
      }
    };

    const handleVisibilityChange = () => {
      if (document.visibilityState === 'hidden') {
        flush();
      }
    };

    window.addEventListener('visibilitychange', handleVisibilityChange);
    window.addEventListener('pagehide', flush);

    return () => {
      flush();
      window.removeEventListener('visibilitychange', handleVisibilityChange);
      window.removeEventListener('pagehide', flush);
    };
  }, []);

  const [modal, setModal] = useState<{
    isOpen: boolean;
    title: string;
    message: string;
    type: 'alert' | 'confirm';
    confirmText?: string;
    onConfirm?: () => void;
    destructive?: boolean;
  }>({
    isOpen: false,
    title: '',
    message: '',
    type: 'alert',
  });

  const {
    books,
    setBooks,
    totalBooks,
    totalReady,
    sortedBooks,
    sortConfig,
    refreshLibrary,
    loadMoreShelf,
    isLoading,
    isLoadingMoreShelf,
    hasMoreShelf,
  } = useBooks(
    view,
    view === 'home' ? homeSearchQuery : searchQuery,
    pageSize,
    page,
    selectedCategory,
    view === 'library' ? librarySort.sortBy : 'uploadDate',
    view === 'library' ? librarySort.order : -1,
    view !== 'library' || activeTab === 'all-books'
  );

  const chat = useChat(view, selectedBook, currentPage);

  const bookActions = useBookActions(
    refreshLibrary,
    setBooks,
    setSelectedBook,
    view,
    setView,
    setModal,
    chat.setChatMessages,
    setCurrentPage,
    setPendingQuoteHighlight
  );

  const value = {
    view,
    setView,
    previousView,
    setPreviousView,
    inspectorInitialPage,
    inspectorOriginView,
    openChunkInspector,
    searchQuery,
    setSearchQuery,
    homeSearchQuery,
    setHomeSearchQuery,
    homeActiveTab,
    setHomeActiveTab,
    homeSearchText,
    setHomeSearchText,
    selectedCategory,
    setSelectedCategory,
    librarySort,
    setLibrarySort,
    currentPage,
    setCurrentPage,
    pendingQuoteHighlight,
    setPendingQuoteHighlight,
    selectedBook,
    setSelectedBook,
    books,
    totalBooks,
    totalReady,
    sortedBooks,
    sortConfig,
    refreshLibrary,
    isLoading,
    page,
    setPage,
    pageSize,
    setPageSize,
    modal,
    setModal,
    bookActions,
    chat,
    loadMoreShelf,
    hasMoreShelf,
    isLoadingMoreShelf,
    loaderRef,
    isReaderFullscreen,
    setIsReaderFullscreen,
    readerInitialMobileTab,
    setReaderInitialMobileTab,
    fontSize,
    setFontSize,
    activeTab,
    setActiveTab,
    globalSearchQuery,
    setGlobalSearchQuery,
    isGlobalSearchOpen,
    setIsGlobalSearchOpen,
    selectedCharacterId: chat.selectedCharacterId,
    setSelectedCharacterId: chat.setSelectedCharacterId,
  };

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
};

export const useAppContext = () => {
  const context = useContext(AppContext);
  if (context === undefined) {
    throw new Error('useAppContext must be used within an AppProvider');
  }
  return context;
};
