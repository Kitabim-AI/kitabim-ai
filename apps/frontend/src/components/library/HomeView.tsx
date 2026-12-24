import { Book as BookIcon, Bot, Keyboard, RefreshCw, Search, X, Delete } from 'lucide-react';
import React, { useEffect, useRef, useState } from 'react';
import { useAppContext } from '../../context/AppContext';
import { useI18n } from '../../i18n/I18nContext';
import { isLtrLanguage, toHtmlLang } from '../../i18n/i18n';
import { inputToUey, isConvertedUyghurScript } from '../../utils/uyghurScript';
import { getCollectionPageSize } from '../../services/authService';
import { PersistenceService } from '../../services/persistenceService';
import { ProverbDisplay } from '../common/ProverbDisplay';
import { QuestionRotator } from '../common/QuestionRotator';
import { BookCard } from './BookCard';
import { DictionaryScopeDropdown } from './DictionaryScopeDropdown';
import { HomeSearchTabResults } from './HomeSearchTabResults';
import { SearchTabBar } from './SearchTabBar';
import {
  SearchTabKey,
  getSavedDictionarySubTab,
  getTabNoResultsKey,
  getTabPlaceholderKey,
  isDictionarySubTab,
  saveDictionarySubTab,
} from './searchTabsConfig';

interface KeyDef {
  latin: string;
  uyghur: string;
  shift: string;
}

const KEYBOARD_ROWS: KeyDef[][] = [
  [
    { latin: 'q', uyghur: 'چ', shift: 'چ' },
    { latin: 'w', uyghur: 'ۋ', shift: 'ۋ' },
    { latin: 'e', uyghur: 'ې', shift: 'ې' },
    { latin: 'r', uyghur: 'ر', shift: 'ر' },
    { latin: 't', uyghur: 'ت', shift: 'ـ' },
    { latin: 'y', uyghur: 'ي', shift: 'ي' },
    { latin: 'u', uyghur: 'ۇ', shift: 'ۇ' },
    { latin: 'i', uyghur: 'ڭ', shift: 'ڭ' },
    { latin: 'o', uyghur: 'و', shift: 'و' },
    { latin: 'p', uyghur: 'پ', shift: 'پ' }
  ],
  [
    { latin: 'a', uyghur: 'ھ', shift: 'ھ' },
    { latin: 's', uyghur: 'س', shift: 'س' },
    { latin: 'd', uyghur: 'د', shift: 'ژ' },
    { latin: 'f', uyghur: 'ا', shift: 'ف' },
    { latin: 'g', uyghur: 'ە', shift: 'گ' },
    { latin: 'h', uyghur: 'ى', shift: 'خ' },
    { latin: 'j', uyghur: 'ق', shift: 'ج' },
    { latin: 'k', uyghur: 'ك', shift: 'ۆ' },
    { latin: 'l', uyghur: 'ل', shift: 'ل' },
    { latin: ';', uyghur: '؛', shift: '؛' }
  ],
  [
    { latin: 'z', uyghur: 'ز', shift: 'ز' },
    { latin: 'x', uyghur: 'ش', shift: 'ش' },
    { latin: 'c', uyghur: 'غ', shift: 'غ' },
    { latin: 'v', uyghur: 'ۈ', shift: 'ۈ' },
    { latin: 'b', uyghur: 'ب', shift: 'ب' },
    { latin: 'n', uyghur: 'ن', shift: 'ن' },
    { latin: 'm', uyghur: 'م', shift: 'م' },
    { latin: ',', uyghur: '،', shift: ',' },
    { latin: '/', uyghur: 'ئ', shift: '؟' }
  ]
];

interface ScriptKeyDef {
  glyph: string;
  shift: string;
  uey: string;
}

const ULY_KEYBOARD_ROWS: ScriptKeyDef[][] = [
  [
    { glyph: 'ë', shift: 'Ë', uey: 'ې' },
    { glyph: 'ö', shift: 'Ö', uey: 'ۆ' },
    { glyph: 'ü', shift: 'Ü', uey: 'ۈ' },
    { glyph: 'ch', shift: 'Ch', uey: 'چ' },
    { glyph: 'sh', shift: 'Sh', uey: 'ش' },
    { glyph: 'gh', shift: 'Gh', uey: 'غ' },
    { glyph: 'ng', shift: 'Ng', uey: 'ڭ' },
    { glyph: 'zh', shift: 'Zh', uey: 'ژ' },
    { glyph: "'", shift: "'", uey: 'ئ' },
  ],
  [
    { glyph: 'q', shift: 'Q', uey: 'ق' },
    { glyph: 'w', shift: 'W', uey: 'ۋ' },
    { glyph: 'e', shift: 'E', uey: 'ە' },
    { glyph: 'r', shift: 'R', uey: 'ر' },
    { glyph: 't', shift: 'T', uey: 'ت' },
    { glyph: 'y', shift: 'Y', uey: 'ي' },
    { glyph: 'u', shift: 'U', uey: 'ۇ' },
    { glyph: 'i', shift: 'I', uey: 'ى' },
    { glyph: 'o', shift: 'O', uey: 'و' },
    { glyph: 'p', shift: 'P', uey: 'پ' },
  ],
  [
    { glyph: 'a', shift: 'A', uey: 'ا' },
    { glyph: 's', shift: 'S', uey: 'س' },
    { glyph: 'd', shift: 'D', uey: 'د' },
    { glyph: 'f', shift: 'F', uey: 'ف' },
    { glyph: 'g', shift: 'G', uey: 'گ' },
    { glyph: 'h', shift: 'H', uey: 'ھ' },
    { glyph: 'j', shift: 'J', uey: 'ج' },
    { glyph: 'k', shift: 'K', uey: 'ك' },
    { glyph: 'l', shift: 'L', uey: 'ل' },
    { glyph: ';', shift: ':', uey: '؛' },
  ],
  [
    { glyph: 'z', shift: 'Z', uey: 'ز' },
    { glyph: 'x', shift: 'X', uey: 'خ' },
    { glyph: 'b', shift: 'B', uey: 'ب' },
    { glyph: 'n', shift: 'N', uey: 'ن' },
    { glyph: 'm', shift: 'M', uey: 'م' },
    { glyph: ',', shift: ',', uey: '،' },
    { glyph: '?', shift: '?', uey: '؟' },
    { glyph: '-', shift: '-', uey: '-' },
  ],
];

