import { VirtualScrollReader } from '@/src/components/reader/VirtualScrollReader';
import * as AuthModule from '@/src/hooks/useAuth';
import { I18nContext } from '@/src/i18n/I18nContext';
import { fireEvent, render, screen } from '@testing-library/react';
import React from 'react';
import { beforeEach, expect, test, vi } from 'vitest';

vi.mock('@/src/hooks/useAuth', () => ({
  useAuth: vi.fn(),
}));

vi.mock('@/src/services/persistenceService', () => ({
  PersistenceService: {
    getBookPages: vi.fn().mockResolvedValue([]),
  },
}));

vi.mock('@/src/components/reader/PageItem', () => ({
  PageItem: ({ bookId, bookTitle, highlightQuote }: any) => (
    <div data-testid="page-item">
      Page Content
      <div data-testid="share-props">{bookId || ''}|{bookTitle || ''}|{highlightQuote || ''}</div>
    </div>
  ),
}));

const i18nValue = {
  language: 'en' as const,
  setLanguage: vi.fn(),
  t: (key: string) => key,
};

const renderReader = () =>
  render(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader bookId="book-1" totalPages={5} fontSize={16} scrollParentRef={{ current: document.createElement('div') }} />
    </I18nContext.Provider>
  );

beforeEach(() => {
  vi.clearAllMocks();
});

test('disables selection and prevents copy for guest users in reader', () => {
  vi.mocked(AuthModule.useAuth).mockReturnValue({
    isAuthenticated: false,
    user: null,
  } as any);

  renderReader();

  const readerContainer = screen.getByTestId('reader-container');
  expect(readerContainer).toHaveClass('select-none');

  const copyEvent = new Event('copy', { bubbles: true, cancelable: true });
  const preventCopySpy = vi.spyOn(copyEvent, 'preventDefault');
  fireEvent(readerContainer, copyEvent);
  expect(preventCopySpy).toHaveBeenCalled();

  const contextMenuEvent = new Event('contextmenu', { bubbles: true, cancelable: true });
  const preventContextMenuSpy = vi.spyOn(contextMenuEvent, 'preventDefault');
  fireEvent(readerContainer, contextMenuEvent);
  expect(preventContextMenuSpy).toHaveBeenCalled();
});

test('allows selection and copying for registered/authenticated users in reader', () => {
  vi.mocked(AuthModule.useAuth).mockReturnValue({
    isAuthenticated: true,
    user: { id: 'user-1', role: 'reader' },
  } as any);

  renderReader();

  const readerContainer = screen.getByTestId('reader-container');
  expect(readerContainer).not.toHaveClass('select-none');

  const copyEvent = new Event('copy', { bubbles: true, cancelable: true });
  const preventCopySpy = vi.spyOn(copyEvent, 'preventDefault');
  fireEvent(readerContainer, copyEvent);
  expect(preventCopySpy).not.toHaveBeenCalled();

  const contextMenuEvent = new Event('contextmenu', { bubbles: true, cancelable: true });
  const preventContextMenuSpy = vi.spyOn(contextMenuEvent, 'preventDefault');
  fireEvent(readerContainer, contextMenuEvent);
  expect(preventContextMenuSpy).not.toHaveBeenCalled();
});

test('observes every rendered page for resize, so async content loads cannot silently shift scroll position', () => {
  const observe = vi.fn();
  const realResizeObserver = global.ResizeObserver;
  vi.stubGlobal('ResizeObserver', class {
    observe = observe;
    unobserve = vi.fn();
    disconnect = vi.fn();
  });

  vi.mocked(AuthModule.useAuth).mockReturnValue({
    isAuthenticated: true,
    user: { id: 'user-1', role: 'reader' },
  } as any);

  renderReader();

  const observedPages = observe.mock.calls
    .map(([el]) => el.getAttribute('data-page-number'))
    .filter(Boolean);
  expect(new Set(observedPages)).toEqual(new Set(['1', '2', '3', '4', '5']));

  vi.stubGlobal('ResizeObserver', realResizeObserver);
});

