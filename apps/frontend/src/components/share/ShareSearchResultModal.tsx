import { Check, ClipboardPaste, Copy, X } from 'lucide-react';
import React, { useState } from 'react';
import { createPortal } from 'react-dom';
import { useI18n } from '../../i18n/I18nContext';
import { withLocalePrefix } from '../../i18n/localePath';
import { buildSafeTweetText, formatShareSource, DEFAULT_SHARE_HASHTAGS } from '../../utils/shareText';
import { FacebookIcon, XIcon } from './ShareIcons';

interface ShareSearchResultModalProps {
  title: string;
  subtitle?: string;
  content: string;
  sourceLabel?: string;
  url?: string;
  bookId?: string;
  bookTitle?: string;
  bookAuthor?: string;
  pageNumber?: number | string;
  quote?: string;
  variant?: 'searchResult' | 'page' | 'quote';
  onClose: () => void;
}

export const ShareSearchResultModal: React.FC<ShareSearchResultModalProps> = ({
  title,
  subtitle,
  content,
  sourceLabel,
  url,
  bookId,
  bookTitle,
  bookAuthor,
  pageNumber,
  quote,
  variant = 'searchResult',
  onClose,
}) => {
  const { t, language, dir } = useI18n();
  const isEnglish = language === 'en';
  const isUly = language === 'uly' || language === 'cyr';
  const isLtr = isEnglish || isUly;
  const uiTextClass = isLtr ? '' : 'uyghur-text';
  const effectiveDir = dir ?? (isLtr ? 'ltr' : 'rtl');
  const [copied, setCopied] = useState(false);
  const [fbClicked, setFbClicked] = useState(false);

  const isPageShare = bookId !== undefined && pageNumber !== undefined;
  const pagePath = isPageShare ? withLocalePrefix(`/books/${bookId}/${pageNumber}`, language) : undefined;
  const ogParams = new URLSearchParams();
  if (quote) ogParams.set('quote', quote);
  if (isEnglish) ogParams.set('lang', 'en');
  if (language === 'uly') ogParams.set('lang', 'uly');
  if (language === 'cyr') ogParams.set('lang', 'cyr');
  const ogQueryString = ogParams.toString() ? `?${ogParams.toString()}` : '';
  const quoteQueryParam = quote ? `?quote=${encodeURIComponent(quote)}` : '';
  const deepLink = pagePath
    ? `${window.location.origin}${pagePath}${quoteQueryParam}`
    : undefined;
  const ogPreviewLink = isPageShare
    ? `${window.location.origin}/api/share/page/${bookId}/${pageNumber}${ogQueryString}`
    : undefined;

  const shareTargetUrl = deepLink || url || `${window.location.origin}${withLocalePrefix('/', language)}`;
  const facebookTargetUrl = ogPreviewLink || shareTargetUrl;
  const plainPageUrl = pagePath
    ? `${window.location.origin}${pagePath}`
    : (url || `${window.location.origin}${withLocalePrefix('/', language)}`);

  const effectiveBookTitle = bookTitle || (isPageShare || variant === 'page' || variant === 'quote' ? title : undefined);
  const rawAuthor = bookAuthor || subtitle;
  const effectiveBookAuthor = rawAuthor ? rawAuthor.replace(/^Author:\s*/i, '') : undefined;

  const formattedSource = formatShareSource({
    bookTitle: effectiveBookTitle,
    bookAuthor: effectiveBookAuthor,
    pageNumber: pageNumber ?? sourceLabel,
    language,
  });

  const finalSourceLabel = formattedSource || (sourceLabel ? `— ${sourceLabel}` : '');

  const fullTextToShare = [
    title ? `📌 ${title}` : '',
    subtitle ? `(${subtitle})` : '',
    content || '',
    finalSourceLabel,
    `Kitabim AI: ${shareTargetUrl}`,
  ]
    .filter(Boolean)
    .join('\n\n');

  const handleCopy = async () => {
    await navigator.clipboard.writeText(fullTextToShare);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const handleTwitter = () => {
    const tweetText = buildSafeTweetText({
      headLines: [title ? `📌 ${title}` : ''],
      contentPrefix: '',
      contentText: content,
      tailLines: [
        finalSourceLabel,
        plainPageUrl,
        DEFAULT_SHARE_HASHTAGS,
      ],
    });

    const twitterUrl = `https://x.com/intent/tweet?text=${encodeURIComponent(tweetText)}`;
    window.open(twitterUrl, '_blank', 'noopener,noreferrer,width=550,height=420');
  };

  const handleFacebook = async () => {
    await navigator.clipboard.writeText(fullTextToShare).catch(() => {});
    const fbUrl = `https://www.facebook.com/sharer/sharer.php?u=${encodeURIComponent(facebookTargetUrl)}`;
    window.open(fbUrl, '_blank', 'noopener,noreferrer,width=620,height=560');
    setFbClicked(true);
  };

  const previewContent = content.length > 200 ? content.slice(0, 200) + '…' : content;

  const headerLabel =
    variant === 'page' ? t('share.sharePage') :
    variant === 'quote' ? t('share.shareQuote') :
    t('share.shareSearchResult');

  return createPortal(
    <div className="fixed inset-0 z-[300] flex items-center justify-center p-4" dir={effectiveDir}>
      <div className="absolute inset-0 bg-slate-900/60 backdrop-blur-xl" onClick={onClose} />

      <div
        className="relative z-10 w-full max-w-md bg-white/95 dark:bg-slate-900/95 backdrop-blur-2xl rounded-[32px] shadow-[0_32px_128px_rgba(0,0,0,0.25)] dark:shadow-black/35 overflow-hidden border border-white/40 dark:border-slate-800 animate-scale-up"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between p-5 pb-4 border-b border-slate-100 dark:border-slate-800">
          <div className="flex items-center gap-3">
            <div className="p-2 bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8] rounded-xl">
              <XIcon />
            </div>
            <span className={`font-normal text-[#1a1a1a] dark:text-slate-100 ${uiTextClass}`}>
              {headerLabel}
            </span>
          </div>
          <button
            onClick={onClose}
            className="p-2 hover:bg-red-50 dark:hover:bg-red-950/20 text-slate-300 dark:text-slate-500 hover:text-red-400 dark:hover:text-red-400 rounded-xl transition-all"
          >
            <X size={20} strokeWidth={2.5} />
          </button>
        </div>

        {/* Search Result Card Preview */}
        <div className="p-5 pb-4 flex flex-col gap-3">
          <p className="text-xs text-slate-400 dark:text-slate-500 uppercase tracking-wider font-normal text-start">
            {t('share.previewLabel')}
          </p>

          <div className="rounded-2xl overflow-hidden border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-950 p-4 shadow-sm flex flex-col gap-2">
            <div className="flex items-center justify-between gap-2">
              <h4 className={`font-bold text-sm text-[#1a1a1a] dark:text-slate-100 ${uiTextClass}`}>
                <bdi dir="auto">{title}</bdi>
              </h4>
              {sourceLabel && (
                <span className="px-2.5 py-0.5 bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8] font-medium text-xs rounded-full shrink-0">
                  {sourceLabel}
                </span>
              )}
            </div>

            {subtitle && (
              <p className={`text-xs text-slate-500 dark:text-slate-400 font-medium ${uiTextClass}`}>
                <bdi dir="auto">{subtitle}</bdi>
              </p>
            )}

            {previewContent && (
              <p className="text-sm text-slate-700 dark:text-slate-300 uyghur-text leading-relaxed bg-slate-50 dark:bg-slate-900 p-3 rounded-xl border border-slate-100 dark:border-slate-800" dir="auto">
                {previewContent}
              </p>
            )}
          </div>
        </div>

        {/* Paste hint — shown after FB button is clicked */}
        {fbClicked && (
          <div className="mx-5 mb-3 flex items-center gap-2 px-4 py-2.5 bg-[#1877F2]/8 dark:bg-[#1877F2]/10 border border-[#1877F2]/20 rounded-2xl">
            <ClipboardPaste size={15} className="text-[#1877F2] shrink-0" strokeWidth={2} />
            <p className={`text-xs text-[#1877F2] font-normal leading-relaxed text-start ${uiTextClass}`}>
              {t('share.pasteHint')}
            </p>
          </div>
        )}

        {/* Actions */}
        <div className="flex flex-wrap sm:flex-nowrap items-stretch gap-2 p-5 pt-0">
          <button
            onClick={handleCopy}
            className="flex-auto flex items-center justify-center gap-1.5 px-3 py-2.5 bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-[#1a1a1a] dark:text-slate-200 rounded-2xl text-xs font-normal whitespace-nowrap transition-all active:scale-95"
          >
            {copied ? (
              <Check size={15} className="text-emerald-500 shrink-0" strokeWidth={2.5} />
            ) : (
              <Copy size={15} className="shrink-0" strokeWidth={2.5} />
            )}
            <span className={uiTextClass}>{copied ? t('share.linkCopied') : t('share.copyLink')}</span>
          </button>

          <button
            onClick={handleTwitter}
            className="flex-auto flex items-center justify-center gap-1.5 px-3 py-2.5 bg-black hover:bg-slate-900 dark:bg-slate-800 dark:hover:bg-slate-700 text-white rounded-2xl text-xs font-normal whitespace-nowrap transition-all active:scale-95 shadow-md"
          >
            <XIcon />
            <span className={uiTextClass}>{t('share.postToX')}</span>
          </button>

          <button
            onClick={handleFacebook}
            className="flex-auto flex items-center justify-center gap-1.5 px-3 py-2.5 bg-[#1877F2] hover:bg-[#166fe5] text-white rounded-2xl text-xs font-normal whitespace-nowrap transition-all active:scale-95 shadow-md shadow-[#1877F2]/30"
          >
            {fbClicked
              ? <><Check size={15} className="shrink-0" strokeWidth={2.5} /><span className={uiTextClass}>{t('share.textCopied')}</span></>
              : <><FacebookIcon /><span className={uiTextClass}>{t('share.postToFacebook')}</span></>
            }
          </button>
        </div>
      </div>
    </div>,
    document.body
  );
};
