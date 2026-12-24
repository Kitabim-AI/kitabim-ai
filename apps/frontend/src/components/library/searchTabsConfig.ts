import { Bot, Library, BookOpen, FileSearch, BookMarked, Users, ScrollText, MessageSquareQuote, SpellCheck, ArrowLeftRight, Languages, LucideIcon } from 'lucide-react';

export type SearchTabKey =
  | 'ask'
  | 'books'
  | 'quran'
  | 'content'
  | 'dictionary'
  | 'names'
  | 'history'
  | 'proverbs'
  | 'spell-check'
  | 'synonyms'
  | 'en-ug';

export interface SearchTabDef {
  key: SearchTabKey;
  labelKey: string;
  optionLabelKey?: string;
  placeholderKey: string;
  noResultsKey: string;
  descriptionKey?: string;
  icon: LucideIcon;
}

export const DICTIONARY_TAB_KEYS: SearchTabKey[] = [
  'dictionary',
  'names',
  'synonyms',
  'spell-check',
  'en-ug',
];

export const isDictionarySubTab = (tabKey: SearchTabKey): boolean =>
  DICTIONARY_TAB_KEYS.includes(tabKey);

export const getTopLevelTabKey = (tabKey: SearchTabKey): SearchTabKey =>
  isDictionarySubTab(tabKey) ? 'dictionary' : tabKey;

const LAST_DICTIONARY_SUB_TAB_STORAGE_KEY = 'kitabim_last_dictionary_tab';

export const getSavedDictionarySubTab = (): SearchTabKey => {
  try {
    const saved = localStorage.getItem(LAST_DICTIONARY_SUB_TAB_STORAGE_KEY) as SearchTabKey | null;
    if (saved && isDictionarySubTab(saved)) {
      return saved;
    }
  } catch {
    // Ignore storage errors (e.g. private browsing)
  }
  return 'dictionary';
};

export const saveDictionarySubTab = (tabKey: SearchTabKey): void => {
  if (!isDictionarySubTab(tabKey)) return;
  try {
    localStorage.setItem(LAST_DICTIONARY_SUB_TAB_STORAGE_KEY, tabKey);
  } catch {
    // Ignore storage errors
  }
};

// Fixed order per docs/feature/graph-rag-with-GDS/keyword-search-rework-plan.md Phase 3 — static, no usage tracking.
export const SEARCH_TABS: SearchTabDef[] = [
  { key: 'ask', labelKey: 'home.tabs.ask', placeholderKey: 'home.placeholders.ask', noResultsKey: 'home.noResults.ask', icon: Bot },
  { key: 'books', labelKey: 'home.tabs.books', placeholderKey: 'home.placeholders.books', noResultsKey: 'home.noResults.books', icon: Library },
  { key: 'content', labelKey: 'home.tabs.content', placeholderKey: 'home.placeholders.content', noResultsKey: 'home.noResults.content', icon: FileSearch },
  { key: 'history', labelKey: 'home.tabs.history', placeholderKey: 'home.placeholders.history', noResultsKey: 'home.noResults.history', icon: ScrollText },
  { key: 'proverbs', labelKey: 'home.tabs.proverbs', placeholderKey: 'home.placeholders.proverbs', noResultsKey: 'home.noResults.proverbs', icon: MessageSquareQuote },
  { key: 'dictionary', labelKey: 'home.tabs.dictionary', optionLabelKey: 'home.dictionaryMenu.labels.dictionary', placeholderKey: 'home.placeholders.dictionary', noResultsKey: 'home.noResults.dictionary', descriptionKey: 'home.dictionaryMenu.descriptions.dictionary', icon: BookMarked },
  { key: 'quran', labelKey: 'home.tabs.quran', placeholderKey: 'home.placeholders.quran', noResultsKey: 'home.noResults.quran', icon: BookOpen },
  { key: 'names', labelKey: 'home.tabs.names', placeholderKey: 'home.placeholders.names', noResultsKey: 'home.noResults.names', descriptionKey: 'home.dictionaryMenu.descriptions.names', icon: Users },
  { key: 'synonyms', labelKey: 'home.tabs.synonyms', placeholderKey: 'home.placeholders.synonyms', noResultsKey: 'home.noResults.synonyms', descriptionKey: 'home.dictionaryMenu.descriptions.synonyms', icon: ArrowLeftRight },
  { key: 'spell-check', labelKey: 'home.tabs.spellCheck', placeholderKey: 'home.placeholders.spellCheck', noResultsKey: 'home.noResults.spellCheck', descriptionKey: 'home.dictionaryMenu.descriptions.spell-check', icon: SpellCheck },
  { key: 'en-ug', labelKey: 'home.tabs.enUg', placeholderKey: 'home.placeholders.enUg', noResultsKey: 'home.noResults.enUg', descriptionKey: 'home.dictionaryMenu.descriptions.en-ug', icon: Languages },
];

// Top-level tabs shown on the home search bar (7 tabs; History Terms and Proverbs stay separate).
export const TOP_LEVEL_SEARCH_TABS: SearchTabDef[] = SEARCH_TABS.filter(
  (tab) => tab.key === 'dictionary' || !isDictionarySubTab(tab.key)
);

// Dictionary sub-targets shown inside the inline Dictionary scope dropdown.
export const DICTIONARY_SUB_TABS: SearchTabDef[] = DICTIONARY_TAB_KEYS
  .map((key) => SEARCH_TABS.find((tab) => tab.key === key))
  .filter((tab): tab is SearchTabDef => Boolean(tab));

export const DEFAULT_SEARCH_TAB: SearchTabKey = 'ask';

export const getTabPlaceholderKey = (tabKey: SearchTabKey): string => {
  const tab = SEARCH_TABS.find((t) => t.key === tabKey);
  return tab ? tab.placeholderKey : 'home.searchOrChatPlaceholder';
};

export const getTabNoResultsKey = (tabKey: SearchTabKey): string => {
  const tab = SEARCH_TABS.find((t) => t.key === tabKey);
  return tab ? tab.noResultsKey : 'library.noResults.title';
};