test('re-observes all pages after exiting edit mode so scrolling down loads subsequent pages', () => {
  const observe = vi.fn();
  const realIntersectionObserver = global.IntersectionObserver;
  vi.stubGlobal('IntersectionObserver', class {
    observe = observe;
    unobserve = vi.fn();
    disconnect = vi.fn();
  });

  vi.mocked(AuthModule.useAuth).mockReturnValue({
    isAuthenticated: true,
    user: { id: 'user-1', role: 'reader' },
  } as any);

  const { rerender } = render(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader bookId="book-1" totalPages={5} fontSize={16} editingPageNum={2} scrollParentRef={{ current: document.createElement('div') }} />
    </I18nContext.Provider>
  );

  // During edit mode for page 2, only page 2 is rendered & observed
  observe.mockClear();

  // Exit edit mode
  rerender(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader bookId="book-1" totalPages={5} fontSize={16} editingPageNum={null} scrollParentRef={{ current: document.createElement('div') }} />
    </I18nContext.Provider>
  );

  const reobservedPages = observe.mock.calls
    .map(([el]) => el?.getAttribute?.('data-page-number'))
    .filter(Boolean);

  expect(new Set(reobservedPages)).toEqual(new Set(['1', '2', '3', '4', '5']));

  vi.stubGlobal('IntersectionObserver', realIntersectionObserver);
});

test('scrolls back to the edited page after exiting edit mode (save or cancel)', () => {
  // Regression test: exiting edit mode remounts every other page at once
  // (see the previous test) — the reader used to correct for this with a
  // one-shot scroll that had nothing to re-check itself against subsequent
  // layout shifts. It now reuses the same alignment mechanism the ToC-jump
  // path uses (useScrollToPage), which is asserted here via its externally
  // observable effect: scrolling the container and reporting the edited
  // page back through onPageChange.
  vi.mocked(AuthModule.useAuth).mockReturnValue({
    isAuthenticated: true,
    user: { id: 'user-1', role: 'reader' },
  } as any);

  const container = document.createElement('div');
  container.scrollTo = vi.fn();
  const onPageChange = vi.fn();

  const { rerender } = render(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader
        bookId="book-1"
        totalPages={5}
        fontSize={16}
        editingPageNum={2}
        scrollParentRef={{ current: container }}
        onPageChange={onPageChange}
      />
    </I18nContext.Provider>
  );

  onPageChange.mockClear();

  // Exit edit mode (save or cancel both just clear editingPageNum)
  rerender(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader
        bookId="book-1"
        totalPages={5}
        fontSize={16}
        editingPageNum={null}
        scrollParentRef={{ current: container }}
        onPageChange={onPageChange}
      />
    </I18nContext.Provider>
  );

  expect(container.scrollTo).toHaveBeenCalled();
  expect(onPageChange).toHaveBeenCalledWith(2);
});

test('passes bookId/bookTitle to PageItem and only gates highlightQuote to the current-center page', () => {
  vi.mocked(AuthModule.useAuth).mockReturnValue({
    isAuthenticated: true,
    user: { id: 'user-1', role: 'reader' },
  } as any);

  // On initial mount, VirtualScrollReader's "reset pages cache when bookId changes"
  // effect (keyed on [bookId]) runs AFTER the "sync selectedBookPages into cache"
  // effect and wipes out what it just set, since a fresh bookId counts as a change
  // on mount too. Mounting without selectedBookPages first and rerendering with it
  // avoids that — bookId is unchanged across the rerender, so only the sync effect
  // fires the second time.
  const { rerender } = render(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader
        bookId="book-1"
        totalPages={2}
        fontSize={16}
        scrollParentRef={{ current: document.createElement('div') }}
        initialPage={1}
        bookTitle="My Book"
        pendingQuoteHighlight="a quote"
      />
    </I18nContext.Provider>
  );

  rerender(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader
        bookId="book-1"
        totalPages={2}
        fontSize={16}
        scrollParentRef={{ current: document.createElement('div') }}
        selectedBookPages={[
          { pageNumber: 1, text: 'Page 1 text', status: 'ready' },
          { pageNumber: 2, text: 'Page 2 text', status: 'ready' },
        ]}
        initialPage={1}
        bookTitle="My Book"
        pendingQuoteHighlight="a quote"
      />
    </I18nContext.Provider>
  );

  const shareProps = screen.getAllByTestId('share-props').map(el => el.textContent);
  expect(shareProps).toContain('book-1|My Book|a quote'); // page 1 (current center) is highlighted
  expect(shareProps).toContain('book-1|My Book|'); // page 2 is not
});

