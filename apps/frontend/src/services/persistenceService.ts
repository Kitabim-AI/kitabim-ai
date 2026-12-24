
import { Book, BookStoredAnswerResponse, PaginatedBooks, Bookmark, ReadingProgressEntry, ChunkInspectorResponse, ChunkInspectorFilterType, ChunkInspectorSearchMode, FeaturedQuestionItem, FeaturedQuestionAnswerResponse, LibraryShowcaseResponse, BookGraphNode } from '@shared/types';
import { authFetch } from './authService';

const API_BASE = '/api';

export const PersistenceService = {
  async getBookSummary(bookId: string): Promise<{ summary: string; summaryEn: string | null; generatedAt: string | null } | null> {
    try {
      const response = await authFetch(`${API_BASE}/books/${bookId}/summary`);
      if (!response.ok) return null;
      const data = await response.json();
      return data.summary
        ? {
            summary: data.summary,
            summaryEn: data.summary_en || null,
            generatedAt: data.generated_at || null,
          }
        : null;
    } catch {
      return null;
    }
  },

  async getBookStoredAnswer(bookId: string, evalId: number): Promise<BookStoredAnswerResponse | null> {
    try {
      const response = await authFetch(`${API_BASE}/books/${encodeURIComponent(bookId)}/qa/${evalId}`);
      if (!response.ok) return null;
      const data = await response.json();
      if (!data?.answer) return null;
      return data as BookStoredAnswerResponse;
    } catch (error) {
      console.error("Failed to fetch stored book answer", error);
      return null;
    }
  },

  async getBookContent(id: string): Promise<string> {
    try {
      const response = await authFetch(`${API_BASE}/books/${id}/content`);
      if (!response.ok) throw new Error("Failed to fetch content");
      const data = await response.json();
      return data.content || "";
    } catch (error) {
      console.error("Failed to fetch book content:", error);
      return "";
    }
  },

  async findBookByHash(hash: string): Promise<Book | null> {
    try {
      const response = await authFetch(`${API_BASE}/books/hash/${hash}`);
      if (!response.ok) return null;
      const data = await response.json();
      return {
        ...data,
        pages: data.pages || [],
        uploadDate: new Date(data.uploadDate)
      };
    } catch (error) {
      console.error("Backend unreachable", error);
      return null;
    }
  },

  async saveBookGlobally(book: Book): Promise<void> {
    const response = await authFetch(`${API_BASE}/books/${book.id}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(book),
    });

    if (!response.ok) {
      const errorText = await response.text();
      throw new Error(`Failed to save book: ${response.status} ${errorText}`);
    }
  },

  async getGlobalLibrary(page: number = 1, pageSize: number = 10, q?: string, sortBy: string = 'title', order: number = 1, groupByWork: boolean = false, category?: string, includeStats: boolean = false): Promise<PaginatedBooks> {
    try {
      let url = `${API_BASE}/books/?page=${page}&pageSize=${pageSize}&sortBy=${sortBy}&order=${order}`;
      if (q && q.trim()) url += `&q=${encodeURIComponent(q.trim())}`;
      if (category && category.trim()) url += `&category=${encodeURIComponent(category.trim())}`;
      if (groupByWork) url += `&groupByWork=true`;
      if (includeStats) url += `&includeStats=true`;

      const response = await authFetch(url);
      if (!response.ok) throw new Error("Failed to fetch");
      const data = await response.json();
      return {
        ...data,
        books: data.books.map((b: any) => ({
          ...b,
          pages: b.pages || [],
          uploadDate: new Date(b.uploadDate),
          lastUpdated: b.lastUpdated ? new Date(b.lastUpdated) : null,
        }))
      };
    } catch (error) {
      console.error("Failed to fetch library", error);
      return { books: [], total: 0, totalReady: 0, page, pageSize };
    }
  },

  async getBookById(id: string): Promise<Book | null> {
    try {
      const response = await authFetch(`${API_BASE}/books/${id}`);
      if (!response.ok) throw new Error("Failed to fetch book");
      const b = await response.json();
      return {
        ...b,
        pages: b.pages || [],
        uploadDate: new Date(b.uploadDate),
        lastUpdated: b.lastUpdated ? new Date(b.lastUpdated) : null,
      };
    } catch (error) {
      console.error("Failed to fetch book by id", error);
      return null;
    }
  },

  async getBookPages(id: string, skip: number, limit: number): Promise<any[]> {
    try {
      const response = await authFetch(`${API_BASE}/books/${id}/pages?skip=${skip}&limit=${limit}`);
      if (!response.ok) throw new Error("Failed to fetch pages");
      return await response.json();
    } catch (error) {
      console.error("Failed to fetch pages", error);
      return [];
    }
  },

  async getPage(bookId: string, pageNum: number): Promise<any | null> {
    try {
      const response = await authFetch(`${API_BASE}/books/${bookId}/pages/${pageNum}`);
      if (!response.ok) throw new Error("Failed to fetch page");
      return await response.json();
    } catch (error) {
      console.error("Failed to fetch page", error);
      return null;
    }
  },

  async getQuranSurah(surahNum: number): Promise<any[]> {
    try {
      const response = await authFetch(`${API_BASE}/quran?surah=${surahNum}&limit=350`);
      if (!response.ok) throw new Error("Failed to fetch Quran surah");
      return await response.json();
    } catch (error) {
      console.error("Failed to fetch Quran surah", error);
      return [];
    }
  },

  async deleteBook(bookId: string): Promise<void> {
    try {
      const response = await authFetch(`${API_BASE}/books/${bookId}`, {
        method: 'DELETE',
      });
      if (!response.ok) {
        if (response.status === 403) {
          throw new Error("Permission denied: Admin access required");
        }
        throw new Error("Failed to delete book");
      }
    } catch (error) {
      console.error("Failed to delete book from backend", error);
      throw error;
    }
  },

  /**
   * Uploads a PDF to the backend for server-side processing.
   */
  async uploadPdf(file: File): Promise<{ bookId: string; status: string }> {
    const formData = new FormData();
    formData.append('file', file);

    const response = await authFetch(`${API_BASE}/books/upload`, {
      method: 'POST',
      body: formData,
    });

    if (!response.ok) {
      if (response.status === 403) {
        throw new Error("Permission denied: Editor access required");
      }
      const errorText = await response.text();
      throw new Error(`Upload failed: ${response.status} ${errorText}`);
    }

    const data = await response.json();
    return { bookId: data.bookId, status: data.status };
  },

  async downloadBook(bookId: string, fileName: string): Promise<void> {
    try {
      // Step 1: Request high-speed download ticket or direct signed URL
      try {
        const ticketRes = await authFetch(`${API_BASE}/books/${bookId}/download-ticket`, {
          method: 'POST',
        });
        if (ticketRes.ok) {
          const data = await ticketRes.json();
          if (data?.download_url) {
            // Trigger native browser download directly — no in-memory blob buffering
            const a = document.createElement('a');
            a.href = data.download_url;
            a.download = fileName;
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
            return;
          }
        }
      } catch (ticketErr) {
        console.warn("Could not get download ticket, falling back to direct download:", ticketErr);
      }

      // Step 2: Fallback to direct authenticated fetch
      const response = await authFetch(`${API_BASE}/books/${bookId}/download`);
      if (!response.ok) {
        if (response.status === 401) throw new Error("Authentication required");
        if (response.status === 403) throw new Error("Permission denied");
        if (response.status === 404) throw new Error("File not found");
        throw new Error("Failed to download book");
      }

      const blob = await response.blob();
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = fileName;
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);
    } catch (error) {
      console.error("Download failed:", error);
      throw error;
    }
  },

  async triggerSpellCheck(bookId: string): Promise<{ queued: number }> {
    const response = await authFetch(`${API_BASE}/books/${bookId}/spell-check/trigger`, {
      method: 'POST',
    });
    if (!response.ok) {
      const err = await response.json().catch(() => ({}));
      throw new Error(err.detail || "Failed to trigger spell check");
    }
    return response.json();
  },

  async reprocessOcr(bookId: string): Promise<void> {
    const response = await authFetch(`${API_BASE}/books/${bookId}/reprocess/ocr`, {
      method: 'POST',
    });
    if (!response.ok) {
      if (response.status === 403) {
        throw new Error("Permission denied: Admin access required");
      }
      throw new Error("Failed to start re-OCR");
    }
  },

  async reprocessStructure(bookId: string): Promise<void> {
    const response = await authFetch(`${API_BASE}/books/${bookId}/reprocess/structure`, {
      method: 'POST',
    });
    if (!response.ok) {
      if (response.status === 403) {
        throw new Error("Permission denied: Editor access required");
      }
      throw new Error("Failed to start structure re-extraction");
    }
  },

  async setStartPage(bookId: string, pageNum: number, startContentPage: number = 1): Promise<{
    status: string;
    contentPageOffset: number;
    contentPageMap?: Record<string, number>;
  }> {
    const response = await authFetch(`${API_BASE}/books/${bookId}/pages/${pageNum}/set-start-page`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ startContentPage }),
    });
    if (!response.ok) {
      if (response.status === 403) {
        throw new Error("Permission denied: Editor access required");
      }
      throw new Error("Failed to set start page");
    }
    return response.json();
  },

  async reprocessChunking(bookId: string): Promise<void> {
    const response = await authFetch(`${API_BASE}/books/${bookId}/reprocess/chunking`, {
      method: 'POST',
    });
    if (!response.ok) {
      if (response.status === 403) {
        throw new Error("Permission denied: Editor access required");
      }
      throw new Error("Failed to start re-chunking");
    }
  },

  async reprocessEmbedding(bookId: string): Promise<void> {
    const response = await authFetch(`${API_BASE}/books/${bookId}/reprocess/embedding`, {
      method: 'POST',
    });
    if (!response.ok) {
      if (response.status === 403) {
        throw new Error("Permission denied: Editor access required");
      }
      throw new Error("Failed to start re-embedding");
    }
  },


  async reprocessSpellCheck(bookId: string): Promise<void> {
    const response = await authFetch(`${API_BASE}/books/${bookId}/reprocess/spell-check`, {
      method: 'POST',
    });
    if (!response.ok) {
      if (response.status === 403) {
        throw new Error("Permission denied: Editor access required");
      }
      throw new Error("Failed to start re-spell-check");
    }
  },

  async autoCorrectBook(bookId: string): Promise<void> {
    const response = await authFetch(`${API_BASE}/books/${bookId}/auto-correct`, {
      method: 'POST',
    });
    if (!response.ok) {
      if (response.status === 403) {
        throw new Error("Permission denied: Admin access required");
      }
      throw new Error("Failed to start book auto-correction");
    }
  },

  async reprocessGraph(bookId: string, scope: 'fiction' | 'nonfiction'): Promise<void> {
    const response = await authFetch(`${API_BASE}/books/${bookId}/reprocess/graph`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ scope }),
    });
    if (!response.ok) {
      if (response.status === 403) {
        throw new Error("Permission denied: Editor access required");
      }
      throw new Error("Failed to start reprocessing graph");
    }
  },

  async reprocessSummary(bookId: string): Promise<void> {
    const response = await authFetch(`${API_BASE}/books/${bookId}/reprocess/summary`, {
      method: 'POST',
    });
    if (!response.ok) {
      if (response.status === 403) {
        throw new Error("Permission denied: Admin access required");
      }
      throw new Error("Failed to start reprocessing summary");
    }
  },

  async addToDictionary(word: string): Promise<void> {
    const response = await authFetch(`${API_BASE}/spell-check/dictionary`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ word }),
    });
    if (!response.ok) {
      if (response.status === 403) throw new Error("Permission denied: Admin access required");
      throw new Error("Failed to add word to dictionary");
    }
  },

  async retryFailedPages(bookId: string): Promise<{ status: string; count: number }> {
    const response = await authFetch(`${API_BASE}/books/${bookId}/retry-failed`, {
      method: 'POST',
    });
    if (!response.ok) {
      if (response.status === 403) {
        throw new Error("Permission denied: Editor access required");
      }
      const err = await response.json().catch(() => ({}));
      throw new Error(err.detail || "Failed to retry failed pages");
    }
    return response.json();
  },

  async updatePage(bookId: string, pageNum: number, text: string): Promise<void> {
    const response = await authFetch(`${API_BASE}/books/${bookId}/pages/${pageNum}/update`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text })
    });
    if (!response.ok) {
      throw new Error("Failed to update page text");
    }
  },

  async resetPage(bookId: string, pageNum: number): Promise<void> {
    const response = await authFetch(`${API_BASE}/books/${bookId}/pages/${pageNum}/reset`, {
      method: 'POST',
    });
    if (!response.ok) {
      throw new Error("Failed to reset page");
    }
  },

  async saveReadingProgress(bookId: string, pageNumber: number): Promise<void> {
    try {
      await authFetch(`${API_BASE}/bookmarks/progress/${bookId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ page_number: pageNumber }),
      });
    } catch (error) {
      console.error("Failed to save reading progress", error);
    }
  },

  async getReadingProgress(bookId: string): Promise<number | null> {
    try {
      const response = await authFetch(`${API_BASE}/bookmarks/progress/${bookId}`);
      if (!response.ok) return null;
      const data = await response.json();
      return data.pageNumber ?? null;
    } catch (error) {
      console.error("Failed to fetch reading progress", error);
      return null;
    }
  },

  async listReadingProgress(): Promise<ReadingProgressEntry[]> {
    try {
      const response = await authFetch(`${API_BASE}/bookmarks/progress`);
      if (!response.ok) return [];
      const data = await response.json();
      return data.items || [];
    } catch (error) {
      console.error("Failed to fetch reading progress list", error);
      return [];
    }
  },

  async createBookmark(bookId: string, pageNumber: number, name: string, quoteText?: string): Promise<Bookmark> {
    const response = await authFetch(`${API_BASE}/bookmarks/${bookId}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ page_number: pageNumber, name, quote_text: quoteText }),
    });
    if (!response.ok) throw new Error("Failed to create bookmark");
    return response.json();
  },

  async listBookmarks(bookId?: string): Promise<Bookmark[]> {
    try {
      const url = bookId ? `${API_BASE}/bookmarks?book_id=${bookId}` : `${API_BASE}/bookmarks`;
      const response = await authFetch(url);
      if (!response.ok) return [];
      const data = await response.json();
      return data.bookmarks || [];
    } catch (error) {
      console.error("Failed to fetch bookmarks", error);
      return [];
    }
  },

  async renameBookmark(id: string, name: string): Promise<void> {
    const response = await authFetch(`${API_BASE}/bookmarks/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    });
    if (!response.ok) throw new Error("Failed to rename bookmark");
  },

  async deleteBookmark(id: string): Promise<void> {
    const response = await authFetch(`${API_BASE}/bookmarks/${id}`, { method: 'DELETE' });
    if (!response.ok) throw new Error("Failed to delete bookmark");
  },

  async setPageToc(bookId: string, pageNum: number, isToc: boolean): Promise<{ isToc: boolean; contentPageOffset?: number }> {
    const response = await authFetch(`${API_BASE}/books/${bookId}/pages/${pageNum}/toc`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ isToc })
    });
    if (!response.ok) {
      throw new Error("Failed to update page ToC flag");
    }
    return response.json();
  },

  async updateBookMetadata(book_id: string, updates: Partial<Book>): Promise<void> {
    const response = await authFetch(`${API_BASE}/books/${book_id}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(updates)
    });

    if (!response.ok) {
      if (response.status === 403) {
        throw new Error("Permission denied: Editor access required");
      }
      throw new Error("Failed to update book metadata");
    }
  },

  async updateBookCover(bookId: string, file: File): Promise<{ coverUrl: string }> {
    const formData = new FormData();
    formData.append('file', file);

    const response = await authFetch(`${API_BASE}/books/${bookId}/cover`, {
      method: 'POST',
      body: formData,
    });

    if (!response.ok) {
      if (response.status === 403) {
        throw new Error("Permission denied: Editor access required");
      }
      const errorText = await response.text();
      throw new Error(`Upload failed: ${response.status} ${errorText}`);
    }

    return response.json();
  },

  async updateBookTags(bookId: string, tags: string[]): Promise<void> {
    // Legacy support or specific tag update
    return this.updateBookMetadata(bookId, { tags });
  },

  async getSuggestions(q: string): Promise<any[]> {
    try {
      const response = await authFetch(`${API_BASE}/books/suggest?q=${encodeURIComponent(q)}`);
      if (!response.ok) return [];
      const data = await response.json();
      return data.suggestions || [];
    } catch (error) {
      console.error("Failed to fetch suggestions", error);
      return [];
    }
  },

  async getRandomProverb(keywords?: string | string[]): Promise<{ text: string; volume: number; pageNumber: number }> {
    try {
      let url = `${API_BASE}/books/random-proverb`;
      if (keywords) {
        const keywordParam = Array.isArray(keywords) ? keywords.join(',') : keywords;
        url += `?keyword=${encodeURIComponent(keywordParam)}`;
      }
      const response = await authFetch(url);
      if (!response.ok) throw new Error("Failed to fetch proverb");
      return await response.json();
    } catch (error) {
      console.error("Failed to fetch random proverb", error);
      return { text: "كىتاب — بىلىم بۇلىقى.", volume: 1, pageNumber: 1 };
    }
  },

  async getTopCategories(limit: number = 100, sort: string = 'count'): Promise<string[]> {
    try {
      const response = await authFetch(`${API_BASE}/books/top-categories?limit=${limit}&sort=${sort}`);
      if (!response.ok) throw new Error("Failed to fetch categories");
      const data = await response.json();
      return data.categories || [];
    } catch (error) {
      console.error("Failed to fetch categories", error);
      return [];
    }
  },

  async getRecentQuestions(limit: number = 20): Promise<string[]> {
    try {
      const response = await authFetch(`${API_BASE}/chat/recent-questions?limit=${limit}`);
      if (!response.ok) throw new Error("Failed to fetch recent questions");
      const data = await response.json();
      return data.questions || [];
    } catch (error) {
      console.error("Failed to fetch recent questions", error);
      return [];
    }
  },

  async getFeaturedQuestions(limit: number = 20, language?: string): Promise<FeaturedQuestionItem[]> {
    try {
      const langParam = language ? `&language=${encodeURIComponent(language)}` : '';
      const response = await authFetch(`${API_BASE}/questions/featured?limit=${limit}${langParam}`);
      if (!response.ok) throw new Error("Failed to fetch featured questions");
      const data = await response.json();
      if (!Array.isArray(data)) return [];
      return data
        .map((item: unknown): FeaturedQuestionItem | null => {
          if (typeof item === 'string') {
            return { question: item };
          }
          if (item && typeof item === 'object' && typeof (item as any).question === 'string') {
            return {
              id: typeof (item as any).id === 'number' ? (item as any).id : undefined,
              question: (item as any).question,
            };
          }
          return null;
        })
        .filter((item): item is FeaturedQuestionItem => item !== null);
    } catch (error) {
      console.error("Failed to fetch featured questions", error);
      return [];
    }
  },

  async getFeaturedQuestionAnswer(question: string, evalId?: number): Promise<FeaturedQuestionAnswerResponse | null> {
    try {
      const params = new URLSearchParams({ question });
      if (typeof evalId === 'number') {
        params.set('eval_id', String(evalId));
      }
      const response = await authFetch(`${API_BASE}/questions/featured/answer?${params.toString()}`);
      if (!response.ok) return null;
      return await response.json();
    } catch (error) {
      console.error("Failed to fetch featured question answer", error);
      return null;
    }
  },

  async getBookChunksInspector(
    bookId: string,
    params: {
      page?: number | null;
      sectionId?: number | null;
      filterType?: ChunkInspectorFilterType;
      mode?: ChunkInspectorSearchMode;
      q?: string;
      rerank?: boolean;
      skip?: number;
      limit?: number;
    } = {}
  ): Promise<ChunkInspectorResponse> {
    const query = new URLSearchParams();
    if (params.page !== undefined && params.page !== null && params.page >= 1) {
      query.set('page', String(params.page));
    }
    if (params.sectionId !== undefined && params.sectionId !== null) {
      query.set('sectionId', String(params.sectionId));
    }
    if (params.filterType) {
      query.set('filterType', params.filterType);
    }
    if (params.mode) {
      query.set('mode', params.mode);
    }
    if (params.q && params.q.trim()) {
      query.set('q', params.q.trim());
    }
    if (params.rerank) {
      query.set('rerank', 'true');
    }
    if (params.skip !== undefined) {
      query.set('skip', String(params.skip));
    }
    if (params.limit !== undefined) {
      query.set('limit', String(params.limit));
    }
    const qs = query.toString();
    const response = await authFetch(`${API_BASE}/books/${bookId}/chunks${qs ? `?${qs}` : ''}`);
    if (!response.ok) {
      const errText = await response.text();
      throw new Error(errText || `Failed to load chunks (${response.status})`);
    }
    return await response.json();
  },

  async getLibraryShowcase(): Promise<LibraryShowcaseResponse | null> {
    const hydrateBook = (b: any): Book => ({
      ...b,
      pages: b.pages || [],
      uploadDate: new Date(b.uploadDate),
      lastUpdated: b.lastUpdated ? new Date(b.lastUpdated) : null,
    });

    try {
      const response = await authFetch(`${API_BASE}/books/library-showcase`);
      if (!response.ok) return null;
      const data = await response.json();
      return {
        totalBooks: data.totalBooks ?? 0,
        totalReady: data.totalReady ?? 0,
        categories: data.categories || [],
        featured: (data.featured || []).map((item: any) => ({
          ...item,
          book: hydrateBook(item.book),
        })),
        mostViewed: (data.mostViewed || []).map(hydrateBook),
        recentlyAdded: (data.recentlyAdded || []).map(hydrateBook),
        trendingInAi: (data.trendingInAi || []).map((item: any) => ({
          ...item,
          book: hydrateBook(item.book),
        })),
        collections: (data.collections || []).map((col: any) => ({
          ...col,
          previewBooks: (col.previewBooks || []).map(hydrateBook),
        })),
        categoryRows: (data.categoryRows || []).map((row: any) => ({
          ...row,
          books: (row.books || []).map(hydrateBook),
        })),
        quickReads: (data.quickReads || []).map(hydrateBook),
      };
    } catch (error) {
      console.error("Failed to fetch library showcase", error);
      return null;
    }
  },

  async getBookGraph(bookId: string): Promise<{ nodes: BookGraphNode[]; links: any[] }> {
    try {
      const response = await authFetch(`${API_BASE}/books/graph?book_id=${encodeURIComponent(bookId)}`);
      if (!response.ok) return { nodes: [], links: [] };
      const data = await response.json();
      return {
        nodes: Array.isArray(data.nodes) ? data.nodes : [],
        links: Array.isArray(data.links) ? data.links : [],
      };
    } catch (error) {
      console.error("Failed to fetch book graph", error);
      return { nodes: [], links: [] };
    }
  }
};
