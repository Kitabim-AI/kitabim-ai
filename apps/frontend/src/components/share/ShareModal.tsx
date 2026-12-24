import { Book } from '@shared/types';
import { Check, ClipboardPaste, Copy, X } from 'lucide-react';
import React, { useEffect, useId, useRef, useState } from 'react';
import { useI18n } from '../../i18n/I18nContext';
import { isLtrLanguage } from '../../i18n/i18n';
import { withLocalePrefix } from '../../i18n/localePath';
import { getBookDisplayAuthor, getBookDisplayTitle } from '../../utils/bookLocalization';
import { buildSafeTweetText, DEFAULT_SHARE_HASHTAGS } from '../../utils/shareText';
import { FacebookIcon, XIcon } from './ShareIcons';

interface ShareModalProps {
  book: Book;
  onClose: () => void;
}

export const ShareModal: React.FC<ShareModalProps> = ({ book, onClose }) => {
  const { t, language, dir } = useI18n();
  const effectiveDir = dir ?? (isLtrLanguage(language) ? 'ltr' : 'rtl');
  const [copied, setCopied] = useState(false);
  const [fbClicked, setFbClicked] = useState(false);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const onCloseRef = useRef(onClose);
  const titleId = useId();

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  // Open as a native modal dialog so it promotes into the top layer above parent <dialog>s (e.g. BookPreviewModal)
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (!dialog.open) {
      if (typeof dialog.showModal === 'function') {
        dialog.showModal();
      } else {
        dialog.setAttribute('open', '');
      }
    }

    const handleClose = () => {
      dialog.returnValue = '';
      onCloseRef.current();
    };
    dialog.addEventListener('close', handleClose);

    // Fallback light-dismiss for browsers without HTMLDialogElement.prototype.closedBy
    let cleanupFallback: (() => void) | undefined;
    if (typeof HTMLDialogElement !== 'undefined' && !('closedBy' in HTMLDialogElement.prototype)) {
      const handleBackdropClick = (event: MouseEvent) => {
        if (event.target !== dialog) return;
        const rect = dialog.getBoundingClientRect();
        const isInside =
          rect.top <= event.clientY &&
          event.clientY <= rect.top + rect.height &&
          rect.left <= event.clientX &&
          event.clientX <= rect.left + rect.width;
        if (!isInside) {
          if (typeof dialog.close === 'function') dialog.close();
          else onCloseRef.current();
        }
      };
      dialog.addEventListener('click', handleBackdropClick);
      cleanupFallback = () => dialog.removeEventListener('click', handleBackdropClick);
    }

    return () => {
      dialog.removeEventListener('close', handleClose);
      cleanupFallback?.();
    };
  }, []);

  const closeDialog = () => {
    const el = dialogRef.current;
    if (el && typeof el.close === 'function' && el.open) {
      el.close();
    } else {
      onCloseRef.current();
    }
  };

  const isEnglish = language === 'en';
  const isUly = language === 'uly' || language === 'cyr';
  const isLtr = isEnglish || isUly;
  const uiTextClass = isLtr ? '' : 'uyghur-text';
  const langQuery = isEnglish ? '?lang=en' : language === 'uly' ? '?lang=uly' : language === 'cyr' ? '?lang=cyr' : '';
  const shareUrl = `${window.location.origin}/api/share/book/${book.id}${langQuery}`;
  const deepLink = `${window.location.origin}${withLocalePrefix(`/books/${book.id}`, language)}`;

  const displayTitle = getBookDisplayTitle(book, language);
  const hasEnglishTitle =
    isUly || (isEnglish && Boolean((book.titleEn ?? (book as any).title_en ?? '').trim()));
  const rawDisplayAuthor = getBookDisplayAuthor(book, language).trim();
  const displayAuthor =
    rawDisplayAuthor && rawDisplayAuthor !== 'Unknown Author' ? rawDisplayAuthor : '';
  const hasEnglishAuthor =
    (isUly && Boolean(displayAuthor)) ||
    (isEnglish &&
      Boolean(displayAuthor) &&
      Boolean((book.authorEn ?? (book as any).author_en ?? '').trim()));
  const titleWithVolume =
    book.volume != null
      ? `${displayTitle} (${t('book.volume', { volume: book.volume })})`
      : displayTitle;

  const fullTextToShare = [
    `📖 ${titleWithVolume}${displayAuthor ? ` - ${displayAuthor}` : ''}`,
    deepLink,
  ].join('\n\n');

  const handleCopy = async () => {
    await navigator.clipboard.writeText(deepLink);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const handleFacebook = async () => {
    await navigator.clipboard.writeText(fullTextToShare).catch(() => {});
    const fbUrl = `https://www.facebook.com/sharer/sharer.php?u=${encodeURIComponent(shareUrl)}`;
    window.open(fbUrl, '_blank', 'noopener,noreferrer,width=600,height=500');
    setFbClicked(true);
  };

  const handleTwitter = () => {
    const tweetText = buildSafeTweetText({
      headLines: [],
      contentPrefix: '📖 ',
      contentText: `${titleWithVolume}${displayAuthor ? ` - ${displayAuthor}` : ''}`,
      tailLines: [deepLink, DEFAULT_SHARE_HASHTAGS],
    });
    const twitterUrl = `https://x.com/intent/tweet?text=${encodeURIComponent(tweetText)}`;
    window.open(twitterUrl, '_blank', 'noopener,noreferrer,width=550,height=420');
  };

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      dir={effectiveDir}
      {...({ closedby: 'any' } as any)}
      className="p-0 m-auto border-0 bg-transparent overflow-visible w-[min(28rem,calc(100vw-2rem))] max-w-none"
    >
      <div
        className="relative w-full bg-white/95 dark:bg-slate-900/95 backdrop-blur-2xl rounded-[32px] shadow-[0_32px_128px_rgba(0,0,0,0.25)] dark:shadow-black/35 overflow-hidden border border-white/40 dark:border-slate-800 animate-scale-up"
        onClick={e => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between p-5 pb-4 border-b border-slate-100 dark:border-slate-800">
          <div className="flex items-center gap-3">
            <div className="p-2 bg-slate-100 dark:bg-slate-800 text-slate-800 dark:text-slate-100 rounded-xl">
              <XIcon />
            </div>
            <span id={titleId} className={`font-normal text-[#1a1a1a] dark:text-slate-100 ${uiTextClass}`}>{t('share.shareBook')}</span>
          </div>
          <button
            type="button"
            onClick={closeDialog}
            aria-label={t('common.close')}
            className="p-2 hover:bg-red-50 dark:hover:bg-red-950/20 text-slate-300 dark:text-slate-500 hover:text-red-400 dark:hover:text-red-400 rounded-xl transition-all"
          >
            <X size={20} strokeWidth={2.5} />
          </button>
        </div>

        {/* Facebook preview card */}
        <div className="p-5 pb-4">
          <p className="text-xs text-slate-400 dark:text-slate-500 uppercase tracking-wider mb-3 font-normal text-start">
            {t('share.previewLabel')}
          </p>
          <div className="rounded-2xl overflow-hidden border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-950 shadow-sm">
            {/* Cover image */}
            <div className="w-full aspect-[1.91/1] bg-gradient-to-br from-[#FFD54F] via-[#FF9800] to-[#F06292] overflow-hidden">
              {book.coverUrl ? (
                <img
                  src={book.coverUrl}
                  alt={displayTitle}
                  className="w-full h-full object-cover"
                />
              ) : (
                <div className="w-full h-full flex items-center justify-center text-4xl">📖</div>
              )}
            </div>
            {/* OG text preview */}
            <div className="p-3 text-start bg-[#f0f2f5] dark:bg-slate-900/50">
              <p dir="ltr" className="text-[10px] text-slate-400 dark:text-slate-500 uppercase tracking-wide text-left">kitabim.ai</p>
              <p
                dir={hasEnglishTitle ? 'ltr' : 'rtl'}
                lang={hasEnglishTitle ? 'en' : 'ug'}
                className={`text-sm font-semibold text-[#1c1e21] dark:text-slate-200 leading-snug mt-0.5 line-clamp-1 ${hasEnglishTitle ? 'text-left' : 'text-right uyghur-text'}`}
              >
                <bdi dir={hasEnglishTitle ? 'ltr' : 'rtl'}>{displayTitle}</bdi>
                {book.volume != null && (
                  <>
                    {' '}
                    <bdi dir={isLtr ? 'ltr' : 'rtl'}>({t('book.volume', { volume: book.volume })})</bdi>
                  </>
                )}
              </p>
              {displayAuthor && (
                <p
                  dir={hasEnglishAuthor ? 'ltr' : 'rtl'}
                  lang={hasEnglishAuthor ? 'en' : 'ug'}
                  className={`text-xs text-slate-500 dark:text-slate-400 mt-0.5 line-clamp-1 ${hasEnglishAuthor ? 'text-left' : 'text-right uyghur-text'}`}
                >
                  {displayAuthor}
                </p>
              )}
            </div>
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
            type="button"
            onClick={handleCopy}
            className="flex-auto flex items-center justify-center gap-1.5 px-3 py-2.5 bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-[#1a1a1a] dark:text-slate-200 rounded-2xl text-xs font-normal whitespace-nowrap transition-all active:scale-95"
          >
            {copied ? <Check size={15} className="text-emerald-500 shrink-0" strokeWidth={2.5} /> : <Copy size={15} className="shrink-0" strokeWidth={2.5} />}
            <span className={uiTextClass}>
              {copied ? t('share.linkCopied') : t('share.copyLink')}
            </span>
          </button>

          <button
            type="button"
            onClick={handleTwitter}
            className="flex-auto flex items-center justify-center gap-1.5 px-3 py-2.5 bg-black hover:bg-slate-900 dark:bg-slate-800 dark:hover:bg-slate-700 text-white rounded-2xl text-xs font-normal whitespace-nowrap transition-all active:scale-95 shadow-md"
          >
            <XIcon />
            <span className={uiTextClass}>{t('share.postToX')}</span>
          </button>

          <button
            type="button"
            onClick={handleFacebook}
            className="flex-auto flex items-center justify-center gap-1.5 px-3 py-2.5 bg-[#1877F2] hover:bg-[#166fe5] text-white rounded-2xl text-xs font-normal whitespace-nowrap transition-all active:scale-95 shadow-md shadow-[#1877F2]/30 dark:shadow-[#1877F2]/10"
          >
            {fbClicked
              ? <><Check size={15} className="shrink-0" strokeWidth={2.5} /><span className={uiTextClass}>{t('share.textCopied')}</span></>
              : <><FacebookIcon /><span className={uiTextClass}>{t('share.postToFacebook')}</span></>
            }
          </button>
        </div>
      </div>
    </dialog>
  );
};
