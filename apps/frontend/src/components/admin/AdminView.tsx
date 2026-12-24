import { BookOpen, BookOpenCheck, Cuboid, Database, Edit2, Globe, Hash, ListTree, MoreVertical, Network, RefreshCw, Save, ScanText, Scissors, Search, Shield, Sparkles, TableOfContents, User, Wand2, X } from 'lucide-react';
import React, { useEffect, useRef, useState } from 'react';
import { useAppContext } from '../../context/AppContext';
import { useI18n } from '../../i18n/I18nContext';
import { authFetch } from '../../services/authService';
import { PersistenceService } from '../../services/persistenceService';
import { getBookDisplayAuthor, getBookDisplayTitle } from '../../utils/bookLocalization';
import { ActionMenu } from './ActionMenu';
import { TagEditor } from './TagEditor';

import {
  ADMIN_PIPELINE_STEPS,
  MILESTONE_FIELD_BY_STEP,
  PAGE_LEVEL_MILESTONE_STEPS,
  PIPELINE_STEP,
} from '../../constants/milestones';

const getStatusTextColor = (step: string | null) => {
  if (!step) return 'text-slate-400';
  switch (step.toLowerCase()) {
    case PIPELINE_STEP.READY: return 'text-emerald-600 font-bold';
    case PIPELINE_STEP.EMBEDDING: return 'text-orange-600 font-bold';
    case PIPELINE_STEP.SPELL_CHECK: return 'text-purple-600 font-bold';
    case PIPELINE_STEP.CHUNKING: return 'text-indigo-600 font-bold';
    case PIPELINE_STEP.STRUCTURE: return 'text-cyan-600 font-bold';
    case PIPELINE_STEP.OCR: return 'text-blue-600 font-bold';
    case PIPELINE_STEP.ERROR: return 'text-red-500 font-bold';
    default: return 'text-slate-400';
  }
};

const getStat = (stats: any, key: string): number => {
  if (!stats) return 0;
  if (typeof stats[key] === 'number') return stats[key];
  // Convert snake_case to camelCase (e.g., spell_check_active -> spellCheckActive)
  const camelKey = key.replace(/_([a-z])/g, (_, letter) => letter.toUpperCase());
  if (typeof stats[camelKey] === 'number') return stats[camelKey];
  return 0;
};

const getPipelineIconClass = (
  book: any,
  stepKey: string,
  isCompleteParam: boolean,
  isFailedParam: boolean
) => {
  const doneCount = getStat(book.pipelineStats, stepKey);
  const activeCount = getStat(book.pipelineStats, `${stepKey}_active`);
  const failedCount = getStat(book.pipelineStats, `${stepKey}_failed`);
  const total = book.totalPages || 0;

  // For page-level steps, use the aggregate counts to determine if finished
  const isPageLevel = PAGE_LEVEL_MILESTONE_STEPS.includes(stepKey as typeof PAGE_LEVEL_MILESTONE_STEPS[number]);

  // Special case: Summary, Graph, Auto-Correct, and Structure are book-level milestones
  const acMilestone = book.autoCorrectMilestone || book.auto_correct_milestone || 'idle';
  const isComplete = stepKey === 'summary'
    ? !!book.hasSummary
    : stepKey === 'graph'
      ? !!(book.hasGraph || book.has_graph)
      : stepKey === 'auto_correct'
        ? acMilestone === 'complete'
        : stepKey === 'structure'
          ? book.structureMilestone === 'complete' || book.structure_milestone === 'complete' || book.status === 'ready'
          : isPageLevel
            ? (total > 0 && doneCount + failedCount === total)
            : isCompleteParam;

  const isFailed = stepKey === 'auto_correct'
    ? acMilestone === 'failed'
    : stepKey === 'structure'
      ? (book.structureMilestone === 'failed' || book.structure_milestone === 'failed')
      : isPageLevel
        ? failedCount > 0
        : isFailedParam;

  // A step is considered "In Progress" (orange/blinking) if:
  // 1. It's not complete AND
  // 2. It has either started (doneCount > 0) or is currently being worked on (activeCount > 0)
  const isInProgress = !isComplete && (
    stepKey === 'auto_correct'
      ? acMilestone === 'in_progress'
      : stepKey === 'structure'
        ? (book.structureMilestone === 'in_progress' || book.structure_milestone === 'in_progress')
        : (doneCount > 0 || activeCount > 0)
  );

  // Order matters: In Progress (blinking) takes precedence over a partial error
  // so the user sees it's still moving even if some pages failed.
  if (isInProgress) return 'text-[#FF9800] animate-pulse drop-shadow-[0_0_8px_rgba(255,152,0,0.4)]';
  if (isFailed) return 'text-red-500';
  if (isComplete) return 'text-emerald-500';
  return 'text-slate-300';
};