test('restricts guest users to first 20 pages and displays GuestAuthWall when totalPages > 20', () => {
  vi.mocked(AuthModule.useAuth).mockReturnValue({
    isAuthenticated: false,
    user: null,
    loginWithGoogle: vi.fn(),
    loginWithFacebook: vi.fn(),
    isLoading: false,
  } as any);

  const { container } = render(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader
        bookId="book-long"
        totalPages={35}
        fontSize={16}
        scrollParentRef={{ current: document.createElement('div') }}
      />
    </I18nContext.Provider>
  );

  // Pages rendered should only be up to 20
  const renderedPageElements = container.querySelectorAll('[data-page-number]');
  expect(renderedPageElements.length).toBe(20);
  expect(container.querySelector('[data-page-number="20"]')).not.toBeNull();
  expect(container.querySelector('[data-page-number="21"]')).toBeNull();

  // GuestAuthWall should be rendered
  const authWall = screen.getByTestId('guest-auth-wall');
  expect(authWall).toBeInTheDocument();
  expect(screen.getByTestId('guest-auth-google-btn')).toBeInTheDocument();
  expect(screen.getByTestId('guest-auth-facebook-btn')).toBeInTheDocument();
});

test('does not display GuestAuthWall for guest users when totalPages <= 20', () => {
  vi.mocked(AuthModule.useAuth).mockReturnValue({
    isAuthenticated: false,
    user: null,
    loginWithGoogle: vi.fn(),
    loginWithFacebook: vi.fn(),
    isLoading: false,
  } as any);

  const { container } = render(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader
        bookId="book-short"
        totalPages={15}
        fontSize={16}
        scrollParentRef={{ current: document.createElement('div') }}
      />
    </I18nContext.Provider>
  );

  const renderedPageElements = container.querySelectorAll('[data-page-number]');
  expect(renderedPageElements.length).toBe(15);
  expect(screen.queryByTestId('guest-auth-wall')).toBeNull();
});

test('renders all pages and does not show GuestAuthWall for authenticated users even if totalPages > 20', () => {
  vi.mocked(AuthModule.useAuth).mockReturnValue({
    isAuthenticated: true,
    user: { id: 'user-1', role: 'reader' },
    loginWithGoogle: vi.fn(),
    loginWithFacebook: vi.fn(),
    isLoading: false,
  } as any);

  const { container } = render(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader
        bookId="book-long-auth"
        totalPages={25}
        fontSize={16}
        scrollParentRef={{ current: document.createElement('div') }}
      />
    </I18nContext.Provider>
  );

  const renderedPageElements = container.querySelectorAll('[data-page-number]');
  expect(renderedPageElements.length).toBe(25);
  expect(container.querySelector('[data-page-number="25"]')).not.toBeNull();
  expect(screen.queryByTestId('guest-auth-wall')).toBeNull();
});

test('allows fetching and displaying pages > 20 after guest user logs in', async () => {
  const { PersistenceService } = await import('@/src/services/persistenceService');
  vi.mocked(PersistenceService.getBookPages).mockClear();

  let loadObserverCallback: any = null;
  const realIntersectionObserver = global.IntersectionObserver;
  vi.stubGlobal('IntersectionObserver', class {
    constructor(cb: any, options: any) {
      if (options?.rootMargin?.includes('1200px')) {
        loadObserverCallback = cb;
      }
    }
    observe = vi.fn();
    unobserve = vi.fn();
    disconnect = vi.fn();
  });

  // Start as guest
  vi.mocked(AuthModule.useAuth).mockReturnValue({
    isAuthenticated: false,
    user: null,
    loginWithGoogle: vi.fn(),
    loginWithFacebook: vi.fn(),
    isLoading: false,
  } as any);

  const { rerender } = render(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader
        bookId="book-test"
        totalPages={25}
        fontSize={16}
        scrollParentRef={{ current: document.createElement('div') }}
      />
    </I18nContext.Provider>
  );

  // User logs in
  vi.mocked(AuthModule.useAuth).mockReturnValue({
    isAuthenticated: true,
    user: { id: 'user-1', role: 'reader' },
    loginWithGoogle: vi.fn(),
    loginWithFacebook: vi.fn(),
    isLoading: false,
  } as any);

  rerender(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader
        bookId="book-test"
        totalPages={25}
        fontSize={16}
        scrollParentRef={{ current: document.createElement('div') }}
      />
    </I18nContext.Provider>
  );

  // Simulate intersection on page 21
  const targetEl = document.createElement('div');
  targetEl.setAttribute('data-page-number', '21');
  loadObserverCallback([{ isIntersecting: true, target: targetEl }]);

  expect(PersistenceService.getBookPages).toHaveBeenCalledWith('book-test', 20, 1);

  vi.stubGlobal('IntersectionObserver', realIntersectionObserver);
});

