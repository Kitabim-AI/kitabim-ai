import React, { useEffect } from 'react';
import { AdminTabs } from './components/admin/AdminTabs';
import { AdminView } from './components/admin/AdminView';
import { ChunkInspectorView } from './components/admin/chunks/ChunkInspectorView';
import { ChatInterface } from './components/chat/ChatInterface';
import { Shell } from './components/layout/Shell';
import { HomeView } from './components/library/HomeView';
import { LibraryView } from './components/library/LibraryView';
import JoinUsView from './components/pages/JoinUsView';
import { ReaderView } from './components/reader/ReaderView';
import { SpellCheckView } from './components/spell-check';
import { AppProvider, useAppContext } from './context/AppContext';
import { ThemeProvider } from './context/ThemeContext';
import { useAuth, useIsEditor } from './hooks/useAuth';
import { useUyghurInput } from './hooks/useUyghurInput';
import { PersistenceService } from './services/persistenceService';
import { GraphView } from './components/graph/GraphView';
import { NotificationProvider, useNotification } from './context/NotificationContext';
import { useI18n } from './i18n/I18nContext';
import DictionaryView from './components/pages/DictionaryView';
import QuranView from './components/pages/QuranView';

const AppContent: React.FC = () => {
  const {
    view,
    selectedBook,
    setSelectedBook,
    books,
    totalReady,
    chat,
    refreshLibrary,
    setView,
    previousView
  } = useAppContext();

  const { isAuthenticated, isLoading: authLoading, errorCode, clearError } = useAuth();
  const isEditor = useIsEditor();
  const { t, language } = useI18n();
  const { addNotification } = useNotification();

  useUyghurInput(language);

  // Surface OAuth callback / signup gate errors in the active UI language
  useEffect(() => {
    if (!errorCode) return;
    addNotification(t(`auth.errors.${errorCode}`), 'error');
    clearError();
  }, [errorCode, addNotification, clearError, t]);

  // Unified Route Guard
  useEffect(() => {
    const handleGuard = () => {
      if (authLoading) return;
      const protectedViews = ['admin', 'spell-check', 'chunk-inspector'];
      if (protectedViews.includes(view) && !isEditor) {
        console.warn(`Unauthorized access attempt to ${view}. Redirecting to home.`);
        setView('home');
      }
    };
    handleGuard();
    // Return nothing explicitly
    return undefined;
  }, [view, isEditor, authLoading, setView]);

  // Polling for processing books
  useEffect(() => {
    const runPolling = () => {
      const isProcessing = (s?: string) => s === 'ocr_processing' || s === 'indexing' || s === 'ocr_done';
      const hasProcessing = selectedBook?.pages?.some(
        r => r.status === 'pending' || isProcessing(r.status)
      );
      const shouldPoll = view === 'admin' && selectedBook && (isProcessing(selectedBook.status) || hasProcessing);

      if (!shouldPoll) return null;

      let cancelled = false;
      const interval = setInterval(async () => {
        try {
          const fresh = await PersistenceService.getBookById(selectedBook.id);
          if (!cancelled && fresh) setSelectedBook(fresh);
        } catch (e) {
          console.error("Polling failed", e);
        }
      }, 30000);

      return () => {
        cancelled = true;
        clearInterval(interval);
      };
    };

    const cleanup = runPolling();
    return cleanup || undefined;
  }, [view, selectedBook?.id, selectedBook?.status, setSelectedBook]);

  // Auth Loading Shield
  if (authLoading && (view === 'admin' || view === 'spell-check' || view === 'chunk-inspector')) {
    return (
      <div className="fixed inset-0 flex items-center justify-center bg-white z-[999]">
        <div className="w-12 h-12 border-4 border-[#0369a1]/10 border-t-[#0369a1] rounded-full animate-spin"></div>
      </div>
    );
  }

  // Determine authorized content
  const isAuthorizedToView = !(['admin', 'spell-check', 'chunk-inspector'].includes(view)) || isEditor;

  // Keep HomeView mounted (just hidden) while the reader or chunk-inspector is open on top of it
  const showHome = view === 'home';
  const keepHomeMounted = showHome || ((view === 'reader' || view === 'chunk-inspector') && previousView === 'home');

  return (
    <Shell>
      {keepHomeMounted && <div className={showHome ? 'contents' : 'hidden'}><HomeView /></div>}
      {view === 'library' && <LibraryView />}
      {view === 'graph' && <GraphView />}
      
      {/* Protected Views - Strictly Conditional */}
      {view === 'admin' && isAuthorizedToView && (
        <AdminTabs bookManagementPanel={<AdminView />} />
      )}
      {view === 'chunk-inspector' && isAuthorizedToView && selectedBook && (
        <ChunkInspectorView />
      )}
      {view === 'spell-check' && isAuthorizedToView && (
        <SpellCheckView />
      )}

      {view === 'reader' && selectedBook && <ReaderView />}
      {view === 'global-chat' && (
        <ChatInterface
          type="global"
          books={books}
          totalReady={totalReady}
          chatMessages={chat.chatMessages}
          chatInput={chat.chatInput}
          setChatInput={chat.setChatInput}
          onSendMessage={chat.handleSendMessage}
          isChatting={chat.isChatting}
          streamingMessage={chat.streamingMessage}
          streamingPartialResult={chat.streamingPartialResult}
          agentSteps={chat.agentSteps}
          usageStatus={chat.usageStatus}
          chatContainerRef={chat.chatContainerRef}
          selectedCharacterId={chat.selectedCharacterId}
          setSelectedCharacterId={chat.setSelectedCharacterId}
          submitFeedback={chat.submitFeedback}
          conversationId={chat.conversationId}
          conversations={chat.conversations}
          isLoadingConversations={chat.isLoadingConversations}
          isLoadingMessages={chat.isLoadingMessages}
          onSelectConversation={chat.selectConversation}
          onStartNewChat={chat.startNewChat}
          onDeleteConversation={chat.deleteConversation}
        />
      )}
      {view === 'join-us' && <JoinUsView />}
      {view === 'dictionary' && <DictionaryView />}
      {view === 'quran' && <QuranView />}
    </Shell>
  );
};

const App: React.FC = () => {
  return (
    <ThemeProvider>
      <NotificationProvider>
        <AppProvider>
          <AppContent />
        </AppProvider>
      </NotificationProvider>
    </ThemeProvider>
  );
};

export default App;
