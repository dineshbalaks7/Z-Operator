import React, { useCallback, useEffect, useState } from 'react';
import { MotionConfig } from 'framer-motion';
import { ThemeProvider } from './context/ThemeContext';
import { ToastProvider } from './context/ToastContext';
import { AppShell } from './components/AppShell';
import { CommandPalette, type NavRoute } from './components/CommandPalette';
import { AuthGate } from './pages/AuthGate';
import { AskWorkspace } from './pages/AskWorkspace';
import { BrowserStudioPage } from './pages/BrowserStudioPage';
import { WorkflowsPage } from './pages/WorkflowsPage';
import { TeachModePage } from './pages/TeachModePage';
import { BulkOperatorPage } from './pages/BulkOperatorPage';
import { ReportStudioPage } from './pages/ReportStudioPage';
import { SchedulerPage } from './pages/SchedulerPage';
import { RadarPage } from './pages/RadarPage';
import { WebsiteWatcherPage } from './pages/WebsiteWatcherPage';
import { ApprovalInboxPage } from './pages/ApprovalInboxPage';
import { NotificationsPage } from './pages/NotificationsPage';
import { TaskHistoryPage } from './pages/TaskHistoryPage';
import { AnalyticsPage } from './pages/AnalyticsPage';
import { TeamPage } from './pages/TeamPage';
import { SettingsPage } from './pages/SettingsPage';
import type { Workflow } from './types/api';
import { api, clearStoredApiKey, getStoredApiKey } from './lib/api';

function WorkspaceApp() {
  const [apiKey, setApiKey] = useState<string>(() => getStoredApiKey());
  const [route, setRoute] = useState<NavRoute>('ask');
  const [conversationNumber, setConversationNumber] = useState(0);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [backendOnline, setBackendOnline] = useState(true);
  const [pendingApprovals, setPendingApprovals] = useState(0);
  const [unreadNotifications, setUnreadNotifications] = useState(0);
  const [workflows, setWorkflows] = useState<Workflow[]>([]);

  const refreshGlobal = useCallback(async () => {
    try {
      await api.health();
      setBackendOnline(true);
    } catch {
      setBackendOnline(false);
      return;
    }
    if (!apiKey) return;
    try {
      const [approvals, deliveries, notifs, wfs] = await Promise.all([
        api.listApprovals('pending'),
        api.listDeliveries(),
        api.listNotifications(true),
        api.listWorkflows(),
      ]);
      const pendingDeliveries = deliveries.filter((d) => d.approval_status === 'pending').length;
      setPendingApprovals(approvals.length + pendingDeliveries);
      setUnreadNotifications(notifs.length);
      setWorkflows(wfs);
    } catch (err: any) {
      if (err?.status === 401) {
        clearStoredApiKey();
        setApiKey('');
      }
    }
  }, [apiKey]);

  useEffect(() => {
    refreshGlobal();
    const id = window.setInterval(refreshGlobal, 20000);
    return () => window.clearInterval(id);
  }, [refreshGlobal]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  if (!apiKey) {
    return <AuthGate onAuthenticated={(key) => setApiKey(key)} />;
  }

  const handleSignOut = () => {
    clearStoredApiKey();
    setApiKey('');
    setRoute('ask');
  };

  return (
    <>
      <AppShell
        route={route}
        onNavigate={setRoute}
        pendingApprovals={pendingApprovals}
        unreadNotifications={unreadNotifications}
        backendOnline={backendOnline}
        onOpenPalette={() => setPaletteOpen(true)}
        onSignOut={handleSignOut}
      >
        {route === 'ask' && (
          <AskWorkspace
            key={conversationNumber}
            startFresh={conversationNumber > 0}
            onNewConversation={() => setConversationNumber((value) => value + 1)}
            workflows={workflows}
            onApprovalsChanged={refreshGlobal}
            onNavigateToReports={() => setRoute('reports')}
            onNavigateToWorkflows={() => setRoute('workflows')}
          />
        )}
        {route === 'browser' && <BrowserStudioPage />}
        {route === 'workflows' && <WorkflowsPage onChanged={refreshGlobal} />}
        {route === 'teach' && <TeachModePage onWorkflowSaved={refreshGlobal} />}
        {route === 'bulk' && <BulkOperatorPage workflows={workflows} />}
        {route === 'reports' && <ReportStudioPage />}
        {route === 'scheduler' && <SchedulerPage workflows={workflows} />}
        {route === 'radar' && <RadarPage onInvestigate={() => setRoute('ask')} />}
        {route === 'watcher' && <WebsiteWatcherPage workflows={workflows} />}
        {route === 'approvals' && <ApprovalInboxPage onChanged={refreshGlobal} />}
        {route === 'notifications' && <NotificationsPage onNotificationsChanged={refreshGlobal} />}
        {route === 'history' && <TaskHistoryPage />}
        {route === 'analytics' && <AnalyticsPage />}
        {route === 'team' && <TeamPage />}
        {route === 'settings' && <SettingsPage onSignOut={handleSignOut} />}
      </AppShell>

      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} onNavigate={setRoute} />
    </>
  );
}

export default function App() {
  return (
    <MotionConfig reducedMotion="user">
      <ThemeProvider>
        <ToastProvider>
          <WorkspaceApp />
        </ToastProvider>
      </ThemeProvider>
    </MotionConfig>
  );
}
