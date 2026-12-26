import { LibraryView } from '@/src/components/library/LibraryView';
import * as AppContextModule from '@/src/context/AppContext';
import { useAuth } from '@/src/hooks/useAuth';
import { PersistenceService } from '@/src/services/persistenceService';
import { renderWithProviders as render } from '@/src/tests/test-utils';
import { Book, LibraryShowcaseResponse } from '@shared/types';
import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, test, vi } from 'vitest';

vi.mock('@/src/hooks/useAuth', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/src/hooks/useAuth')>();
  return {
    ...actual,
    useAuth: vi.fn(() => ({ isAuthenticated: true })),
    useIsEditor: vi.fn(() => true),
    useIsAdmin: vi.fn(() => false),
  };
});

vi.mock('@/src/components/common/ProverbDisplay', () => ({
  ProverbDisplay: () => <div>proverb</div>,
}));

const mockBooks: Book[] = [
  {
    id: '1',
    title: 'Book 1',
    author: 'Author 1',
    totalPages: 120,
    pages: [],
    status: 'ready',
    categories: ['تارىخ'],
    uploadDate: new Date(),
    lastUpdated: new Date(),
    contentHash: 'h1',
    readCount: 42,
    hasSummary: true,
    hasGraph: true,
  } as Book,
  {
    id: '2',
    title: 'Book 2',
    author: 'Author 2',
    totalPages: 340,
    pages: [],
    status: 'ready',
    categories: ['رومان'],
    uploadDate: new Date(),
    lastUpdated: new Date(),
    contentHash: 'h2',
    readCount: 15,
    hasSummary: false,
    hasGraph: false,
  } as Book,
];

const mockShowcase: LibraryShowcaseResponse = {
  totalBooks: 633,
  totalReady: 631,
  categories: [
    { name: 'تارىخ', count: 26 },
    { name: 'رومان', count: 154 },
  ],
  featured: [
    {
      book: mockBooks[0],
      synopsis: 'Featured book overview synopsis text.',
      sampleQuestion: 'بۇ كىتابنىڭ يادرولۇق مەزمۇنى نېمە؟',
      sampleEvalId: 10,
    },
  ],
  mostViewed: mockBooks,
  recentlyAdded: mockBooks,
  trendingInAi: [
    {
      book: mockBooks[0],
      question: 'بۇ كىتابنىڭ يادرولۇق مەزمۇنى نېمە؟',
      questionCount: 5,
      evalId: 10,
    },
  ],
  collections: [
    {
      id: 'series-1',
      kind: 'series',
      title: 'ئانا يۇرت',
      subtitle: 'زوردۇن سابىر',
      filterQuery: 'ئانا يۇرت',
      totalCount: 3,
      previewBooks: mockBooks,
    },
  ],
  categoryRows: [
    {
      category: 'تارىخ',
      totalCount: 26,
      books: [mockBooks[0]],
    },
  ],
  quickReads: [mockBooks[0]],
};

vi.mock('@/src/context/AppContext', async () => {
  const actual = await vi.importActual('@/src/context/AppContext');
  return {
    ...(actual as any),
    useAppContext: vi.fn(),
  };
});

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(useAuth).mockReturnValue({ isAuthenticated: true } as any);
  vi.spyOn(PersistenceService, 'getLibraryShowcase').mockResolvedValue(mockShowcase);
  vi.spyOn(PersistenceService, 'listBookmarks').mockResolvedValue([]);
  vi.spyOn(PersistenceService, 'listReadingProgress').mockResolvedValue([]);
  vi.spyOn(PersistenceService, 'getTopCategories').mockResolvedValue(['تارىخ', 'رومان']);
  vi.spyOn(PersistenceService, 'getBookSummary').mockResolvedValue({
    summary: '1. بايان: قىسقىچە مەزمۇنى',
    summaryEn: null,
    generatedAt: new Date().toISOString(),
  });
  vi.spyOn(PersistenceService, 'getBookGraph').mockResolvedValue({ nodes: [], links: [] });
});

test('LibraryView renders books and header in preserved All Books full list view', () => {
  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: mockBooks,
    totalBooks: 2,
    totalReady: 2,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader: vi.fn() },
    activeTab: 'all-books',
    setActiveTab: vi.fn(),
  } as any);

  render(<LibraryView />);

  expect(screen.getByText(/home\.totalBooks/i)).toBeInTheDocument();
  expect(screen.getAllByText('Book 1').length).toBeGreaterThan(0);
});

