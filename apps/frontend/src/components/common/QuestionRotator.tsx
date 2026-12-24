import { FeaturedQuestionItem } from '@shared/types';
import React, { useEffect, useState } from 'react';
import { useI18n } from '../../i18n/I18nContext';
import { isLtrLanguage } from '../../i18n/i18n';
import { PersistenceService } from '../../services/persistenceService';
import { convertUyghurForDisplay, isConvertedUyghurScript } from '../../utils/uyghurScript';

interface QuestionRotatorProps {
  className?: string;
  intervalMs?: number;
  isActive?: boolean;
  onQuestionClick?: (question: string, evalId?: number) => void;
}

export const QuestionRotator: React.FC<QuestionRotatorProps> = ({
  className = '',
  intervalMs = 3500,
  isActive = true,
  onQuestionClick,
}) => {
  const { t, language } = useI18n();
  const isLtr = isLtrLanguage(language);
  const [questions, setQuestions] = useState<FeaturedQuestionItem[]>([]);
  const [current, setCurrent] = useState(0);
  const [visible, setVisible] = useState(true);

  useEffect(() => {
    let cancelled = false;
    setQuestions([]);
    setCurrent(0);
    setVisible(true);

    // ULY and Cyrillic share the Uyghur featured questions pool; display is converted client-side.
    const fetchLang = isConvertedUyghurScript(language) ? 'ug' : language;
    PersistenceService.getFeaturedQuestions(20, fetchLang).then((featured) => {
      if (cancelled || !Array.isArray(featured)) return;
      const normalized: FeaturedQuestionItem[] = featured
        .map((entry: string | FeaturedQuestionItem): FeaturedQuestionItem | null => {
          if (typeof entry === 'string') return { question: entry };
          if (entry && typeof entry.question === 'string') return entry;
          return null;
        })
        .filter((entry): entry is FeaturedQuestionItem => entry !== null);
      setQuestions(normalized);
      setCurrent(0);
      setVisible(true);
    });

    return () => {
      cancelled = true;
    };
  }, [language]);

  useEffect(() => {
    if (!isActive || questions.length < 2) return;
    let fadeTimer: ReturnType<typeof setTimeout> | undefined;
    const timer = setInterval(() => {
      if (document.hidden) return;
      setVisible(false);
      fadeTimer = setTimeout(() => {
        setCurrent(prev => (prev + 1) % questions.length);
        setVisible(true);
      }, 400);
    }, intervalMs);
    return () => {
      clearInterval(timer);
      if (fadeTimer) clearTimeout(fadeTimer);
    };
  }, [questions, intervalMs, isActive]);

  const item = questions[current];
  if (!item?.question) return null;

  const displayQuestion = isConvertedUyghurScript(language)
    ? convertUyghurForDisplay(item.question, language, { sentenceCase: true })
    : item.question;

  return (
    <div className={`flex flex-col items-center gap-2 ${className}`} dir={isLtr ? 'ltr' : 'rtl'}>
      <span className="text-xs sm:text-sm font-normal tracking-widest uppercase text-[#94a3b8] dark:text-slate-500">
        {t('home.recentQuestions')}
      </span>
      <p
        className={`${isLtr ? '' : 'uyghur-text'} text-sm sm:text-base font-normal text-[#94a3b8] dark:text-slate-400 text-center transition-opacity duration-300 cursor-pointer hover:text-[#0369a1] dark:hover:text-[#38bdf8] px-4`}
        style={{ opacity: visible ? 1 : 0 }}
        dir={isLtr ? 'ltr' : 'auto'}
        onClick={() => onQuestionClick?.(item.question, item.id)}
      >
        {displayQuestion}
      </p>
    </div>
  );
};
