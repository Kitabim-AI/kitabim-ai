import { components } from './api-types';

export type ErrorEventSchema = components['schemas']['ErrorEvent'];
export interface ErrorEvent extends Omit<ErrorEventSchema, 'ts' | 'context'> {
  ts: string | Date;
  context?: Record<string, unknown>;
}

export type ExtractionResultSchema = components['schemas']['ExtractionResult'];
export interface ExtractionResult extends Omit<ExtractionResultSchema, 'status' | 'pipelineStep' | 'milestone' | 'contentPageNumber'> {
  status: 'pending' | 'ocr_processing' | 'ocr_done' | 'indexing' | 'indexed' | 'error';
  pipelineStep?: 'ocr' | 'chunking' | 'embedding' | null;
  milestone?: 'idle' | 'running' | 'succeeded' | 'failed' | null;
  detectedPageNumber?: number | null;
  detected_page_number?: number | null;
  contentPageNumber?: string | number | null;
  content_page_number?: string | number | null;
  contentPageNumberManual?: boolean;
  content_page_number_manual?: boolean;
  displayPageNumber?: string | null;
  display_page_number?: string | null;
}

export type BookSchema = components['schemas']['Book'];
export interface Book extends Omit<
  BookSchema,
  | 'uploadDate'
  | 'lastUpdated'
  | 'lastError'
  | 'pages'
  | 'status'
  | 'visibility'
  | 'pipelineStep'
  | 'ocrMilestone'
  | 'structureMilestone'
  | 'chunkingMilestone'
  | 'embeddingMilestone'
  | 'spellCheckMilestone'
> {
  uploadDate: Date;
  lastUpdated: Date | null;
  lastError?: ErrorEvent | null;
  pages: ExtractionResult[];
  ocrVersion?: number;
  ocr_version?: number;
  titleEn?: string | null;
  authorEn?: string | null;
  contentPageOffset?: number;
  content_page_offset?: number;
  contentPageMap?: Record<string, number> | null;
  content_page_map?: Record<string, number> | null;
  status: 'pending' | 'ocr_processing' | 'ocr_done' | 'indexing' | 'ready' | 'error';
  visibility?: 'public' | 'private';
  pipelineStep?: 'ocr' | 'structure' | 'chunking' | 'embedding' | 'spell_check' | 'ready' | null;
  ocrMilestone?: 'idle' | 'in_progress' | 'complete' | 'partial_failure' | 'failed';
  structureMilestone?: 'idle' | 'in_progress' | 'complete' | 'partial_failure' | 'failed';
  chunkingMilestone?: 'idle' | 'in_progress' | 'complete' | 'partial_failure' | 'failed';
  embeddingMilestone?: 'idle' | 'in_progress' | 'complete' | 'partial_failure' | 'failed';
  spellCheckMilestone?: 'idle' | 'in_progress' | 'complete' | 'partial_failure' | 'failed';
  autoCorrectMilestone?: 'idle' | 'in_progress' | 'complete' | 'partial_failure' | 'failed';
  auto_correct_milestone?: 'idle' | 'in_progress' | 'complete' | 'partial_failure' | 'failed';
}

export type PaginatedBooksSchema = components['schemas']['PaginatedBooks'];
export interface PaginatedBooks extends Omit<PaginatedBooksSchema, 'books'> {
  books: Book[];
}

export interface Message {
  /** Persisted ConversationMessage.id when saved on the backend. */
  id?: string;
  role: 'user' | 'model';
  text: string;
  characterId?: string;
  /** The RAGEvaluation DB id returned in the SSE done event. Used for feedback. */
  evalId?: number;
  /** User thumbs rating once submitted ('positive' | 'negative'). */
  feedback?: 'positive' | 'negative';
  /** Whether the message is a degraded/partial response due to a tool failure */
  partialResult?: boolean;
  /** Estimated LLM token usage/cost for this turn, from the SSE done event. */
  cost?: {
    inputTokens: number;
    outputTokens: number;
    costUsd: number;
    ttsInputTokens?: number;
    ttsOutputTokens?: number;
    ttsCostUsd?: number;
  };
}

export interface TtsUsageStatus {
  usage: number;
  limit: number | null;
  hasReachedLimit: boolean;
}

