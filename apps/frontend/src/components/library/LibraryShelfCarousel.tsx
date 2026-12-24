import { ChevronLeft, ChevronRight } from 'lucide-react';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useI18n } from '../../i18n/I18nContext';
import { isLtrLanguage } from '../../i18n/i18n';

/**
 * Enables click-and-drag horizontal scrolling for mouse pointers while leaving
 * touch/pen pointers 100% on native browser touch scrolling and CSS scroll-snap.
 */
export function useHorizontalDragScroll(
  trackRef: React.RefObject<HTMLElement | null>,
  onDragRelease?: (dx: number) => void
) {
  const onDragReleaseRef = useRef(onDragRelease);
  onDragReleaseRef.current = onDragRelease;

  useEffect(() => {
    const track = trackRef.current;
    if (!track) return;

    let pointerId: number | null = null;
    let startX = 0;
    let startY = 0;
    let startScrollLeft = 0;
    let lastDx = 0;
    let isDragging = false;
    let suppressNextClick = false;

    const handlePointerDown = (e: PointerEvent) => {
      if (e.pointerType !== 'mouse' || e.button !== 0) return;
      pointerId = e.pointerId;
      startX = e.clientX;
      startY = e.clientY;
      startScrollLeft = track.scrollLeft;
      lastDx = 0;
      isDragging = false;
    };

    const handlePointerMove = (e: PointerEvent) => {
      if (pointerId === null || e.pointerId !== pointerId) return;
      const dx = e.clientX - startX;
      const dy = e.clientY - startY;

      if (!isDragging) {
        if (Math.abs(dx) < 8 || Math.abs(dx) <= Math.abs(dy)) return;
        isDragging = true;
        suppressNextClick = true;
        track.style.scrollSnapType = 'none';
        track.style.scrollBehavior = 'auto';
        track.style.userSelect = 'none';
        if (typeof track.setPointerCapture === 'function') {
          try {
            track.setPointerCapture(pointerId);
          } catch {
            // Ignore synthetic events without active pointer
          }
        }
      }

      lastDx = dx;
      track.scrollLeft = startScrollLeft - dx;
    };

    const finishDrag = (e: PointerEvent) => {
      if (pointerId === null || e.pointerId !== pointerId) return;
      const activeId = pointerId;
      const wasDragging = isDragging;
      const finalDx = lastDx;
      pointerId = null;
      isDragging = false;

      if (wasDragging) {
        track.style.scrollBehavior = '';
        track.style.scrollSnapType = '';
        track.style.userSelect = '';
        if (typeof track.releasePointerCapture === 'function') {
          try {
            if (track.hasPointerCapture?.(activeId)) {
              track.releasePointerCapture(activeId);
            }
          } catch {
            // Ignore
          }
        }
        onDragReleaseRef.current?.(finalDx);
        window.setTimeout(() => {
          suppressNextClick = false;
        }, 80);
      }
    };

    const handleClickCapture = (e: MouseEvent) => {
      if (suppressNextClick) {
        suppressNextClick = false;
        e.preventDefault();
        e.stopPropagation();
      }
    };

    track.addEventListener('pointerdown', handlePointerDown);
    track.addEventListener('pointermove', handlePointerMove);
    track.addEventListener('pointerup', finishDrag);
    track.addEventListener('pointercancel', finishDrag);
    track.addEventListener('click', handleClickCapture, true);

    return () => {
      track.removeEventListener('pointerdown', handlePointerDown);
      track.removeEventListener('pointermove', handlePointerMove);
      track.removeEventListener('pointerup', finishDrag);
      track.removeEventListener('pointercancel', finishDrag);
      track.removeEventListener('click', handleClickCapture, true);
    };
  }, [trackRef]);
}

interface LibraryShelfCarouselProps {
  title: string;
  subtitle?: string;
  itemCount: number;
  onSeeAll?: () => void;
  seeAllLabel?: string;
  children: React.ReactNode;
}

