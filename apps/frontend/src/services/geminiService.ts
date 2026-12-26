
import { Conversation, ConversationMessage } from '@shared/types';
import { authFetch } from './authService';

const API_BASE = '/api';

const getUILang = (): 'ug' | 'en' | 'uly' | 'cyr' => {
  try {
    const raw = typeof localStorage !== 'undefined' ? localStorage.getItem('kitabim_language') : null;
    if (raw === 'en' || raw === 'uly' || raw === 'cyr') return raw;
    return 'ug';
  } catch {
    return 'ug';
  }
};

const getLocalizedChatError = (kind: '401' | '403' | '429' | '500' | 'network' | 'stream_network'): string => {
  const lang = getUILang();
  if (lang === 'en') {
    switch (kind) {
      case '401':
        return 'Please sign in to use this feature.';
      case '403':
        return 'You do not have permission to use this feature.';
      case '429':
        return 'Sorry, the system is busy or you have reached your daily chat limit.';
      case '500':
        return 'Sorry, a server error occurred (500). Please try again.';
      case 'network':
        return 'Sorry, a network connection error occurred. You may be offline.';
      case 'stream_network':
        return 'Sorry, a connection error occurred.';
    }
  }
  if (lang === 'uly') {
    switch (kind) {
      case '401':
        return 'Bu iqtidarni ishlitish üchün tizimliting.';
      case '403':
        return 'Bu iqtidarni ishlitish hoquqingiz yoq.';
      case '429':
        return 'Kechürüng, sëstima aldirash yaki kündilik cheklimingiz toshti.';
      case '500':
        return 'Kechürüng, sëstima xataliqi körüldi (500).';
      case 'network':
        return 'Epsus, ulinish xataliqi körüldi. Tordin üzülüp qalghan bolushingiz mumkin.';
      case 'stream_network':
        return 'Epsus, ulinish xataliqi körüldi.';
    }
  }
  if (lang === 'cyr') {
    switch (kind) {
      case '401':
        return 'Бу иқтидарни ишлитиш үчүн тизимлитиң.';
      case '403':
        return 'Бу иқтидарни ишлитиш һоқуқиңиз йоқ.';
      case '429':
        return 'Кечүрүң, сестима алдираш яки күндилик чәклимиңиз тошти.';
      case '500':
        return 'Кечүрүң, сестима хаталиқи көрүлди (500).';
      case 'network':
        return 'Әпсус, улиниш хаталиқи көрүлди. Тордин үзүлүп қалған болушиңиз мумкин.';
      case 'stream_network':
        return 'Әпсус, улиниш хаталиқи көрүлди.';
    }
  }
  switch (kind) {
    case '401':
      return 'بۇ ئىقتىدارنى ئىشلىتىش ئۈچۈن تىزىملىتىڭ.';
    case '403':
      return 'بۇ ئىقتىدارنى ئىشلىتىش ھوقۇقىڭىز يوق.';
    case '429':
      return 'كەچۈرۈڭ، سېستىما ئالدىراش ياكى كۈندىلىك چەكلىمىڭىز توشتى.';
    case '500':
      return 'كەچۈرۈڭ، سېستىما خاتالىقى كۆرۈلدى (500).';
    case 'network':
      return 'ئەپسۇس، ئۇلىنىش خاتالىقى كۆرۈلدى. توردىن ئۈزۈلۈپ قالغان بولۇشىڭىز مۇمكىن.';
    case 'stream_network':
      return 'ئەپسۇس، ئۇلىنىش خاتالىقى كۆرۈلدى.';
  }
};


export const extractUyghurText = async (base64Image: string, retries = 5): Promise<string> => {
  for (let attempt = 0; attempt < retries; attempt++) {
    try {
      const response = await authFetch(`${API_BASE}/ai/ocr/`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ imageBase64: base64Image })
      });
      if (response.status === 403) {
        throw new Error('Permission denied: Editor access required for OCR');
      }
      if (!response.ok) throw new Error(`OCR request failed: ${response.status}`);
      const data = await response.json();
      return data.text || '';
    } catch (error: any) {
      const isOverloaded = error?.message?.includes('503') || error?.message?.includes('overloaded') || error?.message?.includes('429');
      if (isOverloaded && attempt < retries - 1) {
        // More aggressive backoff for parallel processing: 2s, 4s, 8s, 16s...
        const waitTime = Math.pow(2, attempt + 1) * 1000 + Math.random() * 2000;
        console.warn(`Gemini API busy (503/429). Retrying in ${Math.round(waitTime)}ms... (Attempt ${attempt + 1}/${retries})`);
        await new Promise(res => setTimeout(res, waitTime));
        continue;
      }
      throw error;
    }
  }
  return '';
};

