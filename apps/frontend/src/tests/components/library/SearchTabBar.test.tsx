import { SearchTabBar } from '@/src/components/library/SearchTabBar';
import { DICTIONARY_SUB_TABS, TOP_LEVEL_SEARCH_TABS } from '@/src/components/library/searchTabsConfig';
import { I18nContext } from '@/src/i18n/I18nContext';
import { fireEvent, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';

const i18nValue = {
  language: 'en' as const,
  setLanguage: vi.fn(),
  t: (key: string) => key,
};

const renderTabBar = (activeTab = 'ask') => {
  const onChange = vi.fn();
  render(
    <I18nContext.Provider value={i18nValue}>
      <SearchTabBar activeTab={activeTab as any} onChange={onChange} />
    </I18nContext.Provider>
  );
  return { onChange };
};

test('renders 7 top-level tabs without pagination toggle and keeps history and proverbs separate', () => {
  renderTabBar();

  expect(TOP_LEVEL_SEARCH_TABS).toHaveLength(7);
  TOP_LEVEL_SEARCH_TABS.forEach((tabDef) => {
    expect(screen.getByText(tabDef.labelKey)).toBeInTheDocument();
  });

  // Sub-dictionary tabs (other than the combined 'dictionary' tab) are not rendered as top-level tabs
  DICTIONARY_SUB_TABS.filter((tab) => tab.key !== 'dictionary').forEach((tabDef) => {
    expect(screen.queryByText(tabDef.labelKey)).not.toBeInTheDocument();
  });

  expect(screen.getByText('home.tabs.history')).toBeInTheDocument();
  expect(screen.getByText('home.tabs.proverbs')).toBeInTheDocument();
  expect(TOP_LEVEL_SEARCH_TABS.findIndex((tab) => tab.key === 'proverbs')).toBe(4);
  expect(screen.queryByTestId('search-tab-page-toggle')).not.toBeInTheDocument();
});

test('marks the active tab as pressed', () => {
  renderTabBar('quran');
  expect(screen.getByText('home.tabs.quran').closest('button')).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByText('home.tabs.ask').closest('button')).toHaveAttribute('aria-pressed', 'false');
});

test('marks the dictionary tab as pressed when a dictionary sub-tab is active', () => {
  renderTabBar('synonyms');
  expect(screen.getByText('home.tabs.dictionary').closest('button')).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByText('home.tabs.history').closest('button')).toHaveAttribute('aria-pressed', 'false');
  expect(screen.getByText('home.tabs.proverbs').closest('button')).toHaveAttribute('aria-pressed', 'false');
});

test('clicking a tab calls onChange with its key', () => {
  const { onChange } = renderTabBar('ask');
  fireEvent.click(screen.getByText('home.tabs.dictionary'));
  expect(onChange).toHaveBeenCalledWith('dictionary');

  fireEvent.click(screen.getByText('home.tabs.history'));
  expect(onChange).toHaveBeenCalledWith('history');

  fireEvent.click(screen.getByText('home.tabs.proverbs'));
  expect(onChange).toHaveBeenCalledWith('proverbs');
});

test('places synonyms before spell-check inside dictionary sub-tabs', () => {
  const synonymIndex = DICTIONARY_SUB_TABS.findIndex((tab) => tab.key === 'synonyms');
  const spellCheckIndex = DICTIONARY_SUB_TABS.findIndex((tab) => tab.key === 'spell-check');
  expect(synonymIndex).toBeLessThan(spellCheckIndex);
});