const CYR_KEYBOARD_ROWS: ScriptKeyDef[][] = [
  // Highlighted Uyghur-specific Cyrillic letters + iotated я/ю + hard sign ъ
  [
    { glyph: 'ә', shift: 'Ә', uey: 'ە' },
    { glyph: 'ғ', shift: 'Ғ', uey: 'غ' },
    { glyph: 'җ', shift: 'Җ', uey: 'ج' },
    { glyph: 'қ', shift: 'Қ', uey: 'ق' },
    { glyph: 'ң', shift: 'Ң', uey: 'ڭ' },
    { glyph: 'ө', shift: 'Ө', uey: 'ۆ' },
    { glyph: 'ү', shift: 'Ү', uey: 'ۈ' },
    { glyph: 'һ', shift: 'Һ', uey: 'ھ' },
    { glyph: 'я', shift: 'Я', uey: 'يا' },
    { glyph: 'ю', shift: 'Ю', uey: 'يۇ' },
    { glyph: 'ъ', shift: 'Ъ', uey: 'ئ' },
  ],
  // Russian JCUKEN Row 1
  [
    { glyph: 'й', shift: 'Й', uey: 'ي' },
    { glyph: 'ц', shift: 'Ц', uey: '' },
    { glyph: 'у', shift: 'У', uey: 'ۇ' },
    { glyph: 'к', shift: 'К', uey: 'ك' },
    { glyph: 'е', shift: 'Е', uey: 'ې' },
    { glyph: 'н', shift: 'Н', uey: 'ن' },
    { glyph: 'г', shift: 'Г', uey: 'گ' },
    { glyph: 'ш', shift: 'Ш', uey: 'ش' },
    { glyph: 'щ', shift: 'Щ', uey: '' },
    { glyph: 'з', shift: 'З', uey: 'ز' },
    { glyph: 'х', shift: 'Х', uey: 'خ' },
  ],
  // Russian JCUKEN Row 2
  [
    { glyph: 'ф', shift: 'Ф', uey: 'ف' },
    { glyph: 'ы', shift: 'Ы', uey: '' },
    { glyph: 'в', shift: 'В', uey: 'ۋ' },
    { glyph: 'а', shift: 'А', uey: 'ا' },
    { glyph: 'п', shift: 'П', uey: 'پ' },
    { glyph: 'р', shift: 'Р', uey: 'ر' },
    { glyph: 'о', shift: 'О', uey: 'و' },
    { glyph: 'л', shift: 'Л', uey: 'ل' },
    { glyph: 'д', shift: 'Д', uey: 'د' },
    { glyph: 'ж', shift: 'Ж', uey: 'ژ' },
    { glyph: 'э', shift: 'Э', uey: '' },
  ],
  // Russian JCUKEN Row 3 (я/ю live in the top accent row)
  [
    { glyph: 'ч', shift: 'Ч', uey: 'چ' },
    { glyph: 'с', shift: 'С', uey: 'س' },
    { glyph: 'м', shift: 'М', uey: 'م' },
    { glyph: 'и', shift: 'И', uey: 'ى' },
    { glyph: 'т', shift: 'Т', uey: 'ت' },
    { glyph: 'ь', shift: 'Ь', uey: '' },
    { glyph: 'б', shift: 'Б', uey: 'ب' },
    { glyph: ',', shift: ',', uey: '،' },
    { glyph: '?', shift: '?', uey: '؟' },
  ],
];