export const chatWithBook = async (
  question: string,
  bookId: string,
  currentPage?: number,
  history: { role: string, text: string }[] = [],
  characterId?: string,
  onUsageUpdate?: (usage: any) => void
): Promise<string> => {
  try {
    const response = await authFetch(`${API_BASE}/chat/`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ bookId, question, currentPage, history, character_id: characterId })
    });

    if (response.status === 401) {
      return getLocalizedChatError('401');
    }
    if (response.status === 403) {
      return getLocalizedChatError('403');
    }
    if (response.status === 429) {
      try {
        const errorData = await response.json();
        return errorData.detail || getLocalizedChatError('429');
      } catch (e) {
        return getLocalizedChatError('429');
      }
    }
    if (!response.ok) {
      const errorText = await response.text().catch(() => "Unknown error");
      console.error(`Chat API error (${response.status}):`, errorText);
      return getLocalizedChatError('500');
    }
    const data = await response.json();
    if (onUsageUpdate && data.usage) {
      onUsageUpdate(data.usage);
    }
    return data.answer;
  } catch (err) {
    console.error("Chat Error:", err);
    return getLocalizedChatError('network');
  }
};

export interface ChatStreamParams {
  question: string;
  bookId: string;
  currentPage?: number;
  history: { role: string; text: string }[];
  characterId?: string;
  contextBookIds?: string[];
  conversationId?: string;
  fromSampleQuestion?: boolean;
  sampleEvalId?: number;
  signal?: AbortSignal;
}

export interface ChatStreamCallbacks {
  onChunk: (chunk: string) => void;
  onComplete: () => void;
  onError: (error: string) => void;
  onCorrection?: (correctedText: string) => void;
  onUsageUpdate?: (usage: any) => void;
  onContextBookIds?: (bookIds: string[]) => void;
  onAgentEvent?: (event: Record<string, any>) => void;
  onEvalId?: (evalId: number) => void;
  onMessageId?: (messageId: string) => void;
  onConversationId?: (convId: string) => void;
  onCostUpdate?: (cost: { inputTokens: number; outputTokens: number; costUsd: number }) => void;
}