test('LibraryView shows empty state in All Books tab when library is empty', () => {
  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: [],
    totalBooks: 0,
    totalReady: 0,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader: vi.fn() },
    activeTab: 'all-books',
    setActiveTab: vi.fn(),
  } as any);

  render(<LibraryView />);

  expect(screen.getByText('library.empty.title')).toBeInTheDocument();
});

test('renders the 4 library tabs for authenticated users and defaults to Discover', async () => {
  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: mockBooks,
    totalBooks: 633,
    totalReady: 631,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader: vi.fn() },
    activeTab: 'discover',
    setActiveTab: vi.fn(),
  } as any);

  render(<LibraryView />);

  const discoverSpan = screen.getByText('library.tabs.discover');
  const allBooksSpan = screen.getByText('library.tabs.allBooks');
  const readingSpan = screen.getByText('library.tabs.reading');
  const bookmarksSpan = screen.getByText('library.tabs.bookmarks');

  expect(discoverSpan).toBeInTheDocument();
  expect(discoverSpan).toHaveClass('inline');
  expect(allBooksSpan).toBeInTheDocument();
  expect(readingSpan).toBeInTheDocument();
  expect(bookmarksSpan).toBeInTheDocument();

  await waitFor(() => {
    expect(screen.getByText('Featured book overview synopsis text.')).toBeInTheDocument();
  });
  expect(screen.getByText('library.showcase.mostViewedTitle')).toBeInTheDocument();
  expect(screen.getByText('library.showcase.recentlyAddedTitle')).toBeInTheDocument();
  expect(screen.getByText('library.showcase.aiTrendingTitle')).toBeInTheDocument();
  expect(screen.getByText('library.showcase.collectionsTitle')).toBeInTheDocument();
  expect(screen.getByText('library.showcase.quickReadsTitle')).toBeInTheDocument();
});

test('clicking a collection card filters and switches to the All Books tab', async () => {
  const setActiveTab = vi.fn();
  const setSearchQuery = vi.fn();
  const setSelectedCategory = vi.fn();

  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: mockBooks,
    totalBooks: 633,
    totalReady: 631,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader: vi.fn() },
    activeTab: 'discover',
    setActiveTab,
    setSearchQuery,
    setSelectedCategory,
  } as any);

  render(<LibraryView />);

  const collectionCard = await screen.findByText('ئانا يۇرت');
  fireEvent.click(collectionCard);

  expect(setSearchQuery).toHaveBeenCalledWith('ئانا يۇرت');
  expect(setActiveTab).toHaveBeenCalledWith('all-books');
});

test('clicking the Reading History and Bookmarks tabs calls setActiveTab', () => {
  const setActiveTab = vi.fn();
  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: mockBooks,
    totalBooks: 2,
    totalReady: 2,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader: vi.fn() },
    activeTab: 'all-books',
    setActiveTab,
  } as any);

  render(<LibraryView />);
  fireEvent.click(screen.getByText('library.tabs.reading'));
  expect(setActiveTab).toHaveBeenCalledWith('reading');

  fireEvent.click(screen.getByText('library.tabs.bookmarks'));
  expect(setActiveTab).toHaveBeenCalledWith('bookmarks');
});

test('hides reading and bookmarks tabs for guest users and renders Discover + All Books', () => {
  vi.mocked(useAuth).mockReturnValue({ isAuthenticated: false } as any);
  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: mockBooks,
    totalBooks: 2,
    totalReady: 2,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader: vi.fn() },
    activeTab: 'discover',
    setActiveTab: vi.fn(),
  } as any);

  render(<LibraryView />);

  expect(screen.getByText('library.tabs.discover')).toBeInTheDocument();
  expect(screen.getByText('library.tabs.allBooks')).toBeInTheDocument();
  expect(screen.queryByText('library.tabs.reading')).not.toBeInTheDocument();
  expect(screen.queryByText('library.tabs.bookmarks')).not.toBeInTheDocument();
});

