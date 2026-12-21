import { ReaderView } from '@/src/components/reader/ReaderView';
import * as AppContextModule from '@/src/context/AppContext';
import * as AuthModule from '@/src/hooks/useAuth';
import { I18nContext } from '@/src/i18n/I18nContext';
import { PersistenceService } from '@/src/services/persistenceService';
import { Book } from '@shared/types';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import React from 'react';
import { beforeEach, expect, test, vi } from 'vitest';

vi.mock('@/src/context/AppContext', () => ({
  useAppContext: vi.fn(),
}));

vi.mock('@/src/context/NotificationContext', () => ({
  useNotification: () => ({ addNotification: vi.fn() }),
}));

vi.mock('@/src/hooks/useAuth', () => ({
  useAuth: vi.fn(),
  useIsEditor: vi.fn(),
  useIsAdmin: vi.fn(),
}));

vi.mock('@/src/services/persistenceService', () => ({
  PersistenceService: {
    getBookContent: vi.fn(),
    getBookPages: vi.fn(),
    downloadBook: vi.fn(),
    listBookmarks: vi.fn().mockResolvedValue([]),
    createBookmark: vi.fn(),
    renameBookmark: vi.fn(),
    deleteBookmark: vi.fn(),
  }
}));

vi.mock('@/src/components/chat/ChatInterface', () => ({
  ChatInterface: () => <div>chat-panel</div>,
}));

vi.mock('@/src/components/ui/GlassPanel', () => ({
  GlassPanel: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}));

vi.mock('@/src/components/reader/VirtualScrollReader', () => ({
  default: ({ onEdit, onSave, onCancel, onReprocess, coverUrl }: any) => (
    <div>
      <div>virtual-reader</div>
      <div data-testid="virtual-cover-url">{coverUrl || ''}</div>
      <button onClick={() => onEdit?.(1, 'Page 1 content')}>virtual-edit-1</button>
      <button onClick={() => onSave?.(1, 'Page 1 updated')}>virtual-save-1</button>
      <button onClick={() => onCancel?.()}>virtual-cancel-1</button>
      <button onClick={() => onReprocess?.(1)}>virtual-reprocess-1</button>
    </div>
  ),
}));

vi.mock('@/src/components/reader/PageItem', () => ({
  PageItem: ({
    page,
    isEditing,
    onEdit,
    onSave,
    onCancel,
    onReprocess,
    bookId,
    bookTitle,
    highlightQuote,
  }: any) => (
    <div>
      <div>{page.text}</div>
      {!isEditing && <button onClick={onEdit}>edit-{page.pageNumber}</button>}
      {isEditing && <button onClick={() => onSave()}>save-{page.pageNumber}</button>}
      {isEditing && <button onClick={onCancel}>cancel-{page.pageNumber}</button>}
      <button onClick={onReprocess}>reprocess-{page.pageNumber}</button>
      <div data-testid={`share-props-${page.pageNumber}`}>
        {bookId || ''}|{bookTitle || ''}|{highlightQuote || ''}
      </div>
    </div>
  ),
}));

const mockBook: Book = {
  id: '1',
  title: 'Reader Book',
  author: 'Author',
  totalPages: 2,
  pages: [
    { pageNumber: 1, text: 'Page 1 content', status: 'ocr_done' },
    { pageNumber: 2, text: 'Page 2 content', status: 'ocr_done' }
  ],
  status: 'ready',
  uploadDate: new Date(),
  lastUpdated: new Date(),
  contentHash: 'hash',
  tags: ['History']
};

const i18nValue = {
  language: 'en' as const,
  setLanguage: vi.fn(),
  t: (key: string, params?: Record<string, string | number>) => {
    if (params) {
      return Object.entries(params).reduce(
        (value, [paramKey, paramValue]) => value.replace(`{{${paramKey}}}`, String(paramValue)),
        key
      );
    }
    return key;
  },
};

const createContextValue = () => ({
  selectedBook: mockBook,
  view: 'reader',
  setView: vi.fn(),
  previousView: 'library',
  currentPage: 1,
  setCurrentPage: vi.fn(),
  pendingQuoteHighlight: null,
  setPendingQuoteHighlight: vi.fn(),
  chat: {
    chatMessages: [],
    chatInput: '',
    setChatInput: vi.fn(),
    handleSendMessage: vi.fn(),
    isChatting: false,
    streamingMessage: '',
    usageStatus: null,
    chatContainerRef: { current: document.createElement('div') },
  },
  bookActions: {
    saveCorrections: vi.fn(),
    handleUpdatePage: vi.fn().mockResolvedValue(undefined),
    handleReProcessPage: vi.fn(),
  },
  setModal: vi.fn(),
  setIsReaderFullscreen: vi.fn(),
  fontSize: 18,
  setFontSize: vi.fn(),
});