const MANDATORY_PIPELINE_STEPS = [PIPELINE_STEP.OCR, PIPELINE_STEP.STRUCTURE, PIPELINE_STEP.CHUNKING, PIPELINE_STEP.EMBEDDING] as const;

const getMilestoneColor = (book: any, stepKey: string) => {
  const milestoneField = MILESTONE_FIELD_BY_STEP[stepKey as keyof typeof MILESTONE_FIELD_BY_STEP];
  if (!milestoneField) return 'text-slate-300';

  if (stepKey === PIPELINE_STEP.SUMMARY) {
    return book.hasSummary ? 'text-emerald-500' : 'text-slate-300';
  }
  if (stepKey === PIPELINE_STEP.GRAPH) {
    return (book.hasGraph || book.has_graph) ? 'text-emerald-500' : 'text-slate-300';
  }

  const milestone = book[milestoneField];

  // For mandatory steps (OCR, Chunking, Embedding) on a ready book:
  // book.status === 'ready' guarantees these steps are terminal. If the DB field
  // still shows 'idle' or 'in_progress', it is stale denormalized data.
  if (MANDATORY_PIPELINE_STEPS.includes(stepKey as typeof MANDATORY_PIPELINE_STEPS[number]) && book.status === 'ready') {
    if (!milestone || milestone === 'idle' || milestone === 'in_progress') {
      return 'text-emerald-500';
    }
  }

  switch (milestone) {
    case 'complete':
      return 'text-emerald-500';
    case 'partial_failure':
      return 'text-yellow-500';
    case 'failed':
      return 'text-red-500';
    case 'in_progress':
      return 'text-[#FF9800] animate-pulse drop-shadow-[0_0_8px_rgba(255,152,0,0.4)]';
    case 'idle':
    default:
      return 'text-slate-300';
  }
};

const isBookReadable = (book: any): boolean => {
  // A book is readable if OCR has started (not idle) or if status is ready
  // This replaces the old check: !book.pipelineStep && book.status === 'pending'
  return book.status === PIPELINE_STEP.READY ||
         book.ocrMilestone !== 'idle' ||
         (book.status !== 'pending');
};