test('opens searchable CategoryBrowserModal from header trigger and selects a category', async () => {
  const setActiveTab = vi.fn();
  const setSelectedCategory = vi.fn();

  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: mockBooks,
    totalBooks: 633,
    totalReady: 631,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader: vi.fn() },
    activeTab: 'discover',
    setActiveTab,
    setSelectedCategory,
  } as any);

  render(<LibraryView />);

  const categoryTrigger = await screen.findByText('library.showcase.filterByCategory');
  fireEvent.click(categoryTrigger);

  expect(screen.getByText('library.showcase.browseCategories')).toBeInTheDocument();
  // Display label is localized to English ('Novel'), while filter value stays canonical Uyghur ('رومان')
  fireEvent.click(screen.getByTitle('Novel'));

  expect(setSelectedCategory).toHaveBeenCalledWith('رومان');
  expect(setActiveTab).toHaveBeenCalledWith('all-books');
});

test('opens custom glassmorphic sort dropdown in All Books tab and updates librarySort', () => {
  const setLibrarySort = vi.fn();

  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: mockBooks,
    totalBooks: 2,
    totalReady: 2,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader: vi.fn() },
    activeTab: 'all-books',
    setActiveTab: vi.fn(),
    librarySort: { sortBy: 'uploadDate', order: -1 },
    setLibrarySort,
  } as any);

  render(<LibraryView />);

  const trigger = screen.getByRole('button', { name: 'library.showcase.sortNewest' });
  fireEvent.click(trigger);

  const mostViewedOption = screen.getByRole('option', { name: 'library.showcase.sortMostViewed' });
  fireEvent.click(mostViewedOption);

  expect(setLibrarySort).toHaveBeenCalledWith({ sortBy: 'readCount', order: -1 });
});

test('preview modal shows only AI summary without Ask or Graph tabs', async () => {
  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: mockBooks,
    totalBooks: 633,
    totalReady: 631,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader: vi.fn() },
    activeTab: 'discover',
    setActiveTab: vi.fn(),
  } as any);

  render(<LibraryView />);
  const summaryBtn = await screen.findByRole('button', { name: 'library.showcase.moreInfo' });
  fireEvent.click(summaryBtn);

  await waitFor(() => {
    expect(screen.getByText('قىسقىچە مەزمۇنى')).toBeInTheDocument();
  });
  expect(screen.queryByText('library.showcase.modalAskTab')).not.toBeInTheDocument();
  expect(screen.queryByText('library.showcase.modalGraphTab')).not.toBeInTheDocument();
});

test('clicking Ask Zerekchaq button sets mobile reader tab to chat and opens reader', async () => {
  const openReader = vi.fn();
  const setChatInput = vi.fn();
  const setReaderInitialMobileTab = vi.fn();

  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: mockBooks,
    totalBooks: 633,
    totalReady: 631,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader },
    chat: { setChatInput },
    setReaderInitialMobileTab,
    activeTab: 'discover',
    setActiveTab: vi.fn(),
  } as any);

  render(<LibraryView />);
  const askButtons = await screen.findAllByRole('button', { name: 'library.showcase.askAi' });
  fireEvent.click(askButtons[0]);

  expect(setReaderInitialMobileTab).toHaveBeenCalledWith('chat');
  expect(openReader).toHaveBeenCalledWith(mockBooks[0]);
});

test('clicking a discovery question link loads the stored answer into reader chat', async () => {
  const openReader = vi.fn();
  const setChatInput = vi.fn();
  const setReaderInitialMobileTab = vi.fn();

  vi.spyOn(PersistenceService, 'getBookStoredAnswer').mockResolvedValue({
    evalId: 10,
    question: 'بۇ كىتابنىڭ يادرولۇق مەزمۇنى نېمە؟',
    answer: 'بۇ ئەسەر 20-ئەسىرنىڭ باشلىرىدىكى ۋەقەلەرنى بايان قىلىدۇ.',
    cost: { inputTokens: 100, outputTokens: 50, costUsd: 0.001 },
  });

  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: mockBooks,
    totalBooks: 633,
    totalReady: 631,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader },
    chat: { setChatInput, selectedCharacterId: 'default' },
    setReaderInitialMobileTab,
    activeTab: 'discover',
    setActiveTab: vi.fn(),
  } as any);

  render(<LibraryView />);
  const questionButtons = await screen.findAllByText('بۇ كىتابنىڭ يادرولۇق مەزمۇنى نېمە؟');
  fireEvent.click(questionButtons[0]);

  await waitFor(() => {
    expect(PersistenceService.getBookStoredAnswer).toHaveBeenCalledWith('1', 10);
    expect(openReader).toHaveBeenCalledWith(mockBooks[0], undefined, undefined, [
      { role: 'user', text: 'بۇ كىتابنىڭ يادرولۇق مەزمۇنى نېمە؟' },
      {
        role: 'model',
        text: 'بۇ ئەسەر 20-ئەسىرنىڭ باشلىرىدىكى ۋەقەلەرنى بايان قىلىدۇ.',
        evalId: 10,
        characterId: 'default',
        cost: { inputTokens: 100, outputTokens: 50, costUsd: 0.001 },
      },
    ]);
  });
  expect(setReaderInitialMobileTab).toHaveBeenCalledWith('chat');
  expect(setChatInput).toHaveBeenCalledWith('');
});