const renderReader = () =>
  render(
    <I18nContext.Provider value={i18nValue}>
      <ReaderView />
    </I18nContext.Provider>
  );

beforeEach(() => {
  vi.clearAllMocks();
  Object.defineProperty(window, 'IntersectionObserver', {
    writable: true,
    value: class {
      observe() {}
      disconnect() {}
      unobserve() {}
    }
  });
  window.scrollTo = vi.fn();
  vi.mocked(AuthModule.useAuth).mockReturnValue({
    isAuthenticated: true,
    user: { role: 'editor' },
  } as any);
  vi.mocked(AuthModule.useIsEditor).mockReturnValue(true);
  vi.mocked(AuthModule.useIsAdmin).mockReturnValue(false);
});

test('ReaderView renders book title, virtual scroll by default, and controls', () => {
  vi.mocked(AppContextModule.useAppContext).mockReturnValue(createContextValue() as any);

  renderReader();

  expect(screen.getByText('Reader Book')).toBeInTheDocument();
  expect(screen.getByText('virtual-reader')).toBeInTheDocument();
  expect(screen.getByText('chat-panel')).toBeInTheDocument();
});

test('ReaderView handles font size changes', () => {
  const context = createContextValue();
  vi.mocked(AppContextModule.useAppContext).mockReturnValue(context as any);

  renderReader();

  const fontToggleButton = document.querySelector('.lucide-alarge-small')?.closest('button');
  if (fontToggleButton) fireEvent.click(fontToggleButton);

  const fontControls = screen.getByText('18').parentElement;
  const buttons = fontControls?.querySelectorAll('button') || [];
  if (buttons[0]) fireEvent.click(buttons[0]);
  if (buttons[1]) fireEvent.click(buttons[1]);

  expect(context.setFontSize).toHaveBeenCalled();
});

test('ReaderView toggles full document mode for editor', async () => {
  const context = createContextValue();
  vi.mocked(AppContextModule.useAppContext).mockReturnValue(context as any);
  vi.mocked(PersistenceService.getBookPages).mockResolvedValue(mockBook.pages as any);

  renderReader();

  // Initially virtual scroll is shown
  expect(screen.getByText('virtual-reader')).toBeInTheDocument();

  // Click Load Full Document button
  const toggleBtn = screen.getByTitle('reader.loadFullDocument');
  fireEvent.click(toggleBtn);

  await waitFor(() => {
    expect(screen.getByText('Page 1 content')).toBeInTheDocument();
    expect(screen.getByText('Page 2 content')).toBeInTheDocument();
  });
});

test('ReaderView enters global edit mode and saves corrections', async () => {
  const context = createContextValue();
  vi.mocked(AppContextModule.useAppContext).mockReturnValue(context as any);
  vi.mocked(PersistenceService.getBookContent).mockResolvedValue('[[PAGE 1]]\nFetched content' as any);

  renderReader();

  fireEvent.click(screen.getByText('reader.editBook'));

  await waitFor(() => {
    expect(PersistenceService.getBookContent).toHaveBeenCalledWith('1');
  });

  const textarea = await screen.findByRole('textbox');
  expect(textarea).toHaveValue('[[PAGE 1]]\nFetched content');

  fireEvent.click(screen.getByText('common.save'));
  expect(context.bookActions.saveCorrections).toHaveBeenCalledWith(
    mockBook,
    '[[PAGE 1]]\nFetched content',
    expect.any(Function)
  );
});

test('ReaderView saves and cancels page edits in full document mode', async () => {
  const context = createContextValue();
  vi.mocked(AppContextModule.useAppContext).mockReturnValue(context as any);
  vi.mocked(PersistenceService.getBookPages).mockResolvedValue(mockBook.pages as any);

  renderReader();

  // Switch to full document mode first
  fireEvent.click(screen.getByTitle('reader.loadFullDocument'));

  await waitFor(() => {
    expect(screen.getByText('Page 1 content')).toBeInTheDocument();
  });

  fireEvent.click(screen.getByText('edit-1'));
  fireEvent.click(await screen.findByText('save-1'));

  await waitFor(() => {
    expect(context.bookActions.handleUpdatePage).toHaveBeenCalledWith('1', 1, 'Page 1 content', expect.any(Function));
  });

  fireEvent.click(screen.getByText('cancel-1'));
});