test('proactively loads page 21 when a guest reading at page 20 logs in', async () => {
  const { PersistenceService } = await import('@/src/services/persistenceService');
  vi.mocked(PersistenceService.getBookPages).mockClear();

  // Start as guest at page 20
  vi.mocked(AuthModule.useAuth).mockReturnValue({
    isAuthenticated: false,
    user: null,
    loginWithGoogle: vi.fn(),
    loginWithFacebook: vi.fn(),
    isLoading: false,
  } as any);

  const { rerender } = render(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader
        bookId="book-test-20"
        totalPages={30}
        initialPage={20}
        fontSize={16}
        scrollParentRef={{ current: document.createElement('div') }}
      />
    </I18nContext.Provider>
  );

  // User logs in
  vi.mocked(AuthModule.useAuth).mockReturnValue({
    isAuthenticated: true,
    user: { id: 'user-1', role: 'reader' },
    loginWithGoogle: vi.fn(),
    loginWithFacebook: vi.fn(),
    isLoading: false,
  } as any);

  rerender(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader
        bookId="book-test-20"
        totalPages={30}
        initialPage={20}
        fontSize={16}
        scrollParentRef={{ current: document.createElement('div') }}
      />
    </I18nContext.Provider>
  );

  // Proactive fetch fires for center (20), center+1 (21), center+2 (22)
  expect(PersistenceService.getBookPages).toHaveBeenCalledWith('book-test-20', 20, 1); // skip 20 = page 21
});