test('clicking Ask Zerekchaq button on Trending in AI card opens clean reader chat without injecting the sample question', async () => {
  const openReader = vi.fn();
  const setChatInput = vi.fn();
  const setReaderInitialMobileTab = vi.fn();

  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: mockBooks,
    totalBooks: 633,
    totalReady: 631,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader },
    chat: { setChatInput, selectedCharacterId: 'default' },
    setReaderInitialMobileTab,
    activeTab: 'discover',
    setActiveTab: vi.fn(),
  } as any);

  render(<LibraryView />);
  const askThisBookBtn = await screen.findByRole('button', {
    name: 'library.showcase.askThisQuestion',
  });
  fireEvent.click(askThisBookBtn);

  expect(PersistenceService.getBookStoredAnswer).not.toHaveBeenCalled();
  expect(setReaderInitialMobileTab).toHaveBeenCalledWith('chat');
  expect(setChatInput).toHaveBeenCalledWith('');
  expect(openReader).toHaveBeenCalledWith(mockBooks[0]);
});

test('focuses the library search box by default when page refreshes on All Books tab', () => {
  const setSearchQuery = vi.fn();

  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: mockBooks,
    totalBooks: 2,
    totalReady: 2,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader: vi.fn() },
    activeTab: 'all-books',
    setActiveTab: vi.fn(),
    searchQuery: '',
    setSearchQuery,
  } as any);

  render(<LibraryView />);

  const searchInput = screen.getByPlaceholderText('library.showcase.searchInLibrary');
  expect(searchInput).toHaveFocus();
});

test('preserves protected library tab during auth loading on refresh and focuses its search box once authenticated', async () => {
  const setActiveTab = vi.fn();

  vi.mocked(useAuth).mockReturnValue({ isAuthenticated: false, isLoading: true } as any);
  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: mockBooks,
    totalBooks: 2,
    totalReady: 2,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader: vi.fn() },
    activeTab: 'reading',
    setActiveTab,
  } as any);

  const { rerender } = render(<LibraryView />);
  expect(setActiveTab).not.toHaveBeenCalled();

  vi.mocked(useAuth).mockReturnValue({ isAuthenticated: true, isLoading: false } as any);
  rerender(<LibraryView />);

  const readingSearchInput = await screen.findByPlaceholderText(
    'library.readingHistory.searchPlaceholder'
  );
  expect(readingSearchInput).toHaveFocus();
});

test('clamps long Trending in AI question text to 2 rows inside an unpadded inner span', async () => {
  const longQuestion =
    '«كەلىلە ۋە دىمنە» ئەسىرىدىكى ھۆقۇشلار بىلەن قاغىلار ھېكايىسىنى كارتون ئىشلىگۈدەك پېرسوناژلارنى ئېنىق تەسۋىرلەپ بېرىڭ';

  vi.spyOn(PersistenceService, 'getLibraryShowcase').mockResolvedValue({
    ...mockShowcase,
    trendingInAi: [
      {
        book: mockBooks[0],
        question: longQuestion,
        questionCount: 7,
        evalId: 42,
      },
    ],
  });

  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: mockBooks,
    totalBooks: 633,
    totalReady: 631,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader: vi.fn() },
    chat: { setChatInput: vi.fn(), selectedCharacterId: 'default' },
    setReaderInitialMobileTab: vi.fn(),
    activeTab: 'discover',
    setActiveTab: vi.fn(),
  } as any);

  render(<LibraryView />);

  const clampedSpan = await screen.findByText(longQuestion);
  expect(clampedSpan.tagName).toBe('SPAN');
  expect(clampedSpan).toHaveClass('line-clamp-2');
  expect(clampedSpan).not.toHaveClass('p-2.5');
  expect(clampedSpan.closest('button')).not.toHaveClass('line-clamp-2');
});

