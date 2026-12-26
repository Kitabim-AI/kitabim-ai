import { Book } from '@shared/types';
import { BookOpen, Clock, HardDrive, Loader2, Share2, Sparkles, Wand2, X } from 'lucide-react';
import React, { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { useI18n } from '../../i18n/I18nContext';
import { isLtrLanguage, toHtmlLang } from '../../i18n/i18n';
import { convertUyghurForDisplay, isConvertedUyghurScript } from '../../utils/uyghurScript';
import { PersistenceService } from '../../services/persistenceService';
import { getBookDisplayAuthor, getBookDisplayTitle } from '../../utils/bookLocalization';
import { ShareModal } from '../share/ShareModal';

interface BookCardProps {
  book: Book;
  onClick: (book: Book) => void;
  onDelete?: (bookId: string) => void;
}

const getStatusStyles = (status: string) => {
  switch (status.toLowerCase()) {
    case 'ready': return 'bg-emerald-50 text-emerald-600';
    case 'ocr_done': return 'bg-blue-50 text-blue-600';
    case 'chunking': return 'bg-indigo-50 text-indigo-600';
    case 'indexing': return 'bg-orange-50 text-orange-600';
    case 'ocr': return 'bg-blue-50 text-blue-600';
    case 'embedding': return 'bg-orange-50 text-orange-600';
    case 'spell_check': return 'bg-purple-50 text-purple-600';
    case 'ocr_processing': return 'bg-blue-50 text-blue-600';
    case 'error': return 'bg-red-50 text-red-500';
    case 'pending': return 'bg-amber-50 text-amber-600';
    default: return 'bg-slate-50 text-slate-500';
  }
};

const parseBold = (str: string): React.ReactNode[] =>
  str.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    part.startsWith('**') && part.endsWith('**')
      ? <strong key={i} className="font-bold text-[#1a1a1a] dark:text-slate-100">{part.slice(2, -2)}</strong>
      : part
  );

