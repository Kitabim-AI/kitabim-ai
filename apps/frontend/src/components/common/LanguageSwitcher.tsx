import { Globe } from 'lucide-react';
import React, { useEffect, useRef, useState } from 'react';
import { useI18n } from '../../i18n/I18nContext';
import { isLtrLanguage, Language, toHtmlLang } from '../../i18n/i18n';

interface LanguageSwitcherProps {
  inline?: boolean;
  onSelect?: () => void;
}

export const LanguageSwitcher: React.FC<LanguageSwitcherProps> = ({
  inline = false,
  onSelect,
}) => {
  const { language, setLanguage, t } = useI18n();
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);

  const languages: { code: Language; label: string; shortLabel: string; inlineLabel: string }[] = [
    { code: 'ug', label: 'ئۇيغۇرچە', shortLabel: 'UG', inlineLabel: 'ئۇيغۇرچە' },
    { code: 'uly', label: 'Uyghurche', shortLabel: 'ULY', inlineLabel: 'ULY' },
    { code: 'cyr', label: 'Уйғурчә', shortLabel: 'CYR', inlineLabel: 'Уйғурчә' },
    { code: 'en', label: 'English', shortLabel: 'EN', inlineLabel: 'EN' },
  ];

  useEffect(() => {
    if (!open || inline) return;
    const handleOutside = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', handleOutside);
    return () => document.removeEventListener('mousedown', handleOutside);
  }, [open, inline]);

  const handleChoose = (code: Language) => {
    setLanguage(code);
    setOpen(false);
    onSelect?.();
  };

  if (inline) {
    return (
      <div className="grid grid-cols-2 gap-2">
        {languages.map((lang) => (
          <button
            key={lang.code}
            type="button"
            onClick={() => handleChoose(lang.code)}
            className={`px-3 py-2.5 rounded-2xl text-sm font-medium transition-all ${
              language === lang.code
                ? 'bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950 shadow-sm'
                : 'bg-slate-100/80 dark:bg-slate-800/80 text-[#4a5568] dark:text-slate-300 hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10'
            }`}
          >
            {lang.inlineLabel}
          </button>
        ))}
      </div>
    );
  }

  return (
    <div ref={containerRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        aria-label={t('nav.switchLanguage')}
        title={t('nav.switchLanguage')}
        className="group relative flex items-center justify-center gap-1.5 h-9 md:h-11 px-2.5 md:px-3.5 bg-white/50 dark:bg-slate-900/50 backdrop-blur-md border border-[#0369a1]/10 dark:border-[#38bdf8]/10 rounded-xl md:rounded-2xl hover:border-[#0369a1] dark:hover:border-[#38bdf8] hover:bg-[#0369a1]/5 dark:hover:bg-[#38bdf8]/5 transition-all shadow-sm active:scale-90 text-[#0369a1] dark:text-[#38bdf8]"
      >
        <Globe size={19} strokeWidth={2.5} className="shrink-0" />
        <span
          className="hidden sm:inline-flex items-center text-sm font-semibold leading-none tracking-wide font-sans"
          dir="ltr"
          lang="en"
        >
          {language.toUpperCase()}
        </span>
      </button>

      {open && (
        <div className="absolute end-0 top-full mt-2 bg-white/95 dark:bg-slate-900/95 backdrop-blur-2xl rounded-2xl shadow-xl border border-[#0369a1]/20 dark:border-[#38bdf8]/20 overflow-hidden min-w-[164px] z-[110]">
          {languages.map((lang) => (
            <button
              key={lang.code}
              type="button"
              onClick={() => handleChoose(lang.code)}
              lang={toHtmlLang(lang.code)}
              dir={isLtrLanguage(lang.code) ? 'ltr' : 'rtl'}
              className={`w-full px-4 py-2.5 text-sm transition-colors text-start flex items-center justify-between gap-2 ${
                language === lang.code
                  ? 'bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950 font-semibold'
                  : 'text-[#1a1a1a] dark:text-slate-200 hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10 font-normal'
              }`}
            >
              <span>{lang.label}</span>
              <span className="text-[11px] opacity-70" dir="ltr">
                {lang.shortLabel}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
};
