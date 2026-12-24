import React, { createContext, ReactNode, useContext, useEffect, useState } from 'react';
import {
  defaultLanguage,
  getNestedTranslation,
  isLtrLanguage,
  Language,
  toHtmlLang,
  translations,
} from './i18n';
import { getLocaleFromPath, withLocalePrefix } from './localePath';

interface I18nContextType {
  language: Language;
  dir?: 'rtl' | 'ltr';
  setLanguage: (lang: Language) => void;
  t: (key: string, params?: Record<string, string | number>) => string;
}

export const I18nContext = createContext<I18nContextType | undefined>(undefined);

function applyDocumentLanguage(lang: Language) {
  if (typeof document === 'undefined') return;
  const dir = isLtrLanguage(lang) ? 'ltr' : 'rtl';
  document.documentElement.lang = toHtmlLang(lang);
  document.documentElement.dir = dir;
  if (document.body) {
    document.body.dir = dir;
  }
}

export const I18nProvider: React.FC<{ children: ReactNode }> = ({ children }) => {
  const pathLang = typeof window !== 'undefined' ? getLocaleFromPath(window.location.pathname) : null;
  const savedRaw = localStorage.getItem('kitabim_language');
  const savedLang: Language =
    pathLang ??
    (savedRaw === 'en' || savedRaw === 'ug' || savedRaw === 'uly' || savedRaw === 'cyr'
      ? savedRaw
      : defaultLanguage);
  const [language, setLanguageState] = useState<Language>(savedLang);

  useEffect(() => {
    if (pathLang) {
      localStorage.setItem('kitabim_language', pathLang);
    }
  }, [pathLang]);

  useEffect(() => {
    applyDocumentLanguage(language);
  }, [language]);

  useEffect(() => {
    const handlePopState = () => {
      const nextLang: Language = getLocaleFromPath(window.location.pathname) ?? 'ug';
      setLanguageState(nextLang);
      localStorage.setItem('kitabim_language', nextLang);
      applyDocumentLanguage(nextLang);
    };
    window.addEventListener('popstate', handlePopState);
    return () => window.removeEventListener('popstate', handlePopState);
  }, []);

  const setLanguage = (lang: Language) => {
    setLanguageState(lang);
    localStorage.setItem('kitabim_language', lang);
    applyDocumentLanguage(lang);
    if (typeof window !== 'undefined') {
      const nextPath = withLocalePrefix(window.location.pathname, lang);
      if (nextPath !== window.location.pathname) {
        const nextUrl = `${nextPath}${window.location.search}${window.location.hash}`;
        window.history.pushState({}, '', nextUrl);
      }
    }
  };

  const t = (key: string, params?: Record<string, string | number>): string => {
    let translation = getNestedTranslation(translations[language], key);
    if (translation === key && language !== defaultLanguage) {
      translation = getNestedTranslation(translations[defaultLanguage], key);
    }

    // Replace parameters if provided
    if (params) {
      Object.entries(params).forEach(([paramKey, value]) => {
        translation = translation.replace(new RegExp(`\\{\\{${paramKey}\\}\\}`, 'g'), String(value));
      });
    }

    return translation;
  };

  const dir: 'rtl' | 'ltr' = isLtrLanguage(language) ? 'ltr' : 'rtl';

  return (
    <I18nContext.Provider value={{ language, dir, setLanguage, t }}>
      {children}
    </I18nContext.Provider>
  );
};

export const useI18n = (): I18nContextType => {
  const context = useContext(I18nContext);
  if (!context) {
    throw new Error('useI18n must be used within I18nProvider');
  }
  return context;
};
