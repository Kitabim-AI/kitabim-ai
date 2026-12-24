import { Check, ChevronDown } from 'lucide-react';
import React, { useEffect, useId, useRef, useState } from 'react';
import { useI18n } from '../../i18n/I18nContext';
import { isLtrLanguage } from '../../i18n/i18n';
import { DICTIONARY_SUB_TABS, SearchTabKey } from './searchTabsConfig';

interface DictionaryScopeDropdownProps {
  activeSubTab: SearchTabKey;
  onSelect: (tab: SearchTabKey) => void;
}

export const DictionaryScopeDropdown: React.FC<DictionaryScopeDropdownProps> = ({
  activeSubTab,
  onSelect,
}) => {
  const { t, language, dir } = useI18n();
  const isEn = isLtrLanguage(language);
  const uiTextClass = isEn ? '' : 'uyghur-text';
  const effectiveDir = dir ?? (isEn ? 'ltr' : 'rtl');

  const [isOpen, setIsOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const optionRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const listboxId = useId();

  const currentTab =
    DICTIONARY_SUB_TABS.find((tab) => tab.key === activeSubTab) || DICTIONARY_SUB_TABS[0];
  const currentTabLabel = t(currentTab.optionLabelKey || currentTab.labelKey);
  const CurrentIcon = currentTab.icon;

  // Close menu on outside click / touch
  useEffect(() => {
    if (!isOpen) return;
    const handleOutside = (e: MouseEvent | TouchEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setIsOpen(false);
      }
    };
    document.addEventListener('mousedown', handleOutside);
    document.addEventListener('touchstart', handleOutside);
    return () => {
      document.removeEventListener('mousedown', handleOutside);
      document.removeEventListener('touchstart', handleOutside);
    };
  }, [isOpen]);

  // Focus active option when menu opens
  useEffect(() => {
    if (!isOpen) return;
    const activeIndex = Math.max(
      0,
      DICTIONARY_SUB_TABS.findIndex((tab) => tab.key === activeSubTab)
    );
    const frame = requestAnimationFrame(() => {
      optionRefs.current[activeIndex]?.focus();
    });
    return () => cancelAnimationFrame(frame);
  }, [isOpen, activeSubTab]);

  const handleTriggerKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      setIsOpen(true);
    } else if (e.key === 'Escape' && isOpen) {
      e.preventDefault();
      e.stopPropagation();
      setIsOpen(false);
    }
  };

  const handleOptionKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>, index: number) => {
    const count = DICTIONARY_SUB_TABS.length;
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      setIsOpen(false);
      triggerRef.current?.focus();
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      optionRefs.current[(index + 1) % count]?.focus();
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      optionRefs.current[(index - 1 + count) % count]?.focus();
    } else if (e.key === 'Home') {
      e.preventDefault();
      optionRefs.current[0]?.focus();
    } else if (e.key === 'End') {
      e.preventDefault();
      optionRefs.current[count - 1]?.focus();
    }
  };

  const handleChoose = (tabKey: SearchTabKey) => {
    setIsOpen(false);
    onSelect(tabKey);
  };

  return (
    <div
      ref={rootRef}
      className="relative flex items-center shrink-0 ps-2 sm:ps-2.5"
      dir={effectiveDir}
    >
      <button
        ref={triggerRef}
        type="button"
        data-testid="dictionary-scope-trigger"
        aria-haspopup="listbox"
        aria-expanded={isOpen}
        aria-controls={isOpen ? listboxId : undefined}
        aria-label={`${t('home.dictionaryMenu.selectLabel')}: ${currentTabLabel}`}
        title={currentTabLabel}
        onClick={() => setIsOpen((prev) => !prev)}
        onKeyDown={handleTriggerKeyDown}
        className={`inline-flex items-center gap-1.5 px-2.5 sm:px-3 py-1.5 sm:py-2 rounded-full border border-[#0369a1]/25 dark:border-[#38bdf8]/30 bg-[#0369a1]/10 dark:bg-[#38bdf8]/15 hover:bg-[#0369a1]/15 dark:hover:bg-[#38bdf8]/20 text-[#0369a1] dark:text-[#38bdf8] text-xs font-semibold transition-colors cursor-pointer whitespace-nowrap outline-none focus-visible:ring-2 focus-visible:ring-[#0369a1] dark:focus-visible:ring-[#38bdf8] ${uiTextClass}`}
      >
        <CurrentIcon size={15} strokeWidth={2.2} className="shrink-0" aria-hidden="true" />
        <span className={`hidden sm:inline max-w-[160px] truncate ${isEn ? '' : 'mt-[1px]'}`}>
          {currentTabLabel}
        </span>
        <ChevronDown
          size={14}
          strokeWidth={2.4}
          aria-hidden="true"
          className={`shrink-0 transition-transform duration-150 ${isOpen ? 'rotate-180' : ''}`}
        />
      </button>

      <span
        className="mx-2 h-6 w-px bg-slate-200 dark:bg-slate-700 shrink-0"
        aria-hidden="true"
      />

      {isOpen && (
        <div
          id={listboxId}
          role="listbox"
          aria-label={t('home.dictionaryMenu.title')}
          data-testid="dictionary-scope-menu"
          className="absolute top-full mt-2 start-0 z-30 w-[264px] max-w-[calc(100vw-2.5rem)] rounded-2xl bg-white/95 dark:bg-slate-900/95 backdrop-blur-2xl border border-slate-200/80 dark:border-slate-700/80 shadow-2xl p-1.5 space-y-0.5 animate-in fade-in duration-150"
        >
          <div
            className={`px-2.5 pt-1.5 pb-1 text-xs font-semibold text-slate-500 dark:text-slate-400 ${uiTextClass}`}
          >
            {t('home.dictionaryMenu.title')}
          </div>
          {DICTIONARY_SUB_TABS.map((tab, index) => {
            const Icon = tab.icon;
            const isSelected = tab.key === activeSubTab;
            return (
              <button
                key={tab.key}
                ref={(el) => {
                  optionRefs.current[index] = el;
                }}
                type="button"
                role="option"
                aria-selected={isSelected}
                data-testid={`dictionary-scope-option-${tab.key}`}
                onClick={() => handleChoose(tab.key)}
                onKeyDown={(e) => handleOptionKeyDown(e, index)}
                className={`w-full flex items-center gap-2.5 px-2.5 py-2 rounded-xl text-start transition-colors cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-[#0369a1] dark:focus-visible:ring-[#38bdf8] ${
                  isSelected
                    ? 'bg-[#0369a1]/10 dark:bg-[#38bdf8]/15 border border-[#0369a1]/25 dark:border-[#38bdf8]/30 font-semibold text-[#0369a1] dark:text-[#38bdf8]'
                    : 'border border-transparent text-slate-800 dark:text-slate-100 hover:bg-slate-100/80 dark:hover:bg-slate-800/70'
                }`}
              >
                <span
                  className={`w-8 h-8 rounded-lg flex items-center justify-center shrink-0 ${
                    isSelected
                      ? 'bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950'
                      : 'bg-slate-100 dark:bg-slate-800 text-slate-500 dark:text-slate-400'
                  }`}
                >
                  <Icon size={16} strokeWidth={2} aria-hidden="true" />
                </span>
                <span className="min-w-0 flex-1">
                  <span className={`block text-xs sm:text-sm truncate ${uiTextClass}`}>
                    {t(tab.optionLabelKey || tab.labelKey)}
                  </span>
                  {tab.descriptionKey && (
                    <span
                      className={`block text-xs font-normal text-slate-500 dark:text-slate-400 truncate ${uiTextClass}`}
                    >
                      {t(tab.descriptionKey)}
                    </span>
                  )}
                </span>
                {isSelected && (
                  <Check
                    size={16}
                    strokeWidth={2.5}
                    className="shrink-0 text-[#0369a1] dark:text-[#38bdf8]"
                    aria-hidden="true"
                  />
                )}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
};
