import { TagEditor } from '@/src/components/admin/TagEditor';
import { I18nContext } from '@/src/i18n/I18nContext';
import { fireEvent, render, screen } from '@testing-library/react';
import React, { useState } from 'react';
import { describe, expect, test, vi } from 'vitest';

const renderWithLang = (
  ui: React.ReactElement,
  language: 'en' | 'ug' = 'ug'
) => {
  return render(
    <I18nContext.Provider
      value={{
        language,
        dir: language === 'en' ? 'ltr' : 'rtl',
        setLanguage: vi.fn(),
        t: (key: string) => key,
      }}
    >
      {ui}
    </I18nContext.Provider>
  );
};

interface HarnessProps {
  initialItems?: string[];
  existingItems?: string[];
  suggestedCategories?: string[];
  onSave?: () => void;
  language?: 'en' | 'ug';
}

const Harness: React.FC<HarnessProps> = ({
  initialItems = [],
  existingItems = [],
  suggestedCategories,
  onSave = vi.fn(),
  language = 'ug',
}) => {
  const [items, setItems] = useState(initialItems);
  const [tempValue, setTempValue] = useState('');

  return (
    <TagEditor
      isOpen={true}
      onClose={vi.fn()}
      onSave={onSave}
      items={items}
      tempValue={tempValue}
      onTempValueChange={setTempValue}
      onAddItem={val => {
        setItems(prev => [...prev, val]);
        setTempValue('');
      }}
      onRemoveItem={idx => setItems(prev => prev.filter((_, i) => i !== idx))}
      existingItems={existingItems}
      suggestedCategories={suggestedCategories}
      placeholder="Add Category..."
      hideActions={true}
    />
  );
};

describe('TagEditor autocomplete', () => {
  const allCats = ['رومان', 'تارىخىي رومان', 'ھېكايىلەر', 'تارىخ', 'ئۇيغۇر تارىخى'];

  test('shows filtered suggestions from suggestedCategories excluding already added items', () => {
    renderWithLang(
      <Harness
        initialItems={['رومان']}
        existingItems={['رومان']}
        suggestedCategories={allCats}
      />
    );

    const input = screen.getByRole('combobox');
    fireEvent.focus(input);

    // Already-added item should be excluded
    expect(screen.queryByRole('option', { name: /^رومان/ })).not.toBeInTheDocument();
    expect(screen.getByRole('option', { name: /^تارىخىي رومان/ })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: /^تارىخ(?!ىي)/ })).toBeInTheDocument();

    // Filtering ranks prefix matches first
    fireEvent.change(input, { target: { value: 'تارىخ' } });
    const options = screen.getAllByRole('option');
    const uyLabels = options
      .map(o => o.querySelector('span[dir="rtl"]')?.textContent)
      .filter(Boolean);
    expect(uyLabels).toEqual([
      'تارىخ',
      'تارىخىي رومان',
      'ئۇيغۇر تارىخى',
    ]);
  });

  test('supports ArrowDown and Enter keyboard selection', () => {
    renderWithLang(<Harness suggestedCategories={allCats} />);

    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'رومان' } });

    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(input).toHaveAttribute('aria-activedescendant');
    fireEvent.keyDown(input, { key: 'Enter' });

    // Selected tag is rendered and dropdown closes
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    expect(screen.getByText('رومان')).toBeInTheDocument();
  });

  test('closes dropdown on Escape without losing input text', () => {
    renderWithLang(<Harness suggestedCategories={allCats} />);

    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    expect(screen.getByRole('listbox')).toBeInTheDocument();

    fireEvent.keyDown(input, { key: 'Escape' });
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
  });

  test('matches English display labels in EN mode while adding canonical Uyghur value', () => {
    renderWithLang(<Harness suggestedCategories={allCats} language="en" />, 'en');

    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'Novel' } });

    const option = screen.getByRole('option', { name: /^رومان/ });
    expect(option).toBeInTheDocument();
    fireEvent.click(option);

    expect(screen.getByText('رومان')).toBeInTheDocument();
  });

  test('shows a create option when typed value does not match an existing category', () => {
    renderWithLang(<Harness suggestedCategories={allCats} />);

    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'يېڭى تۈر' } });

    const createOption = screen.getByRole('option', { name: /يېڭى تۈر/ });
    fireEvent.click(createOption);

    expect(screen.getByText('يېڭى تۈر')).toBeInTheDocument();
  });

  test('closed mode displays only existingItems, not suggestedCategories', () => {
    renderWithLang(
      <TagEditor
        isOpen={false}
        onClose={vi.fn()}
        onSave={vi.fn()}
        items={['رومان']}
        tempValue=""
        onTempValueChange={vi.fn()}
        onAddItem={vi.fn()}
        onRemoveItem={vi.fn()}
        existingItems={['رومان']}
        suggestedCategories={allCats}
        placeholder="Add Category..."
      />
    );

    expect(screen.getByText('رومان')).toBeInTheDocument();
    expect(screen.queryByText('تارىخ')).not.toBeInTheDocument();
  });
});
