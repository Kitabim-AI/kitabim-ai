import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { ShareModal } from '../../../components/share/ShareModal';
import { Book } from '@shared/types';

const mockUseI18n = vi.fn();

vi.mock('../../../i18n/I18nContext', () => ({
  useI18n: () => mockUseI18n(),
}));

const mockBook = {
  id: 'book-123',
  title: 'ھاۋارەڭ كۆڭلەك',
  author: 'تۇرسۇن لېتىپ',
  titleEn: 'The Blue Dress',
  authorEn: 'Tursun Letip',
  volume: 1,
  coverUrl: 'https://example.com/cover.jpg',
} as unknown as Book;

describe('ShareModal', () => {
  const onCloseMock = vi.fn();

  beforeEach(() => {
    vi.clearAllMocks();
    mockUseI18n.mockReturnValue({
      t: (key: string, params?: Record<string, string | number>) =>
        key === 'book.volume' && params ? `Volume ${params.volume}` : key,
      language: 'en',
      dir: 'ltr',
    });
    vi.stubGlobal('open', vi.fn());
    Object.assign(navigator, {
      clipboard: {
        writeText: vi.fn().mockResolvedValue(undefined),
      },
    });
  });

  it('renders English book title and author and share buttons in English mode', () => {
    render(<ShareModal book={mockBook} onClose={onCloseMock} />);

    expect(screen.getByText('share.shareBook')).toBeInTheDocument();
    expect(screen.getByText('The Blue Dress')).toBeInTheDocument();
    expect(screen.getByText('Tursun Letip')).toBeInTheDocument();
    expect(screen.queryByText('ھاۋارەڭ كۆڭلەك')).not.toBeInTheDocument();
    expect(screen.getByText('share.copyLink')).toBeInTheDocument();
    expect(screen.getByText('share.postToX')).toBeInTheDocument();
    expect(screen.getByText('share.postToFacebook')).toBeInTheDocument();
  });

  it('uses /en/books link, ?lang=en OG URL, and English title/author when sharing in English mode', async () => {
    render(<ShareModal book={mockBook} onClose={onCloseMock} />);

    fireEvent.click(screen.getByText('share.copyLink'));
    await waitFor(() => {
      expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
        `${window.location.origin}/en/books/book-123`
      );
    });

    fireEvent.click(screen.getByText('share.postToX'));
    const xCallUrl = (window.open as ReturnType<typeof vi.fn>).mock.calls[0][0] as string;
    expect(xCallUrl).toContain('https://x.com/intent/tweet?text=');
    const decodedTweet = decodeURIComponent(xCallUrl.split('text=')[1]);
    expect(decodedTweet).toContain('The Blue Dress (Volume 1) - Tursun Letip');
    expect(decodedTweet).toContain(`${window.location.origin}/en/books/book-123`);

    fireEvent.click(screen.getByText('share.postToFacebook'));
    await waitFor(() => {
      expect(window.open).toHaveBeenCalledTimes(2);
    });
    const fbCallUrl = (window.open as ReturnType<typeof vi.fn>).mock.calls[1][0] as string;
    expect(fbCallUrl).toContain(
      encodeURIComponent(`${window.location.origin}/api/share/book/book-123?lang=en`)
    );
  });

  it('falls back to Uyghur title and author with RTL direction when English fields are missing', () => {
    const uyghurOnlyBook = {
      id: 'book-456',
      title: 'ھاۋارەڭ كۆڭلەك',
      author: 'تۇرسۇن لېتىپ',
      coverUrl: 'https://example.com/cover.jpg',
    } as unknown as Book;

    render(<ShareModal book={uyghurOnlyBook} onClose={onCloseMock} />);

    const titleEl = screen.getByText('ھاۋارەڭ كۆڭلەك').closest('p');
    const authorEl = screen.getByText('تۇرسۇن لېتىپ');
    expect(titleEl).toHaveAttribute('dir', 'rtl');
    expect(titleEl).toHaveAttribute('lang', 'ug');
    expect(authorEl).toHaveAttribute('dir', 'rtl');
    expect(authorEl).toHaveAttribute('lang', 'ug');
  });

  it('renders Uyghur title and author and unprefixed links in Uyghur mode', async () => {
    mockUseI18n.mockReturnValue({
      t: (key: string) => key,
      language: 'ug',
      dir: 'rtl',
    });

    render(<ShareModal book={mockBook} onClose={onCloseMock} />);

    expect(screen.getByText('ھاۋارەڭ كۆڭلەك')).toBeInTheDocument();
    expect(screen.getByText('تۇرسۇن لېتىپ')).toBeInTheDocument();

    fireEvent.click(screen.getByText('share.copyLink'));
    await waitFor(() => {
      expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
        `${window.location.origin}/books/book-123`
      );
    });

    fireEvent.click(screen.getByText('share.postToFacebook'));
    await waitFor(() => {
      expect(window.open).toHaveBeenCalledTimes(1);
    });
    const fbCallUrl = (window.open as ReturnType<typeof vi.fn>).mock.calls[0][0] as string;
    expect(fbCallUrl).toContain(
      encodeURIComponent(`${window.location.origin}/api/share/book/book-123`)
    );
    expect(fbCallUrl).not.toContain('lang%3Den');
  });

  it('opens X Web Intent URL when Post to X is clicked', () => {
    render(<ShareModal book={mockBook} onClose={onCloseMock} />);

    const xButton = screen.getByText('share.postToX');
    fireEvent.click(xButton);

    expect(window.open).toHaveBeenCalledWith(
      expect.stringContaining('https://x.com/intent/tweet?text='),
      '_blank',
      'noopener,noreferrer,width=550,height=420'
    );
  });

  it('opens in a native modal dialog top layer when showModal is available and closes on button click', () => {
    const showModalSpy = vi.fn(function (this: HTMLDialogElement) {
      this.setAttribute('open', '');
    });
    const closeSpy = vi.fn(function (this: HTMLDialogElement) {
      this.removeAttribute('open');
      this.dispatchEvent(new Event('close'));
    });

    const originalShowModal = HTMLDialogElement.prototype.showModal;
    const originalClose = HTMLDialogElement.prototype.close;
    HTMLDialogElement.prototype.showModal = showModalSpy;
    HTMLDialogElement.prototype.close = closeSpy;

    try {
      render(<ShareModal book={mockBook} onClose={onCloseMock} />);
      expect(showModalSpy).toHaveBeenCalledTimes(1);

      fireEvent.click(screen.getByLabelText('common.close'));
      expect(closeSpy).toHaveBeenCalledTimes(1);
      expect(onCloseMock).toHaveBeenCalledTimes(1);
    } finally {
      HTMLDialogElement.prototype.showModal = originalShowModal;
      HTMLDialogElement.prototype.close = originalClose;
    }
  });
});
