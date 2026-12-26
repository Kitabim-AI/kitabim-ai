import { Book, Conversation, Message } from '@shared/types';
import { useCallback, useEffect, useRef, useState } from 'react';
import { DEFAULT_CHARACTER_ID } from '../constants/characters';
import { useI18n } from '../i18n/I18nContext';
import {
  chatWithBookStream,
  deleteConversation,
  getChatUsage,
  getConversationMessages,
  getUserConversations,
  submitChatFeedback,
} from '../services/geminiService';
import { PersistenceService } from '../services/persistenceService';
import { inputToUey, isConvertedUyghurScript } from '../utils/uyghurScript';
import { useNotification } from '../context/NotificationContext';
import { useAuth } from './useAuth';

export interface AgentStep {
  id: string;
  type: 'decomposing' | 'planning' | 'thinking' | 'tool' | 'grading' | 'generating';
  tool?: string;
  found?: number;
  kept?: number;
  total?: number;
  count?: number;
  status: 'active' | 'done';
}

export const useChat = (view: string, selectedBook: Book | null, currentPage: number | null) => {
  const { isAuthenticated } = useAuth();
  const { addNotification } = useNotification();
  const { t, language } = useI18n();
  const [selectedCharacterId, setSelectedCharacterId] = useState<string>(DEFAULT_CHARACTER_ID);
  const [chatMessages, setChatMessagesInternal] = useState<Message[]>([]);
  const seededInitialMessagesRef = useRef(false);

  const setChatMessages: React.Dispatch<React.SetStateAction<Message[]>> = useCallback((action) => {
    if (Array.isArray(action)) {
      seededInitialMessagesRef.current = action.length > 0;
    }
    setChatMessagesInternal(action);
  }, []);
  const [chatInput, setChatInput] = useState('');
  const [isChatting, setIsChatting] = useState(false);
  const [streamingMessage, setStreamingMessage] = useState('');
  const [streamingPartialResult, setStreamingPartialResult] = useState(false);
  const [agentSteps, setAgentSteps] = useState<AgentStep[]>([]);
  const streamingMessageRef = useRef('');
  const hasToolFailureRef = useRef(false);
  const [usageStatus, setUsageStatus] = useState<{ usage: number, limit: number | null, hasReachedLimit: boolean } | null>(null);
  const chatContainerRef = useRef<HTMLDivElement>(null);
  const abortControllerRef = useRef<AbortController | null>(null);
  const [conversationId, setConversationId] = useState<string | undefined>(undefined);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [isLoadingConversations, setIsLoadingConversations] = useState(false);
  const [isLoadingMessages, setIsLoadingMessages] = useState(false);
  const contextBookIdsRef = useRef<string[]>([]);
  const pendingEvalIdRef = useRef<number | null>(null);
  const pendingMessageIdRef = useRef<string | null>(null);
  const pendingCostRef = useRef<Message['cost']>(undefined);
  const pendingSampleQuestionRef = useRef<{ question: string; evalId?: number } | null>(null);
  const streamUpdateTimerRef = useRef<number | null>(null);

  const prepareSampleQuestion = useCallback((question: string, evalId?: number) => {
    pendingSampleQuestionRef.current = { question, evalId };
    setChatInput(question);
  }, []);

  const scheduleStreamingUpdate = useCallback(() => {
    if (streamUpdateTimerRef.current !== null) return;
    streamUpdateTimerRef.current = requestAnimationFrame(() => {
      setStreamingMessage(streamingMessageRef.current);
      streamUpdateTimerRef.current = null;
    });
  }, []);

  const cancelStreamingUpdate = useCallback(() => {
    if (streamUpdateTimerRef.current !== null) {
      cancelAnimationFrame(streamUpdateTimerRef.current);
      streamUpdateTimerRef.current = null;
    }
  }, []);

  const fetchConversations = useCallback(async () => {
    if (!isAuthenticated) {
      setConversations([]);
      return;
    }
    setIsLoadingConversations(true);
    const list = await getUserConversations(50, 0);
    setConversations(list);
    setIsLoadingConversations(false);
  }, [isAuthenticated]);

  const handleAgentEvent = useCallback((event: Record<string, any>) => {
    const { type } = event;

    if (type === 'error' && event.code === 'tool_failure') {
      hasToolFailureRef.current = true;
      setStreamingPartialResult(true);
      return;
    }

    if (type === 'page_hits') {
      let displayText = typeof event.text === 'string' ? event.text : '';
      if (Array.isArray(event.hits) && event.hits.length > 0) {
        const headerLine = displayText ? displayText.split('\n')[0] : '';
        const hitLines = event.hits.map((h: Record<string, any>) => {
          const titleEn = language === 'en' ? String(h.titleEn ?? h.title_en ?? '').trim() : '';
          const authorEn = language === 'en' ? String(h.authorEn ?? h.author_en ?? '').trim() : '';
          const title = titleEn || h.title || 'Unknown';
          const effectiveAuthor = authorEn || h.author;
          const authorPart = effectiveAuthor ? ` (${effectiveAuthor})` : '';
          const sep = language === 'en' ? ', ' : '، ';
          const volPart = h.volume != null ? `${sep}${t('chat.volumeLabel', { volume: h.volume })}` : '';
          const secTitle = h.sectionTitle ?? h.section_title;
          const secPart = secTitle ? ` — ${secTitle}` : '';
          const bookId = h.bookId ?? h.book_id;
          const physPage = h.page ?? h.page_number;
          const dispPage = h.contentPageNumber ?? h.content_page_number ?? physPage;
          const rawSnippet = typeof h.snippet === 'string' ? h.snippet.replace(/\s+/g, ' ').trim() : '';
          const snippetPart = rawSnippet ? ` — «${rawSnippet}»` : '';
          if (bookId && physPage != null) {
            return `- [«${title}»${authorPart}${volPart}${secPart}${sep}${t('chat.pageShortLabel', { page: dispPage })}](ref:${bookId}:${physPage})${snippetPart}`;
          }
          return `- «${title}»${authorPart}${volPart}${secPart}${snippetPart}`;
        });
        displayText = [headerLine, ...hitLines].filter(Boolean).join('\n');
      }
      streamingMessageRef.current = displayText;
      setStreamingMessage(displayText);
      setAgentSteps(prev =>
        prev.map(s => (s.status === 'active' ? { ...s, status: 'done' as const } : s))
      );
      return;
    }

    if (type === 'answer_start') {
      streamingMessageRef.current = '';
      setStreamingMessage('');
      setAgentSteps(prev => {
        const steps = prev.map(s => s.status === 'active' ? { ...s, status: 'done' as const } : s);
        return [...steps, { id: 'generating', type: 'generating' as const, status: 'active' as const }];
      });
      return;
    }

    setAgentSteps(prev => {
      if (type === 'tool_result') {
        let toolIdx = -1;
        for (let i = prev.length - 1; i >= 0; i--) {
          if (prev[i].type === 'tool' && prev[i].status === 'active') { toolIdx = i; break; }
        }
        if (toolIdx < 0) return prev;
        return prev.map((s, i) => i === toolIdx ? { ...s, status: 'done' as const, found: event.found } : s);
      }

      const steps = prev.map(s => s.status === 'active' ? { ...s, status: 'done' as const } : s);

      if (type === 'decompose') {
        return [...steps, { id: 'decompose', type: 'decomposing' as const, count: event.count, status: 'done' as const }];
      }
      if (type === 'planning') {
        return [...steps, { id: 'plan', type: 'planning' as const, status: 'done' as const }];
      }
      if (type === 'agent_thinking') {
        let thinkIdx = -1;
        for (let i = steps.length - 1; i >= 0; i--) {
          if (steps[i].type === 'thinking') { thinkIdx = i; break; }
        }
        const thinkStep: AgentStep = { id: 'think', type: 'thinking', status: 'active' };
        if (thinkIdx >= 0) {
          return [...steps.slice(0, thinkIdx), thinkStep, ...steps.slice(thinkIdx + 1)];
        }
        return [...steps, thinkStep];
      }
      if (type === 'tool_call') {
        return [...steps, { id: `tool-${event.tool}-${Date.now()}`, type: 'tool' as const, tool: event.tool, status: 'active' as const }];
      }
      if (type === 'grading') {
        return [...steps, { id: 'grade', type: 'grading' as const, kept: event.after, total: event.before, status: 'done' as const }];
      }
      return steps;
    });
  }, []);

  const scrollToBottom = useCallback((onlyIfNearBottom = true) => {
    const el = chatContainerRef.current;
    if (!el) return;
    if (onlyIfNearBottom) {
      const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
      if (distanceFromBottom > 140) return;
    }
    el.scrollTop = el.scrollHeight;
  }, []);

  useEffect(() => {
    // Force scroll during thinking phase (when isChatting is true but streamingMessage hasn't started yet),
    // or when chatMessages/view changes, so user question and thinking steps are always scrolled into view.
    const isThinkingPhase = isChatting && !streamingMessage;
    scrollToBottom(!isThinkingPhase);
  }, [chatMessages, isChatting, view, streamingMessage, agentSteps, scrollToBottom]);

  // Fetch usage status and conversation history when entering a chat view
  useEffect(() => {
    if (isAuthenticated && (view === 'global-chat' || view === 'reader')) {
      getChatUsage().then(setUsageStatus);
    } else if (!isAuthenticated) {
      setUsageStatus(null);
    }
    if (view === 'global-chat') {
      fetchConversations();
    }
  }, [isAuthenticated, view, fetchConversations]);

  const abortOngoingChat = () => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    streamingMessageRef.current = '';
    setIsChatting(false);
    setStreamingMessage('');
    setStreamingPartialResult(false);
    hasToolFailureRef.current = false;
    setAgentSteps([]);
  };

  // Terminate chat if context changes (view or book switches) & auto-load book conversation in reader
  useEffect(() => {
    abortOngoingChat();
    setConversationId(undefined);

    if (view === 'reader' && selectedBook?.id && seededInitialMessagesRef.current) {
      // Preserve stored Q&A explicitly seeded via openReader(..., initialMessages)
      seededInitialMessagesRef.current = false;
      setIsLoadingMessages(false);
      return;
    }

    if (view === 'reader' && selectedBook?.id && isAuthenticated) {
      setIsLoadingMessages(true);
      getUserConversations(1, 0, selectedBook.id)
        .then(async list => {
          if (list.length > 0) {
            const latestConv = list[0];
            setConversationId(latestConv.id);
            const msgs = await getConversationMessages(latestConv.id);
            const formatted: Message[] = msgs.map(m => ({
              id: m.id,
              role: m.role,
              text: m.content,
              evalId: m.evalId ?? undefined,
              cost: m.cost ?? undefined,
              feedback: m.feedback ?? undefined,
            }));
            const lastWithBooks = [...msgs]
              .reverse()
              .find(m => m.role === 'model' && Array.isArray(m.usedBookIds) && m.usedBookIds.length > 0);
            contextBookIdsRef.current = Array.isArray(lastWithBooks?.usedBookIds)
              ? lastWithBooks.usedBookIds
              : [];
            setChatMessagesInternal(formatted);
          } else {
            clearChat();
          }
        })
        .catch(err => {
          console.error('Failed to auto-load book conversation history:', err);
          clearChat();
        })
        .finally(() => {
          setIsLoadingMessages(false);
        });
    } else if (view !== 'reader') {
      clearChat();
    }
  }, [view, selectedBook?.id, isAuthenticated]);

  // Clean up on unmount
  useEffect(() => {
    return () => {
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
      }
    };
  }, []);

  const selectConversation = async (convId: string) => {
    if (convId === conversationId) return;
    abortOngoingChat();
    setIsLoadingMessages(true);
    setConversationId(convId);
    try {
      const msgs = await getConversationMessages(convId);
      const formatted: Message[] = msgs.map(m => ({
        id: m.id,
        role: m.role,
        text: m.content,
        evalId: m.evalId ?? undefined,
        cost: m.cost ?? undefined,
        feedback: m.feedback ?? undefined,
      }));
      const lastWithBooks = [...msgs]
        .reverse()
        .find(m => m.role === 'model' && Array.isArray(m.usedBookIds) && m.usedBookIds.length > 0);
      contextBookIdsRef.current = Array.isArray(lastWithBooks?.usedBookIds)
        ? lastWithBooks.usedBookIds
        : [];
      setChatMessagesInternal(formatted);
    } finally {
      setIsLoadingMessages(false);
    }
  };

  const startNewChat = () => {
    pendingSampleQuestionRef.current = null;
    abortOngoingChat();
    setConversationId(undefined);
    clearChat();
  };

  const deleteConversationHandler = async (convId: string) => {
    try {
      const success = await deleteConversation(convId);
      if (success) {
        setConversations(prev => prev.filter(c => c.id !== convId));
        if (conversationId === convId) {
          startNewChat();
        }
        addNotification(t('chat.deleteSuccess'), 'success');
      } else {
        addNotification(t('chat.deleteError'), 'error');
      }
    } catch {
      addNotification(t('chat.deleteError'), 'error');
    }
  };

  const handleSendMessage = async () => {
    if (!chatInput.trim()) return;
    if (view !== 'global-chat' && !selectedBook) return;

    const trimmedInput = chatInput.trim();
    const pendingSample = pendingSampleQuestionRef.current;
    const isSampleQuestion = Boolean(
      pendingSample && pendingSample.question.trim() === trimmedInput
    );
    const sampleEvalId = isSampleQuestion ? pendingSample?.evalId : undefined;
    pendingSampleQuestionRef.current = null;

    if (usageStatus?.hasReachedLimit && !isSampleQuestion) return;

    if (trimmedInput.length > 500) {
      setChatMessages(prev => [
        ...prev,
        { role: 'user', text: chatInput },
        { role: 'model', text: t('chat.textTooLong'), characterId: selectedCharacterId }
      ]);
      setChatInput('');
      return;
    }

    const userMsg: Message = { role: 'user', text: chatInput };
    setChatMessages(prev => [...prev, userMsg]);
    setChatInput('');

    // Abort any existing chat before starting new one
    abortOngoingChat();

    const controller = new AbortController();
    abortControllerRef.current = controller;

    streamingMessageRef.current = '';
    setIsChatting(true);
    setStreamingMessage('');
    setStreamingPartialResult(false);
    hasToolFailureRef.current = false;
    setAgentSteps([{ id: 'initial-think', type: 'thinking', status: 'active' }]);

    try {
      if (isSampleQuestion && !isAuthenticated) {
        const cachedSample = await PersistenceService.getFeaturedQuestionAnswer(
          trimmedInput,
          sampleEvalId,
        );
        if (controller.signal.aborted) return;
        if (cachedSample?.cached && cachedSample.answer) {
          if (view === 'global-chat' && Array.isArray(cachedSample.usedBookIds)) {
            contextBookIdsRef.current = cachedSample.usedBookIds;
          }
          setChatMessages(prev => [
            ...prev,
            {
              role: 'model',
              text: cachedSample.answer!,
              characterId: selectedCharacterId,
              cost: cachedSample.cost ?? undefined,
            },
          ]);
          setIsChatting(false);
          setAgentSteps([]);
          return;
        }
      }

      const bookId = (view === 'global-chat') ? 'global' : selectedBook!.id;
      const historyToSend = [...chatMessages, userMsg];
      const activeUiLang =
        typeof localStorage !== 'undefined' ? localStorage.getItem('kitabim_language') : null;
      const apiQuestion = activeUiLang && isConvertedUyghurScript(activeUiLang)
        ? inputToUey(userMsg.text, activeUiLang)
        : userMsg.text;

      await chatWithBookStream(
        {
          question: apiQuestion,
          bookId,
          currentPage: view === 'reader' ? (currentPage || undefined) : undefined,
          history: historyToSend,
          characterId: selectedCharacterId,
          contextBookIds: view === 'global-chat' ? contextBookIdsRef.current : [],
          conversationId,
          fromSampleQuestion: isSampleQuestion ? true : undefined,
          sampleEvalId,
          signal: controller.signal,
        },
        {
          onChunk: (chunk: string) => {
            streamingMessageRef.current += chunk;
            scheduleStreamingUpdate();
          },
          onComplete: () => {
            cancelStreamingUpdate();
            const finalMessage = streamingMessageRef.current;
            const evalId = pendingEvalIdRef.current ?? undefined;
            pendingEvalIdRef.current = null;
            const messageId = pendingMessageIdRef.current ?? undefined;
            pendingMessageIdRef.current = null;
            const cost = pendingCostRef.current;
            pendingCostRef.current = undefined;
            setChatMessages(prev => [...prev, {
              id: messageId,
              role: 'model',
              text: finalMessage,
              characterId: selectedCharacterId,
              evalId,
              cost,
              partialResult: hasToolFailureRef.current
            }]);
            streamingMessageRef.current = '';
            setStreamingMessage('');
            setIsChatting(false);
            setStreamingPartialResult(false);
            hasToolFailureRef.current = false;
            fetchConversations();
          },
          onError: (error: string) => {
            cancelStreamingUpdate();
            if (controller.signal.aborted) return;
            setChatMessages(prev => [...prev, { role: 'model', text: error, characterId: selectedCharacterId }]);
            streamingMessageRef.current = '';
            setStreamingMessage('');
            setIsChatting(false);
            setStreamingPartialResult(false);
            hasToolFailureRef.current = false;
          },
          onCorrection: (correctedText: string) => {
            streamingMessageRef.current = correctedText;
            setStreamingMessage(correctedText);
          },
          onUsageUpdate: (usage: any) => {
            setUsageStatus(usage);
          },
          onContextBookIds: view === 'global-chat' ? (ids: string[]) => { contextBookIdsRef.current = ids; } : undefined,
          onAgentEvent: handleAgentEvent,
          onEvalId: (evalId: number) => { pendingEvalIdRef.current = evalId; },
          onMessageId: (messageId: string) => { pendingMessageIdRef.current = messageId; },
          onConversationId: (convId: string) => { setConversationId(convId); },
          onCostUpdate: (cost) => { pendingCostRef.current = cost; },
        },
      );
    } catch (err: any) {
      cancelStreamingUpdate();
      if (err.name === 'AbortError') return;

      setChatMessages(prev => [...prev, { role: 'model', text: t('chat.errorFallback'), characterId: selectedCharacterId }]);
      streamingMessageRef.current = '';
      setStreamingMessage('');
      setIsChatting(false);
      setStreamingPartialResult(false);
      hasToolFailureRef.current = false;
    } finally {
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
      }
    }
  };

  const clearChat = () => {
    seededInitialMessagesRef.current = false;
    setChatMessagesInternal([]);
    contextBookIdsRef.current = [];
    pendingEvalIdRef.current = null;
    pendingMessageIdRef.current = null;
    pendingCostRef.current = undefined;
  };

  const submitFeedback = async (messageIndex: number, feedback: 'positive' | 'negative') => {
    const msg = chatMessages[messageIndex];
    if (!msg || msg.role !== 'model' || !msg.evalId) return;
    const prevFeedback = msg.feedback;
    const nextFeedback: 'positive' | 'negative' | null =
      prevFeedback === feedback ? null : feedback;
    setChatMessages(prev =>
      prev.map((m, i) =>
        i === messageIndex ? { ...m, feedback: nextFeedback ?? undefined } : m
      )
    );
    const ok = await submitChatFeedback(msg.evalId, nextFeedback);
    if (!ok) {
      setChatMessages(prev =>
        prev.map((m, i) =>
          i === messageIndex &&
          m.evalId === msg.evalId &&
          (m.feedback ?? null) === nextFeedback
            ? { ...m, feedback: prevFeedback }
            : m
        )
      );
    }
  };

  return {
    chatMessages,
    setChatMessages,
    chatInput,
    setChatInput,
    prepareSampleQuestion,
    isChatting,
    streamingMessage,
    streamingPartialResult,
    agentSteps,
    usageStatus,
    handleSendMessage,
    clearChat,
    chatContainerRef,
    selectedCharacterId,
    setSelectedCharacterId,
    submitFeedback,
    conversationId,
    conversations,
    isLoadingConversations,
    isLoadingMessages,
    selectConversation,
    startNewChat,
    deleteConversation: deleteConversationHandler,
    fetchConversations,
  };
};

