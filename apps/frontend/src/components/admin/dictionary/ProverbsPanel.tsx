import {
  AlertCircle,
  Edit2,
  Hash,
  Loader2,
  RefreshCw,
  Save,
  Search,
  Trash2,
  X
} from 'lucide-react';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useAppContext } from '../../../context/AppContext';
import { useNotification } from '../../../context/NotificationContext';
import { useI18n } from '../../../i18n/I18nContext';
import { useIsAdmin, useIsEditor } from '../../../hooks/useAuth';
import { authFetch } from '../../../services/authService';
import { UYGHUR_ALPHABET, getAlphabetLabel } from '../../../utils/uyghurAlphabet';
import { convertUyghurForDisplay, inputToUey, isConvertedUyghurScript } from '../../../utils/uyghurScript';

interface ProverbEntry {
  id: number;
  text: string;
  volume?: number;
  page_number?: number;
}

export const ProverbsPanel: React.FC = () => {
  const { t, language, dir } = useI18n();
  const effectiveDir = dir ?? (language === 'en' ? 'ltr' : 'rtl');
  const isEditor = useIsEditor();
  const isAdmin = useIsAdmin();
  const { setModal } = useAppContext();
  const { addNotification } = useNotification();
  const [searchQuery, setSearchQuery] = useState('');
  const [suggestions, setSuggestions] = useState<ProverbEntry[]>([]);
  const [isSearching, setIsSearching] = useState(false);
  const [stats, setStats] = useState<{ total_entries: number } | null>(null);
  const [letterGroups] = useState<string[]>(UYGHUR_ALPHABET);
  const [activeGroup, setActiveGroup] = useState<string | null>(null);

  // Inline Edit state
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editForm, setEditForm] = useState<{ text: string }>({ text: '' });
  const [isSaving, setIsSaving] = useState(false);

  // Infinite Scroll State
  const [allEntries, setAllEntries] = useState<ProverbEntry[]>([]);
  const [page, setPage] = useState(0);
  const [hasMore, setHasMore] = useState(true);
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const loaderRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const PAGE_SIZE = 20;

  useEffect(() => {
    const timer = setTimeout(() => {
      inputRef.current?.focus();
    }, 50);
    return () => clearTimeout(timer);
  }, []);

  const fetchStats = async (group: string | null = activeGroup) => {
    try {
      const params = new URLSearchParams();
      if (group) params.set('letter_group', group);
      const resp = await authFetch(`/api/proverbs/stats?${params}`);
      if (resp.ok) setStats(await resp.json());
    } catch (e) {
      console.error('Failed to fetch proverbs stats', e);
    }
  };

  const fetchAllEntries = useCallback(async (pageNum: number, clear: boolean = false, group: string | null = activeGroup) => {
    if (isLoadingMore) return;
    setIsLoadingMore(true);
    try {
      const params = new URLSearchParams({ skip: String(pageNum * PAGE_SIZE), limit: String(PAGE_SIZE) });
      if (group) params.set('letter_group', group);
      const resp = await authFetch(`/api/proverbs?${params}`);
      if (resp.ok) {
        const data = await resp.json();
        if (clear) {
          setAllEntries(data);
        } else {
          setAllEntries(prev => [...prev, ...data]);
        }
        setHasMore(data.length === PAGE_SIZE);
      }
    } catch (e) {
      console.error('Failed to fetch proverbs entries', e);
    } finally {
      setIsLoadingMore(false);
    }
  }, [isLoadingMore, activeGroup]);

  const activeSearchRef = useRef<AbortController | null>(null);

  const searchEntries = useCallback(async (q: string) => {
    const trimmed = q.trim();
    if (!trimmed) {
      activeSearchRef.current?.abort();
      activeSearchRef.current = null;
      setSuggestions([]);
      setIsSearching(false);
      return;
    }

    activeSearchRef.current?.abort();
    const controller = new AbortController();
    activeSearchRef.current = controller;

    setIsSearching(true);
    try {
      const resp = await authFetch(`/api/proverbs/search?q=${encodeURIComponent(isConvertedUyghurScript(language) ? inputToUey(trimmed, language) : trimmed)}&limit=10`, {
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      if (resp.ok) {
        const data = await resp.json();
        if (controller.signal.aborted) return;
        setSuggestions(data);
      }
    } catch (e: any) {
      if (e?.name !== 'AbortError') {
        console.error('Failed to search proverbs', e);
      }
    } finally {
      if (activeSearchRef.current === controller) {
        setIsSearching(false);
      }
    }
  }, []);

  useEffect(() => {
    fetchStats();
    fetchAllEntries(0, true, null);
  }, []);

  useEffect(() => {
    if (!searchQuery.trim()) {
      activeSearchRef.current?.abort();
      activeSearchRef.current = null;
      setSuggestions([]);
      setIsSearching(false);
      return;
    }

    const timer = setTimeout(() => {
      searchEntries(searchQuery);
    }, 300);

    return () => {
      clearTimeout(timer);
      activeSearchRef.current?.abort();
    };
  }, [searchQuery, searchEntries]);

  const handleGroupSelect = (group: string | null) => {
    setActiveGroup(group);
    setPage(0);
    setAllEntries([]);
    setHasMore(true);
    fetchStats(group);
    fetchAllEntries(0, true, group);
  };

  const handleEditRow = (entry: ProverbEntry) => {
    setEditingId(entry.id);
    setEditForm({ text: entry.text });
  };

  const handleCancelEdit = () => {
    setEditingId(null);
  };

  const handleSaveRow = async (entry: ProverbEntry) => {
    if (!editForm.text.trim()) return;
    setIsSaving(true);
    try {
      const body = { text: editForm.text.trim() };
      const resp = await authFetch(`/api/proverbs/${entry.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (resp.ok) {
        const updated: ProverbEntry = await resp.json();
        setAllEntries(prev => prev.map(e => (e.id === updated.id ? updated : e)));
        setSuggestions(prev => prev.map(e => (e.id === updated.id ? updated : e)));
        setEditingId(null);
      } else {
        const err = await resp.json();
        alert(err.detail || 'Failed to update proverb');
      }
    } catch (e: any) {
      console.error('Failed to update proverb', e);
      alert(e.message || 'Error saving proverb');
    } finally {
      setIsSaving(false);
    }
  };

  const handleDeleteEntry = (entry: ProverbEntry) => {
    setModal({
      isOpen: true,
      title: t('common.delete'),
      message: t('admin.proverbs.confirmDelete', { word: entry.text }),
      type: 'confirm',
      confirmText: t('common.delete'),
      destructive: true,
      onConfirm: async () => {
        setModal((prev: any) => ({ ...prev, isLoading: true }));
        try {
          const resp = await authFetch(`/api/proverbs/${entry.id}`, { method: 'DELETE' });
          if (!resp.ok) throw new Error('Failed to delete proverb');
          setAllEntries(prev => prev.filter(e => e.id !== entry.id));
          setSuggestions(prev => prev.filter(e => e.id !== entry.id));
          fetchStats();
          setModal((prev: any) => ({ ...prev, isOpen: false }));
          addNotification(t('admin.proverbs.deleteSuccess'), 'success');
        } catch (e) {
          console.error('Failed to delete proverb', e);
          setModal((prev: any) => ({ ...prev, isOpen: false }));
          addNotification(t('admin.proverbs.deleteError'), 'error');
        }
      },
    });
  };

  // Infinite Scroll Observer
  useEffect(() => {
    if (!hasMore || isLoadingMore || searchQuery.trim()) return;

    const observer = new IntersectionObserver((entries) => {
      if (entries[0].isIntersecting) {
        const next = page + 1;
        setPage(next);
        fetchAllEntries(next);
      }
    }, { threshold: 0.1 });

    if (loaderRef.current) {
      observer.observe(loaderRef.current);
    }
    return () => observer.disconnect();
  }, [hasMore, isLoadingMore, page, fetchAllEntries, searchQuery]);

  const activeEntries = searchQuery.trim() ? suggestions : allEntries;

  return (
    <div className="space-y-6 md:space-y-8 animate-fade-in pb-20" dir={effectiveDir} lang={language}>
      {/* Main Search & Tool Section */}
      <div className="flex flex-col-reverse md:flex-row items-center justify-between w-full gap-3 md:gap-4">
        <div className="relative flex-1 lg:flex-none lg:w-[40%] group w-full">
          <div className="absolute inset-y-0 start-4 md:start-5 flex items-center pointer-events-none text-[#0369a1] dark:text-[#38bdf8] transition-colors z-10 font-bold">
            {isSearching ? (
              <RefreshCw className="animate-spin" size={16} />
            ) : (
              <Search size={18} strokeWidth={3} className="md:w-5 md:h-5" />
            )}
          </div>
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            ref={inputRef}
            className={`w-full ps-11 md:ps-14 py-2.5 md:py-3 bg-white dark:bg-slate-900 border-2 border-[#0369a1]/10 dark:border-[#38bdf8]/10 rounded-2xl uyghur-text outline-none focus:border-[#0369a1] dark:focus:border-[#38bdf8] text-slate-800 dark:text-slate-100 transition-all shadow-sm placeholder:text-slate-300 dark:placeholder:text-slate-500 text-base md:pe-14 ${
              searchQuery ? 'pe-11' : 'pe-4'
            }`}
            placeholder={t('admin.proverbs.searchPlaceholder')}
            dir={effectiveDir}
          />
          <div className="absolute inset-y-0 end-3 md:end-4 flex items-center gap-1 md:gap-2 z-10">
            {searchQuery && (
              <button 
                onClick={() => setSearchQuery('')}
                className="p-1.5 md:p-2 text-slate-300 dark:text-slate-500 hover:text-red-500 dark:hover:text-red-400 transition-colors"
                title={t('common.clear')}
              >
                <X strokeWidth={2.5} className="w-4 h-4 md:w-5 md:h-5" />
              </button>
            )}
          </div>
        </div>

        {stats && (
          <div className="flex items-center gap-2 text-[12px] md:text-[14px] font-normal text-[#0369a1] dark:text-[#38bdf8] bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 px-3 md:px-4 py-2 md:py-2.5 rounded-full border border-[#0369a1]/20 dark:border-[#38bdf8]/20 shadow-sm whitespace-nowrap self-end md:self-auto md:ms-auto">
            <Hash size={12} className="md:w-[14px] md:h-[14px]" />
            {t('admin.proverbs.totalEntries', { count: stats.total_entries.toLocaleString() })}
          </div>
        )}
      </div>

      {/* Letter group filter pills */}
      {!searchQuery.trim() && letterGroups.length > 0 && (
        <div className="flex flex-wrap gap-2">
          <button
            onClick={() => handleGroupSelect(null)}
            className={`px-3 py-1 rounded-full text-[12px] md:text-[13px] uyghur-text transition-all border ${
              activeGroup === null
                ? 'bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950 border-[#0369a1] dark:border-[#38bdf8]'
                : 'bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-200 border-slate-200 dark:border-slate-800 hover:border-[#0369a1]/40 dark:hover:border-[#38bdf8]/40 hover:text-[#0369a1] dark:hover:text-[#38bdf8]'
            }`}
          >
            {t('common.all')}
          </button>
          {letterGroups.map((group) => (
            <button
              key={group}
              onClick={() => handleGroupSelect(group)}
              className={`px-3 py-1 rounded-full text-[13px] md:text-[14px] ${isConvertedUyghurScript(language) ? '' : 'uyghur-text '}transition-all border ${
                activeGroup === group
                  ? 'bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950 border-[#0369a1] dark:border-[#38bdf8]'
                  : 'bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-200 border-slate-200 dark:border-slate-800 hover:border-[#0369a1]/40 dark:hover:border-[#38bdf8]/40 hover:text-[#0369a1] dark:hover:text-[#38bdf8]'
              }`}
            >
              {getAlphabetLabel(group, language)}
            </button>
          ))}
        </div>
      )}

      {/* List content */}
      <div className="space-y-3">
        {isSearching && activeEntries.length === 0 && (
           <div className="flex justify-center py-20">
              <Loader2 size={40} className="animate-spin text-[#0369a1]/20" />
           </div>
        )}

        {searchQuery.trim() && !isSearching && suggestions.length === 0 && (
          <div className="glass-panel rounded-[24px] md:rounded-[32px] py-8 md:py-12 px-4 md:px-8 flex flex-col items-center justify-center gap-3 md:gap-4 text-center animate-fade-in shadow-lg border border-[#0369a1]/10">
             <div className="p-3 md:p-4 bg-amber-50 dark:bg-amber-500/10 text-amber-500 dark:text-amber-400 rounded-full shadow-inner ring-4 ring-amber-50/50 dark:ring-amber-500/10">
                <AlertCircle className="w-6 h-6 md:w-8 md:h-8" />
             </div>
             <div className="space-y-1">
                <h3 className="text-lg md:text-xl font-normal text-[#1a1a1a] dark:text-slate-100">{t('admin.proverbs.entryNotFound')}</h3>
                <p className="text-slate-400 font-bold text-[9px] md:text-xs uppercase tracking-widest opacity-60 line-clamp-1">{searchQuery}</p>
             </div>
          </div>
        )}

        {activeEntries.length > 0 && (
          <div className="space-y-3">
            <div className="glass-panel rounded-[32px] p-2 overflow-hidden shadow-xl animate-fade-in border border-[#0369a1]/5 dark:border-[#38bdf8]/10">
              <div className="grid grid-cols-1 gap-1">
                  {activeEntries.map((entry) => {
                    const isEditingThis = entry.id === editingId;
                    return (
                      <div 
                        key={entry.id} 
                        className="flex flex-col px-4 md:px-6 py-4 md:py-5 rounded-2xl transition-all group hover:bg-slate-50/50 dark:hover:bg-slate-800/30 gap-3"
                      >
                        {isEditingThis ? (
                          <div className="w-full">
                            <textarea
                              rows={2}
                              value={editForm.text}
                              onChange={(e) => setEditForm(prev => ({ ...prev, text: e.target.value }))}
                              className="w-full px-4 py-2.5 text-base sm:text-lg border-2 border-[#0369a1] dark:border-[#38bdf8] rounded-xl bg-white dark:bg-slate-950 text-slate-800 dark:text-slate-100 outline-none uyghur-text resize-y font-normal"
                              placeholder={t('admin.proverbs.searchPlaceholder')}
                            />
                          </div>
                        ) : (
                          <div className="w-full">
                            <span className={`${isConvertedUyghurScript(language) ? '' : 'uyghur-text '}text-sm sm:text-lg font-normal text-slate-800 dark:text-slate-100 italic leading-relaxed block`}>
                              {isConvertedUyghurScript(language) ? convertUyghurForDisplay(entry.text, language, { sentenceCase: true }) : entry.text}
                            </span>
                          </div>
                        )}

                        <div className="flex items-center justify-between gap-4 w-full pt-1">
                          {isEditor && (entry.volume != null || entry.page_number != null) ? (
                            <p className="uyghur-text text-sm sm:text-lg text-slate-400 dark:text-slate-500 font-bold opacity-80">
                              {t('admin.proverbs.volumeAndPage', { volume: entry.volume ?? '-', page: entry.page_number ?? '-' })}
                            </p>
                          ) : (
                            <div />
                          )}

                          <div className="flex items-center gap-2 shrink-0">
                            {isEditingThis ? (
                              <>
                                <button
                                  onClick={() => handleSaveRow(entry)}
                                  disabled={isSaving || !editForm.text.trim()}
                                  className="p-2.5 bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950 rounded-xl hover:bg-[#0369a1]/90 dark:hover:bg-[#38bdf8]/90 transition-all shadow-lg shadow-[#0369a1]/10 dark:shadow-[#38bdf8]/10 disabled:opacity-50"
                                  title={t('common.save')}
                                >
                                  {isSaving ? <Loader2 size={18} className="animate-spin" /> : <Save size={18} />}
                                </button>
                                <button
                                  onClick={handleCancelEdit}
                                  className="p-2 bg-slate-100 dark:bg-slate-800 text-slate-400 dark:text-slate-500 rounded-xl hover:bg-slate-200 dark:hover:bg-slate-700 active:scale-90 transition-all"
                                  title={t('common.cancel')}
                                >
                                  <X size={20} />
                                </button>
                              </>
                            ) : (
                              <>
                                {isEditor && (
                                  <button
                                    onClick={() => handleEditRow(entry)}
                                    className="p-2 bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8] hover:bg-[#0369a1] dark:hover:bg-[#38bdf8] hover:text-white dark:hover:text-slate-950 rounded-xl transition-all"
                                    title={t('common.edit')}
                                  >
                                    <Edit2 size={18} />
                                  </button>
                                )}
                                {isAdmin && (
                                  <button
                                    onClick={() => handleDeleteEntry(entry)}
                                    className="p-2 bg-red-50 dark:bg-red-500/10 text-red-500 dark:text-red-400 rounded-xl hover:bg-red-500 dark:hover:bg-red-600 hover:text-white transition-all"
                                    title={t('common.delete')}
                                  >
                                    <Trash2 size={18} />
                                  </button>
                                )}
                              </>
                            )}
                          </div>
                        </div>
                      </div>
                    );
                  })}
              </div>
            </div>

            {/* Loader Trigger for Infinite Scroll */}
            {!searchQuery.trim() && hasMore && (
              <div ref={loaderRef} className="flex justify-center py-8">
                <Loader2 size={24} className="animate-spin text-[#0369a1]/40" />
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