export const chatWithBookStream = async (
  params: ChatStreamParams,
  callbacks: ChatStreamCallbacks,
): Promise<void> => {
  const { question, bookId, currentPage, history, characterId, contextBookIds, conversationId, fromSampleQuestion, sampleEvalId, signal } = params;
  const { onChunk, onComplete, onError, onCorrection, onUsageUpdate, onContextBookIds, onAgentEvent, onEvalId, onMessageId, onConversationId, onCostUpdate } = callbacks;

  try {
    const response = await authFetch(`${API_BASE}/chat/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        bookId,
        question,
        currentPage,
        history,
        character_id: characterId,
        contextBookIds: contextBookIds ?? [],
        conversationId,
        ...(fromSampleQuestion ? { fromSampleQuestion: true } : {}),
        ...(typeof sampleEvalId === 'number' ? { sampleEvalId } : {}),
      }),
      signal,
    });

    if (response.status === 401) {
      onError(getLocalizedChatError('401'));
      return;
    }
    if (response.status === 403) {
      onError(getLocalizedChatError('403'));
      return;
    }
    if (response.status === 429) {
      onError(getLocalizedChatError('429'));
      return;
    }
    if (!response.ok) {
      let detail = '';
      try {
        const errBody = await response.json();
        if (typeof errBody?.detail === 'string') detail = errBody.detail;
      } catch {
        // ignore non-JSON error body
      }
      onError(detail || getLocalizedChatError('500'));
      return;
    }

    // Parse SSE stream
    const reader = response.body?.getReader();
    if (!reader) {
      onError("Stream not available");
      return;
    }

    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();

      if (signal?.aborted) {
        await reader.cancel();
        return;
      }

      if (done) {
        break;
      }

      // Decode and add to buffer
      buffer += decoder.decode(value, { stream: true });

      // Process complete SSE events (lines ending with \n\n)
      const lines = buffer.split('\n\n');
      buffer = lines.pop() || ''; // Keep incomplete event in buffer

      for (const line of lines) {
        if (line.startsWith('data: ')) {
          try {
            const data = JSON.parse(line.slice(6));

            if (data.error) {
              onError(data.error);
              return;
            } else if (data.chunk) {
              onChunk(data.chunk);
            } else if (data.correction) {
              if (onCorrection) {
                onCorrection(data.correction);
              }
            } else if (data.type) {
              onAgentEvent?.(data);
            } else if (data.done) {
              if (onUsageUpdate && data.usage) {
                onUsageUpdate(data.usage);
              }
              if (onContextBookIds && Array.isArray(data.contextBookIds) && data.contextBookIds.length > 0) {
                onContextBookIds(data.contextBookIds);
              }
              if (onEvalId && typeof data.evalId === 'number') {
                onEvalId(data.evalId);
              }
              if (onMessageId && typeof data.messageId === 'string') {
                onMessageId(data.messageId);
              }
              if (onConversationId && data.conversationId) {
                onConversationId(data.conversationId);
              }
              if (onCostUpdate && data.cost) {
                onCostUpdate(data.cost);
              }
              onComplete();
              return;
            }
          } catch (parseError) {
            console.error("Failed to parse SSE event:", line, parseError);
          }
        }
      }
    }

    onComplete();
  } catch (err) {
    console.error("Chat Stream Error:", err);
    onError(getLocalizedChatError('stream_network'));
  }
};

export const getChatUsage = async (): Promise<{ usage: number, limit: number | null, hasReachedLimit: boolean }> => {
  try {
    const response = await authFetch(`${API_BASE}/chat/usage`);
    if (!response.ok) return { usage: 0, limit: null, hasReachedLimit: false };
    return await response.json();
  } catch (err) {
    console.error("Chat Usage Error:", err);
    return { usage: 0, limit: null, hasReachedLimit: false };
  }
};

export const submitChatFeedback = async (
  evalId: number,
  feedback: 'positive' | 'negative' | null,
): Promise<boolean> => {
  try {
    const response = await authFetch(`${API_BASE}/chat/feedback`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ eval_id: evalId, feedback }),
    });
    return response.ok;
  } catch (err) {
    console.error('Chat Feedback Error:', err);
    return false;
  }
};

export const getUserConversations = async (
  limit = 50,
  offset = 0,
  bookId?: string,
  isGlobal?: boolean,
): Promise<Conversation[]> => {
  try {
    let url = `${API_BASE}/chat/conversations?limit=${limit}&offset=${offset}`;
    if (bookId) {
      url += `&book_id=${encodeURIComponent(bookId)}`;
    }
    if (isGlobal !== undefined) {
      url += `&is_global=${isGlobal}`;
    }
    const response = await authFetch(url);
    if (!response.ok) return [];
    const data = await response.json();
    return data.conversations || [];
  } catch (err) {
    console.error('Fetch Conversations Error:', err);
    return [];
  }
};

export const getConversationMessages = async (
  conversationId: string,
  limit = 100,
): Promise<ConversationMessage[]> => {
  try {
    const response = await authFetch(`${API_BASE}/chat/conversations/${conversationId}/messages?limit=${limit}`);
    if (!response.ok) return [];
    const data = await response.json();
    return data.messages || [];
  } catch (err) {
    console.error('Fetch Conversation Messages Error:', err);
    return [];
  }
};

export const createConversation = async (
  bookId?: string,
  isGlobal = false,
  title?: string,
): Promise<Conversation | null> => {
  try {
    const response = await authFetch(`${API_BASE}/chat/conversations`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ book_id: bookId, is_global: isGlobal, title }),
    });
    if (!response.ok) return null;
    return await response.json();
  } catch (err) {
    console.error('Create Conversation Error:', err);
    return null;
  }
};

export const deleteConversation = async (conversationId: string): Promise<boolean> => {
  try {
    const response = await authFetch(`${API_BASE}/chat/conversations/${conversationId}`, {
      method: 'DELETE',
    });
    return response.ok;
  } catch (err) {
    console.error('Delete Conversation Error:', err);
    return false;
  }
};