test('Continue Reading preview modal renders full book page count and metadata even for books absent from showcase shelves', async () => {
  vi.spyOn(PersistenceService, 'listReadingProgress').mockResolvedValue([
    {
      bookId: 'ed2ee9aa117a',
      bookTitle: 'ئېغىر تىنىقلار',
      bookAuthor: 'يۈسۈپ ئىلياس',
      bookVolume: 2,
      bookTotalPages: 753,
      bookCategories: ['تارىخىي رومان'],
      bookReadCount: 3,
      bookCoverUrl: '/api/covers/ed2ee9aa117a.jpg',
      pageNumber: 12,
      updatedAt: new Date().toISOString(),
    },
  ]);
  const getBookByIdSpy = vi.spyOn(PersistenceService, 'getBookById');

  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: mockBooks,
    totalBooks: 633,
    totalReady: 631,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader: vi.fn() },
    activeTab: 'discover',
    setActiveTab: vi.fn(),
  } as any);

  const { container } = render(<LibraryView />);

  const continueCardTitle = await screen.findByText('ئېغىر تىنىقلار (book.volume)');
  fireEvent.click(continueCardTitle);

  const dialog = container.querySelector('dialog.book-preview-dialog')!;
  await waitFor(() => {
    expect(dialog.textContent).toContain('يۈسۈپ ئىلياس');
    expect(dialog.textContent).toContain('Historical Novel');
    expect(dialog.textContent).toContain('book.pagesCount');
  });
  expect(getBookByIdSpy).not.toHaveBeenCalled();
});

test('BookPreviewModal hydrates via getBookById and hides 0 pages when opened from a legacy partial progress entry', async () => {
  vi.spyOn(PersistenceService, 'listReadingProgress').mockResolvedValue([
    {
      bookId: 'ed2ee9aa117a',
      bookTitle: 'ئېغىر تىنىقلار',
      bookCoverUrl: '/api/covers/ed2ee9aa117a.jpg',
      pageNumber: 12,
      updatedAt: new Date().toISOString(),
    },
  ]);
  let resolveBook!: (book: Book | null) => void;
  const getBookByIdSpy = vi.spyOn(PersistenceService, 'getBookById').mockImplementation(
    () =>
      new Promise<Book | null>((res) => {
        resolveBook = res;
      })
  );

  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: mockBooks,
    totalBooks: 633,
    totalReady: 631,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader: vi.fn() },
    activeTab: 'discover',
    setActiveTab: vi.fn(),
  } as any);

  const { container } = render(<LibraryView />);

  const continueCards = await screen.findAllByText('ئېغىر تىنىقلار');
  fireEvent.click(continueCards[0]);

  const dialog = container.querySelector('dialog.book-preview-dialog')!;
  expect(getBookByIdSpy).toHaveBeenCalledWith('ed2ee9aa117a');
  // While totalPages is 0 / unknown, pagesCount ('0 بەت') must NOT be rendered
  expect(dialog.textContent).not.toContain('book.pagesCount');

  resolveBook({
    id: 'ed2ee9aa117a',
    title: 'ئېغىر تىنىقلار',
    author: 'يۈسۈپ ئىلياس',
    volume: 2,
    totalPages: 753,
    coverUrl: '/api/covers/ed2ee9aa117a.jpg',
    categories: ['تارىخىي رومان'],
    readCount: 3,
    pages: [],
    status: 'ready',
    uploadDate: new Date(),
    lastUpdated: new Date(),
    contentHash: 'h-eghir',
  } as Book);

  await waitFor(() => {
    expect(dialog.textContent).toContain('يۈسۈپ ئىلياس');
    expect(dialog.textContent).toContain('Historical Novel');
    expect(dialog.textContent).toContain('book.pagesCount');
  });
});

