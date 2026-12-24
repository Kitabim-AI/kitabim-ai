import { BookA, BookOpen, BookOpenCheck, Bot, HeartHandshake, Home, LibraryBig, Menu, Monitor, Moon, Network, RefreshCw, Search, Settings, Sun, Upload, X } from 'lucide-react';
import React, { useEffect, useRef, useState } from 'react';
import { useAppContext } from '../../context/AppContext';
import { useTheme } from '../../context/ThemeContext';
import { useAuth, useIsEditor } from '../../hooks/useAuth';
import { useI18n } from '../../i18n/I18nContext';
import { isLtrLanguage } from '../../i18n/i18n';
import { AuthButton } from '../auth';
import { LanguageSwitcher } from '../common/LanguageSwitcher';

export const Navbar: React.FC = () => {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const { isAuthenticated } = useAuth();
  const isEditor = useIsEditor();
  const { t, dir, language } = useI18n();
  const isEn = isLtrLanguage(language);
  const {
    view,
    previousView,
    setView,
    setSearchQuery,
    isGlobalSearchOpen,
    setIsGlobalSearchOpen,
    homeSearchQuery,
    setHomeSearchQuery,
    bookActions,
    chat,
    setPage,
    isLoading,
    activeTab
  } = useAppContext();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const { theme, setTheme } = useTheme();

  const getThemeIcon = () => {
    if (theme === 'light') {
      return <Sun size={22} className="text-[#0369a1] dark:text-[#38bdf8]" />;
    }
    return <Moon size={22} className="text-[#0369a1] dark:text-[#38bdf8]" />;
  };

  const toggleTheme = () => {
    setTheme(theme === 'light' ? 'dark' : 'light');
  };

  const handleNavClick = (callback: () => void) => {
    callback();
    setMobileMenuOpen(false);
  };

  return (
    <>
      <nav className="fixed top-0 left-0 right-0 px-4 sm:px-6 md:px-8 lg:px-8 xl:px-10 py-1.5 sm:py-2 flex items-center justify-between z-[100] transition-all duration-300" dir={dir}>
        {/* Glass Backdrop - Matching Prototype */}
        <div className="absolute inset-0 bg-white/75 dark:bg-slate-950/75 backdrop-blur-[20px] border-b border-[rgba(255,193,7,0.2)] shadow-[0_4px_30px_rgba(117,197,240,0.1),0_1px_0_rgba(255,255,255,0.8)_inset]"
          style={{ backdropFilter: 'blur(20px) saturate(180%)', WebkitBackdropFilter: 'blur(20px) saturate(180%)' }} />

        {/* Gradient Border at Bottom - Matching Prototype */}
        <div className="absolute -bottom-px left-0 right-0 h-px bg-gradient-to-l from-transparent via-[rgba(255,193,7,0.5)] to-transparent"
          style={{ background: 'linear-gradient(270deg, transparent, rgba(255, 193, 7, 0.5), rgba(156, 39, 176, 0.3), transparent)' }} />

        <div className="relative flex items-center gap-3 sm:gap-4 md:gap-3 lg:gap-4 xl:gap-5">
          <div className="flex items-center h-[48px] gap-2 sm:gap-3 cursor-pointer group transition-transform duration-300 hover:-translate-y-0.5" onClick={() => setView('home')}>
            <div className="flex-shrink-0 w-9 h-9 md:w-11 md:h-11 flex items-center justify-center rounded-xl md:rounded-2xl shadow-[0_4px_20px_rgba(255,193,7,0.4),0_8px_40px_rgba(156,39_176,0.2),inset_0_1px_0_rgba(255,255,255,0.4)] transition-all duration-300 relative overflow-hidden group-hover:shadow-[0_6px_20px_rgba(3,105,161,0.5)] icon-shake"
              style={{
                background: 'linear-gradient(135deg, #FFD54F 0%, #FF9800 50%, #9C27B0 100%)'
              }}>
              <div className="absolute inset-0 opacity-30"
                style={{
                  background: 'repeating-conic-gradient(from 0deg at 50% 50%, transparent 0deg, transparent 10deg, rgba(255, 255, 255, 0.1) 10deg, rgba(255, 255, 255, 0.1) 20deg)'
                }} />
              <BookOpen size={24} className="md:w-7 md:h-7 text-white relative z-10" strokeWidth={2} />
            </div>
            <span dir="ltr" className={`flex items-center font-semibold text-[#1a1a1a] dark:text-[#f8fafc] text-[24px] md:text-[28px] lg:text-[30px] xl:text-[32px] leading-none tracking-tight ${isEn ? 'mt-0' : 'mt-[12px] md:mt-[14px] lg:mt-[15px] xl:mt-[16px]'}`}>
              Kitabim<span className="text-[#0369a1] dark:text-[#38bdf8]">.AI</span>
            </span>
          </div>

          {/* Desktop/Tablet Navigation - hide icons on md, show on lg+ */}
          <div className="hidden lg:flex items-center gap-1">
            <NavButton
              active={view === 'home'}
              onClick={() => setView('home')}
              icon={<Home size={20} strokeWidth={2.5} />}
              label={t('nav.home')}
            />
            <NavButton
              active={view === 'library' || (view === 'reader' && previousView === 'library')}
              onClick={() => { setSearchQuery(''); setView('library'); }}
              icon={<LibraryBig size={20} strokeWidth={2.5} />}
              label={t('nav.library')}
            />
            <NavButton
              active={view === 'global-chat'}
              onClick={() => { setSearchQuery(''); setView('global-chat'); chat.clearChat(); }}
              icon={<Bot size={24} strokeWidth={2.5} />}
              label={t('nav.globalChat')}
            />
            <NavButton
              active={view === 'graph'}
              onClick={() => { setSearchQuery(''); setView('graph'); }}
              icon={<Network size={20} strokeWidth={2.5} />}
              label={t('nav.graph')}
            />
            <NavButton
              active={view === 'dictionary'}
              onClick={() => { setSearchQuery(''); setView('dictionary'); }}
              icon={<BookA size={20} strokeWidth={2.5} />}
              label={t('nav.dictionary')}
            />
            {isEditor && (
              <NavButton
                active={view === 'spell-check'}
                onClick={() => { setSearchQuery(''); setView('spell-check'); }}
                icon={<BookOpenCheck size={20} strokeWidth={2.5} />}
                label={t('nav.spellCheck')}
              />
            )}
            <NavButton
              active={view === 'quran'}
              onClick={() => { setSearchQuery(''); setView('quran'); }}
              icon={<BookOpen size={20} strokeWidth={2.5} />}
              label={t('nav.quran')}
            />
            {isEditor && (
              <NavButton
                active={view === 'admin' || (view === 'reader' && previousView === 'admin')}
                onClick={() => { setSearchQuery(''); setView('admin'); setPage(1); }}
                icon={<Settings size={20} strokeWidth={2.5} />}
                label={t('nav.admin')}
              />
            )}
            <NavButton
              active={view === 'join-us'}
              onClick={() => { setSearchQuery(''); setView('join-us'); }}
              icon={<HeartHandshake size={20} strokeWidth={2.5} />}
              label={t('nav.joinUs')}
            />
          </div>
        </div>

        <div className="relative flex items-center gap-2 lg:gap-3">
          {/* Search Toggle Button */}
          <button
            onClick={() => setIsGlobalSearchOpen(true)}
            className="group relative flex items-center justify-center w-9 h-9 md:w-11 md:h-11 bg-white/50 dark:bg-slate-900/50 backdrop-blur-md border border-[#0369a1]/10 dark:border-[#38bdf8]/10 rounded-xl md:rounded-2xl hover:border-[#0369a1] dark:hover:border-[#38bdf8] hover:bg-[#0369a1]/5 dark:hover:bg-[#38bdf8]/5 transition-all shadow-sm overflow-hidden active:scale-90"
            title={t('library.searchPlaceholder')}
          >
            <Search size={22} className="text-[#0369a1] dark:text-[#38bdf8] group-hover:scale-110 transition-transform" strokeWidth={2.5} />
            <div className="absolute inset-0 bg-gradient-to-tr from-[#0369a1]/0 to-[#0369a1]/10 opacity-0 group-hover:opacity-100 transition-opacity" />
          </button>

          {isEditor && (
            <>
              <button
                onClick={() => fileInputRef.current?.click()}
                disabled={bookActions.isCheckingGlobal}
                title={t('nav.addBook')}
                className="group relative flex items-center justify-center w-9 h-9 md:w-11 md:h-11 bg-white/50 dark:bg-slate-900/50 backdrop-blur-md border border-[#0369a1]/10 dark:border-[#38bdf8]/10 rounded-xl md:rounded-2xl hover:border-[#0369a1] dark:hover:border-[#38bdf8] hover:bg-[#0369a1]/5 dark:hover:bg-[#38bdf8]/5 transition-all shadow-sm overflow-hidden active:scale-90"
                aria-busy={bookActions.isCheckingGlobal}
              >
                {bookActions.isCheckingGlobal ? (
                  <RefreshCw size={22} strokeWidth={2.5} className="text-[#0369a1] dark:text-[#38bdf8] relative z-10 animate-spin" />
                ) : (
                  <Upload size={22} strokeWidth={2.5} className="text-[#0369a1] dark:text-[#38bdf8] relative z-10 group-hover:scale-110 transition-transform" />
                )}
                <div className="absolute inset-0 bg-gradient-to-tr from-[#0369a1]/0 to-[#0369a1]/10 dark:from-[#38bdf8]/0 dark:to-[#38bdf8]/10 opacity-0 group-hover:opacity-100 transition-opacity" />
              </button>
              <input
                type="file"
                ref={fileInputRef}
                onChange={bookActions.handleFileUpload}
                accept="application/pdf,.docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                className="hidden"
              />
            </>
          )}

          {/* Language Switcher */}
          <LanguageSwitcher />

          {/* Theme Toggle Button */}
          <button
            onClick={toggleTheme}
            className="group relative flex items-center justify-center w-9 h-9 md:w-11 md:h-11 bg-white/50 dark:bg-slate-900/50 backdrop-blur-md border border-[#0369a1]/10 dark:border-[#38bdf8]/10 rounded-xl md:rounded-2xl hover:border-[#0369a1] dark:hover:border-[#38bdf8] hover:bg-[#0369a1]/5 dark:hover:bg-[#38bdf8]/5 transition-all shadow-sm overflow-hidden active:scale-90"
            title={theme === 'light' ? t('theme.dark') : t('theme.light')}
          >
            {getThemeIcon()}
            <div className="absolute inset-0 bg-gradient-to-tr from-[#0369a1]/0 to-[#0369a1]/10 opacity-0 group-hover:opacity-100 transition-opacity" />
          </button>
          <div className="hidden sm:block">
            <AuthButton onLogout={() => setView('home')} />
          </div>

          {/* Mobile Menu Button */}
          <button
            data-testid="mobile-menu-toggle"
            onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
            aria-expanded={mobileMenuOpen}
            className="lg:hidden group relative flex items-center justify-center w-9 h-9 md:w-11 md:h-11 bg-white/50 dark:bg-slate-900/50 backdrop-blur-md border border-[#0369a1]/10 dark:border-[#38bdf8]/10 rounded-xl md:rounded-2xl hover:border-[#0369a1] dark:hover:border-[#38bdf8] hover:bg-[#0369a1]/5 dark:hover:bg-[#38bdf8]/5 transition-all shadow-sm overflow-hidden active:scale-90 z-10"
          >
            {mobileMenuOpen ? (
              <X size={22} className="text-[#0369a1] dark:text-[#38bdf8] group-hover:scale-110 transition-transform" strokeWidth={2.5} />
            ) : (
              <Menu size={22} className="text-[#0369a1] dark:text-[#38bdf8] group-hover:scale-110 transition-transform" strokeWidth={2.5} />
            )}
            <div className="absolute inset-0 bg-gradient-to-tr from-[#0369a1]/0 to-[#0369a1]/10 dark:from-[#38bdf8]/0 dark:to-[#38bdf8]/10 opacity-0 group-hover:opacity-100 transition-opacity" />
          </button>
        </div>
      </nav>

      {/* Mobile Menu Overlay */}
      {mobileMenuOpen && (
        <>
          {/* Backdrop */}
          <div
            className="fixed inset-0 bg-black/20 backdrop-blur-sm z-[90] lg:hidden"
            onClick={() => setMobileMenuOpen(false)}
          />

          {/* Menu Panel */}
          <div data-testid="mobile-menu-panel" className="fixed top-[72px] left-0 right-0 max-h-[calc(100dvh-72px)] overflow-y-auto overscroll-contain bg-white/95 dark:bg-slate-900/95 backdrop-blur-2xl border-b border-[#0369a1]/10 dark:border-[#38bdf8]/10 shadow-2xl z-[95] lg:hidden animate-fade-in" dir={dir}>
            <div className="px-4 pt-6 pb-[calc(1.5rem+env(safe-area-inset-bottom))] space-y-2">
              <MobileNavButton
                active={view === 'home'}
                onClick={() => handleNavClick(() => setView('home'))}
                icon={<Home size={20} strokeWidth={2.5} />}
                label={t('nav.home')}
              />
              <MobileNavButton
                active={view === 'library' || (view === 'reader' && previousView === 'library')}
                onClick={() => handleNavClick(() => setView('library'))}
                icon={<LibraryBig size={20} strokeWidth={2.5} />}
                label={t('nav.library')}
              />
              <MobileNavButton
                active={view === 'global-chat'}
                onClick={() => handleNavClick(() => { setView('global-chat'); chat.clearChat(); })}
                icon={<Bot size={24} strokeWidth={2.5} />}
                label={t('nav.globalChat')}
              />
              <MobileNavButton
                active={view === 'graph'}
                onClick={() => handleNavClick(() => setView('graph'))}
                icon={<Network size={20} strokeWidth={2.5} />}
                label={t('nav.graph')}
              />
              <MobileNavButton
                active={view === 'dictionary'}
                onClick={() => handleNavClick(() => setView('dictionary'))}
                icon={<BookA size={20} strokeWidth={2.5} />}
                label={t('nav.dictionary')}
              />
              {isEditor && (
                <MobileNavButton
                  active={view === 'spell-check'}
                  onClick={() => handleNavClick(() => setView('spell-check'))}
                  icon={<BookOpenCheck size={20} strokeWidth={2.5} />}
                  label={t('nav.spellCheck')}
                />
              )}
              <MobileNavButton
                active={view === 'quran'}
                onClick={() => handleNavClick(() => setView('quran'))}
                icon={<BookOpen size={20} strokeWidth={2.5} />}
                label={t('nav.quran')}
              />
              {isEditor && (
                <MobileNavButton
                  active={view === 'admin' || (view === 'reader' && previousView === 'admin')}
                  onClick={() => handleNavClick(() => { setView('admin'); setPage(1); })}
                  icon={<Settings size={20} strokeWidth={2.5} />}
                  label={t('nav.admin')}
                />
              )}
              <MobileNavButton
                active={view === 'join-us'}
                onClick={() => handleNavClick(() => setView('join-us'))}
                icon={<HeartHandshake size={20} strokeWidth={2.5} />}
                label={t('nav.joinUs')}
              />

              {/* Language switcher in mobile menu */}
              <div className="pt-4 border-t border-[#0369a1]/10 dark:border-[#38bdf8]/10">
                <LanguageSwitcher inline onSelect={() => setMobileMenuOpen(false)} />
              </div>

              {/* Auth section in mobile menu */}
              <div className="pt-4 border-t border-[#0369a1]/10 dark:border-[#38bdf8]/10 sm:hidden">
                <AuthButton onLogout={() => { setView('home'); setMobileMenuOpen(false); }} dropdownSide={dir === 'rtl' ? 'right' : 'left'} inline />
              </div>
            </div>
          </div>
        </>
      )}
    </>
  );
};