test('renders ambient blurred book cover above visible page 1 without affecting data-page-number elements', () => {
  vi.mocked(AuthModule.useAuth).mockReturnValue({
    isAuthenticated: true,
    user: { id: 'user-1', role: 'reader' },
  } as any);

  const { container, rerender } = render(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader
        bookId="book-cover"
        totalPages={3}
        fontSize={16}
        bookTitle="Cover Book"
        coverUrl="/api/covers/book-cover.jpg"
        scrollParentRef={{ current: document.createElement('div') }}
      />
    </I18nContext.Provider>
  );

  // Re-render with loaded page data to verify both page 1 and page 2 are visible below the cover
  rerender(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader
        bookId="book-cover"
        totalPages={3}
        fontSize={16}
        bookTitle="Cover Book"
        coverUrl="/api/covers/book-cover.jpg"
        selectedBookPages={[
          { pageNumber: 1, text: 'Visible page 1 text', status: 'ready' },
          { pageNumber: 2, text: 'Visible page 2 text', status: 'ready' },
        ]}
        scrollParentRef={{ current: document.createElement('div') }}
      />
    </I18nContext.Provider>
  );

  const coverEl = screen.getByTestId('book-cover-page');
  expect(coverEl).toBeInTheDocument();
  expect(coverEl).not.toHaveAttribute('data-page-number');

  // Ambient blurred backdrop + crisp foreground cover image
  const imgs = coverEl.querySelectorAll('img');
  expect(imgs.length).toBe(2);
  expect(imgs[0]).toHaveAttribute('aria-hidden', 'true');
  expect(imgs[1]).toHaveAttribute('src', '/api/covers/book-cover.jpg');
  expect(imgs[1]).toHaveAttribute('alt', 'Cover Book');
  expect(imgs[1]).toHaveAttribute('loading', 'eager');

  const numberedPages = container.querySelectorAll('[data-page-number]');
  expect(numberedPages.length).toBe(3);
  expect(coverEl.compareDocumentPosition(numberedPages[0]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

  // Both page 1 and page 2 render PageItem below the cover
  expect(screen.getAllByTestId('page-item').length).toBe(2);
});

test('does not render book cover when coverUrl is absent or while editing a page', () => {
  vi.mocked(AuthModule.useAuth).mockReturnValue({
    isAuthenticated: true,
    user: { id: 'user-1', role: 'reader' },
  } as any);

  const { rerender } = render(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader
        bookId="book-no-cover"
        totalPages={3}
        fontSize={16}
        scrollParentRef={{ current: document.createElement('div') }}
      />
    </I18nContext.Provider>
  );
  expect(screen.queryByTestId('book-cover-page')).not.toBeInTheDocument();

  rerender(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader
        bookId="book-editing"
        totalPages={3}
        fontSize={16}
        coverUrl="/api/covers/book-editing.jpg"
        editingPageNum={1}
        scrollParentRef={{ current: document.createElement('div') }}
      />
    </I18nContext.Provider>
  );
  expect(screen.queryByTestId('book-cover-page')).not.toBeInTheDocument();
});

test('hides book cover cleanly if the cover image fails to load', () => {
  vi.mocked(AuthModule.useAuth).mockReturnValue({
    isAuthenticated: true,
    user: { id: 'user-1', role: 'reader' },
  } as any);

  render(
    <I18nContext.Provider value={i18nValue}>
      <VirtualScrollReader
        bookId="book-broken-cover"
        totalPages={3}
        fontSize={16}
        coverUrl="/api/covers/missing.jpg"
        scrollParentRef={{ current: document.createElement('div') }}
      />
    </I18nContext.Provider>
  );

  const coverEl = screen.getByTestId('book-cover-page');
  fireEvent.error(coverEl.querySelectorAll('img')[1]);
  expect(screen.queryByTestId('book-cover-page')).not.toBeInTheDocument();
});

test('keeps initial scroll on cover when opening at page 1, and scrolls to page when resuming or highlighting a quote', () => {
  vi.mocked(AuthModule.useAuth).mockReturnValue({
    isAuthenticated: true,
    user: { id: 'user-1', role: 'reader' },
  } as any);

  const originalGetBCR = HTMLElement.prototype.getBoundingClientRect;
  HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement) {
    if (this.getAttribute('data-testid') === 'book-cover-page') {
      return { top: 24, bottom: 524, left: 0, right: 400, width: 400, height: 500, x: 0, y: 24, toJSON() {} } as DOMRect;
    }
    if (this.getAttribute('data-page-number') === '1') {
      return { top: 540, bottom: 940, left: 0, right: 400, width: 400, height: 400, x: 0, y: 540, toJSON() {} } as DOMRect;
    }
    if (this.getAttribute('data-page-number') === '3') {
      return { top: 1340, bottom: 1740, left: 0, right: 400, width: 400, height: 400, x: 0, y: 1340, toJSON() {} } as DOMRect;
    }
    return { top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0, x: 0, y: 0, toJSON() {} } as DOMRect;
  };

  try {
    const container1 = document.createElement('div');
    container1.scrollTo = vi.fn();
    render(
      <I18nContext.Provider value={i18nValue}>
        <VirtualScrollReader
          bookId="book-start-cover"
          totalPages={4}
          initialPage={1}
          fontSize={16}
          coverUrl="/api/covers/book-start-cover.jpg"
          scrollParentRef={{ current: container1 }}
        />
      </I18nContext.Provider>
    );
    expect(container1.scrollTo).toHaveBeenCalledWith({ top: 0, behavior: 'instant' });

    const container2 = document.createElement('div');
    container2.scrollTo = vi.fn();
    render(
      <I18nContext.Provider value={i18nValue}>
        <VirtualScrollReader
          bookId="book-quote-p1"
          totalPages={4}
          initialPage={1}
          pendingQuoteHighlight="highlighted quote"
          fontSize={16}
          coverUrl="/api/covers/book-quote-p1.jpg"
          scrollParentRef={{ current: container2 }}
        />
      </I18nContext.Provider>
    );
    expect(container2.scrollTo).toHaveBeenCalledWith({ top: 516, behavior: 'instant' });

    const container3 = document.createElement('div');
    container3.scrollTo = vi.fn();
    render(
      <I18nContext.Provider value={i18nValue}>
        <VirtualScrollReader
          bookId="book-resume-p3"
          totalPages={4}
          initialPage={3}
          fontSize={16}
          coverUrl="/api/covers/book-resume-p3.jpg"
          scrollParentRef={{ current: container3 }}
        />
      </I18nContext.Provider>
    );
    expect(container3.scrollTo).toHaveBeenCalledWith({ top: 1316, behavior: 'instant' });
  } finally {
    HTMLElement.prototype.getBoundingClientRect = originalGetBCR;
  }
});



