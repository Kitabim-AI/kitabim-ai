import { LibraryView } from '@/src/components/library/LibraryView';
import * as AppContextModule from '@/src/context/AppContext';
import { useAuth } from '@/src/hooks/useAuth';
import { PersistenceService } from '@/src/services/persistenceService';
import { renderWithProviders as render } from '@/src/tests/test-utils';
import { Book, LibraryShowcaseResponse } from '@shared/types';
import { fireEvent, screen, waitFor } from '@testing-library/react';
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
  fireEvent.click(screen.getByTitle('رومان'));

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
    expect(dialog.textContent).toContain('تارىخىي رومان');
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
    expect(dialog.textContent).toContain('تارىخىي رومان');
    expect(dialog.textContent).toContain('book.pagesCount');
  });
});
