import { Plus, Save, Tag, X } from 'lucide-react';
import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { getCategoryLabel } from '../../constants/categories';
import { useI18n } from '../../i18n/I18nContext';

const INVISIBLE_CHARS = /[\u200B-\u200D\uFEFF]/g;

function cleanCategoryValue(value: string): string {
  return value.replace(INVISIBLE_CHARS, '').trim();
}

interface TagEditorProps {
  isOpen: boolean;
  onOpen?: () => void;
  onClose: () => void;
  onSave: () => void;
  items: string[];
  tempValue: string;
  onTempValueChange: (val: string) => void;
  onAddItem: (val: string) => void;
  onRemoveItem: (index: number) => void;
  /** Tags displayed when closed (and fallback suggestion pool if suggestedCategories is omitted). */
  existingItems: string[];
  /** Full pool of known categories across all books for autocomplete suggestions. */
  suggestedCategories?: string[];
  placeholder?: string;
  hideActions?: boolean;
  autoFocus?: boolean;
}

const MAX_SUGGESTIONS = 25;
const DROPDOWN_MAX_HEIGHT = 240;

export const TagEditor: React.FC<TagEditorProps> = ({
  isOpen,
  onOpen,
  onClose,
  onSave,
  items,
  tempValue,
  onTempValueChange,
  onAddItem,
  onRemoveItem,
  existingItems,
  suggestedCategories,
  placeholder,
  hideActions,
  autoFocus = false,
}) => {
  const { t, language, dir } = useI18n();
  const effectiveDir = dir ?? (language === 'en' ? 'ltr' : 'rtl');
  const [showSuggestions, setShowSuggestions] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const [dropdownStyle, setDropdownStyle] = useState<React.CSSProperties | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const dropdownRef = useRef<HTMLDivElement>(null);
  const optionRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const listboxId = useId();

  // Preserve order from suggestedCategories (typically sorted by frequency from API)
  const allCategories = useMemo(() => {
    const source = suggestedCategories ?? existingItems;
    const seen = new Set<string>();
    const result: string[] = [];
    for (const raw of source) {
      const cleaned = cleanCategoryValue(raw);
      if (cleaned && !seen.has(cleaned)) {
        seen.add(cleaned);
        result.push(cleaned);
      }
    }
    return result;
  }, [suggestedCategories, existingItems]);

  const normalizedItems = useMemo(
    () => new Set(items.map(cleanCategoryValue)),
    [items]
  );

  // Filter suggestions: exclude already-added items, rank startsWith before substring match.
  // In English UI mode, also match against the translated display label while inserting the canonical Uyghur value.
  const suggestions = useMemo(() => {
    const available = allCategories.filter(cat => !normalizedItems.has(cat));
    const query = cleanCategoryValue(tempValue).toLowerCase();
    if (!query) return available.slice(0, MAX_SUGGESTIONS);

    const exactMatches: string[] = [];
    const prefixMatches: string[] = [];
    const substringMatches: string[] = [];

    for (const cat of available) {
      const catLower = cat.toLowerCase();
      const labelLower = language === 'en' ? getCategoryLabel(cat, 'en').toLowerCase() : '';
      if (catLower === query || (labelLower && labelLower === query)) {
        exactMatches.push(cat);
      } else if (catLower.startsWith(query) || (labelLower && labelLower.startsWith(query))) {
        prefixMatches.push(cat);
      } else if (catLower.includes(query) || (labelLower && labelLower.includes(query))) {
        substringMatches.push(cat);
      }
    }

    return [...exactMatches, ...prefixMatches, ...substringMatches].slice(0, MAX_SUGGESTIONS);
  }, [tempValue, allCategories, normalizedItems, language]);

  const cleanedTemp = cleanCategoryValue(tempValue);
  const hasExactMatch = useMemo(() => {
    if (!cleanedTemp) return true;
    const q = cleanedTemp.toLowerCase();
    return (
      normalizedItems.has(cleanedTemp) ||
      allCategories.some(cat => cat.toLowerCase() === q)
    );
  }, [cleanedTemp, allCategories, normalizedItems]);

  // Show a "create new" row when user types a value not in existing categories or already added
  const showCreateOption = Boolean(cleanedTemp) && !hasExactMatch && !normalizedItems.has(cleanedTemp);
  const isDropdownVisible = isOpen && showSuggestions && (suggestions.length > 0 || showCreateOption);

  // Keep activeIndex in bounds when filtered suggestions change
  useEffect(() => {
    if (!isDropdownVisible) {
      setActiveIndex(-1);
      return;
    }
    setActiveIndex(prev => (prev >= suggestions.length ? -1 : prev));
  }, [isDropdownVisible, suggestions.length]);

  // Scroll highlighted option into view
  useEffect(() => {
    if (activeIndex >= 0) {
      optionRefs.current[activeIndex]?.scrollIntoView?.({ block: 'nearest' });
    }
  }, [activeIndex]);

  // Position portal dropdown relative to input (avoids clipping inside overflow-hidden/x-auto tables)
  const updateDropdownPosition = useCallback(() => {
    const input = inputRef.current;
    if (!input) return;
    const rect = input.getBoundingClientRect();
    const spaceBelow = window.innerHeight - rect.bottom - 8;
    const spaceAbove = rect.top - 8;
    const openAbove = spaceBelow < Math.min(DROPDOWN_MAX_HEIGHT, 160) && spaceAbove > spaceBelow;
    const maxHeight = Math.max(100, Math.min(DROPDOWN_MAX_HEIGHT, openAbove ? spaceAbove : spaceBelow));

    setDropdownStyle({
      position: 'fixed',
      left: rect.left,
      width: rect.width,
      maxHeight,
      zIndex: 9999,
      ...(openAbove
        ? { bottom: window.innerHeight - rect.top + 4 }
        : { top: rect.bottom + 4 }),
    });
  }, []);

  useEffect(() => {
    if (!isDropdownVisible) return;
    updateDropdownPosition();
    window.addEventListener('scroll', updateDropdownPosition, true);
    window.addEventListener('resize', updateDropdownPosition);
    return () => {
      window.removeEventListener('scroll', updateDropdownPosition, true);
      window.removeEventListener('resize', updateDropdownPosition);
    };
  }, [isDropdownVisible, updateDropdownPosition, suggestions.length, showCreateOption]);

  // Handle clicking outside to close suggestions
  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (
        dropdownRef.current &&
        !dropdownRef.current.contains(event.target as Node) &&
        inputRef.current &&
        !inputRef.current.contains(event.target as Node)
      ) {
        setShowSuggestions(false);
        setActiveIndex(-1);
      }
    };

    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  const handleAddTag = (value: string) => {
    const cleaned = cleanCategoryValue(value);
    if (cleaned && !normalizedItems.has(cleaned)) {
      onAddItem(cleaned);
      setActiveIndex(-1);
    }
    setShowSuggestions(false);
  };

  const activeOptionId =
    isDropdownVisible && activeIndex >= 0 && activeIndex < suggestions.length
      ? `${listboxId}-opt-${activeIndex}`
      : undefined;

  if (isOpen) {
    return (
      <div className="flex flex-col gap-2 w-full" dir={effectiveDir}>
        {/* Input with + button */}
        <div className="relative w-full">
          <div className="relative flex items-center w-full">
            <input
              ref={inputRef}
              autoFocus={autoFocus}
              type="text"
              role="combobox"
              aria-autocomplete="list"
              aria-expanded={isDropdownVisible}
              aria-controls={isDropdownVisible ? listboxId : undefined}
              aria-activedescendant={activeOptionId}
              aria-label={placeholder}
              autoComplete="off"
              spellCheck={false}
              value={tempValue}
              onChange={e => {
                const raw = e.target.value;
                if (raw.endsWith(',') || raw.endsWith('،')) {
                  handleAddTag(raw.slice(0, -1));
                } else {
                  onTempValueChange(raw);
                  setActiveIndex(-1);
                  setShowSuggestions(true);
                }
              }}
              onKeyDown={e => {
                if (e.key === 'ArrowDown') {
                  e.preventDefault();
                  if (!showSuggestions) {
                    setShowSuggestions(true);
                    if (suggestions.length > 0) setActiveIndex(0);
                  } else if (suggestions.length > 0) {
                    setActiveIndex(prev => (prev + 1) % suggestions.length);
                  }
                } else if (e.key === 'ArrowUp') {
                  e.preventDefault();
                  if (!showSuggestions) {
                    setShowSuggestions(true);
                    if (suggestions.length > 0) setActiveIndex(suggestions.length - 1);
                  } else if (suggestions.length > 0) {
                    setActiveIndex(prev => (prev <= 0 ? suggestions.length - 1 : prev - 1));
                  }
                } else if (e.key === 'Enter') {
                  e.preventDefault();
                  if (isDropdownVisible && activeIndex >= 0 && suggestions[activeIndex]) {
                    handleAddTag(suggestions[activeIndex]);
                  } else if (cleanedTemp) {
                    handleAddTag(cleanedTemp);
                  } else if (onSave) {
                    onSave();
                  }
                } else if (e.key === 'Backspace' && !tempValue && items.length > 0) {
                  onRemoveItem(items.length - 1);
                } else if (e.key === 'Escape') {
                  if (showSuggestions) {
                    e.stopPropagation();
                    setShowSuggestions(false);
                    setActiveIndex(-1);
                  }
                }
              }}
              onFocus={() => setShowSuggestions(true)}
              onBlur={() => {
                // Close when focus moves out via Tab (option mousedown uses preventDefault)
                setShowSuggestions(false);
                setActiveIndex(-1);
              }}
              className="ps-4 pe-12 py-2 text-[16px] border-2 border-[#0369a1] dark:border-[#38bdf8] rounded-xl bg-white dark:bg-slate-950 text-slate-800 dark:text-slate-100 placeholder:text-slate-400 dark:placeholder:text-slate-500 w-full outline-none focus:ring-4 focus:ring-[#0369a1]/10 dark:focus:ring-[#38bdf8]/10 transition-all font-normal text-start"
              dir="rtl"
              placeholder={placeholder}
            />

            {/* Add button - Positioned absolutely inside the input area */}
            <button
              type="button"
              onMouseDown={e => e.preventDefault()}
              onClick={() => handleAddTag(tempValue)}
              disabled={!cleanedTemp}
              className="absolute left-2 p-1.5 bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8] rounded-lg hover:bg-[#0369a1] dark:hover:bg-[#38bdf8] hover:text-white dark:hover:text-slate-950 transition-all disabled:opacity-0 disabled:pointer-events-none"
              title={t('common.add') || 'Add'}
              aria-label={t('common.add') || 'Add'}
            >
              <Plus size={18} strokeWidth={2.5} aria-hidden="true" />
            </button>
          </div>

          {!hideActions && (
            <div className="flex gap-1 mt-2 justify-end">
              <button
                type="button"
                onClick={() => {
                  if (cleanedTemp && !normalizedItems.has(cleanedTemp)) {
                    onAddItem(cleanedTemp);
                  }
                  onTempValueChange('');
                  setShowSuggestions(false);
                  onSave();
                }}
                className="p-2 bg-[#0369a1] text-white rounded-xl hover:bg-[#0284c7]"
                aria-label={t('common.save') || 'Save'}
              >
                <Save size={16} aria-hidden="true" />
              </button>
              <button
                type="button"
                onClick={onClose}
                className="p-2 bg-slate-100 dark:bg-slate-800 text-slate-500 dark:text-slate-400 rounded-xl"
                aria-label={t('common.cancel') || 'Cancel'}
              >
                <X size={16} aria-hidden="true" />
              </button>
            </div>
          )}

          {/* Portal autocomplete dropdown to avoid table overflow clipping */}
          {isDropdownVisible && dropdownStyle && createPortal(
            <div
              ref={dropdownRef}
              id={listboxId}
              role="listbox"
              aria-label={placeholder}
              dir={effectiveDir}
              style={{ ...dropdownStyle, borderRadius: '12px' }}
              className="glass-panel border border-[#0369a1]/20 dark:border-[#38bdf8]/20 bg-white dark:bg-slate-900 shadow-2xl overflow-y-auto custom-scrollbar"
            >
              <div className="py-1">
                {suggestions.map((suggestion, idx) => {
                  const isActive = idx === activeIndex;
                  const enLabel = language === 'en' ? getCategoryLabel(suggestion, 'en') : suggestion;
                  const showSecondaryLabel = language === 'en' && enLabel !== suggestion;
                  return (
                    <button
                      key={suggestion}
                      ref={el => { optionRefs.current[idx] = el; }}
                      id={`${listboxId}-opt-${idx}`}
                      type="button"
                      role="option"
                      aria-selected={isActive}
                      onMouseDown={e => e.preventDefault()}
                      onMouseEnter={() => setActiveIndex(idx)}
                      onClick={() => handleAddTag(suggestion)}
                      className={`w-full px-3 py-2 text-[13px] transition-colors flex items-center gap-2 text-start ${
                        isActive
                          ? 'bg-[#0369a1]/15 dark:bg-[#38bdf8]/20 text-[#0369a1] dark:text-[#38bdf8]'
                          : 'text-[#1a1a1a] dark:text-slate-100 hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10'
                      }`}
                    >
                      <Tag size={12} className="text-[#0369a1] dark:text-[#38bdf8] shrink-0" aria-hidden="true" />
                      <span dir="rtl" className="truncate">{suggestion}</span>
                      {showSecondaryLabel && (
                        <span className="ms-auto text-[11px] text-slate-400 dark:text-slate-500 truncate">
                          {enLabel}
                        </span>
                      )}
                    </button>
                  );
                })}
                {showCreateOption && (
                  <button
                    type="button"
                    role="option"
                    aria-selected={false}
                    onMouseDown={e => e.preventDefault()}
                    onClick={() => handleAddTag(cleanedTemp)}
                    className={`w-full px-3 py-2 text-[13px] text-[#0369a1] dark:text-[#38bdf8] hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10 transition-colors flex items-center gap-2 text-start ${
                      suggestions.length > 0 ? 'border-t border-slate-100 dark:border-slate-800' : ''
                    }`}
                  >
                    <Plus size={12} className="shrink-0" aria-hidden="true" />
                    <span className="truncate">
                      {t('common.add') || 'Add'}: <bdi dir="rtl">{cleanedTemp}</bdi>
                    </span>
                  </button>
                )}
              </div>
            </div>,
            document.body
          )}
        </div>

        {/* Current tags */}
        <div className="flex flex-wrap gap-1">
          {items.map((item: string, idx: number) => (
            <span key={`${item}-${idx}`} className="flex items-center gap-1 px-2 py-0.5 bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8] text-[13px] rounded-md border border-[#0369a1]/20 dark:border-[#38bdf8]/20">
              <bdi dir="rtl">{item}</bdi>
              <button
                type="button"
                onClick={() => onRemoveItem(idx)}
                className="hover:text-red-500 dark:hover:text-red-400"
                aria-label={`${t('common.remove') || 'Remove'} ${item}`}
              >
                <X size={10} aria-hidden="true" />
              </button>
            </span>
          ))}
        </div>
      </div>
    );
  }

  return (
    <div
      onClick={onOpen}
      className={`flex flex-wrap gap-1 p-1 rounded-lg transition-all min-h-[32px] items-center ${onOpen ? 'cursor-pointer hover:bg-[#0369a1]/5 dark:hover:bg-[#38bdf8]/5' : 'cursor-default'}`}
    >
      {existingItems.length > 0 ? existingItems.map((cat: string, i: number) => (
        <span key={i} className="px-2 py-0.5 bg-[#0369a1]/5 dark:bg-[#38bdf8]/5 text-[#0369a1] dark:text-[#38bdf8] text-[13px] rounded-md border border-[#0369a1]/10 dark:border-[#38bdf8]/10">
          <bdi dir="rtl">{cat}</bdi>
        </span>
      )) : (
        <span className="text-[12px] text-slate-400 dark:text-slate-500 italic flex items-center gap-1">
          <Tag size={12} aria-hidden="true" /> {placeholder}
        </span>
      )}
    </div>
  );
};
