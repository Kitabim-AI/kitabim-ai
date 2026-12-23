import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { QuestionRotator } from '../../../components/common/QuestionRotator';
import { PersistenceService } from '../../../services/persistenceService';

let mockLanguage: 'ug' | 'en' = 'ug';
vi.mock('../../../i18n/I18nContext', () => ({
  useI18n: () => ({
    language: mockLanguage,
    t: (key: string) => (key === 'home.recentQuestions' ? 'ئەڭ يېڭى جاۋاب بېرىلگەن سوئاللار' : key),
  }),
}));

vi.mock('../../../services/persistenceService', () => ({
  PersistenceService: {
    getFeaturedQuestions: vi.fn(),
  },
}));

describe('QuestionRotator', () => {
  beforeEach(() => {
    mockLanguage = 'ug';
    vi.clearAllMocks();
  });

  it('fetches latest 20 featured questions and displays title and first question', async () => {
    const mockQuestions = [
      'ئەڭ يېڭى سوئال 1',
      'ئەڭ يېڭى سوئال 2',
      'ئەڭ يېڭى سوئال 3',
    ];
    (PersistenceService.getFeaturedQuestions as any).mockResolvedValue(mockQuestions);

    render(<QuestionRotator />);

    expect(PersistenceService.getFeaturedQuestions).toHaveBeenCalledWith(20, 'ug');

    await waitFor(() => {
      expect(screen.getByText('ئەڭ يېڭى جاۋاب بېرىلگەن سوئاللار')).toBeInTheDocument();
      expect(screen.getByText('ئەڭ يېڭى سوئال 1')).toBeInTheDocument();
    });
  });

  it('refetches and hides stale Uyghur questions when switching to English with no featured EN questions', async () => {
    (PersistenceService.getFeaturedQuestions as any)
      .mockResolvedValueOnce([{ id: 1, question: 'ئەڭ يېڭى سوئال 1' }])
      .mockResolvedValueOnce([]);

    const { rerender } = render(<QuestionRotator />);
    await screen.findByText('ئەڭ يېڭى سوئال 1');

    mockLanguage = 'en';
    rerender(<QuestionRotator />);

    await waitFor(() => {
      expect(PersistenceService.getFeaturedQuestions).toHaveBeenCalledWith(20, 'en');
      expect(screen.queryByText('ئەڭ يېڭى سوئال 1')).not.toBeInTheDocument();
    });
  });

  it('passes question text and original eval id when clicking a featured question item', async () => {
    const onQuestionClick = vi.fn();
    (PersistenceService.getFeaturedQuestions as any).mockResolvedValue([
      { id: 88, question: 'مەھمۇد قەشقەرى كىم؟' },
    ]);

    render(<QuestionRotator onQuestionClick={onQuestionClick} />);

    const questionEl = await screen.findByText('مەھمۇد قەشقەرى كىم؟');
    fireEvent.click(questionEl);

    expect(onQuestionClick).toHaveBeenCalledWith('مەھمۇد قەشقەرى كىم؟', 88);
  });
});
