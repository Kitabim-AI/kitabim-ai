import {
  ALargeSmall,
  Bookmark as BookmarkIcon,
  BookOpen,
  Bot,
  Download,
  Edit3,
  FileText,
  Layers,
  Loader2,
  Maximize2, Minimize2,
  PanelLeftOpen,
  Save,
  Share2,
  X
} from 'lucide-react';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useNotification } from '../../context/NotificationContext';
import { useAppContext } from '../../context/AppContext';
import { useAuth, useIsEditor } from '../../hooks/useAuth';
import { useBookmarks } from '../../hooks/useBookmarks';
import { useI18n } from '../../i18n/I18nContext';
import { toHtmlLang } from '../../i18n/i18n';
import { isConvertedUyghurScript } from '../../utils/uyghurScript';
import { PersistenceService } from '../../services/persistenceService';
import { BookmarksDrawer } from './BookmarksDrawer';
import { ChatInterface } from '../chat/ChatInterface';
import { getBookDisplayAuthor, getBookDisplayTitle } from '../../utils/bookLocalization';
import { ShareModal } from '../share/ShareModal';
import { GlassPanel } from '../ui/GlassPanel';
import { BookCoverPage } from './BookCoverPage';
import { PageItem } from './PageItem';
import VirtualScrollReader from './VirtualScrollReader';

