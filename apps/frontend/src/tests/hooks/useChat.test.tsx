import { useChat } from '@/src/hooks/useChat';
import * as AuthModule from '@/src/hooks/useAuth';
import { chatWithBookStream, getChatUsage } from '@/src/services/geminiService';
import { PersistenceService } from '@/src/services/persistenceService';
import { Book } from '@shared/types';
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, expect, test, vi } from 'vitest';

vi.mock('@/src/services/persistenceService', () => ({
  PersistenceService: {
    getFeaturedQuestionAnswer: vi.fn(),
  },
}));

vi.mock('@/src/services/geminiService', () => ({
  chatWithBook: vi.fn(),
  chatWithBookStream: vi.fn(),
  getChatUsage: vi.fn(),
  getUserConversations: vi.fn(() => Promise.resolve([])),
  getConversationMessages: vi.fn(() => Promise.resolve([])),
  deleteConversation: vi.fn(() => Promise.resolve(true)),
  submitChatFeedback: vi.fn(() => Promise.resolve(true)),
}));

vi.mock('@/src/hooks/useAuth', () => ({
  useAuth: vi.fn(() => ({
    isAuthenticated: true,
  })),
}));

vi.mock('../context/NotificationContext', () => ({
  useNotification: vi.fn(() => ({
    addNotification: vi.fn(),
    removeNotification: vi.fn(),
  })),
}));

vi.mock('@/src/context/NotificationContext', () => ({
  useNotification: vi.fn(() => ({
    addNotification: vi.fn(),
    removeNotification: vi.fn(),
  })),
}));

const mockBook: Book = {
  id: '1',
  title: 'T',
  author: 'A',
  totalPages: 10,
  pages: [],
  status: 'ready',
  uploadDate: new Date(),
  lastUpdated: new Date(),
  contentHash: 'h',
  readCount: 0,
  hasSummary: false,
  hasGraph: false,
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(AuthModule.useAuth).mockReturnValue({ isAuthenticated: true } as any);
  vi.mocked(getChatUsage).mockResolvedValue({ usage: 0, limit: 10, hasReachedLimit: false });
});

test('useChat handles sending message', async () => {
  vi.mocked(chatWithBookStream).mockImplementation(async (_params, callbacks) => {
    callbacks.onChunk('AI ');
    callbacks.onChunk('Response');
    callbacks.onComplete();
  });

  const { result } = renderHook(() => useChat('reader', mockBook, 1));

  await waitFor(() => {
    expect(result.current.isLoadingMessages).toBe(false);
  });

  act(() => {
    result.current.setChatInput('سالام');
  });

  await act(async () => {
    await result.current.handleSendMessage();
  });

  await waitFor(() => {
    expect(result.current.chatMessages).toHaveLength(2);
  });

  expect(result.current.chatMessages[0].text).toBe('سالام');
  expect(result.current.chatMessages[1].text).toBe('AI Response');
  expect(chatWithBookStream).toHaveBeenCalled();
  const [params] = vi.mocked(chatWithBookStream).mock.calls[0];
  expect(params.question).toBe('سالام');
  expect(params.bookId).toBe('1');
  expect(params.currentPage).toBe(1);
});

test('useChat handles global chat', async () => {
  vi.mocked(chatWithBookStream).mockImplementation(async (_params, callbacks) => {
    callbacks.onChunk('Global Answer');
    callbacks.onComplete();
  });

  const { result } = renderHook(() => useChat('global-chat', null, null));

  act(() => {
    result.current.setChatInput('دۇنيادىكى سوئال');
  });

  await act(async () => {
    await result.current.handleSendMessage();
  });

  await waitFor(() => {
    expect(result.current.chatMessages.at(-1)?.text).toBe('Global Answer');
  });

  expect(chatWithBookStream).toHaveBeenCalled();
  const [globalParams] = vi.mocked(chatWithBookStream).mock.calls[0];
  expect(globalParams.question).toBe('دۇنيادىكى سوئال');
  expect(globalParams.bookId).toBe('global');
  expect(globalParams.currentPage).toBeUndefined();
});