export const LibraryShelfCarousel: React.FC<LibraryShelfCarouselProps> = ({
  title,
  subtitle,
  itemCount,
  onSeeAll,
  seeAllLabel,
  children,
}) => {
  const { t, language } = useI18n();
  const isRtl = !isLtrLanguage(language);
  const trackRef = useRef<HTMLDivElement>(null);
  const prevBtnRef = useRef<HTMLButtonElement>(null);
  const nextBtnRef = useRef<HTMLButtonElement>(null);
  const settledIndexRef = useRef(0);

  const [canPrev, setCanPrev] = useState(false);
  const [canNext, setCanNext] = useState(itemCount > 1);
  const [liveStatus, setLiveStatus] = useState('');

  useHorizontalDragScroll(trackRef);

  const syncControls = useCallback(
    (announce: boolean) => {
      const track = trackRef.current;
      if (!track) return;
      const slides = Array.from(track.children) as HTMLElement[];
      if (slides.length === 0) {
        setCanPrev(false);
        setCanNext(false);
        return;
      }

      const tr = track.getBoundingClientRect();
      if (tr.width === 0) return;

      const firstRect = slides[0].getBoundingClientRect();
      const lastRect = slides[slides.length - 1].getBoundingClientRect();

      const nextCanPrev = isRtl
        ? firstRect.right > tr.right + 4
        : firstRect.left < tr.left - 4;
      const nextCanNext = isRtl
        ? lastRect.left < tr.left - 4
        : lastRect.right > tr.right + 4;

      // Redirect focus before disabling an active arrow so keyboard focus isn't lost
      if (!nextCanPrev && document.activeElement === prevBtnRef.current && nextCanNext) {
        nextBtnRef.current?.focus();
      } else if (!nextCanNext && document.activeElement === nextBtnRef.current && nextCanPrev) {
        prevBtnRef.current?.focus();
      }

      setCanPrev(nextCanPrev);
      setCanNext(nextCanNext);

      let nearest = 0;
      let bestDist = Infinity;
      slides.forEach((slide, idx) => {
        const sr = slide.getBoundingClientRect();
        const dist = isRtl ? Math.abs(tr.right - sr.right) : Math.abs(tr.left - sr.left);
        if (dist < bestDist) {
          bestDist = dist;
          nearest = idx;
        }
      });

      if (announce && nearest !== settledIndexRef.current) {
        settledIndexRef.current = nearest;
        setLiveStatus(
          t('library.showcase.slidePosition', {
            current: nearest + 1,
            total: slides.length,
          })
        );
      } else {
        settledIndexRef.current = nearest;
      }
    },
    [isRtl, t]
  );

  useEffect(() => {
    const track = trackRef.current;
    if (!track) return;

    const rafId = requestAnimationFrame(() => syncControls(false));
    const onResize = () => syncControls(false);
    window.addEventListener('resize', onResize);

    const supportsScrollEnd = 'onscrollend' in window;
    let debounceTimer: number | undefined;

    const handleScrollEnd = () => syncControls(true);
    const handleScrollDebounced = () => {
      window.clearTimeout(debounceTimer);
      debounceTimer = window.setTimeout(() => syncControls(true), 140);
    };

    if (supportsScrollEnd) {
      track.addEventListener('scrollend', handleScrollEnd);
    } else {
      track.addEventListener('scroll', handleScrollDebounced, { passive: true });
    }

    // Fallback edge-fade classes when scroll-driven animations are unsupported
    let io: IntersectionObserver | null = null;
    const supportsScrollTimeline =
      typeof CSS !== 'undefined' &&
      typeof CSS.supports === 'function' &&
      CSS.supports('animation-timeline', 'scroll()');

    const slides = Array.from(track.children);
    if (!supportsScrollTimeline && typeof IntersectionObserver !== 'undefined' && slides.length > 0) {
      io = new IntersectionObserver(
        (entries) => {
          for (const { target, intersectionRatio } of entries) {
            if (target === slides[0]) {
              track.classList.toggle('more-start', intersectionRatio < 1);
            }
            if (target === slides[slides.length - 1]) {
              track.classList.toggle('more-end', intersectionRatio < 1);
            }
          }
        },
        { root: track, threshold: 1, rootMargin: '2px' }
      );
      io.observe(slides[0]);
      io.observe(slides[slides.length - 1]);
    }

    return () => {
      cancelAnimationFrame(rafId);
      window.removeEventListener('resize', onResize);
      window.clearTimeout(debounceTimer);
      if (supportsScrollEnd) {
        track.removeEventListener('scrollend', handleScrollEnd);
      } else {
        track.removeEventListener('scroll', handleScrollDebounced);
      }
      io?.disconnect();
    };
  }, [syncControls, itemCount]);

  const scrollStep = (direction: 'prev' | 'next') => {
    const track = trackRef.current;
    if (!track) return;
    const tr = track.getBoundingClientRect();
    const magnitude = Math.max(300, tr.width * 0.82);
    const sign = (direction === 'next' ? 1 : -1) * (isRtl ? -1 : 1);
    track.scrollBy({ left: sign * magnitude });
  };

  const PrevIcon = isRtl ? ChevronRight : ChevronLeft;
  const NextIcon = isRtl ? ChevronLeft : ChevronRight;

  return (
    <section
      aria-roledescription="carousel"
      aria-label={title}
      className="w-full min-w-0 space-y-2.5"
    >
      <div className="flex items-end justify-between gap-4 px-1">
        <div className="min-w-0 space-y-0.5">
          <div className="flex items-center gap-3 flex-wrap">
            <h2 className="text-lg sm:text-2xl font-bold text-[#1a1a1a] dark:text-slate-100 uyghur-text truncate">
              {title}
            </h2>
            {onSeeAll && (
              <button
                type="button"
                onClick={onSeeAll}
                className="inline-flex items-center gap-1 text-xs sm:text-sm font-semibold text-[#0369a1] dark:text-[#38bdf8] hover:underline cursor-pointer shrink-0 uyghur-text"
              >
                <span>{seeAllLabel || t('library.showcase.seeAll')}</span>
                <NextIcon size={15} strokeWidth={2.5} />
              </button>
            )}
          </div>
          {subtitle && (
            <p className="text-xs sm:text-sm text-[#64748b] dark:text-slate-400 uyghur-text truncate">
              {subtitle}
            </p>
          )}
        </div>

        {/* Previous / Next Controls placed before track in DOM order */}
        <div className="flex items-center gap-2 shrink-0">
          <button
            ref={prevBtnRef}
            type="button"
            disabled={!canPrev}
            onClick={() => scrollStep('prev')}
            aria-label={`${t('library.showcase.previousSlide')}: ${title}`}
            className="w-9 h-9 sm:w-10 sm:h-10 min-w-[36px] min-h-[36px] rounded-full flex items-center justify-center bg-white/90 dark:bg-slate-900/90 border border-[#0369a1]/30 dark:border-[#38bdf8]/35 text-[#1a1a1a] dark:text-slate-100 hover:bg-[#0369a1] dark:hover:bg-[#38bdf8] hover:text-white dark:hover:text-slate-950 disabled:opacity-30 disabled:pointer-events-none transition-all shadow-sm cursor-pointer"
          >
            <PrevIcon size={18} strokeWidth={2.5} />
          </button>
          <button
            ref={nextBtnRef}
            type="button"
            disabled={!canNext}
            onClick={() => scrollStep('next')}
            aria-label={`${t('library.showcase.nextSlide')}: ${title}`}
            className="w-9 h-9 sm:w-10 sm:h-10 min-w-[36px] min-h-[36px] rounded-full flex items-center justify-center bg-white/90 dark:bg-slate-900/90 border border-[#0369a1]/30 dark:border-[#38bdf8]/35 text-[#1a1a1a] dark:text-slate-100 hover:bg-[#0369a1] dark:hover:bg-[#38bdf8] hover:text-white dark:hover:text-slate-950 disabled:opacity-30 disabled:pointer-events-none transition-all shadow-sm cursor-pointer"
          >
            <NextIcon size={18} strokeWidth={2.5} />
          </button>
        </div>
      </div>

      <div
        ref={trackRef}
        tabIndex={0}
        role="group"
        aria-label={title}
        className="library-shelf-track"
      >
        {children}
      </div>

      <p className="sr-only" role="status" aria-live="polite">
        {liveStatus}
      </p>
    </section>
  );
};
