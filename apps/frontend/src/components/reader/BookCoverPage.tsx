import React, { forwardRef, useEffect, useState } from 'react';

interface BookCoverPageProps {
  coverUrl?: string | null;
  bookTitle?: string;
  priority?: boolean;
  onImageError?: () => void;
}

const SPINE_OVERLAY_STYLE: React.CSSProperties = {
  background:
    'linear-gradient(to left, rgba(255,255,255,0.24) 0%, rgba(0,0,0,0.28) 2.2%, rgba(255,255,255,0.10) 4%, rgba(0,0,0,0) 10%), ' +
    'linear-gradient(to right, rgba(0,0,0,0.18) 0%, rgba(255,255,255,0.06) 1.5%, rgba(0,0,0,0) 4%)',
};

const LIGHT_SCRIM_STYLE: React.CSSProperties = {
  background:
    'radial-gradient(circle at 50% 45%, rgba(255, 255, 255, 0.66) 0%, rgba(241, 245, 249, 0.76) 100%)',
};

const DARK_SCRIM_STYLE: React.CSSProperties = {
  background:
    'radial-gradient(circle at 50% 45%, rgba(10, 18, 30, 0.29) 0%, rgba(7, 13, 24, 0.66) 100%)',
};

export const BookCoverPage = forwardRef<HTMLDivElement, BookCoverPageProps>(({
  coverUrl,
  bookTitle,
  priority = false,
  onImageError,
}, ref) => {
  const [imgFailed, setImgFailed] = useState(false);

  useEffect(() => {
    setImgFailed(false);
  }, [coverUrl]);

  if (!coverUrl || imgFailed) {
    return null;
  }

  return (
    <div
      ref={ref}
      data-testid="book-cover-page"
      className="relative w-full min-h-[360px] sm:min-h-[480px] rounded-[24px] overflow-hidden border border-[#0369a1]/10 dark:border-white/10 bg-white dark:bg-slate-900 shadow-xl flex items-center justify-center py-7 px-5 sm:py-10 sm:px-8"
    >
      {/* Blurred ambient backdrop derived from the book's own cover */}
      <img
        src={coverUrl}
        alt=""
        aria-hidden="true"
        draggable={false}
        loading={priority ? 'eager' : 'lazy'}
        decoding="async"
        className="absolute inset-0 w-full h-full object-cover pointer-events-none select-none scale-[1.22] blur-[40px] saturate-[1.18]"
      />

      {/* Theme-aware radial scrim for balanced contrast on light, dark, and vivid covers */}
      <div
        aria-hidden="true"
        className="absolute inset-0 pointer-events-none dark:hidden"
        style={LIGHT_SCRIM_STYLE}
      />
      <div
        aria-hidden="true"
        className="absolute inset-0 pointer-events-none hidden dark:block"
        style={DARK_SCRIM_STYLE}
      />

      {/* Crisp foreground cover with subtle RTL right-edge spine crease */}
      <div className="relative z-10 w-full flex justify-center">
        <div className="relative rounded-[10px] overflow-hidden w-[min(360px,82%)] shadow-[-10px_20px_42px_rgba(15,23,42,0.24),-2px_5px_12px_rgba(15,23,42,0.14),0_0_0_1px_rgba(15,23,42,0.08)] dark:shadow-[-12px_24px_48px_rgba(0,0,0,0.55),-2px_6px_14px_rgba(0,0,0,0.38),0_0_0_1px_rgba(255,255,255,0.08)]">
          <img
            src={coverUrl}
            alt={bookTitle || ''}
            draggable={false}
            loading={priority ? 'eager' : 'lazy'}
            fetchPriority={priority ? 'high' : 'auto'}
            decoding="async"
            onError={() => {
              setImgFailed(true);
              onImageError?.();
            }}
            className="block w-full h-auto object-contain select-none"
          />
          <div
            aria-hidden="true"
            className="absolute inset-0 pointer-events-none rounded-[inherit]"
            style={SPINE_OVERLAY_STYLE}
          />
        </div>
      </div>
    </div>
  );
});

BookCoverPage.displayName = 'BookCoverPage';
