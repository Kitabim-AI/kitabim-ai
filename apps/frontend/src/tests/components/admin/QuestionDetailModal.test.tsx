import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QuestionDetailModal } from '@/src/components/admin/QuestionDetailModal';

// Stub the reference viewer: it fetches book pages, and these tests only care
// that a citation click opens it with the right book and pages.
vi.mock('@/src/components/chat/ReferenceModal', () => ({
  ReferenceModal: (props: { bookId: string; pageNumbers: number[]; isGraph?: boolean }) => (
    <div data-testid="reference-modal">
      {props.bookId}:{props.pageNumbers.join(',')}:{props.isGraph ? 'graph' : 'book'}
    </div>
  ),
}));

const mockQuestion = {
  id: 1,
  question: 'ئۇيغۇر تارىخى ھەققىدە سۆزلەپ بېرىڭ',
  answer: 'بۇ ئۇيغۇر تارىخى ھەققىدىكى تەپسىلىي جاۋاب.',
  retrievedContext: 'تارىخىي ماتېرىياللار',
  isGlobal: false,
  bookId: 'book-1',
  bookTitle: 'ئۇيغۇرلار تارىخى',
  userId: 'user-1',
  userDisplayName: 'ئۆمەرجان',
  isFirstTurn: true,
  showOnHomepage: false,
  userFeedback: 'positive',
  ts: '2026-08-16T12:00:00Z',
  evalStatus: 'completed',
  faithfulnessScore: 0.95,
  answerRelevanceScore: 0.9,
  contextPrecisionScore: 0.88,
  inputTokens: 1200,
  outputTokens: 400,
  costUsd: 0.0025,
};

describe('QuestionDetailModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders question, answer, book title, and user info', () => {
    render(<QuestionDetailModal question={mockQuestion} onClose={vi.fn()} />);

    expect(screen.getByText('ئۇيغۇر تارىخى ھەققىدە سۆزلەپ بېرىڭ')).toBeInTheDocument();
    expect(screen.getByText('بۇ ئۇيغۇر تارىخى ھەققىدىكى تەپسىلىي جاۋاب.')).toBeInTheDocument();
    expect(screen.getByText(/ئۇيغۇرلار تارىخى/)).toBeInTheDocument();
    expect(screen.getByText('ئۆمەرجان')).toBeInTheDocument();
  });

  it('renders fallback when answer is missing', () => {
    const questionWithoutAnswer = {
      ...mockQuestion,
      answer: null,
    };
    render(<QuestionDetailModal question={questionWithoutAnswer} onClose={vi.fn()} />);

    expect(screen.getByText('admin.questions.noAnswer')).toBeInTheDocument();
  });

  it('calls onClose when close button or backdrop is clicked', () => {
    const onClose = vi.fn();
    render(<QuestionDetailModal question={mockQuestion} onClose={onClose} />);

    // Click close icon button
    const closeBtn = screen.getByLabelText('common.close');
    fireEvent.click(closeBtn);
    expect(onClose).toHaveBeenCalledTimes(1);

    // Click backdrop
    const backdrop = document.querySelector('.modal-backdrop');
    if (backdrop) {
      fireEvent.click(backdrop);
      expect(onClose).toHaveBeenCalledTimes(2);
    }
  });

  it('copies answer to clipboard when copy button is clicked', async () => {
    const writeTextMock = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, {
      clipboard: {
        writeText: writeTextMock,
      },
    });

    render(<QuestionDetailModal question={mockQuestion} onClose={vi.fn()} />);

    const copyBtn = screen.getByTitle('admin.questions.copyAnswer');
    fireEvent.click(copyBtn);

    expect(writeTextMock).toHaveBeenCalledWith('بۇ ئۇيغۇر تارىخى ھەققىدىكى تەپسىلىي جاۋاب.');
  });

  it('calls onToggleHomepage when toggle button is clicked', () => {
    const onToggleHomepage = vi.fn();
    render(
      <QuestionDetailModal
        question={mockQuestion}
        onClose={vi.fn()}
        onToggleHomepage={onToggleHomepage}
      />
    );

    const toggleBtn = screen.getByRole('button', { name: 'admin.questions.showOnHome' });
    fireEvent.click(toggleBtn);

    expect(onToggleHomepage).toHaveBeenCalledWith(mockQuestion);
  });

  it('opens share modal when share button is clicked', () => {
    render(<QuestionDetailModal question={mockQuestion} onClose={vi.fn()} />);

    const shareBtns = screen.getAllByTitle('share.shareQA');
    expect(shareBtns.length).toBeGreaterThan(0);
    fireEvent.click(shareBtns[0]);

    expect(screen.getByText('share.copyContent')).toBeInTheDocument();
  });

  it('opens the reference viewer when a citation in the answer is clicked', () => {
    const onClose = vi.fn();
    render(
      <QuestionDetailModal
        question={{ ...mockQuestion, answer: 'جاۋاب [مەنبە، 12-بەت](ref:book-9:12,13)' }}
        onClose={onClose}
      />
    );

    expect(screen.queryByTestId('reference-modal')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'مەنبە، 12-بەت' }));

    expect(screen.getByTestId('reference-modal')).toHaveTextContent('book-9:12,13:book');
  });

  it('passes knowledge-graph citations through as graph references', () => {
    render(
      <QuestionDetailModal
        question={{ ...mockQuestion, answer: 'جاۋاب [بىلىم گىرافى](ref:graph:book-9:4)' }}
        onClose={vi.fn()}
      />
    );

    fireEvent.click(screen.getByRole('button', { name: 'بىلىم گىرافى' }));

    expect(screen.getByTestId('reference-modal')).toHaveTextContent('book-9:4:graph');
  });

  it('Escape closes the open reference first, then the question modal', () => {
    const onClose = vi.fn();
    render(
      <QuestionDetailModal
        question={{ ...mockQuestion, answer: 'جاۋاب [مەنبە](ref:book-9:12)' }}
        onClose={onClose}
      />
    );
    fireEvent.click(screen.getByRole('button', { name: 'مەنبە' }));

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByTestId('reference-modal')).not.toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('shows the cached-audio listen button only when hasCachedAudio is true', () => {
    const { rerender } = render(
      <QuestionDetailModal
        question={{ ...mockQuestion, hasCachedAudio: false }}
        onClose={vi.fn()}
      />
    );
    expect(screen.queryByTestId('admin-tts-listen-button')).not.toBeInTheDocument();

    rerender(
      <QuestionDetailModal
        question={{ ...mockQuestion, hasCachedAudio: true, ttsDurationSec: 18.4 }}
        onClose={vi.fn()}
      />
    );
    expect(screen.getByTestId('admin-tts-listen-button')).toBeInTheDocument();
  });
});