test('hero spotlight places category tags inline with author and appends summary link at end of 3rd synopsis line', async () => {
  const setSelectedCategory = vi.fn();
  const setActiveTab = vi.fn();

  vi.spyOn(PersistenceService, 'getLibraryShowcase').mockResolvedValue({
    ...mockShowcase,
    featured: [
      {
        book: mockBooks[0],
        synopsis: Array.from({ length: 40 }, (_, i) => `سۆز${i + 1}`).join(' '),
        sampleQuestion: 'بۇ كىتابنىڭ يادرولۇق مەزمۇنى نېمە؟',
        sampleEvalId: 10,
      },
    ],
  });

  const origClientWidth = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'clientWidth');
  const origGetBCR = HTMLElement.prototype.getBoundingClientRect;

  Object.defineProperty(HTMLElement.prototype, 'clientWidth', {
    configurable: true,
    get() {
      return this.tagName === 'P' ? 500 : 200;
    },
  });
  HTMLElement.prototype.getBoundingClientRect = function () {
    if (this.tagName === 'P') {
      const len = (this.textContent || '').length;
      // Simulate ~45 chars per line at 24px line height
      const lines = Math.max(1, Math.ceil(len / 45));
      return {
        width: 500,
        height: lines * 24,
        top: 0,
        left: 0,
        right: 500,
        bottom: lines * 24,
        x: 0,
        y: 0,
        toJSON: () => ({}),
      } as DOMRect;
    }
    return origGetBCR.call(this);
  };

  try {
    vi.mocked(AppContextModule.useAppContext).mockReturnValue({
      sortedBooks: mockBooks,
      totalBooks: 633,
      totalReady: 631,
      isLoading: false,
      isLoadingMoreShelf: false,
      hasMoreShelf: false,
      loaderRef: { current: null },
      bookActions: { openReader: vi.fn() },
      activeTab: 'discover',
      setActiveTab,
      setSelectedCategory,
    } as any);

    render(<LibraryView />);

    const summaryBtn = await screen.findByRole('button', { name: 'library.showcase.moreInfo' });
    // Summary link must be inline inside the synopsis paragraph, not a separate CTA button
    const synopsisPara = summaryBtn.closest('p');
    expect(synopsisPara).not.toBeNull();
    expect(synopsisPara!.textContent).toContain('سۆز1');
    expect(synopsisPara!.textContent).toContain('… ');
    expect(synopsisPara!.textContent).not.toContain('سۆز40');

    // Only one summary trigger exists (standalone CTA button removed)
    expect(screen.getAllByRole('button', { name: 'library.showcase.moreInfo' })).toHaveLength(1);

    // Author and category tag share the same inline flex metadata row
    const heroSection = summaryBtn.closest('section')!;
    const heroBookmarkBtn = Array.from(heroSection.querySelectorAll('button')).find((btn) =>
      btn.textContent?.includes('library.showcase.addBookmark')
    );
    expect(heroBookmarkBtn).toBeDefined();

    const authorSpan = Array.from(heroSection.querySelectorAll('span')).find(
      (el) => el.textContent === 'Author 1'
    );
    const categoryPill = Array.from(heroSection.querySelectorAll('button')).find(
      (btn) => btn.textContent === 'History'
    );
    expect(authorSpan).toBeDefined();
    expect(categoryPill).toBeDefined();
    expect(authorSpan!.parentElement).toBe(categoryPill!.parentElement);

    fireEvent.click(categoryPill!);
    expect(setSelectedCategory).toHaveBeenCalledWith('تارىخ');
    expect(setActiveTab).toHaveBeenCalledWith('all-books');

    // Clicking the synopsis text itself also opens the summary modal
    fireEvent.click(synopsisPara!.querySelector('span')!);
    await waitFor(() => {
      expect(screen.getByText('قىسقىچە مەزمۇنى')).toBeInTheDocument();
    });
  } finally {
    if (origClientWidth) {
      Object.defineProperty(HTMLElement.prototype, 'clientWidth', origClientWidth);
    } else {
      delete (HTMLElement.prototype as any).clientWidth;
    }
    HTMLElement.prototype.getBoundingClientRect = origGetBCR;
  }
});