test('useChat handles error state', async () => {
  vi.mocked(chatWithBookStream).mockImplementation(async (_params, callbacks) => {
    callbacks.onError('كەچۈرۈڭ، جاۋاب بېرەلمىدىم.');
  });

  const { result } = renderHook(() => useChat('reader', mockBook, 1));

  await waitFor(() => {
    expect(result.current.isLoadingMessages).toBe(false);
  });

  act(() => {
    result.current.setChatInput('سالام');
  });

  await act(async () => {
    await result.current.handleSendMessage();
  });

  await waitFor(() => {
    expect(result.current.chatMessages.at(-1)?.text).toBe('كەچۈرۈڭ، جاۋاب بېرەلمىدىم.');
  });
});

test('useChat carries the server-assigned conversationId to the next message and resets it on book switch', async () => {
  vi.mocked(chatWithBookStream).mockImplementation(async (_params, callbacks) => {
    callbacks.onConversationId?.('conv-123');
    callbacks.onChunk('Answer');
    callbacks.onComplete();
  });

  const { result, rerender } = renderHook(
    ({ book }) => useChat('reader', book, 1),
    { initialProps: { book: mockBook } }
  );

  act(() => {
    result.current.setChatInput('بىرىنچى سوئال');
  });
  await act(async () => {
    await result.current.handleSendMessage();
  });

  await waitFor(() => {
    expect(vi.mocked(chatWithBookStream)).toHaveBeenCalledTimes(1);
  });

  act(() => {
    result.current.setChatInput('ئىككىنچى سوئال');
  });
  await act(async () => {
    await result.current.handleSendMessage();
  });

  await waitFor(() => {
    expect(vi.mocked(chatWithBookStream)).toHaveBeenCalledTimes(2);
  });
  const [secondParams] = vi.mocked(chatWithBookStream).mock.calls[1];
  expect(secondParams.conversationId).toBe('conv-123');

  const otherBook: Book = { ...mockBook, id: '2' };
  rerender({ book: otherBook });

  act(() => {
    result.current.setChatInput('ئۈچىنچى سوئال');
  });
  await act(async () => {
    await result.current.handleSendMessage();
  });

  await waitFor(() => {
    expect(vi.mocked(chatWithBookStream)).toHaveBeenCalledTimes(3);
  });
  const [thirdParams] = vi.mocked(chatWithBookStream).mock.calls[2];
  expect(thirdParams.conversationId).toBeUndefined();
});

test('useChat loads conversation messages preserving cost and feedback', async () => {
  const { getUserConversations, getConversationMessages } = await import('@/src/services/geminiService');
  vi.mocked(getUserConversations).mockResolvedValue([
    {
      id: 'conv-test-1',
      userId: 'user-1',
      isGlobal: false,
      createdAt: '2026-09-13T00:00:00Z',
      updatedAt: '2026-09-13T00:00:00Z',
    },
  ]);
  vi.mocked(getConversationMessages).mockResolvedValue([
    {
      id: 'm1',
      conversationId: 'conv-test-1',
      role: 'user',
      content: 'سۇئال',
      createdAt: '2026-09-13T00:00:00Z',
    },
    {
      id: 'm2',
      conversationId: 'conv-test-1',
      role: 'model',
      content: 'جاۋاب',
      evalId: 42,
      cost: {
        inputTokens: 1200,
        outputTokens: 300,
        costUsd: 0.00045,
      },
      feedback: 'positive',
      createdAt: '2026-09-13T00:00:01Z',
    },
  ]);

  const { result } = renderHook(() => useChat('reader', mockBook, 1));

  await waitFor(() => {
    expect(result.current.isLoadingMessages).toBe(false);
  });

  await waitFor(() => {
    expect(result.current.chatMessages).toHaveLength(2);
  });

  const modelMsg = result.current.chatMessages[1];
  expect(modelMsg.cost).toEqual({
    inputTokens: 1200,
    outputTokens: 300,
    costUsd: 0.00045,
  });
  expect(modelMsg.feedback).toBe('positive');
  expect(modelMsg.evalId).toBe(42);
});

