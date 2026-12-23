import { Plus, Save, Tag, X } from 'lucide-react';
import React, { useEffect, useRef, useState } from 'react';
import { useI18n } from '../../i18n/I18nContext';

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
  existingItems: string[];
  placeholder?: string;
}

export const TagEditor: React.FC<TagEditorProps & { hideActions?: boolean }> = ({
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
  placeholder,
  hideActions
}) => {
  const { t, language, dir } = useI18n();
  const effectiveDir = dir ?? (language === 'en' ? 'ltr' : 'rtl');
  const [showSuggestions, setShowSuggestions] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const dropdownRef = useRef<HTMLDivElement>(null);

  // Get unique existing categories from all books (not just current book's categories)
  const allCategories = React.useMemo(() => {
    return Array.from(new Set(existingItems)).sort();
  }, [existingItems]);

  // Filter suggestions based on input and exclude already added items
  const suggestions = React.useMemo(() => {
    if (!tempValue.trim()) return allCategories.filter(cat => !items.includes(cat));
    const query = tempValue.toLowerCase().trim();
    return allCategories.filter(cat =>
      cat.toLowerCase().includes(query) && !items.includes(cat)
    );
  }, [tempValue, allCategories, items]);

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
      }
    };

    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  const handleAddTag = (value: string) => {
    const trimmed = value.trim();
    if (trimmed && !items.includes(trimmed)) {
      onAddItem(trimmed);
      setShowSuggestions(false);
    }
  };

  if (isOpen) {
    return (
      <div className="flex flex-col gap-2 w-full" dir={effectiveDir}>
        {/* Input with + button */}
        <div className="relative w-full">
          <div className="relative flex items-center w-full">
            <input
              ref={inputRef}
              autoFocus
              type="text"
              value={tempValue}
              onChange={e => {
                if (e.target.value.endsWith(',')) {
                  handleAddTag(e.target.value.slice(0, -1));
                } else {
                  onTempValueChange(e.target.value);
                  setShowSuggestions(true);
                }
              }}
              onKeyDown={e => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  if (tempValue.trim()) {
                    handleAddTag(tempValue);
                  } else if (onSave) {
                    onSave();
                  }
                } else if (e.key === 'Backspace' && !tempValue && items.length > 0) {
                  onRemoveItem(items.length - 1);
                } else if (e.key === 'Escape') {
                  setShowSuggestions(false);
                }
              }}
              onFocus={() => setShowSuggestions(true)}
              className="px-4 py-2 text-[16px] border-2 border-[#0369a1] dark:border-[#38bdf8] rounded-xl bg-white dark:bg-slate-950 text-slate-800 dark:text-slate-100 placeholder:text-slate-400 dark:placeholder:text-slate-500 w-full outline-none focus:ring-4 focus:ring-[#0369a1]/10 dark:focus:ring-[#38bdf8]/10 transition-all font-normal text-right pl-12"
              dir="rtl"
              placeholder={placeholder}
            />

            {/* Add button - Positioned absolutely inside the input area */}
            <button
              onClick={() => handleAddTag(tempValue)}
              disabled={!tempValue.trim()}
              className="absolute left-2 p-1.5 bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8] rounded-lg hover:bg-[#0369a1] dark:hover:bg-[#38bdf8] hover:text-white dark:hover:text-slate-950 transition-all disabled:opacity-0 disabled:pointer-events-none"
              title={t('common.add') || 'Add'}
            >
              <Plus size={18} strokeWidth={2.5} />
            </button>
          </div>

          {!hideActions && (
            <div className="flex gap-1 mt-2 justify-end">
              <button
                onClick={() => {
                  if (tempValue.trim() && !items.includes(tempValue.trim())) {
                    onAddItem(tempValue.trim());
                  }
                  onTempValueChange('');
                  setShowSuggestions(false);
                  onSave();
                }}
                className="p-2 bg-[#0369a1] text-white rounded-xl hover:bg-[#0284c7]"
              >
                <Save size={16} />
              </button>
              <button onClick={onClose} className="p-2 bg-slate-100 dark:bg-slate-800 text-slate-450 dark:text-slate-400 rounded-xl"><X size={16} /></button>
            </div>
          )}

          {/* Autocomplete dropdown */}
          {showSuggestions && suggestions.length > 0 && (
            <div
              ref={dropdownRef}
              className="absolute top-full left-0 right-0 mt-1 glass-panel border border-[#0369a1]/10 dark:border-[#38bdf8]/15 bg-white dark:bg-slate-900 shadow-lg z-[100] overflow-hidden max-h-[200px] overflow-y-auto"
              style={{ borderRadius: '12px' }}
            >
              <div className="py-1">
                {suggestions.slice(0, 10).map((suggestion, idx) => (
                  <button
                    key={idx}
                    onClick={() => handleAddTag(suggestion)}
                    className="w-full text-right px-3 py-2 text-[13px] text-[#1a1a1a] dark:text-slate-100 hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10 transition-all flex items-center gap-2"
                  >
                    <Tag size={12} className="text-[#0369a1] dark:text-[#38bdf8]" />
                    {suggestion}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* Current tags */}
        <div className="flex flex-wrap gap-1">
          {items.map((item: string, idx: number) => (
            <span key={idx} className="flex items-center gap-1 px-2 py-0.5 bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8] text-[13px] rounded-md border border-[#0369a1]/20 dark:border-[#38bdf8]/20">
              {item}
              <button onClick={() => onRemoveItem(idx)} className="hover:text-red-500 dark:hover:text-red-450"><X size={10} /></button>
            </span>
          ))}
        </div>

        {/* Quick-add existing categories (when not searching) */}
        {!tempValue && allCategories.filter(cat => !items.includes(cat)).length > 0 && (
          <div className="flex flex-col gap-1">
            <div className="text-[11px] text-slate-400 dark:text-slate-500 uppercase tracking-wide">{t('admin.categories.existingCategories') || 'Existing Categories'}</div>
            <div className="flex flex-wrap gap-1">
              {allCategories
                .filter(cat => !items.includes(cat))
                .slice(0, 8)
                .map((cat, idx) => (
                  <button
                    key={idx}
                    onClick={() => handleAddTag(cat)}
                    className="px-2 py-0.5 bg-slate-50 dark:bg-slate-800/40 text-slate-600 dark:text-slate-400 border border-slate-200 dark:border-slate-800 hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10 hover:text-[#0369a1] dark:hover:text-[#38bdf8] hover:border-[#0369a1]/20 dark:hover:border-[#38bdf8]/20 transition-all"
                  >
                    {cat}
                  </button>
                ))}
            </div>
          </div>
        )}
      </div>
    );
  }

  return (
    <div
      onClick={onOpen}
      className={`flex flex-wrap gap-1 p-1 rounded-lg transition-all min-h-[32px] items-center ${onOpen ? 'cursor-pointer hover:bg-[#0369a1]/5 dark:hover:bg-[#38bdf8]/5' : 'cursor-default'}`}
    >
      {existingItems.length > 0 ? existingItems.map((cat: string, i: number) => <span key={i} className="px-2 py-0.5 bg-[#0369a1]/5 dark:bg-[#38bdf8]/5 text-[#0369a1] dark:text-[#38bdf8] text-[13px] rounded-md border border-[#0369a1]/10 dark:border-[#38bdf8]/10">{cat}</span>) : <span className="text-[12px] text-slate-400 dark:text-slate-500 italic flex items-center gap-1"><Tag size={12} /> {placeholder}</span>}
    </div>
  );
};