test('supports mobile touch swipe with 1:1 drag tracking, infinite wrap, and disabled mobile auto-play', async () => {
  const origMatchMedia = window.matchMedia;
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: query.includes('max-width: 767px') || query.includes('pointer: coarse'),
    media: query,
    onchange: null,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
    dispatchEvent: vi.fn(),
  })) as any;

  vi.spyOn(PersistenceService, 'getLibraryShowcase').mockResolvedValue({
    ...mockShowcase,
    featured: [
      {
        book: mockBooks[0],
        synopsis: 'First featured book synopsis.',
        sampleQuestion: 'Question 1?',
        sampleEvalId: 10,
      },
      {
        book: mockBooks[1],
        synopsis: 'Second featured book synopsis.',
        sampleQuestion: 'Question 2?',
        sampleEvalId: 11,
      },
    ],
    categoryRows: [
      {
        category: 'تارىخ',
        totalCount: 26,
        books: [
          { ...mockBooks[0], coverUrl: '/api/covers/1.jpg' },
          { ...mockBooks[1], coverUrl: '/api/covers/2.jpg' },
        ],
      },
    ],
  });

  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: mockBooks,
    totalBooks: 633,
    totalReady: 631,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader: vi.fn() },
    activeTab: 'discover',
    setActiveTab: vi.fn(),
  } as any);

  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const { container } = render(<LibraryView />);

    const dot1 = await screen.findByRole('button', { name: 'Book 1' });
    const dot2 = screen.getByRole('button', { name: 'Book 2' });
    expect(dot1).toHaveAttribute('aria-current', 'true');
    expect(dot2).toHaveAttribute('aria-current', 'false');

    // Pause/Play button is hidden on mobile and auto-play does not advance slides
    expect(
      screen.queryByRole('button', { name: 'library.showcase.pauseCarousel' })
    ).not.toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(15000);
    expect(dot1).toHaveAttribute('aria-current', 'true');

    const heroTrack = container.querySelector('.hero-spotlight-track') as HTMLElement;
    expect(heroTrack).not.toBeNull();
    // 2 real slides + 2 inert boundary clones = 4 track children
    expect(heroTrack.children).toHaveLength(4);

    // Light 45px left swipe in LTR tracks finger 1:1 and advances cleanly without resistance
    const heroSection = heroTrack.closest('section')!;
    fireEvent.touchStart(heroSection, {
      touches: [{ clientX: 200, clientY: 120 }],
    });
    fireEvent.touchMove(heroSection, {
      touches: [{ clientX: 155, clientY: 122 }],
    });
    expect(heroTrack.style.transform).toContain('-45px');
    fireEvent.touchEnd(heroSection, {
      changedTouches: [{ clientX: 155, clientY: 122 }],
    });

    expect(dot2).toHaveAttribute('aria-current', 'true');
    expect(dot1).toHaveAttribute('aria-current', 'false');

    // Swiping forward again from last slide wraps infinitely to slide 1
    fireEvent.touchStart(heroSection, {
      touches: [{ clientX: 200, clientY: 120 }],
    });
    fireEvent.touchMove(heroSection, {
      touches: [{ clientX: 150, clientY: 121 }],
    });
    fireEvent.touchEnd(heroSection, {
      changedTouches: [{ clientX: 150, clientY: 121 }],
    });

    expect(dot1).toHaveAttribute('aria-current', 'true');
    expect(dot2).toHaveAttribute('aria-current', 'false');

    // Category shelf row renders horizontally scrollable track with non-draggable cover images
    const categorySection = container.querySelector('section[aria-label="History"]')!;
    expect(categorySection).not.toBeNull();
    const categoryTrack = categorySection.querySelector('.library-shelf-track')!;
    expect(categoryTrack).not.toBeNull();
    const coverImgs = categoryTrack.querySelectorAll('img');
    expect(coverImgs.length).toBeGreaterThan(0);
    coverImgs.forEach((img) => {
      expect(img).toHaveAttribute('draggable', 'false');
    });
  } finally {
    vi.useRealTimers();
    window.matchMedia = origMatchMedia;
  }
});

