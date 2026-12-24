import React, { useEffect, useState } from 'react';
import { useI18n } from '../../i18n/I18nContext';
import { toHtmlLang } from '../../i18n/i18n';
import { PersistenceService } from '../../services/persistenceService';
import { ueyToUly } from '../../utils/uyghurTranslit';

interface ProverbDisplayProps {
  fontSize?: number;
  size?: 'xs' | 'sm' | 'base' | 'lg' | 'xl';
  keywords?: string | string[];
  className?: string;
  defaultText?: string;
}

const sizeClasses = {
  xs: 'text-xs sm:text-sm md:text-base',
  sm: 'text-sm sm:text-base md:text-lg',
  base: 'text-base sm:text-lg md:text-xl',
  lg: 'text-lg sm:text-xl md:text-2xl',
  xl: 'text-xl sm:text-2xl md:text-3xl lg:text-4xl',
};

export const ProverbDisplay: React.FC<ProverbDisplayProps> = ({
  fontSize,
  size,
  keywords,
  className = "",
  defaultText
}) => {
  const { language } = useI18n();
  const [proverb, setProverb] = useState<{ text: string; volume: number; pageNumber: number } | null>(null);

  useEffect(() => {
    const fetchProverb = async () => {
      try {
        const data = await PersistenceService.getRandomProverb(keywords);
        setProverb(data);
      } catch (e) {
        console.error('Error fetching proverb:', e);
      }
    };
    fetchProverb();
  }, []);

  if (!proverb && !defaultText) return null;

  const rawText = proverb?.text || defaultText || '';
  const displayText = language === 'uly'
    ? ueyToUly(rawText, { sentenceCase: true })
    : rawText;
  const isArabicText = /[\u0600-\u06FF]/.test(displayText);

  return (
    <div className={`flex flex-col gap-1 ${className}`}>
      <p
        dir={isArabicText ? 'rtl' : 'ltr'}
        lang={isArabicText ? 'ug' : toHtmlLang(language)}
        className={`${isArabicText ? 'uyghur-text' : ''} font-normal text-[#1a1a1a] dark:text-slate-300 leading-relaxed ${isArabicText ? '' : 'italic'} transition-all duration-700
          ${size ? sizeClasses[size] : (!fontSize ? sizeClasses.sm : '')}
        `}
        style={fontSize ? { fontSize: `${fontSize}px` } : {}}
      >
        {displayText}
      </p>
    </div>
  );
};