test('ReaderView triggers page reprocess actions in full document mode', async () => {
  const context = createContextValue();
  vi.mocked(AppContextModule.useAppContext).mockReturnValue(context as any);
  vi.mocked(PersistenceService.getBookPages).mockResolvedValue(mockBook.pages as any);

  renderReader();

  // Switch to full document mode first
  fireEvent.click(screen.getByTitle('reader.loadFullDocument'));

  await waitFor(() => {
    expect(screen.getByText('Page 1 content')).toBeInTheDocument();
  });

  fireEvent.click(screen.getByText('reprocess-1'));
  expect(context.bookActions.handleReProcessPage).toHaveBeenCalledWith('1', 1);
});

test('ReaderView saves page edits and handles reprocess in virtual scroll mode', async () => {
  const context = createContextValue();
  vi.mocked(AppContextModule.useAppContext).mockReturnValue(context as any);

  renderReader();

  // Test virtual edit
  fireEvent.click(screen.getByText('virtual-edit-1'));
  fireEvent.click(screen.getByText('virtual-save-1'));

  await waitFor(() => {
    expect(context.bookActions.handleUpdatePage).toHaveBeenCalledWith('1', 1, 'Page 1 updated', expect.any(Function));
  });

  // Test virtual reprocess
  fireEvent.click(screen.getByText('virtual-reprocess-1'));
  expect(context.bookActions.handleReProcessPage).toHaveBeenCalledWith('1', 1);
});

test('ReaderView passes bookId/bookTitle and gated highlightQuote to each PageItem', async () => {
  const contextValue = { ...createContextValue(), pendingQuoteHighlight: 'a quote' };
  vi.mocked(AppContextModule.useAppContext).mockReturnValue(contextValue as any);
  vi.mocked(AuthModule.useAuth).mockReturnValue({ isAuthenticated: true, user: { role: 'admin' } } as any);
  vi.mocked(AuthModule.useIsEditor).mockReturnValue(true);
  vi.mocked(PersistenceService.getBookPages).mockResolvedValue(mockBook.pages as any);

  renderReader();

  // The non-virtual-scroll PageItem list (the one under test) only renders in
  // full document mode — the default virtual-scroll mode uses the separate
  // VirtualScrollReader mock instead, which doesn't render PageItem at all.
  fireEvent.click(screen.getByTitle('reader.loadFullDocument'));

  await waitFor(() => {
    expect(screen.getByText('Page 1 content')).toBeInTheDocument();
  });

  // mockBook.pages has pageNumber 1 (== currentPage) and 2.
  expect(screen.getByTestId('share-props-1').textContent).toBe('1|Reader Book|a quote');
  expect(screen.getByTestId('share-props-2').textContent).toBe('1|Reader Book|');
});

test('ReaderView passes coverUrl to VirtualScrollReader and renders ambient cover above visible page 1 in full document mode', async () => {
  const bookWithCover = { ...mockBook, coverUrl: '/api/covers/1.jpg' };
  const contextValue = { ...createContextValue(), selectedBook: bookWithCover };
  vi.mocked(AppContextModule.useAppContext).mockReturnValue(contextValue as any);
  vi.mocked(PersistenceService.getBookPages).mockResolvedValue(mockBook.pages as any);

  renderReader();

  expect(screen.getByTestId('virtual-cover-url').textContent).toBe('/api/covers/1.jpg');

  fireEvent.click(screen.getByTitle('reader.loadFullDocument'));

  await waitFor(() => {
    expect(screen.getByText('Page 1 content')).toBeInTheDocument();
    expect(screen.getByText('Page 2 content')).toBeInTheDocument();
  });

  const coverEl = screen.getByTestId('book-cover-page');
  expect(coverEl).not.toHaveAttribute('data-page-number');

  const imgs = coverEl.querySelectorAll('img');
  expect(imgs.length).toBe(2); // blurred ambient backdrop + crisp foreground cover
  expect(imgs[1]).toHaveAttribute('src', '/api/covers/1.jpg');

  // Cover appears before actual page 1 in DOM order
  const page1El = document.querySelector('[data-page-number="1"]')!;
  expect(coverEl.compareDocumentPosition(page1El) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

  // If cover image fails to load, cover hides cleanly while page 1 remains visible
  fireEvent.error(imgs[1]);
  await waitFor(() => {
    expect(screen.queryByTestId('book-cover-page')).not.toBeInTheDocument();
    expect(screen.getByText('Page 1 content')).toBeInTheDocument();
  });
});