test('auto-rotates Hero Spotlight slides on desktop in a forward infinite loop without rewinding', async () => {
  const fourBooks: Book[] = [1, 2, 3, 4].map(
    (n) =>
      ({
        ...mockBooks[0],
        id: `b${n}`,
        title: `Spotlight Book ${n}`,
      } as Book)
  );

  vi.spyOn(PersistenceService, 'getLibraryShowcase').mockResolvedValue({
    ...mockShowcase,
    featured: fourBooks.map((b, i) => ({
      book: b,
      synopsis: `Synopsis ${i + 1}`,
      sampleQuestion: `Q${i + 1}?`,
      sampleEvalId: 100 + i,
    })),
  });

  vi.mocked(AppContextModule.useAppContext).mockReturnValue({
    sortedBooks: mockBooks,
    totalBooks: 633,
    totalReady: 631,
    isLoading: false,
    isLoadingMoreShelf: false,
    hasMoreShelf: false,
    loaderRef: { current: null },
    bookActions: { openReader: vi.fn() },
    activeTab: 'discover',
    setActiveTab: vi.fn(),
  } as any);

  vi.useFakeTimers();
  try {
    const { container } = render(<LibraryView />);
    // Flush showcase promise resolution and mount effects at t = 0
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    const dots = fourBooks.map((b) => screen.getByRole('button', { name: b.title }));

    const heroTrack = container.querySelector('.hero-spotlight-track') as HTMLElement;
    expect(heroTrack).not.toBeNull();
    expect(heroTrack.style.transform).toContain('-100%');

    const getActiveIndex = () =>
      dots.findIndex((d) => d.getAttribute('aria-current') === 'true');

    expect(getActiveIndex()).toBe(0);

    const visitedOrder: number[] = [];
    const animatedTransforms: string[] = [];

    for (let tick = 0; tick < 8; tick++) {
      if (tick === 0) {
        await act(async () => {
          await vi.advanceTimersByTimeAsync(7000);
        });
      } else {
        // Flush the 400ms silent boundary-clone reset if on Clone(0), then advance remainder of 7s interval
        await act(async () => {
          await vi.advanceTimersByTimeAsync(500);
        });
        await act(async () => {
          await vi.advanceTimersByTimeAsync(6500);
        });
      }
      visitedOrder.push(getActiveIndex());
      animatedTransforms.push(heroTrack.style.transform);
    }

    // Two complete cycles: 1 -> 2 -> 3 -> 0 -> 1 -> 2 -> 3 -> 0
    expect(visitedOrder).toEqual([1, 2, 3, 0, 1, 2, 3, 0]);
    // At tick 3 (3 -> 0 wrap-around), track animates forward onto Clone(0) at -500% instead of rewinding to -100%!
    expect(animatedTransforms[3]).toContain('-500%');
    expect(animatedTransforms[7]).toContain('-500%');
  } finally {
    vi.useRealTimers();
  }
});

test('LibraryView renders Discover without waiting for reading progress and reuses cached data across tab switches', async () => {
  let resolveProgress!: (items: any[]) => void;
  vi.spyOn(PersistenceService, 'listReadingProgress').mockImplementation(
    () =>
      new Promise((res) => {
        resolveProgress = res;
      })
  );
  vi.spyOn(PersistenceService, 'listBookmarks').mockResolvedValue([
    {
      id: 'bm-1',
      bookId: '1',
      bookTitle: 'Book 1',
      pageNumber: 5,
      name: 'Saved Spot',
      quoteText: null,
      createdAt: new Date().toISOString(),
    },
  ]);

  const makeCtx = (tab: string) =>
    ({
      sortedBooks: mockBooks,
      totalBooks: 2,
      totalReady: 2,
      isLoading: false,
      isLoadingMoreShelf: false,
      hasMoreShelf: false,
      loaderRef: { current: null },
      bookActions: { openReader: vi.fn() },
      activeTab: tab,
      setActiveTab: vi.fn(),
    } as any);

  vi.mocked(AppContextModule.useAppContext).mockReturnValue(makeCtx('discover'));
  const { rerender } = render(<LibraryView />);

  // Discover content renders immediately even while reading progress is still pending
  await waitFor(() => {
    expect(screen.getByText('Featured book overview synopsis text.')).toBeInTheDocument();
  });

  resolveProgress([
    {
      bookId: '1',
      bookTitle: 'Book 1',
      bookCoverUrl: '/api/covers/1.jpg',
      pageNumber: 12,
      updatedAt: new Date().toISOString(),
    },
  ]);

  await waitFor(() => {
    expect(screen.getByText('library.showcase.continueReadingTitle')).toBeInTheDocument();
  });

  // Switch across Reading, Bookmarks, and back to Discover — no duplicate fetches
  vi.mocked(AppContextModule.useAppContext).mockReturnValue(makeCtx('reading'));
  rerender(<LibraryView />);
  expect(await screen.findByText('Book 1')).toBeInTheDocument();

  vi.mocked(AppContextModule.useAppContext).mockReturnValue(makeCtx('bookmarks'));
  rerender(<LibraryView />);
  expect(await screen.findByText('Saved Spot')).toBeInTheDocument();

  vi.mocked(AppContextModule.useAppContext).mockReturnValue(makeCtx('discover'));
  rerender(<LibraryView />);
  expect(await screen.findByText('Featured book overview synopsis text.')).toBeInTheDocument();

  expect(PersistenceService.getLibraryShowcase).toHaveBeenCalledTimes(1);
  expect(PersistenceService.listReadingProgress).toHaveBeenCalledTimes(1);
  expect(PersistenceService.listBookmarks).toHaveBeenCalledTimes(1);
});
