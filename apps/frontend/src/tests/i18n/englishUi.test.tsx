import { act, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, test, vi } from 'vitest';
import React from 'react';
import { I18nProvider, useI18n } from '../../i18n/I18nContext';
import { getLocaleFromPath, stripLocalePrefix, withLocalePrefix } from '../../i18n/localePath';
import { getCategoryLabel } from '../../constants/categories';
import { useUyghurInput } from '../../hooks/useUyghurInput';

// Render a minimal consumer exercising the REAL I18nProvider + useI18n
vi.unmock('@/src/i18n/I18nContext');

describe('English UI i18n, direction, keyboard, and category mapping', () => {
  afterEach(() => {
    localStorage.clear();
    document.documentElement.lang = 'ug';
    document.documentElement.dir = 'rtl';
    window.history.replaceState({}, '', '/');
  });

  test('I18nProvider syncs document lang/dir when switching between ug and en', async () => {
    const Consumer: React.FC = () => {
      const { language, dir, setLanguage, t } = useI18n();
      return (
        <div>
          <span data-testid="lang">{language}</span>
          <span data-testid="dir">{dir}</span>
          <span data-testid="greeting">{t('chat.likeAnswer')}</span>
          <button onClick={() => setLanguage('en')}>switch-en</button>
          <button onClick={() => setLanguage('ug')}>switch-ug</button>
        </div>
      );
    };

    render(
      <I18nProvider>
        <Consumer />
      </I18nProvider>
    );

    expect(document.documentElement.lang).toBe('ug');
    expect(document.documentElement.dir).toBe('rtl');
    expect(screen.getByTestId('dir')).toHaveTextContent('rtl');

    await act(async () => {
      screen.getByText('switch-en').click();
    });

    expect(document.documentElement.lang).toBe('en');
    expect(document.documentElement.dir).toBe('ltr');
    expect(screen.getByTestId('dir')).toHaveTextContent('ltr');
    expect(screen.getByTestId('greeting')).toHaveTextContent('Helpful answer');
    expect(localStorage.getItem('kitabim_language')).toBe('en');

    await act(async () => {
      screen.getByText('switch-ug').click();
    });

    expect(document.documentElement.lang).toBe('ug');
    expect(document.documentElement.dir).toBe('rtl');
  });

  test('useUyghurInput defaults to Latin in en mode and remaps data-uyghur inputs', () => {
    const InputHarness: React.FC = () => {
      useUyghurInput('en');
      return (
        <div>
          <input data-testid="normal" type="text" defaultValue="" />
          <input data-testid="uy" type="text" data-uyghur="true" defaultValue="" />
        </div>
      );
    };

    render(<InputHarness />);

    const normal = screen.getByTestId('normal') as HTMLInputElement;
    const uy = screen.getByTestId('uy') as HTMLInputElement;

    const normalEvt = new KeyboardEvent('keydown', { key: 'a', bubbles: true, cancelable: true });
    normal.dispatchEvent(normalEvt);
    expect(normalEvt.defaultPrevented).toBe(false);

    const uyEvt = new KeyboardEvent('keydown', { key: 'a', bubbles: true, cancelable: true });
    uy.dispatchEvent(uyEvt);
    expect(uyEvt.defaultPrevented).toBe(true);
    expect(uy.value).toBe('\u06BE'); // Uyghur 'ھ'
  });

  test('getCategoryLabel translates known Uyghur categories in en mode only', () => {
    expect(getCategoryLabel('رومان', 'en')).toBe('Novel');
    expect(getCategoryLabel('تارىخ', 'en')).toBe('History');
    expect(getCategoryLabel('رومان', 'ug')).toBe('رومان');
    expect(getCategoryLabel('ئۇيغۇر ئەدەبىياتى', 'en')).toBe('Uyghur Literature');
    expect(getCategoryLabel('Unknown Category', 'en')).toBe('Unknown Category');
  });

  test('localePath helpers parse, strip, and add /en prefix cleanly', () => {
    expect(getLocaleFromPath('/en')).toBe('en');
    expect(getLocaleFromPath('/en/')).toBe('en');
    expect(getLocaleFromPath('/en/library/all-books')).toBe('en');
    expect(getLocaleFromPath('/library')).toBeNull();
    expect(getLocaleFromPath('/english')).toBeNull();

    expect(stripLocalePrefix('/en')).toBe('/');
    expect(stripLocalePrefix('/en/')).toBe('/');
    expect(stripLocalePrefix('/en/chat')).toBe('/chat');
    expect(stripLocalePrefix('/library/all-books')).toBe('/library/all-books');

    expect(withLocalePrefix('/', 'en')).toBe('/en/');
    expect(withLocalePrefix('/library', 'en')).toBe('/en/library');
    expect(withLocalePrefix('/en/library', 'en')).toBe('/en/library');
    expect(withLocalePrefix('/en/library', 'ug')).toBe('/library');
    expect(withLocalePrefix('/en/', 'ug')).toBe('/');
    expect(withLocalePrefix('/', 'ug')).toBe('/');
  });

  test('I18nProvider reads /en/ URL prefix on mount and syncs URL on switch', async () => {
    window.history.replaceState({}, '', '/en/library?tab=1');
    const Consumer: React.FC = () => {
      const { language, setLanguage } = useI18n();
      return (
        <div>
          <span data-testid="lang">{language}</span>
          <button onClick={() => setLanguage('ug')}>to-ug</button>
          <button onClick={() => setLanguage('en')}>to-en</button>
        </div>
      );
    };

    render(
      <I18nProvider>
        <Consumer />
      </I18nProvider>
    );

    expect(screen.getByTestId('lang')).toHaveTextContent('en');
    expect(document.documentElement.dir).toBe('ltr');
    expect(localStorage.getItem('kitabim_language')).toBe('en');

    await act(async () => {
      screen.getByText('to-ug').click();
    });
    expect(window.location.pathname).toBe('/library');
    expect(window.location.search).toBe('?tab=1');

    await act(async () => {
      screen.getByText('to-en').click();
    });
    expect(window.location.pathname).toBe('/en/library');
    expect(window.location.search).toBe('?tab=1');
  });
});
