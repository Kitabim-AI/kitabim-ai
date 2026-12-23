/**
 * Auto-Correction Rules Panel - CRUD interface for global spell rules
 */

import {
  BarChart2,
  Check,
  Clock,
  Edit2,
  Inbox,
  Loader2,
  Plus,
  RefreshCw,
  Save,
  Search,
  Sparkles,
  Trash2,
  X
} from 'lucide-react';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useI18n } from '../../../i18n/I18nContext';
import { authFetch } from '../../../services/authService';


interface AutoCorrectRule {
  id: number;
  misspelled_word: string;
  corrected_word: string;
  is_active: boolean;
  description: string | null;
  created_at: string;
  updated_at: string;
}

interface RuleStats {
  total_rules: number;
  active_rules: number;
  total_auto_corrected: number;
  pending_corrections: number;
}

export function AutoCorrectRulesPanel() {
  const { t, language, dir } = useI18n();
  const effectiveDir = dir ?? (language === 'en' ? 'ltr' : 'rtl');
  const [rules, setRules] = useState<AutoCorrectRule[]>([]);
  const [stats, setStats] = useState<RuleStats | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');

  // Pagination / Infinite Scroll state
  const [page, setPage] = useState(1);
  const [pageSize] = useState(20);
  const [totalCount, setTotalCount] = useState(0);
  const [hasMore, setHasMore] = useState(true);
  const loaderRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  // Modal states
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [isDeleting, setIsDeleting] = useState<AutoCorrectRule | null>(null);
  const [editingRule, setEditingRule] = useState<AutoCorrectRule | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  // Form states
  const [misspelled, setMisspelled] = useState('');
  const [corrected, setCorrected] = useState('');
  const [isActive, setIsActive] = useState(false);
  const [description, setDescription] = useState('');

  // Debounce search input
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(searchQuery);
    }, 500);
    return () => clearTimeout(timer);
  }, [searchQuery]);

  useEffect(() => {
    const timer = setTimeout(() => {
      inputRef.current?.focus();
    }, 50);
    return () => clearTimeout(timer);
  }, []);

  const loadStats = useCallback(async () => {
    try {
      const statsRes = await authFetch('/api/auto-correct-rules/stats');
      if (statsRes.ok) {
        const statsData = await statsRes.json();
        setStats(statsData);
      }
    } catch (err) {
      console.error('Failed to load stats:', err);
    }
  }, []);

  const loadRules = useCallback(async (isInitial = false) => {
    if (!isInitial && (isLoading || isLoadingMore || !hasMore)) return;

    try {
      if (isInitial) {
        setIsLoading(true);
        setPage(1);
      } else {
        setIsLoadingMore(true);
      }
      
      setError(null);
      const nextPage = isInitial ? 1 : page + 1;
      const skip = (nextPage - 1) * pageSize;
      const searchParam = debouncedSearch ? `&search=${encodeURIComponent(debouncedSearch)}` : '';
      const response = await authFetch(`/api/auto-correct-rules?skip=${skip}&limit=${pageSize}${searchParam}`);

      if (!response.ok) {
        throw new Error(t('admin.autoCorrectRules.error') || 'Failed to load rules');
      }

      const data = await response.json();
      
      if (isInitial) {
        setRules(data.items);
      } else {
        setRules(prev => {
          const existingIds = prev.map(r => r.id);
          const newItems = data.items.filter((r: AutoCorrectRule) => !existingIds.includes(r.id));
          return [...prev, ...newItems];
        });
        setPage(nextPage);
      }

      setTotalCount(data.total);
      setHasMore(data.items.length === pageSize && (isInitial ? data.items.length : rules.length + data.items.length) < data.total);
    } catch (err: any) {
      setError(err.message || 'Failed to load auto-correction rules');
    } finally {
      setIsLoading(false);
      setIsLoadingMore(false);
    }
  }, [page, pageSize, debouncedSearch, isLoading, isLoadingMore, hasMore, rules.length, t]);

  // Initial load or search change
  useEffect(() => {
    loadRules(true);
  }, [debouncedSearch]);

  // Infinite Scroll Observer
  useEffect(() => {
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0].isIntersecting && !isLoading && !isLoadingMore && hasMore) {
          loadRules(false);
        }
      },
      { threshold: 0.1, rootMargin: '1200px' }
    );

    if (loaderRef.current) observer.observe(loaderRef.current);
    return () => observer.disconnect();
  }, [loadRules, isLoading, isLoadingMore, hasMore]);

  useEffect(() => {
    loadStats();
  }, [loadStats]);

  const handleRefresh = async () => {
    await Promise.all([loadRules(true), loadStats()]);
  };

  const openAddModal = () => {
    setEditingRule(null);
    setMisspelled('');
    setCorrected('');
    setIsActive(true);
    setDescription('');
    setIsModalOpen(true);
  };

  const openEditModal = (rule: AutoCorrectRule) => {
    setEditingRule(rule);
    setMisspelled(rule.misspelled_word);
    setCorrected(rule.corrected_word);
    setIsActive(rule.is_active);
    setDescription(rule.description || '');
    setIsModalOpen(true);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!misspelled.trim() || !corrected.trim()) return;

    setIsSubmitting(true);
    try {
      const isEdit = !!editingRule;
      const url = isEdit 
        ? `/api/auto-correct-rules/${editingRule!.misspelled_word}` 
        : '/api/auto-correct-rules';
      
      const method = isEdit ? 'PATCH' : 'POST';
      const body = isEdit 
        ? { corrected_word: corrected.trim(), is_active: isActive, description: description.trim() || null }
        : { misspelled_word: misspelled.trim(), corrected_word: corrected.trim(), is_active: isActive, description: description.trim() || null };

      const response = await authFetch(url, {
        method,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });

      if (!response.ok) {
        const errorData = await response.json();
        throw new Error(typeof errorData.detail === 'string' ? errorData.detail : 'Failed to save rule');
      }

      setIsModalOpen(false);
      await Promise.all([loadRules(true), loadStats()]);
    } catch (err: any) {
      alert(err.message);
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleDelete = async () => {
    if (!isDeleting) return;

    setIsSubmitting(true);
    try {
      const response = await authFetch(`/api/auto-correct-rules/${isDeleting.misspelled_word}`, {
        method: 'DELETE',
      });

      if (!response.ok) {
        throw new Error('Failed to delete rule');
      }

      setIsDeleting(null);
      await Promise.all([loadRules(true), loadStats()]);
    } catch (err: any) {
      alert(err.message);
    } finally {
      setIsSubmitting(false);
    }
  };

  const toggleRuleActive = async (rule: AutoCorrectRule) => {
    try {
      const response = await authFetch(`/api/auto-correct-rules/${rule.misspelled_word}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ is_active: !rule.is_active }),
      });

      if (!response.ok) throw new Error('Failed to update status');
      
      setRules(prev => prev.map(r => r.id === rule.id ? { ...r, is_active: !rule.is_active } : r));
      await loadStats();
    } catch (err: any) {
      alert(err.message);
    }
  };

  return (
    <>
    <div className="space-y-6 md:space-y-8 animate-fade-in" dir={effectiveDir} lang={language}>


      {/* Stats Cards */}
      {stats && (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 md:gap-4">
          <div className="glass-panel dark:bg-slate-900/60 shadow-sm p-4 md:p-5 rounded-3xl border border-[#0369a1]/5 dark:border-slate-800 hover:border-[#0369a1]/20 dark:hover:border-[#38bdf8]/35 transition-all group">
            <div className="flex items-center gap-3 mb-2">
              <div className="p-2 bg-blue-50 dark:bg-blue-950/30 text-blue-600 dark:text-blue-400 rounded-xl group-hover:scale-110 transition-transform">
                <BarChart2 size={16} className="md:w-[18px] md:h-[18px]" />
              </div>
              <span className="text-[10px] md:text-xs font-bold text-slate-500 dark:text-slate-400 uppercase tracking-wider">{t('admin.autoCorrectRules.stats.total')}</span>
            </div>
            <div className="text-lg md:text-2xl font-bold text-slate-700 dark:text-slate-200">{stats.total_rules}</div>
          </div>
          <div className="glass-panel dark:bg-slate-900/60 shadow-sm p-4 md:p-5 rounded-3xl border border-[#0369a1]/5 dark:border-slate-800 hover:border-[#0369a1]/20 dark:hover:border-[#38bdf8]/35 transition-all group">
            <div className="flex items-center gap-3 mb-2">
              <div className="p-2 bg-emerald-50 dark:bg-emerald-950/30 text-emerald-600 dark:text-emerald-400 rounded-xl group-hover:scale-110 transition-transform">
                <Check size={16} className="md:w-[18px] md:h-[18px]" />
              </div>
              <span className="text-[10px] md:text-xs font-bold text-slate-500 dark:text-slate-400 uppercase tracking-wider">{t('admin.autoCorrectRules.stats.active')}</span>
            </div>
            <div className="text-lg md:text-2xl font-bold text-slate-700 dark:text-slate-200">{stats.active_rules}</div>
          </div>
          <div className="glass-panel dark:bg-slate-900/60 shadow-sm p-4 md:p-5 rounded-3xl border border-[#0369a1]/5 dark:border-slate-800 hover:border-[#0369a1]/20 dark:hover:border-[#38bdf8]/35 transition-all group">
            <div className="flex items-center gap-3 mb-2">
              <div className="p-2 bg-purple-50 dark:bg-purple-950/30 text-purple-600 dark:text-purple-400 rounded-xl group-hover:scale-110 transition-transform">
                <Sparkles size={16} className="md:w-[18px] md:h-[18px]" />
              </div>
              <span className="text-[10px] md:text-xs font-bold text-slate-500 dark:text-slate-400 uppercase tracking-wider">{t('admin.autoCorrectRules.stats.applied')}</span>
            </div>
            <div className="text-lg md:text-2xl font-bold text-slate-700 dark:text-slate-200">{stats.total_auto_corrected}</div>
          </div>
          <div className="glass-panel dark:bg-slate-900/60 shadow-sm p-4 md:p-5 rounded-3xl border border-[#0369a1]/5 dark:border-slate-800 hover:border-[#0369a1]/20 dark:hover:border-[#38bdf8]/35 transition-all group">
            <div className="flex items-center gap-3 mb-2">
              <div className="p-2 bg-amber-50 dark:bg-amber-950/30 text-amber-600 dark:text-amber-400 rounded-xl group-hover:scale-110 transition-transform">
                <Clock size={16} className="md:w-[18px] md:h-[18px]" />
              </div>
              <span className="text-[10px] md:text-xs font-bold text-slate-500 dark:text-slate-400 uppercase tracking-wider">{t('admin.autoCorrectRules.stats.pending')}</span>
            </div>
            <div className="text-lg md:text-2xl font-bold text-slate-700 dark:text-slate-200">{stats.pending_corrections}</div>
          </div>
        </div>
      )}

      {/* Search Bar - now with buttons on the left in RTL, width matching user tab */}
      <div className="flex flex-col-reverse md:flex-row gap-3 md:gap-4 items-center">
        <div className="relative flex-1 lg:flex-none lg:w-[30%] group w-full">
          <div className="absolute inset-y-0 right-4 flex items-center pointer-events-none text-[#0369a1] dark:text-[#38bdf8] transition-colors">
            <Search size={18} strokeWidth={3} />
          </div>
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            ref={inputRef}
            placeholder={t('common.search')}
            className="w-full pr-12 pl-6 py-2.5 md:py-3 bg-white dark:bg-slate-900 border-2 border-[#0369a1]/10 dark:border-[#38bdf8]/10 rounded-2xl text-[#1a1a1a] dark:text-slate-100 placeholder:text-slate-400 dark:placeholder:text-slate-500 outline-none focus:border-[#0369a1] dark:focus:border-[#38bdf8] transition-all uyghur-text shadow-sm text-base"
          />
          {searchQuery && (
            <button
              onClick={() => setSearchQuery('')}
              className="absolute inset-y-0 left-4 flex items-center text-slate-400 hover:text-[#0369a1] dark:hover:text-[#38bdf8] transition-colors"
            >
              <X size={18} />
            </button>
          )}
        </div>

        <div className="flex items-center gap-2 md:gap-3 shrink-0 w-full justify-end md:w-auto md:justify-start md:mr-auto">
          <button
            onClick={handleRefresh}
            className="flex items-center gap-1.5 md:gap-2 px-3 md:px-4 py-2 md:py-2.5 bg-white dark:bg-slate-800 border border-[#0369a1]/20 dark:border-[#38bdf8]/20 text-[#0369a1] dark:text-[#38bdf8] rounded-xl hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10 transition-all shadow-sm"
          >
            <RefreshCw size={14} className={(isLoading || isLoadingMore) ? 'animate-spin' : ''} />
            <span className="text-xs md:text-sm font-normal">{t('common.refresh')}</span>
          </button>
          <button
            onClick={openAddModal}
            className="flex items-center gap-1.5 md:gap-2 px-3 md:px-4 py-2 md:py-2.5 bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950 rounded-xl hover:bg-[#0284c7] dark:hover:bg-[#38bdf8]/90 transition-all shadow-lg shadow-[#0369a1]/20 dark:shadow-[#38bdf8]/10"
          >
            <Plus size={14} className="md:w-4 md:h-4" />
            <span className="text-xs md:text-sm font-normal">{t('admin.autoCorrectRules.add')}</span>
          </button>
        </div>
      </div>

      {/* Rules Table */}
      <div className="glass-panel dark:bg-slate-900/60 overflow-hidden rounded-[20px] md:rounded-[24px] p-0 shadow-xl border border-[#0369a1]/10 dark:border-slate-800 relative">
        {isLoading && rules.length === 0 && (
          <div className="absolute inset-0 bg-white/60 dark:bg-slate-900/60 backdrop-blur-[2px] z-10 flex items-center justify-center min-h-[400px]">
             <Loader2 size={32} className="md:w-10 md:h-10 text-[#0369a1] dark:text-[#38bdf8] animate-spin" />
          </div>
        )}
        
        <div className="overflow-x-auto custom-scrollbar">
          <table className="w-full text-start" dir={effectiveDir}>
            <thead>
              <tr className="bg-[#0369a1]/5 dark:bg-[#38bdf8]/5 border-b border-[#0369a1]/10 dark:border-slate-800 text-[10px] sm:text-[13px] md:text-[14px] lg:text-[15px] font-bold text-[#0369a1] dark:text-[#38bdf8] uppercase leading-tight">
                <th className="px-2 sm:px-4 md:px-6 py-4 md:py-5 font-bold text-start whitespace-nowrap">{t('admin.autoCorrectRules.misspelled')}</th>
                <th className="px-2 sm:px-4 md:px-6 py-4 md:py-5 font-bold text-start whitespace-nowrap">{t('admin.autoCorrectRules.corrected')}</th>
                <th className="hidden lg:table-cell px-6 py-5 font-bold text-start">{t('admin.autoCorrectRules.description')}</th>
                <th className="hidden sm:table-cell px-4 md:px-6 py-4 md:py-5 font-bold text-center w-24 whitespace-nowrap">{t('admin.autoCorrectRules.isActive')}</th>
                <th className="px-2 sm:px-4 md:px-6 py-4 md:py-5 font-bold text-left whitespace-nowrap">{t('admin.autoCorrectRules.actions')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#0369a1]/5 dark:divide-slate-800/30">
              {rules.length === 0 && !isLoading ? (
                <tr>
                  <td colSpan={6} className="py-20 text-center">
                    <div className="p-6 bg-slate-50 dark:bg-slate-800 rounded-[32px] mb-6 text-slate-200 dark:text-slate-655 inline-block">
                      <Inbox size={48} />
                    </div>
                    <h3 className="text-xl font-normal text-[#1a1a1a] dark:text-slate-100 mb-2">{t('admin.autoCorrectRules.empty')}</h3>
                  </td>
                </tr>
              ) : (
                rules.map(rule => (
                  <tr key={rule.id} className="border-b border-[#0369a1]/5 dark:border-slate-800/30 hover:bg-[#e8f4f8]/20 dark:hover:bg-[#38bdf8]/5 transition-colors group/row">
                    <td className="px-4 md:px-6 py-4 md:py-5">
                      <span className="font-bold text-red-500 dark:text-red-400 bg-red-500/5 dark:bg-red-400/5 px-2 md:px-2.5 py-1 md:py-1.5 rounded-lg border border-red-500/10 dark:border-red-400/10 uyghur-text text-sm md:text-lg">
                        {rule.misspelled_word}
                      </span>
                    </td>
                    <td className="px-4 md:px-6 py-4 md:py-5">
                      <span className="font-bold text-[#0369a1] dark:text-[#38bdf8] bg-[#0369a1]/5 dark:bg-[#38bdf8]/5 px-2 md:px-2.5 py-1 md:py-1.5 rounded-lg border border-[#0369a1]/10 dark:border-[#38bdf8]/10 uyghur-text text-sm md:text-lg">
                        {rule.corrected_word}
                      </span>
                    </td>
                    <td className="hidden lg:table-cell px-6 py-5">
                      <span className="text-sm text-slate-500 dark:text-slate-400 uyghur-text leading-relaxed block max-w-xs truncate" title={rule.description || ''}>
                        {rule.description || <em className="opacity-40 italic">--</em>}
                      </span>
                    </td>
                    <td className="hidden sm:table-cell px-4 md:px-6 py-4 md:py-5 text-center">
                      <button
                        onClick={() => toggleRuleActive(rule)}
                        className={`inline-flex items-center px-2 md:px-3 py-1 md:py-1.5 rounded-lg text-[9px] md:text-[10px] font-bold uppercase transition-all ${
                          rule.is_active 
                            ? 'bg-emerald-500/5 dark:bg-emerald-400/5 text-emerald-600 dark:text-emerald-400 border border-emerald-500/10 dark:border-emerald-400/10' 
                            : 'bg-slate-500/5 dark:bg-slate-400/5 text-slate-500 dark:text-slate-400 border border-slate-500/10 dark:border-slate-400/10 opacity-60'
                        }`}
                      >
                        {rule.is_active ? t('common.active') : t('common.suspended')}
                      </button>
                    </td>
                    <td className="px-4 md:px-6 py-4 md:py-5 text-left">
                      <div className="flex items-center justify-end gap-1.5 md:gap-2">
                        <button
                          onClick={() => openEditModal(rule)}
                          className="p-1.5 md:p-2 bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8] rounded-lg md:rounded-xl hover:bg-[#0369a1] dark:hover:bg-[#38bdf8] hover:text-white dark:hover:text-slate-950 transition-all shadow-sm"
                          title={t('common.edit')}
                        >
                          <Edit2 size={14} className="md:w-4 md:h-4" />
                        </button>
                        <button
                          onClick={() => setIsDeleting(rule)}
                          className="p-1.5 md:p-2 bg-red-50 dark:bg-red-500/10 text-red-500 dark:text-red-400 rounded-lg md:rounded-xl hover:bg-red-500 dark:hover:bg-red-600 hover:text-white dark:hover:text-white transition-all shadow-sm"
                          title={t('common.delete')}
                        >
                          <Trash2 size={14} className="md:w-4 md:h-4" />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        {/* Infinite Scroll Trigger */}
        <div ref={loaderRef} className="px-8 py-8 border-t border-[#0369a1]/10 dark:border-slate-800/50 flex flex-col items-center justify-center bg-[#0369a1]/5 dark:bg-[#38bdf8]/5 gap-4">
          {isLoadingMore && (
            <div className="flex flex-col items-center gap-3 animate-fade-in">
              <div className="w-8 h-8 border-2 border-[#0369a1]/10 dark:border-[#38bdf8]/10 border-t-[#0369a1] dark:border-t-[#38bdf8] rounded-full animate-spin text-[#0369a1] dark:text-[#38bdf8]"></div>
              <span className="text-[10px] font-black text-[#0369a1] dark:text-[#38bdf8] uppercase animate-pulse">{t('common.loadingMore')}</span>
            </div>
          )}
          {!hasMore && rules.length > 0 && (
            <div className="flex flex-col items-center gap-3 opacity-30">
              <div className="w-12 h-[1px] bg-[#94a3b8] dark:bg-slate-700" />
              <p className="text-[10px] font-black text-[#94a3b8] dark:text-slate-400 uppercase">{t('common.endOfList')}</p>
              <div className="w-12 h-[2px] bg-[#94a3b8] dark:bg-slate-700" />
            </div>
          )}
        </div>
      </div>
    </div>

    {/* Add / Edit Modal */}
    {isModalOpen && createPortal(
        <div className="fixed inset-0 z-[200] flex items-center justify-center p-4" dir={effectiveDir} lang={language}>
          <div className="absolute inset-0 bg-slate-900/60 backdrop-blur-md animate-fade-in" onClick={() => setIsModalOpen(false)} />
          <div className="relative w-full max-w-lg bg-white dark:bg-slate-900 rounded-[32px] overflow-hidden shadow-2xl animate-scale-up border border-[#0369a1]/10 dark:border-slate-805 flex flex-col">
            <div className="px-8 py-6 border-b border-slate-100 dark:border-slate-800 flex items-center justify-between bg-[#0369a1]/5 dark:bg-[#38bdf8]/5">
              <div className="flex items-center gap-3">
                <div className="p-2.5 bg-[#0369a1] text-white rounded-xl shadow-lg shadow-[#0369a1]/20">
                  {editingRule ? <Edit2 size={20} /> : <Plus size={20} />}
                </div>
                <h3 className="text-xl font-bold text-[#1a1a1a] dark:text-slate-100">
                  {editingRule ? t('admin.autoCorrectRules.editRule') : t('admin.autoCorrectRules.createNew')}
                </h3>
              </div>
              <button 
                onClick={() => setIsModalOpen(false)} 
                className="p-2 hover:bg-slate-200 dark:hover:bg-slate-805 text-slate-400 dark:text-slate-500 hover:text-[#1a1a1a] dark:hover:text-slate-100 rounded-xl transition-all"
              >
                <X size={20} strokeWidth={2.5} />
              </button>
            </div>

            <form onSubmit={handleSubmit} className="p-8 space-y-6 overflow-y-auto max-h-[70vh]">
              <div className="space-y-2">
                <label className="block text-sm font-bold text-slate-400 dark:text-slate-500 uppercase tracking-widest px-1">
                  {t('admin.autoCorrectRules.misspelled')} <span className="text-red-500">*</span>
                </label>
                <input
                  autoFocus
                  required
                  disabled={!!editingRule}
                  type="text"
                  value={misspelled}
                  onChange={(e) => setMisspelled(e.target.value)}
                  className={`w-full px-5 py-3.5 border-2 rounded-2xl outline-none focus:border-[#0369a1] dark:focus:border-[#38bdf8] transition-all uyghur-text text-xl ${
                    editingRule 
                      ? 'bg-slate-50 dark:bg-slate-800/50 border-slate-100 dark:border-slate-800 text-slate-400 dark:text-slate-500 cursor-not-allowed' 
                      : 'bg-white dark:bg-slate-950 border-slate-100 dark:border-slate-800 text-slate-800 dark:text-slate-100 placeholder:text-slate-400 dark:placeholder:text-slate-500'
                  }`}
                  placeholder={t('admin.autoCorrectRules.misspelled')}
                />
              </div>

              <div className="space-y-2">
                <label className="block text-sm font-bold text-slate-400 dark:text-slate-500 uppercase tracking-widest px-1">
                  {t('admin.autoCorrectRules.corrected')} <span className="text-red-500">*</span>
                </label>
                <input
                  required
                  type="text"
                  value={corrected}
                  onChange={(e) => setCorrected(e.target.value)}
                  className="w-full px-5 py-3.5 border-2 border-slate-100 dark:border-slate-800 rounded-2xl bg-white dark:bg-slate-950 text-slate-800 dark:text-slate-100 placeholder:text-slate-400 dark:placeholder:text-slate-500 outline-none focus:border-[#0369a1] dark:focus:border-[#38bdf8] transition-all uyghur-text text-xl"
                  placeholder={t('admin.autoCorrectRules.corrected')}
                />
              </div>

              <div className="space-y-2">
                <label className="block text-sm font-bold text-slate-400 dark:text-slate-500 uppercase tracking-widest px-1">
                  {t('admin.autoCorrectRules.description')}
                </label>
                <textarea
                  rows={3}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  className="w-full px-5 py-3.5 border-2 border-slate-100 dark:border-slate-800 rounded-2xl bg-white dark:bg-slate-950 text-slate-800 dark:text-slate-100 placeholder:text-slate-400 dark:placeholder:text-slate-500 outline-none focus:border-[#0369a1] dark:focus:border-[#38bdf8] transition-all uyghur-text text-base resize-none"
                  placeholder={t('admin.autoCorrectRules.description')}
                />
              </div>

              <div className="flex items-center gap-3 px-1">
                <button
                  type="button"
                  onClick={() => setIsActive(!isActive)}
                  className={`w-12 h-6 rounded-full transition-all relative ${isActive ? 'bg-emerald-500' : 'bg-slate-200 dark:bg-slate-800'}`}
                >
                  <div className={`absolute top-1 w-4 h-4 bg-white rounded-full transition-all ${isActive ? 'left-1' : 'left-7'}`} />
                </button>
                <span className="text-sm font-bold text-slate-655 dark:text-slate-400 uppercase tracking-wide">
                  {t('admin.autoCorrectRules.isActive')}
                </span>
              </div>
            </form>

            <div className="px-8 py-6 bg-slate-50 dark:bg-slate-950/40 border-t border-slate-100 dark:border-slate-800 flex items-center justify-end gap-3">
              <button
                type="button"
                onClick={() => setIsModalOpen(false)}
                className="px-6 py-2.5 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 text-slate-600 dark:text-slate-400 rounded-xl hover:bg-slate-50 dark:hover:bg-slate-800 transition-all font-bold uppercase tracking-widest text-xs"
              >
                {t('common.cancel')}
              </button>
              <button
                onClick={handleSubmit}
                disabled={isSubmitting || !misspelled.trim() || !corrected.trim()}
                className="flex-1 sm:flex-none flex items-center justify-center gap-2 px-8 py-2.5 bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950 rounded-xl shadow-lg shadow-[#0369a1]/20 dark:shadow-[#38bdf8]/10 hover:bg-[#0284c7] dark:hover:bg-[#38bdf8]/90 transition-all active:scale-95 disabled:opacity-50 font-bold uppercase tracking-widest text-xs"
              >
                {isSubmitting ? <Loader2 size={16} className="animate-spin" /> : <Save size={16} />}
                {t('common.save')}
              </button>
            </div>
          </div>
        </div>,
        document.body
      )}

    {/* Delete Confirmation Modal */}
    {isDeleting && createPortal(
        <div className="fixed inset-0 z-[210] flex items-center justify-center p-4">
          <div className="absolute inset-0 bg-slate-900/40 backdrop-blur-sm animate-fade-in" onClick={() => setIsDeleting(null)} />
          <div className="relative w-full max-w-sm bg-white dark:bg-slate-900 rounded-[40px] p-8 shadow-2xl animate-scale-up border border-[#0369a1]/10 dark:border-slate-800 flex flex-col items-center text-center">
            <div className="w-20 h-20 bg-red-50 dark:bg-red-950/20 text-red-500 rounded-full flex items-center justify-center mb-6 shadow-inner ring-8 ring-red-50/50 dark:ring-red-950/10">
              <Trash2 size={40} />
            </div>
            <h3 className="text-2xl font-bold text-[#1a1a1a] dark:text-slate-100 mb-3 uyghur-text">
              {t('common.delete')}
            </h3>
            <p className="text-slate-500 dark:text-slate-400 mb-8 uyghur-text leading-relaxed">
              {t('admin.autoCorrectRules.confirmDelete')}
              <span className="block mt-2 font-bold text-red-500 text-lg">
                "{isDeleting.misspelled_word}" → "{isDeleting.corrected_word}"
              </span>
            </p>
            <div className="flex gap-3 w-full">
              <button
                onClick={() => setIsDeleting(null)}
                className="flex-1 py-3 bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-400 rounded-2xl font-bold uppercase tracking-widest text-xs hover:bg-slate-200 dark:hover:bg-slate-700 transition-all active:scale-95"
              >
                {t('common.cancel')}
              </button>
              <button
                onClick={handleDelete}
                disabled={isSubmitting}
                className="flex-1 py-3 bg-red-500 dark:bg-red-600 text-white rounded-2xl font-bold uppercase tracking-widest text-xs shadow-lg shadow-red-500/20 hover:bg-red-600 dark:hover:bg-red-700 transition-all active:scale-95 disabled:opacity-50"
              >
                {isSubmitting ? <Loader2 size={16} className="animate-spin mx-auto" /> : t('common.delete')}
              </button>
            </div>
          </div>
        </div>,
        document.body
      )}
    </>
  );
}

export default AutoCorrectRulesPanel;