export interface Conversation {
  id: string;
  userId: string;
  bookId?: string | null;
  bookTitle?: string | null;
  bookTitleEn?: string | null;
  isGlobal: boolean;
  title?: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface ConversationMessage {
  id: string;
  conversationId: string;
  role: 'user' | 'model';
  content: string;
  agentSteps?: Record<string, unknown> | null;
  usedBookIds?: string[] | Record<string, unknown> | null;
  currentPage?: number | null;
  evalId?: number | null;
  cost?: {
    inputTokens: number;
    outputTokens: number;
    costUsd: number;
    ttsInputTokens?: number;
    ttsOutputTokens?: number;
    ttsCostUsd?: number;
  } | null;
  feedback?: 'positive' | 'negative' | null;
  createdAt: string;
}

export interface FeaturedQuestionItem {
  id?: number;
  question: string;
}

export interface FeaturedQuestionAnswerResponse {
  cached: boolean;
  evalId?: number | null;
  question: string;
  answer?: string | null;
  usedBookIds?: string[];
  cost?: {
    inputTokens: number;
    outputTokens: number;
    costUsd: number;
    ttsInputTokens?: number;
    ttsOutputTokens?: number;
    ttsCostUsd?: number;
  } | null;
}

export interface ChatRequest {
  question: string;
  bookId?: string;
  isGlobal?: boolean;
  history?: Message[];
  currentPage?: number;
  characterId?: string;
  conversationId?: string;
  fromSampleQuestion?: boolean;
  sampleEvalId?: number;
}

export interface Bookmark {
  id: string;
  bookId: string;
  bookTitle: string | null;
  bookTitleEn?: string | null;
  pageNumber: number;
  name: string;
  quoteText: string | null;
  createdAt: string;
}

export interface ReadingProgressEntry {
  bookId: string;
  bookTitle: string | null;
  bookTitleEn?: string | null;
  bookAuthor?: string | null;
  bookAuthorEn?: string | null;
  bookVolume?: number | null;
  bookTotalPages?: number | null;
  bookCategories?: string[];
  bookReadCount?: number | null;
  bookCoverUrl: string | null;
  pageNumber: number;
  updatedAt: string;
}

export type ChunkInspectorFilterType = 'all' | 'cross_page' | 'unembedded' | 'short' | 'oversized';
export type ChunkInspectorSearchMode = 'semantic' | 'text';

export interface ChunkInspectorSection {
  id: number;
  parentId: number | null;
  sectionIndex: number;
  level: number;
  sectionType: string;
  source: string | null;
  title: string;
  startPage: number;
  endPage: number;
  chunkCount: number;
}

export interface ChunkInspectorItem {
  id: number;
  chunkIndex: number;
  pageNumber: number;
  endPageNumber: number;
  contentPageNumber: string | null;
  endContentPageNumber: string | null;
  sectionId: number | null;
  sectionTitle: string | null;
  text: string;
  charCount: number;
  textHash: string | null;
  hasEmbedding: boolean;
  embeddingPrefix: string | null;
  overlapPrefix: string | null;
  similarity: number | null;
  rerankRank?: number | null;
  rerankDropped?: boolean;
}

export interface ChunkInspectorStats {
  totalChunks: number;
  embeddedChunks: number;
  unembeddedChunks: number;
  crossPageChunks: number;
  shortChunks: number;
  oversizedChunks: number;
  sectionsCount: number;
}

export interface ChunkInspectorResponse {
  bookId: string;
  bookTitle: string;
  contentPageOffset: number;
  ragThreshold: number;
  reranked?: boolean;
  rerankSelectedCount?: number;
  stats: ChunkInspectorStats;
  sections: ChunkInspectorSection[];
  totalMatching: number;
  chunks: ChunkInspectorItem[];
}

export interface LibraryCategoryCount {
  name: string;
  count: number;
}

export interface FeaturedBookSpotlight {
  book: Book;
  synopsis: string;
  synopsisEn?: string | null;
  sampleQuestion?: string | null;
  sampleEvalId?: number | null;
}

export interface BookStoredAnswerResponse {
  evalId: number;
  question: string;
  answer: string;
  cost?: {
    inputTokens?: number;
    outputTokens?: number;
    costUsd?: number;
  } | null;
}

export interface AiTrendingBookItem {
  book: Book;
  question: string;
  questionCount: number;
  evalId?: number | null;
}

export interface CuratedCollectionItem {
  id: string;
  kind: 'series' | 'author';
  title: string;
  subtitle: string;
  filterQuery: string;
  totalCount: number;
  previewBooks: Book[];
}

export interface CategoryShelfRow {
  category: string;
  totalCount: number;
  books: Book[];
}

export interface LibraryShowcaseResponse {
  totalBooks: number;
  totalReady: number;
  categories: LibraryCategoryCount[];
  featured: FeaturedBookSpotlight[];
  mostViewed: Book[];
  recentlyAdded: Book[];
  trendingInAi: AiTrendingBookItem[];
  collections: CuratedCollectionItem[];
  categoryRows: CategoryShelfRow[];
  quickReads: Book[];
}

export interface BookGraphNode {
  id: string;
  label: string;
  type?: string | null;
  context_summary?: string | null;
}