export const HomeView: React.FC = () => {
  const {
    sortedBooks: books,
    totalBooks,
    isLoading: isInitialLoading,
    isLoadingMoreShelf: isLoadingMore,
    hasMoreShelf: hasMore,
    homeSearchQuery: searchQuery,
    setHomeSearchQuery: setSearchQuery,
    homeActiveTab: activeTab,
    setHomeActiveTab: setActiveTab,
    homeSearchText,
    setHomeSearchText,
    selectedCategory,
    setSelectedCategory,
    bookActions,
    loaderRef,
    view,
    setView,
    chat,
    loadMoreShelf,
    fontSize,
  } = useAppContext();

  const { t, language, dir } = useI18n();
  const isEn = isLtrLanguage(language);
  const isUly = language === 'uly';
  const isCyr = language === 'cyr';
  const isConvertedScript = isConvertedUyghurScript(language);
  const dualKeyboardRows = isCyr ? CYR_KEYBOARD_ROWS : ULY_KEYBOARD_ROWS;
  const isBookTab = activeTab === 'books';
  const isEnUg = activeTab === 'en-ug';
  const isDictionaryTab = isDictionarySubTab(activeTab);

  const handleTopTabChange = (tab: SearchTabKey) => {
    if (tab === 'dictionary') {
      setActiveTab(getSavedDictionarySubTab());
      return;
    }
    setActiveTab(tab);
  };

  const handleSelectDictionarySubTab = (subTab: SearchTabKey) => {
    saveDictionarySubTab(subTab);
    setActiveTab(subTab);
    setTimeout(() => {
      searchInputRef.current?.focus();
    }, 0);
  };
  // The typed query is persisted in `homeSearchText` (AppContext) for every tab, so it
  // survives HomeView unmounting (opening/closing the reader) and carries over when the
  // user switches tabs. Book tabs additionally commit into `searchQuery` to trigger the fetch.
  const [localSearch, setLocalSearch] = useState(homeSearchText);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const localSearchRef = useRef(localSearch);
  const keyboardRef = useRef<HTMLDivElement>(null);

  const [showKeyboardMap, setShowKeyboardMap] = useState(false);
  const [isShiftPressed, setIsShiftPressed] = useState(false);

  useEffect(() => {
    localSearchRef.current = localSearch;
  }, [localSearch]);

  // Listen to physical Shift and Escape keys
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Shift') {
        setIsShiftPressed(true);
      }
      if (e.key === 'Escape') {
        setShowKeyboardMap(false);
      }
    };
    
    const handleKeyUp = (e: KeyboardEvent) => {
      if (e.key === 'Shift') {
        setIsShiftPressed(false);
      }
    };
    
    window.addEventListener('keydown', handleKeyDown);
    window.addEventListener('keyup', handleKeyUp);
    
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
      window.removeEventListener('keyup', handleKeyUp);
    };
  }, []);

  // Close keyboard on click outside
  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (
        showKeyboardMap &&
        keyboardRef.current &&
        !keyboardRef.current.contains(e.target as Node) &&
        !(e.target as HTMLElement).closest('.keyboard-toggle-btn')
      ) {
        setShowKeyboardMap(false);
      }
    };
    
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, [showKeyboardMap]);

  const handleKeyClick = (char: string) => {
    const input = searchInputRef.current;
    if (!input) return;
    
    if (document.activeElement !== input) {
      input.focus();
    }
    
    const start = input.selectionStart || 0;
    const end = input.selectionEnd || 0;
    const value = input.value;
    const newValue = value.substring(0, start) + char + value.substring(end);
    
    setLocalSearch(newValue);
    
    // Position cursor after inserted character and scroll to caret
    setTimeout(() => {
      input.focus();
      input.setSelectionRange(start + char.length, start + char.length);
      if (input.dir === 'rtl') {
        input.scrollLeft = -input.scrollWidth;
        if (input.scrollLeft === 0) {
          input.scrollLeft = input.scrollWidth;
        }
      } else {
        input.scrollLeft = input.scrollWidth;
      }
    }, 0);
  };

  const handleBackspaceClick = () => {
    const input = searchInputRef.current;
    if (!input) return;
    
    if (document.activeElement !== input) {
      input.focus();
    }
    
    const start = input.selectionStart || 0;
    const end = input.selectionEnd || 0;
    const value = input.value;
    
    let newValue = value;
    let newCursorPos = start;
    
    if (start !== end) {
      // Delete selection
      newValue = value.substring(0, start) + value.substring(end);
      newCursorPos = start;
    } else if (start > 0) {
      // Delete single char before cursor
      newValue = value.substring(0, start - 1) + value.substring(start);
      newCursorPos = start - 1;
    }
    
    setLocalSearch(newValue);
    
    setTimeout(() => {
      input.focus();
      input.setSelectionRange(newCursorPos, newCursorPos);
      if (input.dir === 'rtl') {
        input.scrollLeft = -input.scrollWidth;
        if (input.scrollLeft === 0) {
          input.scrollLeft = input.scrollWidth;
        }
      } else {
        input.scrollLeft = input.scrollWidth;
      }
    }, 0);
  };

  // Focus the search input on mount and when activeTab changes
  useEffect(() => {
    searchInputRef.current?.focus();
    if (isEnUg) {
      setShowKeyboardMap(false);
    }
  }, [activeTab, isEnUg]);

  // Keep the input scrolled to the caret (end of text) when the query is long
  useEffect(() => {
    const input = searchInputRef.current;
    if (!input || document.activeElement !== input) return;
    
    const timer = setTimeout(() => {
      if (input.dir === 'rtl') {
        input.scrollLeft = -input.scrollWidth;
        if (input.scrollLeft === 0) {
          input.scrollLeft = input.scrollWidth;
        }
      } else {
        input.scrollLeft = input.scrollWidth;
      }
    }, 0);
    return () => clearTimeout(timer);
  }, [localSearch]);

  // Search is active if we have a category OR at least 3 characters (book tabs), or any
  // typed text for the other tabs (they debounce their own fetches independently).
  const hasBookSearch = (searchQuery.length >= 3) || selectedCategory.length > 0;
  const hasSearch = isBookTab ? hasBookSearch : localSearch.trim().length > 0;

  // No books found for a text query (not a category browse) — prompt to chat.
  // Only the "Ask" tab falls back to chat; "Books" is an explicit title/author/category search.
  const chatHint = activeTab === 'ask' && localSearch.trim().length > 0;
  const isTouchDevice = 'ontouchstart' in window || navigator.maxTouchPoints > 0;
  const isMac = !isTouchDevice && navigator.platform.toUpperCase().startsWith('MAC');

  // Debounce: after 300ms of no typing, persist the query (so it carries over across tabs
  // and survives HomeView unmounting/remounting) and, for book tabs, commit it to `searchQuery`
  // to trigger the API call.
  useEffect(() => {
    const timer = setTimeout(() => {
      const trimmed = localSearch.trim();
      if (trimmed !== homeSearchText) {
        setHomeSearchText(trimmed);
      }
      if (isBookTab) {
        const apiQuery = isConvertedScript ? inputToUey(trimmed, language) : trimmed;
        if (apiQuery === searchQuery) return;
        setSearchQuery(apiQuery);
      }
    }, 300);
    return () => clearTimeout(timer);
  }, [localSearch, searchQuery, homeSearchText, setSearchQuery, setHomeSearchText, isBookTab, isConvertedScript, language]);

  // Sync local search when the persisted query is cleared or changed externally
  // (e.g. the clear button, a chat handoff, or navigating away and back to home).
  useEffect(() => {
    if (localSearchRef.current.trim() !== homeSearchText) {
      setLocalSearch(homeSearchText);
    }
  }, [homeSearchText]);



  useEffect(() => {
    if (!isBookTab || !hasSearch) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0].isIntersecting && !isInitialLoading && hasMore && !isLoadingMore && books.length > 0) {
          loadMoreShelf();
        }
      },
      { threshold: 0.1, rootMargin: '1200px' }
    );
    if (loaderRef.current) observer.observe(loaderRef.current);
    return () => observer.disconnect();
  }, [isBookTab, hasSearch, hasMore, isLoadingMore, loadMoreShelf, loaderRef, isInitialLoading]);

  const handleSearchSubmit = () => {
    const trimmed = localSearch.trim();
    if (activeTab === 'ask' && trimmed.length > 0) {
      chat.clearChat?.();
      chat.setChatInput(trimmed);
      setLocalSearch('');
      setSearchQuery('');
      setHomeSearchText('');
      setView('global-chat');
    } else if (activeTab === 'books' && trimmed.length > 0) {
      setSearchQuery(isConvertedScript ? inputToUey(trimmed, language) : trimmed);
    }
  };



  return (
    <div className={`flex flex-col items-center transition-all duration-1000 ${hasSearch ? 'pt-4 sm:pt-6' : 'pt-8 sm:pt-12 md:pt-20'}`} dir={dir} lang={language}>
      {/* Brand & Hero Section */}
      <div className={`text-center mb-6 sm:mb-8 md:mb-10 transition-all duration-1000 ${hasSearch ? 'scale-75 opacity-70 mb-4' : 'scale-100 opacity-100'}`}>
        <div className="flex flex-col items-center gap-2 mb-4 sm:mb-6">
          <div className="px-4 sm:px-6 py-2 bg-[#0369a1] text-white rounded-full text-xs sm:text-sm font-normal uppercase mb-3 sm:mb-4 border border-[#0369a1]/20 shadow-[0_8px_20px_rgba(3,105,161,0.2)]">
            {t('app.tagline')}
          </div>
          <h1
            className={`font-black text-[#1a1a1a] dark:text-slate-100 leading-none transition-all duration-1000 mt-5 ${hasSearch
              ? 'text-2xl sm:text-3xl md:text-4xl'
              : 'text-4xl sm:text-5xl md:text-6xl lg:text-7xl'
              }`}
          >
            Kitabim<span className="text-[#0369a1] dark:text-[#38bdf8]">.AI</span>
          </h1>
        </div>

        <ProverbDisplay
          className={`items-center text-center transition-all duration-700 ${hasSearch ? 'opacity-60' : 'opacity-100'}`}
          size={hasSearch ? 'sm' : 'lg'}
          keywords={t('proverbs.home')}
          defaultText={t('app.welcome')}
        />
      </div>

      {/* Search Section */}
      <div className={`w-full ${isEn ? 'max-w-[960px]' : 'max-w-[840px]'} px-4 relative mb-8 sm:mb-10 md:mb-12`}>
        <div className="mb-4">
          <SearchTabBar activeTab={activeTab} onChange={handleTopTabChange} />
        </div>
        {/* z-30 lifts the search pill's backdrop-blur stacking context above QuestionRotator, keyboard map (z-20), and results */}
        <div
          className="relative z-30 group flex items-center bg-white/60 dark:bg-slate-900/60 backdrop-blur-2xl border-2 border-[#0369a1]/10 dark:border-[#38bdf8]/10 rounded-[32px] focus-within:border-[#0369a1] dark:focus-within:border-[#38bdf8] focus-within:ring-[12px] focus-within:ring-[#0369a1]/5 dark:focus-within:ring-[#38bdf8]/5 transition-all shadow-xl"
          dir={dir}
        >
          {isDictionaryTab ? (
            <DictionaryScopeDropdown
              activeSubTab={activeTab}
              onSelect={handleSelectDictionarySubTab}
            />
          ) : (
            <button
              type="button"
              onClick={handleSearchSubmit}
              className="ps-4 sm:ps-6 pe-2 flex items-center shrink-0 text-[#94a3b8] group-focus-within:text-[#0369a1] dark:group-focus-within:text-[#38bdf8] transition-colors"
            >
              {activeTab === 'ask' ? (
                <Bot size={20} className="sm:w-[22px] sm:h-[22px] text-[#0369a1] dark:text-[#38bdf8]" strokeWidth={2.5} />
              ) : isInitialLoading && localSearch ? (
                <RefreshCw size={20} className="sm:w-[22px] sm:h-[22px] animate-spin" strokeWidth={3} />
              ) : (
                <Search size={20} className="sm:w-[22px] sm:h-[22px]" strokeWidth={3} />
              )}
            </button>
          )}
          <input
            ref={searchInputRef}
            type="text"
            className={`flex-1 min-w-0 bg-transparent border-none py-4 sm:py-5 text-base sm:text-lg font-normal text-[#1a1a1a] dark:text-slate-100 placeholder:text-slate-300 dark:placeholder:text-slate-500 outline-none ${
              isEnUg || isEn ? '' : 'uyghur-text'
            } ${isDictionaryTab ? 'ps-1' : 'ps-1 sm:ps-2'} pe-2`}
            placeholder={t(getTabPlaceholderKey(activeTab))}
            value={localSearch}
            onChange={(e) => setLocalSearch(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') handleSearchSubmit(); }}
            dir={isEnUg || isEn ? 'ltr' : dir}
            lang={isEnUg ? 'en' : toHtmlLang(language)}
            data-latin={isEnUg ? 'true' : undefined}
          />
          <div className="pe-3 sm:pe-4 flex items-center gap-0.5 shrink-0">
            {localSearch && (
              <button
                type="button"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => { setLocalSearch(''); setSearchQuery(''); setHomeSearchText(''); }}
                className="w-9 h-9 rounded-full flex items-center justify-center text-[#94a3b8] hover:text-[#0369a1] hover:bg-slate-100/50 transition-colors"
                aria-label={t('common.clear')}
                title={t('common.clear')}
              >
                <X size={20} className="sm:w-[22px] sm:h-[22px]" strokeWidth={3} aria-hidden="true" />
              </button>
            )}

            {/* Keyboard layout toggle icon, hidden on mobile and en-ug tab */}
            {!isEnUg && (
              <button
                type="button"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => setShowKeyboardMap(!showKeyboardMap)}
                className={`hidden md:flex items-center justify-center text-[#94a3b8] hover:text-[#0369a1] transition-colors w-9 h-9 rounded-full hover:bg-slate-100/50 keyboard-toggle-btn ${
                  showKeyboardMap ? 'text-[#0369a1] bg-[#0369a1]/10 hover:bg-[#0369a1]/15' : ''
                }`}
                title={t('home.keyboardMapTooltip')}
              >
                <Keyboard size={20} className="sm:w-[22px] sm:h-[22px]" strokeWidth={2.5} />
              </button>
            )}
          </div>
        </div>

        {/* Keyboard Map Panel (UEY, Dual ULY/UEY, or Dual Cyrillic/UEY) */}
        {!isEnUg && showKeyboardMap && (
          <div
            ref={keyboardRef}
            className="absolute left-4 right-4 mt-3 bg-white/95 dark:bg-slate-900/95 backdrop-blur-2xl border border-slate-200/60 dark:border-slate-800 rounded-3xl p-5 shadow-2xl z-20 hidden md:block animate-in fade-in slide-in-from-top-4 duration-200"
            dir="ltr"
          >
            {/* Keyboard Header */}
            <div className="flex justify-between items-center mb-4 pb-3 border-b border-slate-100 dark:border-slate-800" dir={dir}>
              <div className="flex flex-col gap-0.5">
                <h4 className={`text-sm font-semibold text-slate-800 dark:text-slate-200 ${isConvertedScript ? '' : 'uyghur-text'}`}>
                  {isCyr
                    ? 'Кирилл / UEY кунупка тахтиси'
                    : isUly
                      ? 'ULY / UEY kunupka taxtisi'
                      : t('home.keyboardMapTitle')}
                </h4>
                <p className={`text-[11px] text-slate-400 dark:text-slate-500 ${isConvertedScript ? '' : 'uyghur-text'}`}>
                  {isCyr
                    ? 'Уйғурчә кирилл һәрплири билән тәң UEY мас һәрплири көрситилди. Бесип киргүзүң.'
                    : isUly
                      ? 'ULY herpliri bilen teng UEY mas herpliri körsitildi. Bësip kirgüzüng.'
                      : t('home.keyboardMapSubtitle')}
                </p>
              </div>
              <button
                type="button"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => setShowKeyboardMap(false)}
                className="p-1.5 hover:bg-slate-100 dark:hover:bg-slate-800 rounded-full text-slate-400 hover:text-slate-600 dark:hover:text-slate-300 transition-colors"
              >
                <X size={16} />
              </button>
            </div>
            
            {isConvertedScript ? (
              /* Dual ULY/UEY or Cyrillic/UEY Keys Layout */
              <div
                className="flex flex-col gap-2 items-center w-full"
                data-testid={isCyr ? 'cyr-soft-keyboard' : 'uly-soft-keyboard'}
              >
                {/* Special Script Accent Row */}
                <div className="flex gap-1.5 w-full justify-center">
                  {dualKeyboardRows[0].map((key) => (
                    <button
                      key={key.glyph}
                      type="button"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => handleKeyClick(isShiftPressed ? key.shift : key.glyph)}
                      className="h-12 flex-1 max-w-[58px] min-w-[34px] bg-[#0369a1]/8 dark:bg-[#38bdf8]/12 hover:bg-[#0369a1]/15 dark:hover:bg-[#38bdf8]/20 border border-[#0369a1]/25 dark:border-[#38bdf8]/30 rounded-lg flex flex-col justify-between p-1.5 shadow-sm text-[#0369a1] dark:text-[#7dd3fc] transition-all active:scale-95 cursor-pointer select-none"
                    >
                      <span
                        className="text-[11px] leading-none text-slate-500 dark:text-slate-400 self-end font-normal min-h-[11px]"
                        style={{ fontFamily: 'var(--font-uyghur)' }}
                        lang="ug"
                        dir="rtl"
                      >
                        {key.uey}
                      </span>
                      <span className="text-sm sm:text-base font-bold self-center leading-none">
                        {isShiftPressed ? key.shift : key.glyph}
                      </span>
                    </button>
                  ))}
                </div>

                {/* Row 1 */}
                <div className="flex gap-1.5 w-full justify-center">
                  {dualKeyboardRows[1].map((key) => (
                    <button
                      key={key.glyph}
                      type="button"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => handleKeyClick(isShiftPressed ? key.shift : key.glyph)}
                      className="h-12 flex-1 max-w-[54px] min-w-[34px] bg-white dark:bg-slate-800 hover:bg-slate-50 dark:hover:bg-slate-700/80 border border-slate-200 dark:border-slate-700 rounded-lg flex flex-col justify-between p-1.5 shadow-sm text-slate-800 dark:text-slate-200 transition-all active:scale-95 cursor-pointer hover:border-slate-300 dark:hover:border-slate-600 select-none"
                    >
                      <span
                        className="text-[11px] leading-none text-slate-400 dark:text-slate-500 self-end font-normal min-h-[11px]"
                        style={{ fontFamily: 'var(--font-uyghur)' }}
                        lang="ug"
                        dir="rtl"
                      >
                        {key.uey}
                      </span>
                      <span className="text-sm sm:text-base font-bold self-center leading-none">
                        {isShiftPressed ? key.shift : key.glyph}
                      </span>
                    </button>
                  ))}
                </div>

                {/* Row 2 */}
                <div className="flex gap-1.5 w-full justify-center pl-4">
                  {dualKeyboardRows[2].map((key) => (
                    <button
                      key={key.glyph}
                      type="button"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => handleKeyClick(isShiftPressed ? key.shift : key.glyph)}
                      className="h-12 flex-1 max-w-[54px] min-w-[34px] bg-white dark:bg-slate-800 hover:bg-slate-50 dark:hover:bg-slate-700/80 border border-slate-200 dark:border-slate-700 rounded-lg flex flex-col justify-between p-1.5 shadow-sm text-slate-800 dark:text-slate-200 transition-all active:scale-95 cursor-pointer hover:border-slate-300 dark:hover:border-slate-600 select-none"
                    >
                      <span
                        className="text-[11px] leading-none text-slate-400 dark:text-slate-500 self-end font-normal min-h-[11px]"
                        style={{ fontFamily: 'var(--font-uyghur)' }}
                        lang="ug"
                        dir="rtl"
                      >
                        {key.uey}
                      </span>
                      <span className="text-sm sm:text-base font-bold self-center leading-none">
                        {isShiftPressed ? key.shift : key.glyph}
                      </span>
                    </button>
                  ))}
                </div>

                {/* Row 3 */}
                <div className="flex gap-1.5 w-full justify-center pl-8">
                  <button
                    type="button"
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => setIsShiftPressed(!isShiftPressed)}
                    className={`h-12 px-3 border rounded-lg flex items-center justify-center font-semibold text-xs transition-all active:scale-95 cursor-pointer select-none ${
                      isShiftPressed
                        ? 'bg-[#0369a1] dark:bg-[#38bdf8] text-white border-[#0369a1] dark:border-[#38bdf8]'
                        : 'bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:bg-slate-200 dark:hover:bg-slate-700 hover:border-slate-300 dark:hover:border-slate-600'
                    }`}
                  >
                    Shift
                  </button>

                  {dualKeyboardRows[3].map((key) => (
                    <button
                      key={key.glyph}
                      type="button"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => handleKeyClick(isShiftPressed ? key.shift : key.glyph)}
                      className="h-12 flex-1 max-w-[54px] min-w-[34px] bg-white dark:bg-slate-800 hover:bg-slate-50 dark:hover:bg-slate-700/80 border border-slate-200 dark:border-slate-700 rounded-lg flex flex-col justify-between p-1.5 shadow-sm text-slate-800 dark:text-slate-200 transition-all active:scale-95 cursor-pointer hover:border-slate-300 dark:hover:border-slate-600 select-none"
                    >
                      <span
                        className="text-[11px] leading-none text-slate-400 dark:text-slate-500 self-end font-normal min-h-[11px]"
                        style={{ fontFamily: 'var(--font-uyghur)' }}
                        lang="ug"
                        dir="rtl"
                      >
                        {key.uey}
                      </span>
                      <span className="text-sm sm:text-base font-bold self-center leading-none">
                        {isShiftPressed ? key.shift : key.glyph}
                      </span>
                    </button>
                  ))}

                  <button
                    type="button"
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={handleBackspaceClick}
                    className="h-12 px-3 bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 border border-slate-200 dark:border-slate-700 hover:border-slate-300 dark:hover:border-slate-600 rounded-lg flex items-center justify-center text-slate-700 dark:text-slate-300 transition-all active:scale-95 cursor-pointer select-none"
                    aria-label={t('home.backspaceKey')}
                    title={t('home.backspaceKey')}
                  >
                    <Delete size={16} aria-hidden="true" />
                  </button>
                </div>

                {/* Space Bar */}
                <div className="flex gap-1.5 w-full justify-center mt-0.5">
                  <button
                    type="button"
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => handleKeyClick(' ')}
                    className="h-12 w-48 sm:w-64 bg-white dark:bg-slate-800 hover:bg-slate-50 dark:hover:bg-slate-700/80 border border-slate-200 dark:border-slate-700 rounded-lg flex items-center justify-center shadow-sm text-slate-800 dark:text-slate-200 text-xs font-semibold transition-all active:scale-95 cursor-pointer select-none hover:border-slate-300 dark:hover:border-slate-600"
                  >
                    {t('home.spaceKey')}
                  </button>
                </div>
              </div>
            ) : (
            /* UEY Keys Layout */
            <div className="flex flex-col gap-2 items-center w-full">
              {/* Row 1 */}
              <div className="flex gap-1.5 w-full justify-center">
                {KEYBOARD_ROWS[0].map(key => (
                  <button
                    key={key.latin}
                    type="button"
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => handleKeyClick(isShiftPressed ? key.shift : key.uyghur)}
                    className="h-12 flex-1 max-w-[54px] min-w-[36px] bg-white dark:bg-slate-800 hover:bg-slate-50 dark:hover:bg-slate-700/80 border border-slate-200 dark:border-slate-700 rounded-lg flex flex-col justify-between p-1.5 shadow-sm text-slate-800 dark:text-slate-200 transition-all active:scale-95 cursor-pointer hover:border-slate-300 dark:hover:border-slate-600 select-none"
                  >
                    <span className="text-[9px] text-slate-400 dark:text-slate-500 font-medium uppercase self-start">{key.latin}</span>
                    <span className="text-base sm:text-lg font-bold self-center leading-none mt-0.5">{isShiftPressed ? key.shift : key.uyghur}</span>
                  </button>
                ))}
              </div>
              
              {/* Row 2 */}
              <div className="flex gap-1.5 w-full justify-center pl-4">
                {KEYBOARD_ROWS[1].map(key => (
                  <button
                    key={key.latin}
                    type="button"
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => handleKeyClick(isShiftPressed ? key.shift : key.uyghur)}
                    className="h-12 flex-1 max-w-[54px] min-w-[36px] bg-white dark:bg-slate-800 hover:bg-slate-50 dark:hover:bg-slate-700/80 border border-slate-200 dark:border-slate-700 rounded-lg flex flex-col justify-between p-1.5 shadow-sm text-slate-800 dark:text-slate-200 transition-all active:scale-95 cursor-pointer hover:border-slate-300 dark:hover:border-slate-600 select-none"
                  >
                    <span className="text-[9px] text-slate-400 dark:text-slate-500 font-medium uppercase self-start">{key.latin}</span>
                    <span className="text-base sm:text-lg font-bold self-center leading-none mt-0.5">{isShiftPressed ? key.shift : key.uyghur}</span>
                  </button>
                ))}
              </div>
              
              {/* Row 3 */}
              <div className="flex gap-1.5 w-full justify-center pl-8">
                <button
                  type="button"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => setIsShiftPressed(!isShiftPressed)}
                  className={`h-12 px-3 border rounded-lg flex items-center justify-center font-semibold text-xs transition-all active:scale-95 cursor-pointer select-none ${
                    isShiftPressed
                      ? 'bg-[#0369a1] dark:bg-[#38bdf8] text-white border-[#0369a1] dark:border-[#38bdf8]'
                      : 'bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:bg-slate-200 dark:hover:bg-slate-700 hover:border-slate-300 dark:hover:border-slate-600'
                  }`}
                >
                  Shift
                </button>
                
                {KEYBOARD_ROWS[2].map(key => (
                  <button
                    key={key.latin}
                    type="button"
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => handleKeyClick(isShiftPressed ? key.shift : key.uyghur)}
                    className="h-12 flex-1 max-w-[54px] min-w-[36px] bg-white dark:bg-slate-800 hover:bg-slate-50 dark:hover:bg-slate-700/80 border border-slate-200 dark:border-slate-700 rounded-lg flex flex-col justify-between p-1.5 shadow-sm text-slate-800 dark:text-slate-200 transition-all active:scale-95 cursor-pointer hover:border-slate-300 dark:hover:border-slate-600 select-none"
                  >
                    <span className="text-[9px] text-slate-400 dark:text-slate-500 font-medium uppercase self-start">{key.latin}</span>
                    <span className="text-base sm:text-lg font-bold self-center leading-none mt-0.5">{isShiftPressed ? key.shift : key.uyghur}</span>
                  </button>
                ))}
                
                <button
                  type="button"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={handleBackspaceClick}
                  className="h-12 px-3 bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 border border-slate-200 dark:border-slate-700 hover:border-slate-300 dark:hover:border-slate-600 rounded-lg flex items-center justify-center text-slate-700 dark:text-slate-300 transition-all active:scale-95 cursor-pointer select-none"
                  aria-label={t('home.backspaceKey')}
                  title={t('home.backspaceKey')}
                >
                  <Delete size={16} aria-hidden="true" />
                </button>
              </div>
              
              {/* Row 4 */}
              <div className="flex gap-1.5 w-full justify-center mt-0.5">
                <button
                  type="button"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => handleKeyClick(' ')}
                  className="h-12 w-48 sm:w-64 bg-white dark:bg-slate-800 hover:bg-slate-50 dark:hover:bg-slate-700/80 border border-slate-200 dark:border-slate-700 rounded-lg flex items-center justify-center shadow-sm text-slate-800 dark:text-slate-200 text-xs font-semibold transition-all active:scale-95 cursor-pointer select-none hover:border-slate-300 dark:hover:border-slate-600"
                >
                  {t('home.spaceKey')}
                </button>
              </div>
            </div>
            )}
          </div>
        )}

        {/* Chat hint when no books match the query */}
        {chatHint && (
          <p className={`mt-4 text-center text-sm text-[#94a3b8] ${isEn ? '' : 'uyghur-text'}`} dir={dir}>
            {t(isTouchDevice ? 'home.tapToChat' : isMac ? 'home.pressReturnToChat' : 'home.pressEnterToChat')}
          </p>
        )}



        {/* Recent questions rotator */}
        {!hasSearch && (
          <QuestionRotator
            className="mt-8 sm:mt-10"
            isActive={view === 'home'}
            onQuestionClick={(q, evalId) => {
              if (chat.prepareSampleQuestion) {
                chat.prepareSampleQuestion(q, evalId);
              } else {
                chat.setChatInput(q);
              }
              setView('global-chat');
            }}
          />
        )}
      </div>

      {/* Results Section */}
      {isBookTab ? (
        hasSearch && !chatHint && (
          <div className="w-full max-w-none px-4 md:px-8 pb-24 sm:pb-32">
            <div className="flex flex-col mb-10 sm:mb-12 md:mb-16 gap-2">
              <div className="flex items-center justify-between">
                <h2 className="text-xl sm:text-2xl md:text-3xl font-normal text-[#1a1a1a] dark:text-slate-100">{t('home.searchResults')}</h2>
                <div className="px-3 sm:px-4 py-1 bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8] rounded-xl text-xs sm:text-sm font-normal shadow-inner border border-[#0369a1]/5 dark:border-[#38bdf8]/5">
                  {isInitialLoading ? <RefreshCw size={12} className="inline-block animate-spin mx-1" /> : totalBooks} <span className="opacity-60">{t('home.totalBooks')}</span>
                </div>
              </div>
            </div>

            <div className="w-full grid grid-cols-2 sm:grid-cols-[repeat(auto-fill,minmax(212px,1fr))] gap-x-3 sm:gap-x-5 gap-y-6 sm:gap-y-9 justify-items-center">
              {books.map(book => (
                <BookCard
                  key={book.id}
                  book={book}
                  onClick={bookActions.openReader}
                />
              ))}

              {isInitialLoading && books.length === 0 && (
                <div className="col-span-full py-20 w-full flex flex-col items-center justify-center">
                  <div className="relative mb-6">
                    <div className="w-16 h-16 border-4 border-[#0369a1]/10 border-t-[#0369a1] rounded-full animate-spin"></div>
                    <div className="absolute inset-0 flex items-center justify-center text-[#0369a1]">
                      <RefreshCw className="w-8 h-8 animate-pulse" />
                    </div>
                  </div>
                  <h3 className="text-xl font-normal text-[#1a1a1a] dark:text-slate-100">{t('common.loading')}</h3>
                </div>
              )}
            </div>

            {books.length === 0 && !isInitialLoading && (
              <div className="w-full py-12 sm:py-20 px-6 sm:px-8 text-center glass-panel flex flex-col items-center justify-center rounded-[32px]">
                <div className="p-6 bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 rounded-[32px] mb-6">
                  <BookIcon className="w-16 h-16 text-[#0369a1] dark:text-[#38bdf8] opacity-60 dark:opacity-80" />
                </div>
                <p className="text-[#1a1a1a] dark:text-slate-100 font-bold text-xl sm:text-2xl mb-2 uyghur-text max-w-md">{t(hasSearch ? getTabNoResultsKey(activeTab) : 'library.empty.title')}</p>
                <p className="text-[#94a3b8] dark:text-slate-400 font-medium text-sm sm:text-base max-w-sm uyghur-text">{t(hasSearch ? 'library.noResults.message' : 'library.empty.message')}</p>
              </div>
            )}

            {/* Infinite Scroll Trigger */}
            <div ref={loaderRef as any} className="h-60 flex flex-col items-center justify-center gap-6">
              {!isInitialLoading && isLoadingMore && (
                <div className="flex flex-col items-center gap-4">
                  <div className="w-10 h-10 border-4 border-[#0369a1]/10 border-t-[#0369a1] rounded-full animate-spin"></div>
                  <span className="text-xs font-black text-[#0369a1] uppercase animate-pulse">{t('library.loadingMore')}</span>
                </div>
              )}
              {!hasMore && books.length > 0 && (
                <div className="flex flex-col items-center gap-2 opacity-30">
                  <div className="w-8 h-[1px] bg-[#94a3b8] dark:bg-slate-700"></div>
                  <span className="text-xs font-black text-[#94a3b8] dark:text-slate-500 uppercase">{t('common.endOfList')}</span>
                </div>
              )}
            </div>
          </div>
        )
      ) : (
        activeTab !== 'ask' && hasSearch && (
          <div className="w-full max-w-none px-4 md:px-8 pb-24 sm:pb-32">
            <div className="flex flex-col mb-10 sm:mb-12 md:mb-16 gap-2">
              <h2 className="text-xl sm:text-2xl md:text-3xl font-normal text-[#1a1a1a] dark:text-slate-100">{t('home.searchResults')}</h2>
            </div>
            <HomeSearchTabResults
              activeTab={activeTab}
              query={localSearch}
              pageSize={getCollectionPageSize()}
              onOpenBook={bookActions.openReader}
            />
          </div>
        )
      )}
    </div>
  );
};
