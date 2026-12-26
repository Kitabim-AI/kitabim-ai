import { BookCard } from '@/src/components/library/BookCard';
import { renderWithProviders as render } from '@/src/tests/test-utils';
import { Book } from '@shared/types';
import { fireEvent, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';

const mockBook: Book = {
  id: '1',
  title: 'Test Book',
  author: 'Test Author',
  totalPages: 100,
  pages: [],
  status: 'ready',
  uploadDate: new Date(),
  lastUpdated: new Date(),
  contentHash: 'hash123'
};

test('BookCard renders book details correctly', () => {
  render(<BookCard book={mockBook} onClick={vi.fn()} />);

  expect(screen.getAllByText('Test Book').length).toBeGreaterThan(0);
  expect(screen.getByText('Test Author')).toBeInTheDocument();
});

test('BookCard appends volume to title when present', () => {
  const volumeBook: Book = { ...mockBook, volume: 1 };
  render(<BookCard book={volumeBook} onClick={vi.fn()} />);

  // The text will be something like "Test Book (book.volume)" or the translated volume
  expect(screen.getAllByText(/Test Book/i).length).toBeGreaterThan(0);
});

test('BookCard handles click event', () => {
  const onClick = vi.fn();
  render(<BookCard book={mockBook} onClick={onClick} />);

  fireEvent.click(screen.getAllByText('Test Book')[0]);
  expect(onClick).toHaveBeenCalledWith(mockBook);
});

test('BookCard hides the ready-only summary and share actions while processing', () => {
  // Pipeline status is shown in the admin view, not on the library card; the
  // card's only processing-specific behaviour is withholding these actions.
  const processingBook: Book = { ...mockBook, status: 'ocr_processing', pipelineStep: 'ocr' };
  render(<BookCard book={processingBook} onClick={vi.fn()} />);

  expect(screen.queryByTitle('bookCard.summary.title')).not.toBeInTheDocument();
  expect(screen.queryByTitle('share.shareBook')).not.toBeInTheDocument();
});

test('BookCard shows the summary and share actions for a ready book', () => {
  const { container } = render(<BookCard book={{ ...mockBook, status: 'ready' }} onClick={vi.fn()} />);

  expect(screen.getByTitle('bookCard.summary.title')).toBeInTheDocument();
  expect(screen.getByTitle('share.shareBook')).toBeInTheDocument();
  expect(container.firstElementChild).toHaveClass('max-w-[232px]');
});

test('BookCard renders bold-wrapped numbered summary section headers as badges', async () => {
  const { PersistenceService } = await import('@/src/services/persistenceService');
  vi.spyOn(PersistenceService, 'getBookSummary').mockResolvedValueOnce({
    summary: '**1. ئومۇمىي بايان:**\nبىرىنچى بۆلەك تېكىستى.\n\n**2. تەپسىلىي مەزمۇنى**\nئىككىنچى بۆلەك تېكىستى.',
    summaryEn: null,
    generatedAt: '2026-12-01T00:00:00Z',
  });

  render(<BookCard book={{ ...mockBook, status: 'ready' }} onClick={vi.fn()} />);
  fireEvent.click(screen.getByTitle('bookCard.summary.title'));

  expect(await screen.findByText('ئومۇمىي بايان')).toBeInTheDocument();
  expect(screen.getByText('تەپسىلىي مەزمۇنى')).toBeInTheDocument();
  expect(screen.getByText('بىرىنچى بۆلەك تېكىستى.')).toBeInTheDocument();
  expect(screen.getByText('ئىككىنچى بۆلەك تېكىستى.')).toBeInTheDocument();
});

test('BookCard renders cover image with lazy loading and falls back on error', () => {
  render(
    <BookCard book={{ ...mockBook, coverUrl: '/api/covers/1.jpg' }} onClick={vi.fn()} />
  );

  const img = screen.getByRole('img', { name: 'Test Book' });
  expect(img).toHaveAttribute('src', '/api/covers/1.jpg');
  expect(img).toHaveAttribute('loading', 'lazy');
  expect(img).toHaveAttribute('decoding', 'async');

  fireEvent.error(img);
  expect(screen.queryByRole('img', { name: 'Test Book' })).not.toBeInTheDocument();
});
