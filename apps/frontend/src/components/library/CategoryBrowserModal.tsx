import { LibraryCategoryCount } from '@shared/types';
import { ArrowDownWideNarrow, ArrowUpAZ, Check, LayoutGrid, Search, X } from 'lucide-react';
import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import { getCategoryLabel } from '../../constants/categories';
import { useI18n } from '../../i18n/I18nContext';
import { isLtrLanguage } from '../../i18n/i18n';

interface CategoryBrowserModalProps {
  isOpen: boolean;
  categories: LibraryCategoryCount[];
  selectedCategory: string;
  onSelectCategory: (category: string) => void;
  onClose: () => void;
}

export const CategoryBrowserModal: React.FC<CategoryBrowserModalProps> = ({
  isOpen,
  categories,
  selectedCategory,
  onSelectCategory,
  onClose,
}) => {
  const { t, language } = useI18n();
  const dir = isLtrLanguage(language) ? 'ltr' : 'rtl';
  const titleId = useId();
  const dialogRef = useRef<HTMLDialogElement>(null);

  const [query, setQuery] = useState('');
  const [sortMode, setSortMode] = useState<'count' | 'alpha'>('count');

  useEffect(() => {
    if (isOpen) {
      setQuery('');
    }
  }, [isOpen]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog || !isOpen) return;

    if (!dialog.open) {
      if (typeof dialog.showModal === 'function') {
        dialog.showModal();
      } else {
        dialog.setAttribute('open', '');
      }
    }

    const handleClose = () => {
      dialog.returnValue = '';
      onClose();
    };
    dialog.addEventListener('close', handleClose);

    let cleanupFallback: (() => void) | undefined;
    if (typeof HTMLDialogElement !== 'undefined' && !('closedBy' in HTMLDialogElement.prototype)) {
      const handleBackdropClick = (event: MouseEvent) => {
        if (event.target !== dialog) return;
        const rect = dialog.getBoundingClientRect();
        const isInside =
          rect.top <= event.clientY &&
          event.clientY <= rect.top + rect.height &&
          rect.left <= event.clientX &&
          event.clientX <= rect.left + rect.width;
        if (!isInside) {
          if (typeof dialog.close === 'function') dialog.close();
          else onClose();
        }
      };
      dialog.addEventListener('click', handleBackdropClick);
      cleanupFallback = () => dialog.removeEventListener('click', handleBackdropClick);
    }

    return () => {
      dialog.removeEventListener('close', handleClose);
      cleanupFallback?.();
    };
  }, [isOpen, onClose]);

  const filteredCategories = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = q
      ? categories.filter((c) => {
          const enLabel = getCategoryLabel(c.name, 'en').toLowerCase();
          return c.name.toLowerCase().includes(q) || enLabel.includes(q);
        })
      : [...categories];

    if (sortMode === 'alpha') {
      list.sort((a, b) =>
        getCategoryLabel(a.name, language).localeCompare(getCategoryLabel(b.name, language))
      );
    } else {
      list.sort((a, b) => b.count - a.count || a.name.localeCompare(b.name));
    }
    return list;
  }, [categories, query, sortMode, language]);

  if (!isOpen) return null;

  const closeDialog = () => {
    const el = dialogRef.current;
    if (el && typeof el.close === 'function' && el.open) {
      el.close();
    } else {
      onClose();
    }
  };

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      dir={dir}
      {...({ closedby: 'any' } as any)}
      className="book-preview-dialog p-0 w-[min(860px,calc(100vw-1.5rem))] max-h-[82dvh] rounded-[28px] border border-[#0369a1]/20 dark:border-[#38bdf8]/25 bg-white/95 dark:bg-slate-950/95 backdrop-blur-2xl text-[#1a1a1a] dark:text-slate-100 shadow-2xl overflow-hidden"
    >
      {/* Header */}
      <div className="px-5 sm:px-7 py-4 sm:py-5 border-b border-slate-200 dark:border-slate-800 flex items-center justify-between gap-4 shrink-0">
        <div className="flex items-center gap-3 min-w-0">
          <div className="w-10 h-10 rounded-xl bg-[#0369a1]/10 dark:bg-[#38bdf8]/15 text-[#0369a1] dark:text-[#38bdf8] flex items-center justify-center shrink-0">
            <LayoutGrid size={20} />
          </div>
          <div className="min-w-0">
            <h1
              id={titleId}
              className="text-base sm:text-xl font-bold text-[#1a1a1a] dark:text-slate-100 truncate uyghur-text"
            >
              {t('library.showcase.browseCategories')}
            </h1>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              {categories.length} {t('library.showcase.filterByCategory')}
            </p>
          </div>
        </div>

        <form method="dialog" className="shrink-0">
          <button
            type="submit"
            value="close"
            aria-label={t('common.close')}
            className="w-9 h-9 sm:w-10 sm:h-10 rounded-xl bg-slate-100 dark:bg-slate-900 hover:bg-slate-200 dark:hover:bg-slate-800 text-slate-600 dark:text-slate-300 flex items-center justify-center cursor-pointer transition-colors"
          >
            <X size={18} />
          </button>
        </form>
      </div>

      {/* Search & Sort Controls */}
      <div className="px-5 sm:px-7 py-3.5 border-b border-slate-200/70 dark:border-slate-800/70 flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3 bg-slate-50/60 dark:bg-slate-900/40 shrink-0">
        <div className="relative flex-1 group w-full">
          <div className="absolute inset-y-0 start-4 md:start-5 flex items-center pointer-events-none text-[#0369a1] dark:text-[#38bdf8] transition-colors z-10 font-bold">
            <Search size={18} strokeWidth={3} className="md:w-5 md:h-5" />
          </div>
          <input
            type="text"
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t('library.showcase.searchCategoriesPlaceholder')}
            className={`w-full ps-11 md:ps-14 py-2.5 md:py-3 bg-white dark:bg-slate-900 border-2 border-[#0369a1]/10 dark:border-[#38bdf8]/10 rounded-2xl uyghur-text outline-none focus:border-[#0369a1] dark:focus:border-[#38bdf8] text-slate-800 dark:text-slate-100 transition-all shadow-sm placeholder:text-slate-400 dark:placeholder:text-slate-500 text-base md:pe-14 ${
              query ? 'pe-11' : 'pe-4'
            }`}
          />
          {query && (
            <div className="absolute inset-y-0 end-3 md:end-4 flex items-center gap-1 md:gap-2 z-10">
              <button
                type="button"
                onClick={() => setQuery('')}
                aria-label={t('common.clear')}
                title={t('common.clear')}
                className="p-1.5 md:p-2 text-slate-300 dark:text-slate-500 hover:text-red-500 dark:hover:text-red-400 transition-colors cursor-pointer"
              >
                <X strokeWidth={2.5} className="w-4 h-4 md:w-5 md:h-5" />
              </button>
            </div>
          )}
        </div>

        <div className="flex items-center gap-1.5 shrink-0 self-end sm:self-auto">
          <button
            type="button"
            onClick={() => setSortMode('count')}
            className={`px-3 py-2 rounded-xl text-xs font-semibold inline-flex items-center gap-1.5 cursor-pointer transition-colors uyghur-text ${
              sortMode === 'count'
                ? 'bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950'
                : 'bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border border-slate-200 dark:border-slate-800'
            }`}
          >
            <ArrowDownWideNarrow size={14} />
            <span>{t('library.showcase.sortCategoriesCount')}</span>
          </button>
          <button
            type="button"
            onClick={() => setSortMode('alpha')}
            className={`px-3 py-2 rounded-xl text-xs font-semibold inline-flex items-center gap-1.5 cursor-pointer transition-colors uyghur-text ${
              sortMode === 'alpha'
                ? 'bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950'
                : 'bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border border-slate-200 dark:border-slate-800'
            }`}
          >
            <ArrowUpAZ size={14} />
            <span>{t('library.showcase.sortCategoriesAlpha')}</span>
          </button>
        </div>
      </div>

      {/* Multi-column Scrollable Category Grid */}
      <div className="p-5 sm:p-7 overflow-y-auto flex-1 min-h-0 custom-scrollbar">
        {filteredCategories.length === 0 ? (
          <div className="py-12 text-center text-sm text-slate-400 dark:text-slate-500 uyghur-text">
            {t('library.showcase.noCategoriesFound')}
          </div>
        ) : (
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-2.5">
            {!query.trim() && (
              <button
                type="button"
                onClick={() => {
                  closeDialog();
                  onSelectCategory('');
                }}
                className={`p-3 rounded-2xl text-start flex items-center justify-between gap-2 cursor-pointer transition-all border uyghur-text ${
                  !selectedCategory
                    ? 'bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950 border-[#0369a1] dark:border-[#38bdf8] font-bold shadow-sm'
                    : 'bg-slate-50/90 dark:bg-slate-900/60 hover:bg-[#0369a1]/8 dark:hover:bg-[#38bdf8]/10 text-slate-700 dark:text-slate-200 border-slate-200/80 dark:border-slate-800'
                }`}
              >
                <span className="text-xs sm:text-sm truncate">
                  {t('library.showcase.allCategories')}
                </span>
                {!selectedCategory && <Check size={14} className="shrink-0" />}
              </button>
            )}

            {filteredCategories.map((cat) => {
              const active = selectedCategory === cat.name;
              return (
                <button
                  key={cat.name}
                  type="button"
                  onClick={() => {
                    closeDialog();
                    onSelectCategory(active ? '' : cat.name);
                  }}
                  className={`p-3 rounded-2xl text-start flex items-center justify-between gap-2 cursor-pointer transition-all border uyghur-text ${
                    active
                      ? 'bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950 border-[#0369a1] dark:border-[#38bdf8] font-bold shadow-sm'
                      : 'bg-slate-50/90 dark:bg-slate-900/60 hover:bg-[#0369a1]/8 dark:hover:bg-[#38bdf8]/10 text-slate-700 dark:text-slate-200 border-slate-200/80 dark:border-slate-800'
                  }`}
                >
                  <span className="text-xs sm:text-sm truncate" title={getCategoryLabel(cat.name, language)}>
                    {getCategoryLabel(cat.name, language)}
                  </span>
                  {cat.count > 0 && (
                    <span
                      className={`text-[11px] px-2 py-0.5 rounded-full shrink-0 font-semibold ${
                        active
                          ? 'bg-white/20 text-white dark:bg-slate-950/20 dark:text-slate-950'
                          : 'bg-slate-200/80 dark:bg-slate-800 text-slate-500 dark:text-slate-400'
                      }`}
                    >
                      {cat.count}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        )}
      </div>
    </dialog>
  );
};