test('useChat renders page_hits agent event and restores contextBookIds from loaded conversation', async () => {
  const { getConversationMessages } = await import('@/src/services/geminiService');
  vi.mocked(getConversationMessages).mockResolvedValue([
    {
      id: 'm1',
      conversationId: 'conv-global-1',
      role: 'user',
      content: 'سۇئال',
      createdAt: '2026-09-13T00:00:00Z',
    },
    {
      id: 'm2',
      conversationId: 'conv-global-1',
      role: 'model',
      content: 'جاۋاب',
      usedBookIds: ['book-a', 'book-b'],
      createdAt: '2026-09-13T00:00:01Z',
    },
  ]);

  vi.mocked(chatWithBookStream).mockImplementation(async (_params, callbacks) => {
    callbacks.onAgentEvent?.({ type: 'answer_start' });
    callbacks.onAgentEvent?.({
      type: 'page_hits',
      hits: [
        {
          bookId: 'book-a',
          title: 'ئانا يۇرت',
          page: 15,
          snippet: 'تېپىلغان ئۈزۈندە',
        },
      ],
    });
    callbacks.onComplete();
  });

  const { result } = renderHook(() => useChat('global-chat', null, null));

  await act(async () => {
    await result.current.selectConversation('conv-global-1');
  });

  act(() => {
    result.current.setChatInput('«ئانا يۇرت» قايسى بەتتە بار؟');
  });

  await act(async () => {
    await result.current.handleSendMessage();
  });

  await waitFor(() => {
    expect(result.current.chatMessages).toHaveLength(4);
  });

  const [streamParams] = vi.mocked(chatWithBookStream).mock.calls[0];
  expect(streamParams.contextBookIds).toEqual(['book-a', 'book-b']);

  const latestReply = result.current.chatMessages.at(-1)?.text ?? '';
  expect(latestReply).toContain('ref:book-a:15');
  expect(latestReply).toContain('تېپىلغان ئۈزۈندە');
});

test('useChat forwards fromSampleQuestion and sampleEvalId once when prepared from homepage', async () => {
  vi.mocked(chatWithBookStream).mockImplementation(async (_params, callbacks) => {
    callbacks.onChunk('ساقلانغان جاۋاب');
    callbacks.onComplete();
  });

  const { result } = renderHook(() => useChat('global-chat', null, null));

  act(() => {
    result.current.prepareSampleQuestion('مەھمۇد قەشقەرى كىم؟', 91);
  });

  await act(async () => {
    await result.current.handleSendMessage();
  });

  await waitFor(() => {
    expect(result.current.chatMessages).toHaveLength(2);
  });

  const [firstParams] = vi.mocked(chatWithBookStream).mock.calls[0];
  expect(firstParams.fromSampleQuestion).toBe(true);
  expect(firstParams.sampleEvalId).toBe(91);

  // Follow-up question should NOT carry sample question flags
  act(() => {
    result.current.setChatInput('يەنە قانداق ئەسەرلىرى بار؟');
  });
  await act(async () => {
    await result.current.handleSendMessage();
  });

  const [secondParams] = vi.mocked(chatWithBookStream).mock.calls[1];
  expect(secondParams.fromSampleQuestion).toBeUndefined();
  expect(secondParams.sampleEvalId).toBeUndefined();
});