export const AdminView: React.FC = () => {
  const [spellCheckEnabled, setSpellCheckEnabled] = React.useState(true);
  const [knownCategories, setKnownCategories] = React.useState<string[]>([]);
  const {
    books,
    totalBooks,
    bookActions,
    loaderRef,
    isLoadingMoreShelf: isLoadingMore,
    hasMoreShelf: hasMore,
    loadMoreShelf: loadMore,
    isLoading: isInitialLoading,
    searchQuery,
    setSearchQuery,
    selectedCategory,
    setSelectedCategory
  } = useAppContext();
  const { t, language, dir } = useI18n();
  const effectiveDir = dir ?? (language === 'en' ? 'ltr' : 'rtl');
  const isRtl = effectiveDir === 'rtl';

  const [activeMenuId, setActiveMenuId] = useState<string | null>(null);
  const [menuAnchorRect, setMenuAnchorRect] = useState<DOMRect | null>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const [localSearch, setLocalSearch] = useState(searchQuery);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const timer = setTimeout(() => {
      inputRef.current?.focus();
    }, 50);
    return () => clearTimeout(timer);
  }, []);

  // Debounce: update global search query after 500ms
  useEffect(() => {
    const timer = setTimeout(() => {
      if (localSearch !== searchQuery) {
        setSearchQuery(localSearch);
      }
    }, 500);
    return () => clearTimeout(timer);
  }, [localSearch, searchQuery, setSearchQuery]);

  // Sync local search when global search is changed externally
  useEffect(() => {
    setLocalSearch(searchQuery);
  }, [searchQuery]);

  useEffect(() => {
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0].isIntersecting && !isInitialLoading && hasMore && !isLoadingMore) {
          loadMore();
        }
      },
      { threshold: 0.1, rootMargin: '1200px' }
    );

    if (loaderRef.current) observer.observe(loaderRef.current);
    return () => observer.disconnect();
  }, [hasMore, isLoadingMore, loadMore, loaderRef, isInitialLoading]);

  // Row editing state
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editData, setEditData] = useState<{
    title: string;
    author: string;
    volume: string;
    contentPageOffset: string;
    categories: string[];
    tempCategory: string;
  } | null>(null);

  // Lazy loading stats state (cached on hover for performance)
  // Cache key: `${bookId}:${step}` for per-step caching
  const [detailedStats, setDetailedStats] = useState<Record<string, any>>({});
  const [loadingStats, setLoadingStats] = useState<Record<string, boolean>>({});

  const fetchBookStats = async (bookId: string, step: string) => {
    const cacheKey = `${bookId}:${step}`;

    // Skip if already loaded or currently loading
    if (detailedStats[cacheKey] || loadingStats[cacheKey]) return;

    setLoadingStats(prev => ({ ...prev, [cacheKey]: true }));
    try {
      const res = await authFetch(`/api/books/${bookId}/pipeline-stats?step=${step}`);
      if (res.ok) {
        const data = await res.json();
        setDetailedStats(prev => ({ ...prev, [cacheKey]: data }));
      }
    } catch (err) {
      console.error('Failed to fetch book stats:', err);
    } finally {
      setLoadingStats(prev => ({ ...prev, [cacheKey]: false }));
    }
  };
  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        setActiveMenuId(null);
        setMenuAnchorRect(null);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    
    // Fetch system configurations
    const fetchConfigs = async () => {
      try {
        const res = await authFetch('/api/system-configs/spell_check_enabled');
        if (res.ok) {
          const data = await res.json();
          setSpellCheckEnabled(data.value === 'true');
        }
      } catch (err) {
        console.error('Failed to fetch spell check config:', err);
      }
    };
    fetchConfigs();

    // Fetch existing categories across all books for tag autocomplete
    let cancelled = false;
    if (typeof PersistenceService.getTopCategories === 'function') {
      PersistenceService.getTopCategories(200, 'count')
        .then(cats => {
          if (!cancelled && Array.isArray(cats)) {
            setKnownCategories(cats);
          }
        })
        .catch(() => { /* fallback to categories visible in loaded books */ });
    }

    return () => {
      cancelled = true;
      document.removeEventListener('mousedown', handleClickOutside);
    };
  }, []);

  // Merge API categories (frequency-ordered) with any categories already on loaded books
  const allCategorySuggestions = React.useMemo(() => {
    const seen = new Set<string>();
    const merged: string[] = [];
    const add = (cat: string) => {
      const cleaned = cat.replace(/[\u200B-\u200D\uFEFF]/g, '').trim();
      if (cleaned && !seen.has(cleaned)) {
        seen.add(cleaned);
        merged.push(cleaned);
      }
    };
    knownCategories.forEach(add);
    books.forEach(b => (b.categories || []).forEach(add));
    return merged;
  }, [knownCategories, books]);

  const handleEditRow = (book: any) => {
    setEditingId(book.id);
    setEditData({
      title: book.title || '',
      author: book.author || '',
      volume: book.volume?.toString() || '',
      contentPageOffset: (book.contentPageOffset ?? book.content_page_offset ?? 0).toString(),
      categories: book.categories || [],
      tempCategory: ''
    });
  };

  const handleSaveRow = async (id: string | null) => {
    if (!id || !editData) return;

    const volumeValue = editData.volume.toString().trim();
    let volume: number | null = null;
    if (volumeValue.length > 0) {
      volume = parseInt(volumeValue, 10);
      if (isNaN(volume)) volume = null;
    }

    const offsetValue = editData.contentPageOffset.toString().trim();
    let contentPageOffset = parseInt(offsetValue, 10);
    if (isNaN(contentPageOffset)) contentPageOffset = 0;

    // Capture the latest temp category and existing categories
    const currentTemp = editData.tempCategory.trim();
    const currentCategories = [...editData.categories];

    // Add pending category if there's text in the input and it's not already added
    if (currentTemp && !currentCategories.includes(currentTemp)) {
      currentCategories.push(currentTemp);
    }

    const success = await bookActions.handleSaveBookRow(id, {
      title: editData.title.trim(),
      author: editData.author.trim(),
      volume,
      contentPageOffset,
      categories: currentCategories
    });

    if (success) {
      if (currentCategories.length > 0) {
        setKnownCategories(prev => {
          const seen = new Set(prev);
          const next = [...prev];
          for (const cat of currentCategories) {
            if (!seen.has(cat)) {
              seen.add(cat);
              next.push(cat);
            }
          }
          return next;
        });
      }
      setEditingId(null);
      setEditData(null);
    }
  };

  const handleCancelEdit = () => {
    setEditingId(null);
    setEditData(null);
  };

  return (
    <div className="space-y-8 animate-fade-in" lang={language}>


      {/* Search and Filters Bar */}
      <div className="flex flex-col-reverse md:flex-row gap-3 md:gap-4">
        <div className="relative flex-1 lg:flex-none lg:w-[30%] group">
          <div className="absolute inset-y-0 start-4 flex items-center pointer-events-none text-[#0369a1] dark:text-[#38bdf8] transition-colors">
            {(isInitialLoading || isLoadingMore) && localSearch ? (
              <RefreshCw size={18} strokeWidth={3} className="animate-spin" />
            ) : (
              <Search size={18} strokeWidth={3} />
            )}
          </div>
          <input
            type="text"
            value={localSearch}
            onChange={(e) => setLocalSearch(e.target.value)}
            ref={inputRef}
            placeholder={t('admin.searchPlaceholder')}
            dir={effectiveDir}
            className="w-full ps-12 pe-12 py-2.5 md:py-3 bg-white dark:bg-slate-900 border-2 border-[#0369a1]/10 dark:border-[#38bdf8]/10 rounded-2xl outline-none focus:border-[#0369a1] dark:focus:border-[#38bdf8] transition-all uyghur-text text-slate-800 dark:text-slate-100 placeholder:text-slate-400 dark:placeholder:text-slate-500 shadow-sm text-base"
          />
          {localSearch && (
            <button
              onClick={() => { setLocalSearch(''); setSearchQuery(''); }}
              className="absolute inset-y-0 end-4 flex items-center text-[#94a3b8] hover:text-[#0369a1] dark:hover:text-[#38bdf8] transition-colors active:scale-95"
            >
              <X size={16} strokeWidth={3} />
            </button>
          )}
        </div>

        <div className="flex items-center gap-2 text-[12px] md:text-[14px] font-normal text-[#0369a1] dark:text-[#38bdf8] bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 px-3 md:px-4 py-2 md:py-2.5 rounded-full border border-[#0369a1]/20 dark:border-[#38bdf8]/20 shadow-sm whitespace-nowrap self-end md:self-auto md:ms-auto">
          <TableOfContents size={12} className="md:w-[14px] md:h-[14px]" />
          {t('chat.libraryBookCount', { count: totalBooks })}
        </div>
      </div>



      {(bookActions.isCheckingGlobal || (isInitialLoading && books.length === 0)) && (
        <div className="p-20 flex flex-col items-center justify-center text-center z-50">
          <Database className="w-16 h-16 text-[#0369a1] dark:text-[#38bdf8] mb-6 animate-bounce" />
          <h3 className="text-xl font-normal text-[#1a1a1a] dark:text-slate-100">{t('common.loading')}</h3>
        </div>
      )}

      {(!bookActions.isCheckingGlobal && !isInitialLoading && books.length === 0) && (
        <div className="glass-panel p-20 flex flex-col items-center justify-center text-center">
          <Database className="w-16 h-16 text-[#94a3b8] dark:text-slate-600 mb-6" />
          <h3 className="text-xl font-normal text-[#1a1a1a] dark:text-slate-100">{t(searchQuery ? 'admin.table.noResults' : 'admin.table.noBooks')}</h3>
          <p className="text-slate-500 dark:text-slate-400 font-normal">{t(searchQuery ? 'admin.table.tryDifferent' : 'admin.table.uploadFirst')}</p>
        </div>
      )}

      {!bookActions.isCheckingGlobal && books.length > 0 && (
        <div className="glass-panel dark:bg-slate-900/60 overflow-hidden rounded-[16px] md:rounded-[24px] p-0 shadow-xl border border-[#0369a1]/10 dark:border-slate-800">
          <div className="overflow-x-auto custom-scrollbar">
            <table className="w-full text-start lg:min-w-[900px]" dir={effectiveDir}>
              <thead>
                <tr className="bg-[#0369a1]/5 dark:bg-[#38bdf8]/5 border-b border-[#0369a1]/10 dark:border-slate-800 text-[12px] md:text-[14px] lg:text-[16px] font-normal text-[#0369a1] dark:text-[#38bdf8] uppercase">
                  <th className="px-3 md:px-6 py-3 md:py-5 text-start font-normal">{t('admin.table.bookName')}</th>
                  <th className="hidden lg:table-cell px-3 md:px-6 py-3 md:py-5 w-20 md:w-28 text-start font-normal">{t('book.volumeLabel') || t('admin.table.pageCount')}</th>
                  <th className="hidden lg:table-cell px-3 md:px-6 py-3 md:py-5 w-40 md:w-52 text-start font-normal">{t('admin.table.author')}</th>
                  <th className="hidden lg:table-cell px-3 md:px-6 py-3 md:py-5 w-40 md:w-52 text-start font-normal">{t('admin.table.category')}</th>
                  <th className="hidden md:table-cell px-3 md:px-6 py-3 md:py-5 text-start font-normal">{t('admin.table.progress')}</th>
                  <th className="px-3 md:px-6 py-3 md:py-5 text-end font-normal">{t('admin.table.actions')}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#75C5F0]/5 dark:divide-slate-800/30">
                {books.map(book => {
                  const isEditing = editingId === book.id;
                  return (
                    <tr key={book.id} className={`hover:bg-[#e8f4f8]/20 dark:hover:bg-[#38bdf8]/5 transition-colors group/row ${isEditing ? 'bg-[#0369a1]/5 dark:bg-[#38bdf8]/5' : ''}`}>
                      <td className={`px-3 md:px-6 py-4 md:py-6 font-uyghur ${isEditing ? 'align-top' : ''}`}>
                        <div className="flex items-center gap-2 md:gap-4">
                          <button
                            onClick={() => bookActions.openReader(book)}
                            disabled={!isBookReadable(book) || isEditing}
                            className={`p-2 md:p-3 rounded-xl transition-all shadow-sm active:scale-90 ${!isBookReadable(book) || isEditing
                              ? 'bg-slate-100 dark:bg-slate-800 text-slate-300 dark:text-slate-600 cursor-not-allowed'
                              : 'bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8] hover:bg-[#0369a1] dark:hover:bg-[#38bdf8] hover:text-white dark:hover:text-slate-950 group-hover/row:scale-110'
                              }`}
                            title={t('admin.table.view')}
                          >
                            <BookOpen size={18} strokeWidth={2.5} className="md:w-5 md:h-5" />
                          </button>
                          {isEditing ? (
                            <div className="flex-1 min-w-[200px]">
                              <input
                                autoFocus
                                type="text"
                                value={editData?.title}
                                onChange={e => setEditData(prev => prev ? { ...prev, title: e.target.value } : null)}
                                onKeyDown={e => e.key === 'Enter' && handleSaveRow(book.id)}
                                className="px-3 md:px-4 py-1.5 md:py-2 text-[14px] md:text-[16px] border-2 border-[#0369a1] dark:border-[#38bdf8] rounded-xl bg-white dark:bg-slate-950 text-slate-800 dark:text-slate-100 w-full outline-none focus:ring-4 focus:ring-[#0369a1]/10 dark:focus:ring-[#38bdf8]/10 transition-all font-black"
                                placeholder={t('admin.table.bookName')}
                              />
                            </div>
                          ) : (
                            <button
                              onClick={(e) => {
                                e.preventDefault();
                                e.stopPropagation();
                                if (!isBookReadable(book) && !isEditing) return;
                                bookActions.openReader(book);
                              }}
                              className={`text-start group/title transition-all duration-300 block ${isBookReadable(book) && !isEditing ? (isRtl ? 'cursor-pointer hover:translate-x-[-4px]' : 'cursor-pointer hover:translate-x-[4px]') : 'cursor-default'}`}
                              disabled={!isBookReadable(book) || isEditing}
                            >
                              <span className={`font-black text-[14px] md:text-[16px] lg:text-[18px] transition-colors block ${isBookReadable(book) && !isEditing ? 'text-[#1a1a1a] dark:text-slate-100 group-hover/title:text-[#0369a1] dark:group-hover/title:text-[#38bdf8]' : 'text-slate-400'}`}>
                                <bdi dir="auto">{getBookDisplayTitle(book, language)}</bdi>
                                {book.volume !== null && (
                                  <span className="lg:hidden text-[#0369a1] dark:text-[#38bdf8] ms-2">
                                    {' '}{t('book.volume', { volume: book.volume })}
                                  </span>
                                )}
                              </span>
                              <div className="text-[10px] md:text-[12px] font-bold text-slate-450 mt-0.5" dir={effectiveDir}>{t('book.pagesCount', { count: book.totalPages || 0 })}</div>
                              
                              {/* Mobile Pipeline Progress */}
                              <div className="flex md:hidden items-center gap-1.5 mt-2">
                                {[
                                  { key: PIPELINE_STEP.OCR, icon: ScanText },
                                  { key: PIPELINE_STEP.STRUCTURE, icon: ListTree },
                                  { key: PIPELINE_STEP.CHUNKING, icon: Scissors },
                                  { key: PIPELINE_STEP.EMBEDDING, icon: Cuboid },
                                  { key: PIPELINE_STEP.SUMMARY, icon: Wand2 },
                                  { key: PIPELINE_STEP.SPELL_CHECK, icon: BookOpenCheck },
                                  { key: PIPELINE_STEP.AUTO_CORRECT, icon: Sparkles },
                                  { key: PIPELINE_STEP.GRAPH, icon: Network }
                                ].map(({ key, icon: Icon }) => {
                                  // Use the same refined color logic as desktop view
                                  const colorClass = (book.pipelineStats && (book.pipelineStats[key] !== undefined || book.pipelineStats[`${key}_active`] !== undefined))
                                    ? getPipelineIconClass(book, key, false, false)
                                    : getMilestoneColor(book, key);
                                  
                                  return <Icon key={key} size={14} className={`${colorClass} transition-colors duration-300`} />;
                                })}
                              </div>
                            </button>
                          )}
                        </div>
                      </td>
                      <td className={`hidden lg:table-cell px-3 md:px-6 py-4 md:py-6 text-center ${isEditing ? 'align-top' : ''}`}>
                        {isEditing ? (
                          <input
                            type="number"
                            value={editData?.volume}
                            onChange={e => setEditData(prev => prev ? { ...prev, volume: e.target.value } : null)}
                            onKeyDown={e => e.key === 'Enter' && handleSaveRow(book.id)}
                            className="no-spinner px-2 md:px-3 py-1.5 md:py-2 border-2 border-[#0369a1] dark:border-[#38bdf8] rounded-xl bg-white dark:bg-slate-950 text-slate-800 dark:text-slate-100 w-16 md:w-20 outline-none text-center font-black text-sm md:text-base"
                          />
                        ) : (
                          <div className="p-1 md:p-2 text-[14px] md:text-[16px] font-black text-[#1a1a1a] dark:text-slate-100">
                            {book.volume !== null ? t('book.volume', { volume: book.volume }) : <Hash size={12} className="mx-auto text-slate-200 dark:text-slate-700 md:w-[14px] md:h-[14px]" />}
                          </div>
                        )}
                      </td>
                      <td className={`hidden lg:table-cell px-3 md:px-6 py-4 md:py-6 ${isEditing ? 'align-top' : ''}`}>
                        {isEditing ? (
                          <input
                            type="text"
                            value={editData?.author}
                            onChange={e => setEditData(prev => prev ? { ...prev, author: e.target.value } : null)}
                            onKeyDown={e => e.key === 'Enter' && handleSaveRow(book.id)}
                            className="px-3 md:px-4 py-1.5 md:py-2 text-[14px] md:text-[16px] border-2 border-[#0369a1] dark:border-[#38bdf8] rounded-xl bg-white dark:bg-slate-950 text-slate-800 dark:text-slate-100 w-full outline-none font-normal"
                            placeholder={t('admin.table.author')}
                          />
                        ) : (
                          <div className="p-1 md:p-2 text-[14px] md:text-[16px] font-normal text-[#1a1a1a] dark:text-slate-100">
                            {getBookDisplayAuthor(book, language) ? <bdi dir="auto">{getBookDisplayAuthor(book, language)}</bdi> : <User size={12} className="text-slate-200 dark:text-slate-700 md:w-[14px] md:h-[14px]" />}
                          </div>
                        )}
                      </td>
                      <td className={`hidden lg:table-cell px-3 md:px-6 py-4 md:py-6 ${isEditing ? 'align-top' : ''}`}>
                        <TagEditor
                          isOpen={isEditing}
                          onSave={() => handleSaveRow(book.id)}
                          items={editData?.categories || []}
                          tempValue={editData?.tempCategory || ''}
                          onTempValueChange={(val) => setEditData(prev => prev ? { ...prev, tempCategory: val } : null)}
                          onAddItem={(val) => {
                            if (editData && val && !editData.categories.includes(val)) {
                              setEditData(prev => prev ? { ...prev, categories: [...prev.categories, val], tempCategory: '' } : null);
                            }
                          }}
                          onRemoveItem={(idx) => setEditData(prev => prev ? { ...prev, categories: prev.categories.filter((_, i) => i !== idx) } : null)}
                          onClose={handleCancelEdit}
                          existingItems={book.categories || []}
                          suggestedCategories={allCategorySuggestions}
                          placeholder={t('admin.categories.add')}
                          hideActions={true}
                        />
                      </td>
                      <td className={`hidden md:table-cell px-3 md:px-6 py-4 md:py-6 ${isEditing ? 'align-top' : ''}`}>
                        <div className="flex flex-col gap-1.5 min-w-[120px] md:min-w-[150px]">
                          <div className="flex items-center gap-2.5">
                            {/* Baseline Pipeline Icons with Lazy Loading Tooltips */}
                             {[
                              { ...ADMIN_PIPELINE_STEPS[0], icon: ScanText },
                              { ...ADMIN_PIPELINE_STEPS[1], icon: ListTree },
                              { ...ADMIN_PIPELINE_STEPS[2], icon: Scissors },
                              { ...ADMIN_PIPELINE_STEPS[3], icon: Cuboid },
                              { ...ADMIN_PIPELINE_STEPS[4], icon: Wand2 },
                              { ...ADMIN_PIPELINE_STEPS[5], icon: BookOpenCheck },
                              { ...ADMIN_PIPELINE_STEPS[6], icon: Sparkles },
                              { ...ADMIN_PIPELINE_STEPS[7], icon: Network }
                            ].map(({ key, icon: Icon, label }) => {
                              const cacheKey = `${book.id}:${key}`;
                              const stats = detailedStats[cacheKey];
                              const isLoading = loadingStats[cacheKey];
                              const isLoaded = !!stats;

                              const colorClass = isLoaded
                                ? getPipelineIconClass(
                                    { ...book, pipelineStats: stats.pipeline_stats, hasSummary: stats.has_summary, hasGraph: stats.has_graph, autoCorrectMilestone: stats.auto_correct_milestone || book.autoCorrectMilestone, totalPages: stats.total_pages },
                                    key,
                                    false, // handled inside getPipelineIconClass for page levels
                                    false  // handled inside getPipelineIconClass for page levels
                                  )
                                : (book.pipelineStats && (book.pipelineStats[key] !== undefined || book.pipelineStats[`${key}_active`] !== undefined))
                                  ? getPipelineIconClass(book, key, false, false)
                                  : getMilestoneColor(book, key);

                              return (
                                <div
                                  key={key}
                                  className="group/status relative flex items-center"
                                  onMouseEnter={() => fetchBookStats(book.id, key)}
                                >
                                  <Icon size={18} className={`${colorClass} transition-colors duration-300`} />
                                  <div className="absolute bottom-full left-1/2 -translate-x-1/2 mb-2 px-2.5 py-1.5 bg-slate-900/95 text-white text-[11px] font-medium rounded-md shadow-lg opacity-0 group-hover/status:opacity-100 transition-all duration-200 whitespace-nowrap pointer-events-none z-10 border border-slate-700">
                                    <div className="flex flex-col gap-0.5">
                                      <span className="font-bold border-b border-slate-700 pb-0.5 mb-0.5">{t(label)}</span>
                                      {isLoading ? (
                                        <span className="text-slate-400 animate-pulse">{t('common.loading')}...</span>
                                      ) : isLoaded ? (
                                        <>
                                          {key === 'summary' ? (
                                            <span>{stats.has_summary ? t('common.done') : t('common.pending')}</span>
                                          ) : key === 'graph' ? (
                                            <span>{(stats.has_graph || stats.hasGraph) ? t('common.done') : t('common.pending')}</span>
                                          ) : key === 'auto_correct' ? (
                                            <span>
                                              {(stats.auto_correct_milestone || book.autoCorrectMilestone) === 'complete'
                                                ? t('common.done')
                                                : (stats.auto_correct_milestone || book.autoCorrectMilestone) === 'in_progress'
                                                  ? t('common.processing')
                                                  : (stats.auto_correct_milestone || book.autoCorrectMilestone) === 'failed'
                                                    ? t('common.error')
                                                    : t('common.pending')}
                                            </span>
                                          ) : key === 'structure' ? (
                                            <span>{(book.structureMilestone === 'complete' || book.structure_milestone === 'complete' || book.status === 'ready') ? t('common.done') : t('common.pending')}</span>
                                          ) : (
                                            <span>
                                              {getStat(stats.pipeline_stats, key)}/{stats.total_pages}
                                              {getStat(stats.pipeline_stats, `${key}_failed`) > 0 && (
                                                <span className="text-red-400 ms-1">
                                                  ({getStat(stats.pipeline_stats, `${key}_failed`)} {t('common.error')})
                                                </span>
                                              )}
                                            </span>
                                          )}
                                        </>
                                      ) : null}
                                    </div>
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        </div>
                      </td>
                      <td className={`px-3 md:px-6 py-4 md:py-6 text-end ${isEditing ? 'align-top' : ''}`}>
                        <div className="flex items-center justify-end gap-1 md:gap-2">
                          {isEditing ? (
                            <div className="flex items-center gap-2">
                              <button
                                onClick={() => handleSaveRow(book.id)}
                                className="p-2.5 bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950 rounded-xl hover:bg-[#0369a1]/90 dark:hover:bg-[#38bdf8]/90 transition-all shadow-lg shadow-[#0369a1]/10 dark:shadow-[#38bdf8]/10"
                                title={t('common.save')}
                              >
                                <Save size={18} />
                              </button>
                              <button
                                onClick={handleCancelEdit}
                                className="p-2 bg-slate-100 dark:bg-slate-800 text-slate-400 dark:text-slate-500 rounded-xl hover:bg-slate-200 dark:hover:bg-slate-700 active:scale-90 transition-all"
                                title={t('common.cancel')}
                              >
                                <X size={20} />
                              </button>
                            </div>
                          ) : (
                            <div className="hidden md:flex items-center gap-2">
                              <button
                                onClick={() => handleEditRow(book)}
                                className="p-2 bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8] hover:bg-[#0369a1] dark:hover:bg-[#38bdf8] hover:text-white dark:hover:text-slate-950 transition-all"
                                title={t('common.edit')}
                              >
                                <Edit2 size={18} />
                              </button>
                              <button
                                onClick={() => bookActions.handleToggleVisibility(book.id, book.visibility || 'public')}
                                className={`p-2 rounded-xl transition-all ${book.visibility === 'private'
                                  ? 'bg-slate-100 dark:bg-slate-800 text-slate-400 dark:text-slate-500 hover:bg-slate-200 dark:hover:bg-slate-700'
                                  : 'bg-emerald-50 dark:bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 hover:bg-emerald-500 dark:hover:bg-emerald-400 hover:text-white dark:hover:text-slate-950'
                                  }`}
                                title={book.visibility === 'private' ? t('admin.table.makePublic') : t('admin.table.makePrivate')}
                              >
                                {book.visibility === 'private' ? <Shield size={18} /> : <Globe size={18} />}
                              </button>
                            </div>
                          )}
                          <div className="relative">
                            <button
                              onMouseDown={(e) => e.stopPropagation()}
                              onClick={(e) => {
                                if (activeMenuId === book.id) {
                                  setActiveMenuId(null);
                                  setMenuAnchorRect(null);
                                } else {
                                  setActiveMenuId(book.id);
                                  setMenuAnchorRect(e.currentTarget.getBoundingClientRect());
                                }
                              }}
                              className={`p-2 hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10 rounded-xl transition-all ${activeMenuId === book.id ? 'bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8]' : 'text-slate-400'}`}
                            >
                              <MoreVertical size={20} />
                            </button>
                            {activeMenuId === book.id && menuAnchorRect && (
                              <ActionMenu 
                                book={book} 
                                close={() => { setActiveMenuId(null); setMenuAnchorRect(null); }} 
                                anchorRect={menuAnchorRect} 
                                menuRef={menuRef}
                                spellCheckEnabled={spellCheckEnabled}
                              />
                            )}
                          </div>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div ref={loaderRef as any} className="bg-[#0369a1]/5 px-6 py-8 flex flex-col items-center justify-center gap-4">
            {isLoadingMore && !isInitialLoading ? (
              <div className="flex flex-col items-center gap-3 animate-fade-in">
                <div className="w-8 h-8 border-3 border-[#0369a1]/10 border-t-[#0369a1] rounded-full animate-spin"></div>
                <span className="text-[10px] font-black text-[#0369a1] uppercase animate-pulse">{t('common.loadingMore')}</span>
              </div>
            ) : !hasMore && books.length > 0 && (
              <div className="flex flex-col items-center gap-3 opacity-30">
                <div className="w-12 h-[1px] bg-[#94a3b8]" />
                <p className="text-[10px] font-black text-[#94a3b8] uppercase">{t('common.endOfList')}</p>
                <div className="w-12 h-[2px] bg-[#94a3b8]" />
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