const normalizeReaderCategory = (category: string) =>
  category
    .normalize('NFKC')
    .replace(/[\u200B-\u200D\uFEFF]/g, '')
    .replace(/^['"\s]+|['"\s]+$/g, '');

const FULL_DOC_PAGE_BATCH_SIZE = 200;

export const ReaderView: React.FC = () => {
  const { addNotification } = useNotification();
  const {
    selectedBook,
    view,
    setView,
    previousView,
    currentPage,
    setCurrentPage,
    pendingQuoteHighlight,
    setPendingQuoteHighlight,
    chat,
    bookActions,
    setModal,
    setIsReaderFullscreen,
    readerInitialMobileTab = 'reader',
    setReaderInitialMobileTab,
    fontSize,
    setFontSize,
    openChunkInspector,
  } = useAppContext();

  if (!selectedBook) return null;

  const { t, language } = useI18n();
  const displayBookTitle = getBookDisplayTitle(selectedBook, language);
  const rawDisplayBookAuthor = getBookDisplayAuthor(selectedBook, language).trim();
  const displayBookAuthor =
    rawDisplayBookAuthor && rawDisplayBookAuthor !== 'Unknown Author'
      ? rawDisplayBookAuthor
      : '';
  const hasEnglishBookTitle =
    isConvertedUyghurScript(language) ||
    (language === 'en' &&
      Boolean((selectedBook.titleEn ?? (selectedBook as any).title_en ?? '').trim()));
  const hasEnglishBookAuthor =
    (isConvertedUyghurScript(language) && Boolean(displayBookAuthor)) ||
    (language === 'en' &&
      Boolean(displayBookAuthor) &&
      Boolean((selectedBook.authorEn ?? (selectedBook as any).author_en ?? '').trim()));
  const isEditor = useIsEditor();
  const { isAuthenticated, user } = useAuth();
  const { bookmarks, create: createBookmark, rename: renameBookmark, remove: removeBookmark } = useBookmarks(selectedBook.id);
  const isGuest = !isAuthenticated;
  const isGuestOrReader = !isAuthenticated || (user?.role === 'reader');
  const usesArabicReaderFont = (selectedBook.categories || []).some((category) => {
    const normalized = normalizeReaderCategory(category);
    return normalized === 'قۇرئان ۋە تەپسىر' || normalized === 'ئەرەبچە';
  });
  const readerContentFontFamily = usesArabicReaderFont ? '"Adobe Arabic", serif' : undefined;
  const readerContentFontClassName = usesArabicReaderFont ? 'reader-font-adobe' : undefined;

  // Reader-specific state
  const [showShare, setShowShare] = useState(false);
  const [isEditing, setIsEditing] = useState(false);
  const [editContent, setEditContent] = useState('');
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [isFullDocumentMode, setIsFullDocumentMode] = useState(false);
  const isVirtualScroll = !isFullDocumentMode;

  // Sync local fullscreen state → context (so Shell can hide the navbar)
  useEffect(() => {
    setIsReaderFullscreen(isFullscreen);
    return () => setIsReaderFullscreen(false);
  }, [isFullscreen]);

  // Exit fullscreen automatically when screen grows to lg (1024px+)
  useEffect(() => {
    const onResize = () => { if (window.innerWidth >= 1024) setIsFullscreen(false); };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);
  const [editingPageNum, setEditingPageNum] = useState<number | null>(null);
  const [tempPageText, setTempPageText] = useState('');
  const [pageInput, setPageInput] = useState((currentPage || 1).toString());
  const [loadedPages, setLoadedPages] = useState<any[]>(selectedBook.pages || []);
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [hasMorePages, setHasMorePages] = useState(true);
  const [isFetchingContent, setIsFetchingContent] = useState(false);
  const [mobileTab, setMobileTab] = useState<'reader' | 'chat'>(readerInitialMobileTab);
  const [showBookmarksDrawer, setShowBookmarksDrawer] = useState(false);
  const [isSidebarCollapsed, setIsSidebarCollapsed] = useState(false);
  const [fullDocCoverFailed, setFullDocCoverFailed] = useState(false);
  const [showFontSlider, setShowFontSlider] = useState(false);
  const [sliderPos, setSliderPos] = useState({ top: 0, left: 0 });
  const fontButtonRef = useRef<HTMLButtonElement>(null);
  const fontSliderRef = useRef<HTMLDivElement>(null);

  const globalTextAreaRef = useRef<HTMLTextAreaElement>(null);
  const observerTarget = useRef<HTMLDivElement>(null);
  const pageRefs = useRef<Map<number, HTMLDivElement>>(new Map());
  const mainScrollRef = useRef<HTMLDivElement>(null);
  const lastEditedPageRef = useRef<number | null>(null);

  useEffect(() => {
    if (!showFontSlider) return;
    const close = (e: MouseEvent | TouchEvent) => {
      if (
        fontSliderRef.current && !fontSliderRef.current.contains(e.target as Node) &&
        fontButtonRef.current && !fontButtonRef.current.contains(e.target as Node)
      ) {
        setShowFontSlider(false);
      }
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('touchstart', close);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('touchstart', close);
    };
  }, [showFontSlider]);

  const onClose = () => setView(previousView);

  // Prevent body-level scrollbar and pause background animation while reader is open
  useEffect(() => {
    document.body.style.overflowY = 'hidden';
    document.body.classList.add('reader-active');
    return () => {
      document.body.style.overflowY = '';
      document.body.classList.remove('reader-active');
    };
  }, []);

  useEffect(() => {
    setFontSize(usesArabicReaderFont ? 24 : 18);
  }, [selectedBook.id, usesArabicReaderFont, setFontSize]);

  useEffect(() => {
    setMobileTab(readerInitialMobileTab);
    if (readerInitialMobileTab === 'chat') {
      setIsSidebarCollapsed(false);
      setReaderInitialMobileTab?.('reader');
    }
    document.querySelector('main')?.scrollTo({ top: 0, behavior: 'instant' });
  }, [selectedBook.id]);

  useEffect(() => {
    document.querySelector('main')?.scrollTo({ top: 0, behavior: 'instant' });
  }, [mobileTab]);

  useEffect(() => {
    if (!isFullDocumentMode) {
      setLoadedPages([]);
      setHasMorePages(true);
    } else {
      const initialPages = selectedBook.pages || [];
      setLoadedPages(initialPages);
      setHasMorePages(
        initialPages.length === 0 || initialPages.length >= FULL_DOC_PAGE_BATCH_SIZE
      );
    }
  }, [selectedBook.id, isFullDocumentMode]);

  useEffect(() => {
    if (isFullDocumentMode && loadedPages.length === 0 && hasMorePages) {
      const fetchFullDocPages = async () => {
        setIsLoadingMore(true);
        try {
          const pages = await PersistenceService.getBookPages(
            selectedBook.id,
            0,
            FULL_DOC_PAGE_BATCH_SIZE
          );
          setLoadedPages(pages);
          if (pages.length < FULL_DOC_PAGE_BATCH_SIZE) {
            setHasMorePages(false);
          }
        } catch (err) {
          console.error("Failed to fetch full document pages", err);
        } finally {
          setIsLoadingMore(false);
        }
      };
      fetchFullDocPages();
    }
  }, [selectedBook.id, isFullDocumentMode, loadedPages.length, hasMorePages]);

  useEffect(() => {
    if (currentPage !== null) {
      if (isGuest && currentPage > 20) {
        setCurrentPage(20);
        setPageInput('20');
      } else {
        setPageInput(currentPage.toString());
      }
    }
  }, [currentPage, isGuest, setCurrentPage]);

  // When editing ends, scroll back to the page that was being edited.
  useEffect(() => {
    if (editingPageNum !== null) {
      lastEditedPageRef.current = editingPageNum;
    } else if (lastEditedPageRef.current !== null) {
      const target = lastEditedPageRef.current;
      lastEditedPageRef.current = null;
      setTimeout(() => {
        // Enforce root scroll lock first (iOS Safari / Chromium textarea focus push prevention)
        window.scrollTo(0, 0);
        document.body.scrollTop = 0;
        document.documentElement.scrollTop = 0;

        const el = pageRefs.current.get(target);
        const container = mainScrollRef.current;
        if (el && container) {
          const containerTop = container.getBoundingClientRect().top;
          const elTop = el.getBoundingClientRect().top;

          container.scrollTo({
            top: container.scrollTop + (elTop - containerTop) - 24,
            behavior: 'instant'
          });
        }
      }, 50);
    }
  }, [editingPageNum]);

  // Track current page from scrolling (full document mode)
  useEffect(() => {
    if (!isFullDocumentMode || !mainScrollRef.current) return;

    const observer = new IntersectionObserver((entries) => {
      let mostVisiblePage = -1;
      let maxRatio = 0;
      entries.forEach(entry => {
        if (entry.isIntersecting && entry.intersectionRatio > maxRatio) {
          const pageNum = parseInt(entry.target.getAttribute('data-page-number') || '0');
          if (pageNum > 0) { maxRatio = entry.intersectionRatio; mostVisiblePage = pageNum; }
        }
      });
      if (mostVisiblePage !== -1) setCurrentPage(mostVisiblePage);
    }, { root: mainScrollRef.current, rootMargin: '-45% 0px -45% 0px', threshold: [0, 0.5, 1] });

    pageRefs.current.forEach(el => { if (el) observer.observe(el); });
    return () => observer.disconnect();
  }, [loadedPages.length, isFullDocumentMode]);

  // Sync scroll position when switching tabs (not on every currentPage change)
  const currentPageRef = useRef(currentPage);
  currentPageRef.current = currentPage;

  useEffect(() => {
    const page = currentPageRef.current;
    if (page !== null && !isEditing && editingPageNum === null) {
      const el = pageRefs.current.get(page);
      const container = mainScrollRef.current;
      if (el && container) {
        const timer = setTimeout(() => {
          const containerTop = container.getBoundingClientRect().top;
          const elTop = el.getBoundingClientRect().top;
          container.scrollTo({ top: container.scrollTop + (elTop - containerTop) - 24, behavior: 'instant' });
        }, 50);
        return () => clearTimeout(timer);
      }
    }
  }, [mobileTab, isEditing, editingPageNum]);

  useEffect(() => {
    if (!showFontSlider) return;
    const handleClickOutside = (e: MouseEvent) => {
      if (
        fontButtonRef.current && !fontButtonRef.current.contains(e.target as Node) &&
        fontSliderRef.current && !fontSliderRef.current.contains(e.target as Node)
      ) {
        setShowFontSlider(false);
      }
    };
    const updatePos = () => {
      if (fontButtonRef.current) {
        const r = fontButtonRef.current.getBoundingClientRect();
        setSliderPos({ top: r.bottom + 8, left: r.left });
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    window.addEventListener('resize', updatePos);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      window.removeEventListener('resize', updatePos);
    };
  }, [showFontSlider]);

  const fetchMorePages = useCallback(async () => {
    if (isLoadingMore || !hasMorePages || !isFullDocumentMode) return;
    setIsLoadingMore(true);

    try {
      const currentLength = loadedPages.length;
      const newPages = await PersistenceService.getBookPages(
        selectedBook.id,
        currentLength,
        FULL_DOC_PAGE_BATCH_SIZE
      );

      if (newPages.length === 0) {
        setHasMorePages(false);
      } else {
        if (newPages.length < FULL_DOC_PAGE_BATCH_SIZE) {
          setHasMorePages(false);
        }
        setLoadedPages(prev => {
          const existingIds = new Set(prev.map(p => p.pageNumber));
          const uniqueNew = newPages.filter((p: any) => !existingIds.has(p.pageNumber));
          return [...prev, ...uniqueNew].sort((a, b) => Number(a.pageNumber) - Number(b.pageNumber));
        });
      }
    } catch (err) {
      console.error("Failed to load more pages", err);
    } finally {
      setIsLoadingMore(false);
    }
  }, [isLoadingMore, hasMorePages, loadedPages.length, selectedBook.id, isFullDocumentMode]);

  useEffect(() => {
    const observer = new IntersectionObserver(
      entries => {
        if (entries[0].isIntersecting) {
          fetchMorePages();
        }
      },
      { threshold: 0.1, rootMargin: '1200px' }
    );

    if (observerTarget.current) {
      observer.observe(observerTarget.current);
    }

    return () => observer.disconnect();
  }, [fetchMorePages]);

  useEffect(() => {
    if (selectedBook.pages && selectedBook.pages.length > 0) {
      setLoadedPages(prev => {
        const prevMap = new Map<number, any>(prev.map(p => [p.pageNumber, p]));
        let hasChanges = false;

        selectedBook.pages.forEach(p => {
          const existing = prevMap.get(p.pageNumber);
          if (!existing) {
            prevMap.set(p.pageNumber, p);
            hasChanges = true;
          } else {
            const isCurrentlyEditing = editingPageNum !== null && Number(p.pageNumber) === Number(editingPageNum);
            if (isCurrentlyEditing) {
              if (existing.status !== p.status || existing.error !== p.error) {
                prevMap.set(p.pageNumber, { ...existing, status: p.status, error: p.error });
                hasChanges = true;
              }
            } else {
              if (existing.text !== p.text ||
                existing.status !== p.status || existing.error !== p.error) {
                prevMap.set(p.pageNumber, p);
                hasChanges = true;
              }
            }
          }
        });

        if (hasChanges) {
          return Array.from(prevMap.values()).sort((a, b) => Number(a.pageNumber) - Number(b.pageNumber));
        }
        return prev;
      });
    }
  }, [selectedBook.pages, editingPageNum]);

  const handleEnterGlobalEdit = async () => {
    setIsEditing(true);
    if (!editContent && !isFetchingContent) {
      setIsFetchingContent(true);
      try {
        const content = await PersistenceService.getBookContent(selectedBook.id);
        setEditContent(content);
      } catch (err) {
        console.error("Failed to fetch full book content:", err);
      } finally {
        setIsFetchingContent(false);
      }
    }
  };

  const handleSaveCorrections = () => {
    bookActions.saveCorrections(selectedBook, editContent, setIsEditing);
  };

  const [isSaving, setIsSaving] = useState(false);

  const handleUpdatePage = async (id: string, num: number, text: string) => {
    setIsSaving(true);
    try {
      await bookActions.handleUpdatePage(id, num, text, setEditingPageNum);
    } finally {
      setIsSaving(false);
    }
  };

  const handleSetStartPage = (pageNumber: number) => {
    const newOffset = Math.max(0, pageNumber - 1);
    setModal({
      isOpen: true,
      title: t('reader.setStartPageConfirmTitle') || "باش بەت قىلىپ بەلگىلەش",
      message: t('reader.setStartPageConfirmMessage', { page: pageNumber, offset: newOffset }) || `بۇ بەتنى (PDF ${pageNumber}-بەت) كىتاب مەزمۇنىنىڭ 1-بىتى قىلىپ بەلگىلەمسىز؟ (بەت پەرق سالغۇچى: +${newOffset})`,
      type: 'confirm',
      confirmText: t('common.confirm') || "مۇئەييەنلەشتۈرۈش",
      onConfirm: async () => {
        setModal((prev: any) => ({ ...prev, isLoading: true }));
        try {
          if (typeof PersistenceService.setStartPage === 'function') {
            const res = await PersistenceService.setStartPage(selectedBook.id, pageNumber, 1);
            await bookActions.handleSaveBookRow(selectedBook.id, {
              contentPageOffset: res?.contentPageOffset ?? newOffset,
              ...(res?.contentPageMap ? { contentPageMap: res.contentPageMap } : {}),
            }, { silent: true });
            addNotification(
              t('reader.setStartPageSuccess', { page: pageNumber, offset: res?.contentPageOffset ?? newOffset }) ||
              `Physical page ${pageNumber} marked as Content Page 1 (Offset: +${res?.contentPageOffset ?? newOffset})`,
              "success"
            );
          } else {
            const success = await bookActions.handleSaveBookRow(selectedBook.id, {
              contentPageOffset: newOffset
            }, { silent: true });
            if (success) {
              addNotification(
                t('reader.setStartPageSuccess', { page: pageNumber, offset: newOffset }) ||
                `Physical page ${pageNumber} marked as Content Page 1 (Offset: +${newOffset})`,
                "success"
              );
            }
          }
        } catch (err) {
          console.error("Failed to set start page", err);
          addNotification(t('common.error') || "Failed to set start page", "error");
        } finally {
          setModal((prev: any) => ({ ...prev, isOpen: false, isLoading: false }));
        }
      }
    });
  };

  const contentPageOffset = selectedBook.contentPageOffset ?? (selectedBook as any).content_page_offset ?? 0;
  const contentPageMap = selectedBook.contentPageMap ?? (selectedBook as any).content_page_map ?? null;
  const selectedBookCoverUrl = selectedBook.coverUrl ?? (selectedBook as any).cover_url ?? null;

  useEffect(() => {
    setFullDocCoverFailed(false);
  }, [selectedBook.id, selectedBookCoverUrl]);

  const handleTocPageClick = useCallback((targetPage: number) => {
    if (isGuest && targetPage > 20) {
      addNotification(t('reader.guestLimitNotification'), 'info');
      const safeTarget = 20;
      setCurrentPage(safeTarget);
      setPageInput(safeTarget.toString());
      const el = pageRefs.current.get(safeTarget);
      const container = mainScrollRef.current;
      if (el && container) {
        const containerTop = container.getBoundingClientRect().top;
        const elTop = el.getBoundingClientRect().top;
        container.scrollTo({
          top: container.scrollTop + (elTop - containerTop) - 24,
          behavior: 'smooth'
        });
      }
      return;
    }
    setCurrentPage(targetPage);
    setPageInput(targetPage.toString());
    const el = pageRefs.current.get(targetPage);
    const container = mainScrollRef.current;
    if (el && container) {
      const containerTop = container.getBoundingClientRect().top;
      const elTop = el.getBoundingClientRect().top;
      container.scrollTo({
        top: container.scrollTop + (elTop - containerTop) - 24,
        behavior: 'smooth'
      });
    }
  }, [setCurrentPage, isGuest, addNotification, t]);

  const [isDownloading, setIsDownloading] = useState(false);
  const handleDownload = async () => {
    if (isDownloading) return;
    setIsDownloading(true);
    try {
      const fileName = selectedBook.fileName || `${selectedBook.title || selectedBook.id}.${selectedBook.fileType || 'pdf'}`;
      await PersistenceService.downloadBook(selectedBook.id, fileName);
    } catch (err: any) {
      console.error("Download failed:", err);
      // We could use addNotification here if we had access to it from context directly
      // but selectedBook and other actions are already in useAppContext
    } finally {
      setIsDownloading(false);
    }
  };

  return (
    <>
      {showShare && <ShareModal book={selectedBook} onClose={() => setShowShare(false)} />}
      <div className={isFullscreen
        ? 'fixed inset-0 z-50 flex flex-col bg-[#f0f4f8] dark:bg-slate-950 notranslate'
        : `h-[calc(100dvh-72px)] sm:h-[calc(100dvh-88px)] md:h-[calc(100dvh-120px)] xl:h-[calc(100dvh-96px)] flex flex-col xl:flex-row-reverse ${mobileTab === 'chat' ? 'gap-3' : 'gap-4'} xl:gap-6 py-0 md:py-4 notranslate`
      } lang={toHtmlLang(language)} translate="no">

        {/* Main Content Area */}
        <div className={`flex-grow glass-panel flex-col overflow-hidden rounded-[32px] border border-[#0369a1]/10 dark:border-[#38bdf8]/10 shadow-2xl relative ${mobileTab === 'reader' ? 'flex' : 'hidden xl:flex'}`}>
          {/* Floating minimize button — fullscreen only */}
          {isFullscreen && (
            <button
              onClick={() => setIsFullscreen(false)}
              className="absolute top-4 left-4 z-20 p-2.5 bg-white/80 dark:bg-slate-900/80 backdrop-blur-sm text-[#0369a1] dark:text-[#38bdf8] hover:bg-white dark:hover:bg-slate-800 rounded-2xl shadow-lg border border-[#0369a1]/10 dark:border-[#38bdf8]/10 transition-all"
              aria-label={t('reader.exitFullscreen')}
              title={t('reader.exitFullscreen')}
            >
              <Minimize2 size={20} aria-hidden="true" />
            </button>
          )}
          {/* Header Ribbon */}
          <div className={`px-3 sm:px-6 py-2 sm:py-4 border-b border-[#0369a1]/10 dark:border-[#38bdf8]/10 flex flex-row items-center justify-between gap-1 sm:gap-4 bg-white/80 dark:bg-slate-900/80 backdrop-blur-sm ${isFullscreen ? 'hidden' : ''}`}>
            <div className="flex items-center gap-2 sm:gap-4 min-w-0 flex-shrink">
              <div className="flex items-center justify-center min-w-[40px] min-h-[40px] w-10 h-10 bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950 rounded-xl shadow-lg shrink-0">
                <BookOpen size={20} />
              </div>
              <div className="min-w-0 flex flex-col justify-center">
                <h2
                  dir={hasEnglishBookTitle ? 'ltr' : 'rtl'}
                  className={`font-bold text-[#1a1a1a] dark:text-slate-100 truncate ${hasEnglishBookTitle ? '' : 'uyghur-text'}`}
                  style={{ fontSize: '18px' }}
                >
                  {displayBookTitle}
                  {selectedBook.volume ? ` (${t('book.volume', { volume: selectedBook.volume })})` : ''}
                </h2>
                {displayBookAuthor && (
                  <p
                    dir={hasEnglishBookAuthor ? 'ltr' : 'rtl'}
                    className={`text-[#64748b] dark:text-slate-400 mt-0.5 truncate hidden sm:block ${hasEnglishBookAuthor ? '' : 'uyghur-text'}`}
                    style={{ fontSize: '14px' }}
                  >
                    {displayBookAuthor}
                  </p>
                )}
              </div>
            </div>

            <div className="flex items-center gap-0.5 sm:gap-2 shrink-0">
              {isEditor && (
                <div className="flex items-center gap-1 sm:gap-2">
                  {!isEditing ? (
                    <>
                      <button onClick={handleEnterGlobalEdit} className="flex items-center gap-2 px-2 sm:px-4 py-2 min-h-[36px] sm:min-h-[44px] bg-[#0369a1] text-white text-xs sm:text-sm rounded-xl sm:rounded-2xl hover:bg-[#0284c7] transition-all">
                        <Edit3 size={14} className="sm:w-4 sm:h-4" />
                        <span className="hidden sm:inline">{t('reader.editBook')}</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => openChunkInspector(selectedBook, { page: currentPage || 1, from: 'reader' })}
                        className="flex items-center justify-center p-1.5 sm:p-2 min-w-[32px] sm:min-w-[40px] min-h-[32px] sm:min-h-[40px] rounded-xl transition-all bg-white/60 dark:bg-slate-800/80 border border-[#0369a1]/20 dark:border-[#38bdf8]/20 text-[#0369a1] dark:text-[#38bdf8] hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10"
                        title={t('reader.inspectChunksTitle')}
                        aria-label={t('reader.inspectChunksTitle')}
                      >
                        <Layers size={18} className="sm:w-5 sm:h-5" />
                      </button>
                      {!isFullDocumentMode && (
                        <button
                          onClick={() => setIsFullDocumentMode(true)}
                          className="hidden sm:flex items-center justify-center p-1.5 sm:p-2 min-w-[32px] sm:min-w-[40px] min-h-[32px] sm:min-h-[40px] rounded-xl transition-all bg-white/60 dark:bg-slate-800/80 border border-[#0369a1]/20 dark:border-[#38bdf8]/20 text-[#0369a1] dark:text-[#38bdf8] hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10"
                          title={t('reader.loadFullDocument')}
                        >
                          <FileText size={18} className="sm:w-5 sm:h-5" />
                        </button>
                      )}
                      {selectedBook.fileType === 'pdf' && (
                        <button
                          onClick={handleDownload}
                          disabled={isDownloading}
                          className="p-1.5 sm:p-2 min-w-[32px] sm:min-w-[40px] min-h-[32px] sm:min-h-[40px] rounded-xl transition-all bg-white/60 dark:bg-slate-800/80 border border-[#0369a1]/20 dark:border-[#38bdf8]/20 text-[#0369a1] dark:text-[#38bdf8] hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10 disabled:opacity-50"
                          title={t('common.download')}
                        >
                          {isDownloading ? (
                            <Loader2 size={18} className="animate-spin sm:w-5 sm:h-5" />
                          ) : (
                            <Download size={18} className="sm:w-5 sm:h-5" />
                          )}
                        </button>
                      )}
                    </>
                  ) : (
                    <button onClick={handleSaveCorrections} className="flex items-center gap-2 px-2 sm:px-4 py-2 min-h-[36px] sm:min-h-[44px] bg-[#0369a1] text-white text-xs sm:text-sm rounded-xl sm:rounded-2xl hover:bg-[#0284c7] transition-all">
                      <Save size={14} className="sm:w-4 sm:h-4" />
                      <span className="hidden sm:inline">{t('common.save')}</span>
                    </button>
                  )}
                </div>
              )}

              {selectedBook.status === 'ready' && (
                <button
                  onClick={() => setShowShare(true)}
                  title={t('share.shareBook')}
                  className="p-1.5 sm:p-2 min-w-[32px] sm:min-w-[40px] min-h-[32px] sm:min-h-[40px] rounded-xl transition-all bg-white/60 dark:bg-slate-800/80 border border-[#1877F2]/20 dark:border-[#1877F2]/30 text-[#1877F2] dark:text-[#38bdf8] hover:bg-[#1877F2]/10 dark:hover:bg-[#38bdf8]/10"
                >
                  <Share2 size={18} className="sm:w-5 sm:h-5" />
                </button>
              )}

              {!isGuest && (
                <button
                  onClick={() => setShowBookmarksDrawer(true)}
                  title={t('bookmarks.drawerTitle')}
                  className="p-1.5 sm:p-2 min-w-[32px] sm:min-w-[40px] min-h-[32px] sm:min-h-[40px] rounded-xl transition-all bg-white/60 dark:bg-slate-800/80 border border-[#0369a1]/20 dark:border-[#38bdf8]/20 text-[#0369a1] dark:text-[#38bdf8] hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10"
                >
                  <BookmarkIcon size={18} className="sm:w-5 sm:h-5" />
                </button>
              )}

              <div className="relative flex items-center">
                <button
                  ref={fontButtonRef}
                  onClick={() => {
                    if (!showFontSlider && fontButtonRef.current) {
                      const r = fontButtonRef.current.getBoundingClientRect();
                      setSliderPos({ top: r.bottom + 8, left: r.left });
                    }
                    setShowFontSlider(prev => !prev);
                  }}
                  className={`p-1.5 sm:p-2 min-w-[32px] sm:min-w-[40px] min-h-[32px] sm:min-h-[40px] rounded-xl transition-all focus:outline-none ${showFontSlider ? 'bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950 shadow-md' : 'bg-white/60 dark:bg-slate-800/80 border border-[#0369a1]/20 dark:border-[#38bdf8]/20 text-[#0369a1] dark:text-[#38bdf8] hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10'}`}
                >
                  <ALargeSmall size={21} className="sm:w-[23px] sm:h-[23px] -translate-x-[1px]" />
                </button>
                {showFontSlider && createPortal(
                  <div
                    ref={fontSliderRef}
                    className="fixed flex flex-col items-center gap-2 bg-white/95 dark:bg-slate-900/95 backdrop-blur-xl border border-[#0369a1]/20 dark:border-[#38bdf8]/20 rounded-2xl shadow-2xl px-3 py-4 z-[9999]"
                    style={{ top: sliderPos.top, left: sliderPos.left }}
                  >
                    <button onClick={() => setFontSize(f => Math.max(14, f - 2))} className="text-[11px] font-bold text-[#94a3b8] dark:text-slate-500 select-none px-2 py-1 rounded-lg hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10 active:scale-90 transition-all">A-</button>
                    <div style={{ height: '120px', width: '20px', display: 'flex', alignItems: 'center', justifyContent: 'center', overflow: 'visible' }}>
                      <input
                        type="range"
                        min={14}
                        max={64}
                        step={2}
                        value={fontSize}
                        onChange={(e) => setFontSize(Number(e.target.value))}
                        style={{ width: '120px', transform: 'rotate(-90deg)', cursor: 'pointer', accentColor: 'var(--primary-blue)', flexShrink: 0 }}
                      />
                    </div>
                    <button onClick={() => setFontSize(f => Math.min(64, f + 2))} className="text-[11px] font-bold text-[#0369a1] dark:text-[#38bdf8] select-none px-2 py-1 rounded-lg hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10 active:scale-90 transition-all">A+</button>
                    <span className="text-[11px] font-mono font-bold text-[#0369a1] dark:text-[#38bdf8] select-none">{fontSize}</span>
                  </div>,
                  document.body
                )}
              </div>


              <button
                onClick={() => setIsFullscreen(prev => !prev)}
                className="lg:hidden p-1.5 sm:p-2.5 min-w-[32px] sm:min-w-[44px] min-h-[32px] sm:min-h-[44px] text-[#94a3b8] dark:text-slate-400 hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10 hover:text-[#0369a1] dark:hover:text-[#38bdf8] rounded-xl transition-all"
                title={isFullscreen ? 'Exit fullscreen' : 'Fullscreen'}
              >
                {isFullscreen ? <Minimize2 size={18} className="sm:w-5 sm:h-5" /> : <Maximize2 size={18} className="sm:w-5 sm:h-5" />}
              </button>
              <button
                onClick={() => isEditing ? setIsEditing(false) : (editingPageNum !== null ? setEditingPageNum(null) : onClose())}
                title={isEditing || editingPageNum !== null ? t('reader.cancel') : t('reader.backToLibrary')}
                className="p-1.5 sm:p-2 min-w-[32px] sm:min-w-[40px] min-h-[32px] sm:min-h-[40px] rounded-xl transition-all bg-white/60 dark:bg-slate-800/80 border border-red-200 dark:border-red-900/30 text-red-400 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-950/20 hover:text-red-500 dark:hover:text-red-400"
              >
                <X size={18} className="sm:w-5 sm:h-5" />
              </button>
            </div>
          </div>

          {/* Reading Canvas */}
          <div ref={mainScrollRef} dir={isConvertedUyghurScript(language) ? 'ltr' : 'rtl'} style={{ overflowAnchor: 'none' }} className={`flex-grow overflow-y-auto custom-scrollbar paper-background ${isEditing ? 'p-3 sm:p-4' : 'p-4 sm:p-6'} flex flex-col`}>
            {isEditing ? (
              <div className="h-full relative w-full max-w-4xl mx-auto">
                {isFetchingContent && <div className="absolute inset-0 bg-white/60 dark:bg-slate-900/60 backdrop-blur-sm z-20 flex items-center justify-center"><Loader2 className="w-8 h-8 text-[#0369a1] dark:text-[#38bdf8] animate-spin" /></div>}
                <textarea
                  value={editContent}
                  onChange={(e) => setEditContent(e.target.value)}
                  className={`w-full h-full p-6 uyghur-text border-2 border-[#0369a1]/10 dark:border-[#38bdf8]/10 rounded-3xl outline-none resize-none bg-white dark:bg-slate-900 text-slate-800 dark:text-slate-100 placeholder:text-slate-300 dark:placeholder:text-slate-600 shadow-inner ${readerContentFontClassName || ''}`}
                  style={{ fontSize: `${fontSize}px`, fontFamily: readerContentFontFamily }}
                  placeholder={t('common.enterContent')}
                />
              </div>
            ) : isVirtualScroll ? (
              <VirtualScrollReader
                bookId={selectedBook.id}
                totalPages={selectedBook.totalPages || (selectedBook as any).total_pages || 0}
                fontSize={fontSize}
                contentFontFamily={readerContentFontFamily}
                contentFontClassName={readerContentFontClassName}
                initialPage={currentPage || 1}
                onPageChange={setCurrentPage}
                scrollParentRef={mainScrollRef}
                isFullscreen={isFullscreen}
                isChatCollapsed={isSidebarCollapsed}
                editingPageNum={editingPageNum}
                tempPageText={tempPageText}
                bookTitle={displayBookTitle}
                bookAuthor={displayBookAuthor || undefined}
                coverUrl={selectedBookCoverUrl}
                pendingQuoteHighlight={pendingQuoteHighlight}
                onQuoteHighlightApplied={() => setPendingQuoteHighlight(null)}
                onEdit={(pageNum, text) => {
                  setEditingPageNum(pageNum);
                  setTempPageText(text);
                }}
                onReprocess={(pageNum) => {
                  bookActions.handleReProcessPage(selectedBook.id, pageNum);
                }}
                onSetStartPage={isEditor ? (pageNum) => handleSetStartPage(pageNum) : undefined}
                onToggleToc={isEditor ? (pageNum, nextIsToc) => bookActions.handleToggleToc(selectedBook.id, pageNum, nextIsToc) : undefined}
                onTempTextChange={setTempPageText}
                onSave={(pageNum, text) => {
                  handleUpdatePage(selectedBook.id, pageNum, text);
                }}
                onCancel={() => setEditingPageNum(null)}
                isSaving={isSaving}
                selectedBookPages={selectedBook.pages}
                contentPageOffset={contentPageOffset}
                contentPageMap={contentPageMap}
                onTocPageClick={handleTocPageClick}
                bookmarks={bookmarks}
                onCreateBookmark={createBookmark}
                onRenameBookmark={renameBookmark}
                onDeleteBookmark={removeBookmark}
              />
            ) : (
              <div className={`w-full mx-auto transition-all duration-300 ${isSidebarCollapsed ? 'max-w-6xl' : 'max-w-4xl'} ${editingPageNum !== null ? 'h-full flex flex-col' : 'space-y-4 pb-40'}`}>
                {editingPageNum === null && selectedBookCoverUrl && !fullDocCoverFailed && (
                  <BookCoverPage
                    coverUrl={selectedBookCoverUrl}
                    bookTitle={displayBookTitle}
                    priority={(currentPage || 1) === 1}
                    onImageError={() => setFullDocCoverFailed(true)}
                  />
                )}
                {[...loadedPages]
                  .sort((a, b) => a.pageNumber - b.pageNumber)
                  .filter(page => (editingPageNum === null || Number(page.pageNumber) === Number(editingPageNum)))
                  .map(page => (
                    <div
                      key={page.pageNumber}
                      ref={el => { if (el) pageRefs.current.set(page.pageNumber, el); else pageRefs.current.delete(page.pageNumber); }}
                      data-page-number={page.pageNumber}
                      className={editingPageNum === page.pageNumber ? 'h-full flex flex-col' : ''}
                    >
                      <PageItem
                        key={page.pageNumber}
                        page={page}
                        isActive={currentPage === page.pageNumber}
                        isEditing={editingPageNum === page.pageNumber}
                        fontSize={fontSize}
                        contentFontFamily={readerContentFontFamily}
                        contentFontClassName={readerContentFontClassName}
                        bookId={selectedBook.id}
                        bookTitle={displayBookTitle}
                        bookAuthor={displayBookAuthor || undefined}
                        highlightQuote={currentPage === page.pageNumber ? (pendingQuoteHighlight ?? undefined) : undefined}
                        onHighlightApplied={() => setPendingQuoteHighlight(null)}
                        onSetActive={() => setCurrentPage(page.pageNumber)}
                        onEdit={() => { setEditingPageNum(page.pageNumber); setTempPageText(page.text || ''); }}
                        onReprocess={() => bookActions.handleReProcessPage(selectedBook.id, page.pageNumber)}
                        onSetStartPage={isEditor ? () => handleSetStartPage(page.pageNumber) : undefined}
                        onToggleToc={isEditor ? (nextIsToc) => bookActions.handleToggleToc(selectedBook.id, page.pageNumber, nextIsToc) : undefined}
                        tempText={tempPageText}
                        onTempTextChange={setTempPageText}
                        onSave={() => {
                          handleUpdatePage(selectedBook.id, page.pageNumber, tempPageText);
                          window.scrollTo(0, 0);
                        }}
                        onCancel={() => {
                          setEditingPageNum(null);
                          window.scrollTo(0, 0);
                        }}
                        isLoading={!page.text && ((!page.pipelineStep && (page.status === 'ocr_processing' || page.status === 'indexing' || page.status === 'pending')) || (page.pipelineStep === 'ocr' && page.milestone !== 'succeeded'))}
                        isSaving={isSaving}
                        isFullscreen={isFullscreen}
                        contentPageOffset={contentPageOffset}
                        contentPageMap={contentPageMap}
                        onTocPageClick={handleTocPageClick}
                        bookmarks={bookmarks}
                        onCreateBookmark={createBookmark}
                        onRenameBookmark={renameBookmark}
                        onDeleteBookmark={removeBookmark}
                      />
                    </div>
                  ))}
                {!isEditing && hasMorePages && <div ref={observerTarget} className="h-20 flex items-center justify-center">{isLoadingMore && <Loader2 className="animate-spin text-[#0369a1]" />}</div>}
              </div>
            )}
          </div>
        </div>

        {/* Sidebar Area */}
        <div className={`w-full ${isSidebarCollapsed ? 'xl:w-16' : 'xl:w-[500px] 2xl:w-[600px]'} flex-col gap-4 xl:gap-6 min-h-0 transition-all duration-300 ${isFullscreen ? 'hidden' : mobileTab === 'chat' ? 'flex flex-grow' : 'hidden xl:flex'}`}>
          <GlassPanel className={`flex-1 min-h-0 flex flex-col ${mobileTab === 'chat' ? 'rounded-[24px] border' : 'rounded-none xl:rounded-[32px] border'} shadow-xl border-[#0369a1]/10 overflow-hidden`}>
            {/* Chat tab header — mobile only, mirrors reader header without edit button */}
            {mobileTab === 'chat' && (
              <div className="xl:hidden flex-shrink-0 px-3 sm:px-6 py-2 sm:py-4 border-b border-[#0369a1]/10 dark:border-[#38bdf8]/10 flex flex-row items-center justify-between gap-1 sm:gap-4 bg-white/80 dark:bg-slate-900/80 backdrop-blur-sm mb-0">
                {/* Book title — left in RTL */}
                <div className="flex items-center gap-2 sm:gap-4 min-w-0 flex-shrink">
                  <div className="hidden sm:flex items-center justify-center min-w-[40px] min-h-[40px] bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950 rounded-xl shadow-lg shrink-0">
                    <BookOpen size={20} />
                  </div>
                  <div className="min-w-0 flex flex-col justify-center">
                    <h2
                      dir={hasEnglishBookTitle ? 'ltr' : 'rtl'}
                      className={`font-bold text-[#1a1a1a] dark:text-slate-100 truncate ${hasEnglishBookTitle ? '' : 'uyghur-text'}`}
                      style={{ fontSize: '18px' }}
                    >
                      {displayBookTitle}
                      {selectedBook.volume ? ` (${t('book.volume', { volume: selectedBook.volume })})` : ''}
                    </h2>
                    {displayBookAuthor && (
                      <p
                        dir={hasEnglishBookAuthor ? 'ltr' : 'rtl'}
                        className={`text-[#64748b] dark:text-slate-400 mt-0.5 truncate hidden sm:block ${hasEnglishBookAuthor ? '' : 'uyghur-text'}`}
                        style={{ fontSize: '14px' }}
                      >
                        {displayBookAuthor}
                      </p>
                    )}
                  </div>
                </div>
                {/* Controls — right in RTL */}
                <div className="flex items-center gap-0.5 sm:gap-2 shrink-0">
                  {isEditor && selectedBook.fileType === 'pdf' && (
                    <button
                      onClick={handleDownload}
                      disabled={isDownloading}
                      className="p-1.5 sm:p-2 min-w-[32px] sm:min-w-[40px] min-h-[32px] sm:min-h-[40px] rounded-xl transition-all bg-white/60 dark:bg-slate-800/80 border border-[#0369a1]/20 dark:border-[#38bdf8]/20 text-[#0369a1] dark:text-[#38bdf8] hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10 disabled:opacity-50"
                      title={t('common.download')}
                    >
                      {isDownloading ? <Loader2 size={18} /> : <Download size={18} />}
                    </button>
                  )}
                  <button
                    ref={fontButtonRef}
                    onClick={() => {
                      if (!showFontSlider && fontButtonRef.current) {
                        const r = fontButtonRef.current.getBoundingClientRect();
                        setSliderPos({ top: r.bottom + 8, left: r.left });
                      }
                      setShowFontSlider(prev => !prev);
                    }}
                    className={`p-1.5 sm:p-2 min-w-[32px] sm:min-w-[40px] min-h-[32px] sm:min-h-[40px] rounded-xl transition-all focus:outline-none ${showFontSlider ? 'bg-[#0369a1] dark:bg-[#38bdf8] text-white dark:text-slate-950 shadow-md' : 'bg-white/60 dark:bg-slate-800/80 border border-[#0369a1]/20 dark:border-[#38bdf8]/20 text-[#0369a1] dark:text-[#38bdf8] hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10'}`}
                  >
                    <ALargeSmall size={21} className="sm:w-[23px] sm:h-[23px] -translate-x-[1px]" />
                  </button>
                  <button onClick={onClose} className="p-1.5 sm:p-2 min-w-[32px] sm:min-w-[40px] min-h-[32px] sm:min-h-[40px] rounded-xl transition-all bg-white/60 dark:bg-slate-800/80 border border-red-200 dark:border-red-900/30 text-red-400 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-950/20 hover:text-red-500 dark:hover:text-red-400">
                    <X size={18} className="sm:w-5 sm:h-5" />
                  </button>
                </div>
              </div>
            )}
            {/* Panel content */}
            {isSidebarCollapsed && mobileTab !== 'chat' ? (
              <div className="hidden xl:flex flex-col items-center w-full gap-3 py-4">
                <button
                  onClick={() => setIsSidebarCollapsed(false)}
                  className="flex items-center justify-center p-1.5 sm:p-2 min-w-[32px] sm:min-w-[40px] min-h-[32px] sm:min-h-[40px] rounded-xl transition-all bg-white/60 dark:bg-slate-800/80 border border-[#0369a1]/20 dark:border-[#38bdf8]/20 text-[#0369a1] dark:text-[#38bdf8] hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10"
                  title={t('reader.showChat')}
                >
                  <PanelLeftOpen size={18} className="sm:w-5 sm:h-5" />
                </button>
              </div>
            ) : (
              <div className="flex-1 min-h-0 overflow-hidden flex flex-col">
                {!isFullscreen && (
                  <ChatInterface
                    type="book"
                    bookId={selectedBook.id}
                    bookTitle={displayBookTitle || undefined}
                    bookAuthor={displayBookAuthor || undefined}
                    chatMessages={chat.chatMessages}
                    chatInput={chat.chatInput}
                    setChatInput={chat.setChatInput}
                    onSendMessage={chat.handleSendMessage}
                    isChatting={chat.isChatting}
                    streamingMessage={chat.streamingMessage}
                    streamingPartialResult={chat.streamingPartialResult}
                    agentSteps={chat.agentSteps}
                    currentPage={currentPage}
                    usageStatus={chat.usageStatus}
                    chatContainerRef={chat.chatContainerRef}
                    submitFeedback={chat.submitFeedback}
                    conversationId={chat.conversationId}
                    conversations={chat.conversations}
                    isLoadingConversations={chat.isLoadingConversations}
                    isLoadingMessages={chat.isLoadingMessages}
                    onSelectConversation={chat.selectConversation}
                    onStartNewChat={chat.startNewChat}
                    onDeleteConversation={chat.deleteConversationHandler}
                    onHideChat={() => setIsSidebarCollapsed(true)}
                  />
                )}
              </div>
            )}
          </GlassPanel>
        </div>

        {/* Floating reader/chat toggle — mobile only */}
        {!isFullscreen && createPortal(
          <button
            className="xl:hidden fixed bottom-[112px] left-6 z-50 transition-all active:scale-90 hover:opacity-70 text-[#FF9800]"
            onClick={() => setMobileTab(prev => prev === 'reader' ? 'chat' : 'reader')}
          >
            {mobileTab === 'reader' ? <Bot size={38} strokeWidth={2} /> : <BookOpen size={38} strokeWidth={2} />}
          </button>,
          document.body
        )}

        {showBookmarksDrawer && (
          <BookmarksDrawer
            bookmarks={bookmarks}
            onRename={renameBookmark}
            onDelete={removeBookmark}
            onJumpTo={(pageNumber, quoteText) => {
              setCurrentPage(pageNumber);
              if (quoteText) setPendingQuoteHighlight(quoteText);
              setShowBookmarksDrawer(false);
            }}
            onClose={() => setShowBookmarksDrawer(false)}
          />
        )}
      </div>
    </>
  );
};