test('useChat serves cached >=80% sample question answer directly for guest users without calling LLM stream', async () => {
  vi.mocked(AuthModule.useAuth).mockReturnValue({ isAuthenticated: false } as any);
  vi.mocked(PersistenceService.getFeaturedQuestionAnswer).mockResolvedValue({
    cached: true,
    evalId: 91,
    question: 'مەھمۇد قەشقەرى كىم؟',
    answer: 'ساقلانغان جاۋاب [10-بەت](ref:book-1:10)',
    usedBookIds: ['book-1'],
    cost: { inputTokens: 1600, outputTokens: 320, costUsd: 0.00055 },
  });

  const { result } = renderHook(() => useChat('global-chat', null, null));

  act(() => {
    result.current.prepareSampleQuestion('مەھمۇد قەشقەرى كىم؟', 91);
  });

  await act(async () => {
    await result.current.handleSendMessage();
  });

  await waitFor(() => {
    expect(result.current.chatMessages).toHaveLength(2);
  });

  expect(PersistenceService.getFeaturedQuestionAnswer).toHaveBeenCalledWith('مەھمۇد قەشقەرى كىم؟', 91);
  expect(chatWithBookStream).not.toHaveBeenCalled();
  expect(result.current.chatMessages[1].text).toBe('ساقلانغان جاۋاب [10-بەت](ref:book-1:10)');
  expect(result.current.chatMessages[1].cost).toEqual({
    inputTokens: 1600,
    outputTokens: 320,
    costUsd: 0.00055,
  });
});

test('useChat preserves seeded initialMessages when switching into reader view for authenticated users', async () => {
  const { getUserConversations } = await import('@/src/services/geminiService');
  vi.mocked(getUserConversations).mockResolvedValue([]);

  const { result, rerender } = renderHook(
    ({ view, book }: { view: string; book: Book | null }) => useChat(view, book, 1),
    { initialProps: { view: 'library', book: null as Book | null } }
  );

  const seeded = [
    { role: 'user' as const, text: 'بۇ كىتابنىڭ ئاساسى مەزمۇنى نېمە؟' },
    { role: 'model' as const, text: 'ساقلانغان جاۋاب تېكىستى.', evalId: 10 },
  ];

  act(() => {
    result.current.setChatMessages(seeded);
  });

  rerender({ view: 'reader', book: mockBook });

  await waitFor(() => {
    expect(result.current.isLoadingMessages).toBe(false);
  });

  expect(result.current.chatMessages).toEqual(seeded);
  expect(getUserConversations).not.toHaveBeenCalled();
});

test('useChat toggles like/dislike feedback, clears with null, and rolls back on failure', async () => {
  const { submitChatFeedback } = await import('@/src/services/geminiService');
  vi.mocked(submitChatFeedback).mockResolvedValue(true);

  const { result } = renderHook(() => useChat('global-chat', null, null));

  act(() => {
    result.current.setChatMessages([
      { role: 'user', text: 'Question' },
      { role: 'model', text: 'Answer', evalId: 77 },
    ]);
  });

  // Like
  await act(async () => {
    await result.current.submitFeedback(1, 'positive');
  });
  expect(result.current.chatMessages[1].feedback).toBe('positive');
  expect(submitChatFeedback).toHaveBeenLastCalledWith(77, 'positive');

  // Undo like
  await act(async () => {
    await result.current.submitFeedback(1, 'positive');
  });
  expect(result.current.chatMessages[1].feedback).toBeUndefined();
  expect(submitChatFeedback).toHaveBeenLastCalledWith(77, null);

  // Dislike
  await act(async () => {
    await result.current.submitFeedback(1, 'negative');
  });
  expect(result.current.chatMessages[1].feedback).toBe('negative');
  expect(submitChatFeedback).toHaveBeenLastCalledWith(77, 'negative');

  // Switch directly from dislike to like
  await act(async () => {
    await result.current.submitFeedback(1, 'positive');
  });
  expect(result.current.chatMessages[1].feedback).toBe('positive');
  expect(submitChatFeedback).toHaveBeenLastCalledWith(77, 'positive');

  // Failed undo rolls back to previous feedback
  vi.mocked(submitChatFeedback).mockResolvedValueOnce(false);
  await act(async () => {
    await result.current.submitFeedback(1, 'positive');
  });
  expect(result.current.chatMessages[1].feedback).toBe('positive');
  expect(submitChatFeedback).toHaveBeenLastCalledWith(77, null);
});