const NavButton: React.FC<{
  active: boolean;
  onClick: () => void;
  icon: React.ReactNode;
  label: string;
  showIcon?: 'always' | 'lg';
}> = ({ active, onClick, icon, label, showIcon = 'always' }) => {
  const { language } = useI18n();
  const isEn = isLtrLanguage(language);
  return (
  <button
    onClick={onClick}
    title={label}
    className={`relative overflow-hidden px-2 lg:px-2.5 2xl:px-3 h-[36px] md:h-[42px] rounded-xl ${isEn ? 'text-sm' : 'text-sm lg:text-base'} font-normal flex items-center gap-1.5 transition-all duration-300 group shrink-0 ${active
      ? 'text-[#0369a1] dark:text-[#38bdf8] bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 shadow-[inset_0_0_0_1px_rgba(3,105,161,0.2)] dark:shadow-[inset_0_0_0_1px_rgba(56,189,248,0.2)]'
      : 'text-[#64748b] dark:text-slate-400 hover:bg-[#0369a1]/5 dark:hover:bg-[#38bdf8]/5 hover:text-[#0369a1] dark:hover:text-[#38bdf8]'
      }`}
  >
    <div className="flex items-center gap-1.5 relative z-10">
      <span className={`${showIcon === 'lg' ? 'hidden lg:inline-flex' : 'inline-flex'} items-center transition-transform group-hover:scale-110 ${active ? 'text-[#0369a1] dark:text-[#38bdf8]' : ''}`}>
        {icon}
      </span>
      <span className={`transition-all duration-300 whitespace-nowrap ${isEn ? 'mt-0 leading-normal' : 'mt-[3px]'} ${
        // Hide labels on md/lg to save space, show only on xl or larger screens
        'hidden 2xl:inline-flex items-center'
      }`}>
        {label}
      </span>
    </div>
    {active && (
      <div className="absolute inset-0 bg-gradient-to-l from-[#0369a1]/0 via-[#0369a1]/5 to-[#0369a1]/0 animate-shimmer" />
    )}
  </button>
  );
};

const MobileNavButton: React.FC<{
  active: boolean;
  onClick: () => void;
  icon: React.ReactNode;
  label: string;
}> = ({ active, onClick, icon, label }) => (
  <button
    onClick={onClick}
    className={`w-full px-4 py-3 rounded-2xl text-base font-normal flex items-center gap-3 transition-all ${active
      ? 'bg-[#0369a1] dark:bg-[#38bdf8] text-white shadow-lg'
      : 'text-[#4a5568] dark:text-slate-300 hover:bg-[#0369a1]/10 dark:hover:bg-[#38bdf8]/10 hover:text-[#0369a1] dark:hover:text-[#38bdf8]'
      }`}
  >
    {icon}
    {label}
  </button>
);