const renderSummary = (text: string): React.ReactNode =>
  text.split('\n').filter(l => l.trim()).map((line, i) => {
    const trimmedLine = line.trim();

    // 1. Check for headers (hashes)
    const headingMatch = trimmedLine.match(/^(#{1,6})\s+(.*)/);
    const content = headingMatch ? headingMatch[2] : trimmedLine;

    // 2. Check for numbered sections (handles "1. Title:", "**1. Title:**", "1. **Title**:", "**1. Title**")
    const listMatch = content.match(/^\*{0,2}(\d+)\.\s+(.*)/);
    if (listMatch) {
      const sectionNum = listMatch[1];
      const rawRest = listMatch[2].trim();
      const colonIdx = rawRest.search(/[:：]/);
      if (colonIdx !== -1 && colonIdx < 80) {
        const headerTitle = rawRest.slice(0, colonIdx).replace(/\*\*/g, '').trim();
        const inlineBody = rawRest.slice(colonIdx + 1).replace(/^\*\*+\s*/, '').trim();
        return (
          <div key={i} className="mb-5 last:mb-0 mt-6 first:mt-0">
            <h4 className="text-[#0369a1] dark:text-[#38bdf8] font-bold text-base sm:text-lg mb-2 flex items-center gap-2">
              <span className="w-6 h-6 rounded-lg bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 flex items-center justify-center text-xs shrink-0">{sectionNum}</span>
              {headerTitle}
            </h4>
            {inlineBody && (
              <div className="text-slate-700 dark:text-slate-300 leading-relaxed ps-1 sm:ps-2">
                {parseBold(inlineBody)}
              </div>
            )}
          </div>
        );
      }
      const strippedRest = rawRest.replace(/\*\*/g, '').trim();
      if (headingMatch || (rawRest.endsWith('**') && strippedRest.length < 80) || strippedRest.length < 55) {
        return (
          <div key={i} className="mb-3 last:mb-0 mt-6 first:mt-0">
            <h4 className="text-[#0369a1] dark:text-[#38bdf8] font-bold text-base sm:text-lg flex items-center gap-2">
              <span className="w-6 h-6 rounded-lg bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 flex items-center justify-center text-xs shrink-0">{sectionNum}</span>
              {strippedRest}
            </h4>
          </div>
        );
      }
      return (
        <div key={i} className="flex gap-3 mb-4">
          <span className="text-[#0369a1] dark:text-[#38bdf8] font-bold shrink-0 mt-0.5">{sectionNum}.</span>
          <span className="text-slate-700 dark:text-slate-300">{parseBold(rawRest)}</span>
        </div>
      );
    }

    // 3. If it was a heading but not a numbered list, render as heading
    if (headingMatch) {
      const level = headingMatch[1].length;
      const Tag: any = `h${Math.min(6, level + 1)}`;
      return (
        <Tag key={i} className="font-bold text-[#1a1a1a] dark:text-slate-100 text-lg mb-4 mt-6 first:mt-0">
          {parseBold(content)}
        </Tag>
      );
    }

    // 4. Check for bullet points (often used in themes or keywords)
    const bulletMatch = trimmedLine.match(/^([-*•])\s+(.*)/);
    if (bulletMatch) {
      return (
        <div key={i} className="flex gap-3 mb-2 ps-2 sm:ps-4">
          <span className="text-[#0369a1] dark:text-[#38bdf8] font-bold shrink-0 mt-2.5 w-1.5 h-1.5 rounded-full bg-[#0369a1]/30 dark:bg-[#38bdf8]/30" />
          <span className="text-slate-600 dark:text-slate-300">{parseBold(bulletMatch[2])}</span>
        </div>
      );
    }

    // 5. Default paragraph
    return <p key={i} className="mb-4 last:mb-0 text-slate-700 dark:text-slate-300 leading-relaxed">{parseBold(trimmedLine)}</p>;
  });

export const BookCard: React.FC<BookCardProps> = ({ book, onClick }) => {
  const { t, language, dir } = useI18n();
  const isLtr = isLtrLanguage(language);
  const isUly = isConvertedUyghurScript(language);
  const effectiveDir = dir ?? (isLtr ? 'ltr' : 'rtl');
  const [showSummary, setShowSummary] = useState(false);
  const [showShare, setShowShare] = useState(false);
  const [coverFailed, setCoverFailed] = useState(false);
  const [summaryText, setSummaryText] = useState<string | null>(null);
  const [summaryEnText, setSummaryEnText] = useState<string | null>(null);
  const [summaryGeneratedAt, setSummaryGeneratedAt] = useState<string | null>(null);
  const [isLoadingSummary, setIsLoadingSummary] = useState(false);

  const showingEnglishSummary = language === 'en' && Boolean(summaryEnText);
  const rawSummary = showingEnglishSummary ? summaryEnText : summaryText;
  const displayedSummary = isUly && rawSummary ? convertUyghurForDisplay(rawSummary, language, { sentenceCase: true }) : rawSummary;

  const displayTitle = getBookDisplayTitle(book, language);
  const titleWithVolume = book.volume !== null && book.volume !== undefined
    ? `${displayTitle} (${t('book.volume', { volume: book.volume })})`
    : displayTitle;
  const displayAuthor = getBookDisplayAuthor(book, language).trim();

  useEffect(() => {
    setCoverFailed(false);
  }, [book.coverUrl]);

  useEffect(() => {
    if (showSummary) {
      document.body.style.overflow = 'hidden';
    } else {
      document.body.style.overflow = '';
    }
    return () => { document.body.style.overflow = ''; };
  }, [showSummary]);

  const handleSummaryClick = async (e: React.MouseEvent) => {
    e.stopPropagation();
    setShowSummary(true);
    if (summaryText === null && !isLoadingSummary) {
      setIsLoadingSummary(true);
      const result = await PersistenceService.getBookSummary(book.id);
      setSummaryText(result?.summary ?? null);
      setSummaryEnText(result?.summaryEn ?? null);
      setSummaryGeneratedAt(result?.generatedAt ?? null);
      setIsLoadingSummary(false);
    }
  };

  return (
    <>
      <div
        onClick={() => onClick(book)}
        className="group relative w-full max-w-[232px] bg-white/80 dark:bg-slate-900/60 backdrop-blur-xl rounded-2xl sm:rounded-[24px] p-2.5 sm:p-4 cursor-pointer transition-all duration-300 border border-[#0369a1]/10 dark:border-[#38bdf8]/10 hover:border-[#0369a1]/35 dark:hover:border-[#38bdf8]/40 hover:-translate-y-1.5 hover:shadow-[0_12px_24px_rgba(3,105,161,0.12)] dark:hover:shadow-[0_12px_24px_rgba(56,189,248,0.16)] active:-translate-y-2 shadow-md flex flex-col justify-between"
      >
        <div>
          {/* Book Cover */}
          <div className="relative w-full aspect-[5/7] mb-2.5 sm:mb-4 rounded-lg sm:rounded-xl overflow-hidden shadow-lg transition-transform duration-300 group-hover:scale-[1.03] group-hover:shadow-xl">
            {book.coverUrl && !coverFailed ? (
              <img
                src={book.coverUrl}
                alt={displayTitle}
                loading="lazy"
                decoding="async"
                onError={() => setCoverFailed(true)}
                className="absolute inset-0 w-full h-full object-cover"
              />
            ) : (
              <div className="absolute inset-0 bg-gradient-to-br from-[#FFD54F] via-[#FF9800] to-[#F06292] flex items-center justify-center">
                <div className="absolute inset-0 opacity-20" style={{ backgroundImage: 'repeating-linear-gradient(45deg, transparent, transparent 20px, rgba(255,255,255,0.1) 20px, rgba(255,255,255,0.1) 40px)' }} />
                <span className="text-4xl sm:text-5xl drop-shadow-lg">📖</span>
              </div>
            )}

            {/* Action icons — only for ready books */}
            {book.status === 'ready' && (
              <div className="absolute top-2 left-2 flex flex-col gap-1.5 opacity-0 group-hover:opacity-100 transition-opacity duration-200 z-20">
                <button
                  onClick={handleSummaryClick}
                  title={t('bookCard.summary.title')}
                  className="p-1.5 bg-white/80 dark:bg-slate-900/80 backdrop-blur-sm rounded-full text-[#0369a1] dark:text-[#38bdf8] hover:bg-white dark:hover:bg-slate-800 shadow-sm"
                >
                  <Wand2 size={14} strokeWidth={2.5} />
                </button>
                <button
                  onClick={e => { e.stopPropagation(); setShowShare(true); }}
                  title={t('share.shareBook')}
                  className="p-1.5 bg-white/80 dark:bg-slate-900/80 backdrop-blur-sm rounded-full text-[#1877F2] dark:text-[#38bdf8] hover:bg-white dark:hover:bg-slate-800 shadow-sm"
                >
                  <Share2 size={14} strokeWidth={2.5} />
                </button>
              </div>
            )}
          </div>

          {/* Book Title */}
          <h3
            dir={isUly || (language === 'en' && book.titleEn) ? 'ltr' : 'rtl'}
            className={`${isUly || (language === 'en' && book.titleEn) ? 'text-left' : 'text-start uyghur-text'} font-bold text-[#1a1a1a] dark:text-slate-100 text-xs sm:text-base leading-snug line-clamp-2 min-h-[2.25rem] sm:min-h-[2.85rem]`}
            title={titleWithVolume}
          >
            {titleWithVolume}
          </h3>
        </div>

        {/* Book Footer Metadata */}
        <div className="flex items-center justify-between text-[10px] sm:text-xs pt-2 mt-2 border-t border-[#0369a1]/5 dark:border-[#38bdf8]/10" dir={effectiveDir}>
          {/* Author */}
          <div className={`text-[#0369a1] dark:text-[#38bdf8] font-medium truncate max-w-[58%] ${isUly || (language === 'en' && book.authorEn) ? '' : 'uyghur-text'}`}>
            {displayAuthor && displayAuthor !== 'Unknown Author' ? displayAuthor : ''}
          </div>

          {/* Stats & Status */}
          <div className="flex items-center gap-2 text-[#64748b] dark:text-slate-400 shrink-0 font-medium" dir={effectiveDir}>
            {book.status === 'ready' && (book.readCount ?? 0) > 0 && (
              <span className="flex items-center gap-1 text-[10px] sm:text-xs">
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                  <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
                  <circle cx="12" cy="12" r="3" />
                </svg>
                {book.readCount}
              </span>
            )}

            <span className={`text-[10px] sm:text-xs ${language === 'en' ? '' : 'uyghur-text'}`}>
              {t('book.pagesCount', { count: book.totalPages || (book as any).total_pages || 0 })}
            </span>
          </div>
        </div>
      </div>

      {showShare && <ShareModal book={book} onClose={() => setShowShare(false)} />}

      {/* Summary modal */}
      {showSummary && createPortal(
        <div className="fixed inset-0 z-[9999] flex items-center justify-center p-2 sm:p-4 md:p-6 pt-[max(0.5rem,env(safe-area-inset-top))] pb-[max(0.5rem,env(safe-area-inset-bottom))]" dir={effectiveDir} lang={language}>
          <div
            className="absolute inset-0 bg-slate-900/60 backdrop-blur-xl animate-fade-in transition-all duration-500"
            onClick={() => setShowSummary(false)}
          />
          <div
            className="bg-white/95 dark:bg-slate-900/95 backdrop-blur-2xl rounded-[24px] sm:rounded-[32px] shadow-2xl w-full max-w-4xl max-h-[calc(100dvh-2rem)] sm:max-h-[85vh] relative z-10 overflow-hidden animate-scale-up border border-[#0369a1]/10 dark:border-[#38bdf8]/10 flex flex-col"
            onClick={e => e.stopPropagation()}
          >
            {/* Header Ribbon */}
            <div className="px-3 sm:px-6 py-2 sm:py-4 border-b border-[#0369a1]/10 dark:border-[#38bdf8]/10 flex items-center justify-between gap-2 sm:gap-4 bg-white/80 dark:bg-slate-900/80 backdrop-blur-sm shrink-0">
              <div className="flex items-center gap-2 sm:gap-4 min-w-0 flex-shrink">
                <div className="flex items-center justify-center min-w-[40px] min-h-[40px] w-10 h-10 bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950 rounded-xl shadow-lg shrink-0">
                  <BookOpen size={20} />
                </div>
                <div className="min-w-0 flex flex-col justify-center">
                  <h2 className="font-bold text-[#1a1a1a] dark:text-slate-100 truncate text-base sm:text-lg leading-tight flex items-center flex-wrap gap-2 text-start">
                    <span className="truncate">{titleWithVolume}</span>
                    {displayAuthor && (
                      <span className="text-xs sm:text-sm text-[#64748b] dark:text-slate-400 font-normal">
                        ({displayAuthor})
                      </span>
                    )}
                  </h2>
                  <div className="flex items-center gap-2 text-[#94a3b8] text-xs mt-0.5">
                    <span className="flex items-center gap-1.5 px-2.5 py-0.5 bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8] rounded-full text-[11px] font-medium">
                      {t('bookCard.summary.title')}
                    </span>
                    <span className="flex items-center gap-1 px-2 py-0.5 bg-amber-500/10 text-amber-600 dark:text-amber-400 rounded-full text-[10px] font-bold">
                      <Sparkles size={11} strokeWidth={2.5} />
                      {t('bookCard.summary.aiBadge')}
                    </span>
                  </div>
                </div>
              </div>
              <button
                onClick={() => setShowSummary(false)}
                className="p-1.5 sm:p-2 min-w-[32px] sm:min-w-[40px] min-h-[32px] sm:min-h-[40px] rounded-xl transition-all bg-white/60 dark:bg-slate-800/80 border border-red-200 dark:border-red-900/30 text-red-400 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-950/20 hover:text-red-500 dark:hover:text-red-400 flex items-center justify-center shrink-0"
                title={t('common.close')}
              >
                <X size={18} className="sm:w-5 sm:h-5" />
              </button>
            </div>

            {/* Reading Canvas */}
            <div className="flex-1 min-h-0 overflow-y-auto p-4 sm:p-6 custom-scrollbar paper-background">
              {isLoadingSummary ? (
                <div className="h-64 flex flex-col items-center justify-center gap-6 opacity-40">
                  <Loader2 size={48} className="animate-spin text-[#0369a1] dark:text-[#38bdf8]" />
                  <p className="text-sm text-slate-400 dark:text-slate-500 font-normal uppercase tracking-widest">{t('bookCard.summary.loading')}</p>
                </div>
              ) : displayedSummary ? (
                <div className="w-full max-w-4xl mx-auto">
                  <div className="bg-white dark:bg-slate-900/60 p-6 rounded-[24px] shadow-xl border border-[#0369a1]/10 dark:border-[#38bdf8]/10 relative">
                    <div
                      className={`text-[#1e293b] dark:text-slate-200 ${showingEnglishSummary || isUly ? 'leading-[1.75] text-left' : 'leading-[2] uyghur-text'} text-base sm:text-lg relative z-10`}
                      dir={showingEnglishSummary || isUly ? 'ltr' : 'rtl'}
                      lang={showingEnglishSummary ? 'en' : toHtmlLang(language)}
                    >
                      {renderSummary(displayedSummary)}
                    </div>
                  </div>
                </div>
              ) : (
                <div className="h-64 flex flex-col items-center justify-center text-center gap-4 opacity-40">
                  <HardDrive size={48} className="text-slate-300 dark:text-slate-600" />
                  <p className="text-sm sm:text-base text-slate-400 dark:text-slate-500 font-normal">{t('bookCard.summary.noSummary')}</p>
                </div>
              )}
            </div>

            {/* Footer */}
            <div className="px-3 sm:px-6 py-2 sm:py-4 bg-white/80 dark:bg-slate-900/80 backdrop-blur-sm border-t border-[#0369a1]/10 dark:border-[#38bdf8]/10 flex items-center justify-between shrink-0">
              <div className="flex items-center gap-3 sm:gap-6 text-xs text-slate-400 dark:text-slate-500 font-normal">
                {summaryGeneratedAt && (
                  <div className="flex items-center gap-2">
                    <Clock size={14} />
                    <span>{t('common.lastUpdated')}: {new Date(summaryGeneratedAt).toLocaleDateString()}</span>
                  </div>
                )}
              </div>
              <div className="flex items-center gap-2 sm:gap-3">
                <button
                  onClick={() => setShowSummary(false)}
                  className="px-4 py-2 sm:px-6 sm:py-2.5 bg-slate-900 dark:bg-slate-800 hover:bg-slate-800 dark:hover:bg-slate-700 text-white dark:text-slate-100 rounded-xl text-xs sm:text-sm font-normal transition-all active:scale-95 shadow-md"
                >
                  {t('common.close')}
                </button>
              </div>
            </div>
          </div>
        </div>
      , document.body)}
    </>
  );
};
