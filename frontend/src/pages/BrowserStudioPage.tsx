import React, { useEffect, useState } from 'react';
import { Globe, Plus, Trash2, RefreshCw } from 'lucide-react';
import type { BrowserSession, BrowserSessionCapacity, TaskResponse, TaskReview } from '../types/api';
import { api } from '../lib/api';
import { BrowserPreviewPane } from '../components/BrowserPreviewPane';
import { Button, EmptyState, Input, LoadingBar, Modal, SkeletonRows, StatusBadge } from '../components/ui/Glass';
import { useToast } from '../context/ToastContext';

type SessionFilter = 'all' | 'live' | 'stale' | 'closed';

function SessionRuntimeBadge({ session }: { session: BrowserSession }) {
  if (session.runtime_state === 'live') {
    return (
      <span
        title="Live Chromium context currently open in server memory"
        className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10.5px] font-medium bg-emerald-500/12 text-emerald-700 border border-emerald-500/25 shrink-0"
      >
        <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
        Live
      </span>
    );
  }
  if (session.runtime_state === 'stale') {
    return (
      <span
        title="Persisted as active in the database, but no live Chromium context is running in memory (e.g. after a restart or failed launch)"
        className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10.5px] font-medium bg-amber-500/12 text-amber-700 border border-amber-500/25 shrink-0"
      >
        Stale (persisted)
      </span>
    );
  }
  if (session.runtime_state === 'closed' || session.status === 'closed') {
    return (
      <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10.5px] font-medium bg-slate-500/10 text-slate-600 border border-slate-400/20 shrink-0">
        Closed
      </span>
    );
  }
  return <StatusBadge status={session.status} />;
}

export function BrowserStudioPage() {
  const toast = useToast();
  const [sessions, setSessions] = useState<BrowserSession[]>([]);
  const [capacity, setCapacity] = useState<BrowserSessionCapacity | null>(null);
  const [sessionFilter, setSessionFilter] = useState<SessionFilter>('all');
  const [tasks, setTasks] = useState<TaskResponse[]>([]);
  const [selectedTask, setSelectedTask] = useState<TaskResponse | null>(null);
  const [review, setReview] = useState<TaskReview | null>(null);
  const [loading, setLoading] = useState(true);
  const [launching, setLaunching] = useState(false);
  const [closingId, setClosingId] = useState<string | null>(null);
  const [evidenceLoading, setEvidenceLoading] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [name, setName] = useState('crm-session');
  const [headless, setHeadless] = useState(true);

  const loadAll = async () => {
    setLoading(true);
    try {
      const [s, t, cap] = await Promise.all([
        api.listSessions(),
        api.listTasks(undefined, 15),
        api.getSessionCapacity().catch(() => null),
      ]);
      setSessions(s);
      setTasks(t);
      setCapacity(cap);
      if (t.length > 0 && !selectedTask) {
        setSelectedTask(t[0]);
        setReview(await api.reviewTask(t[0].id));
      }
    } catch (err: any) {
      toast.push('Failed to load browser sessions', 'error', err?.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const handleSelectTask = async (t: TaskResponse) => {
    setSelectedTask(t);
    setEvidenceLoading(true);
    try {
      setReview(await api.reviewTask(t.id));
    } catch {
      setReview(null);
    } finally {
      setEvidenceLoading(false);
    }
  };

  const handleCreateSession = async () => {
    setLaunching(true);
    try {
      await api.createSession({ name: name.trim() || 'session', headless, persistent: true });
      toast.push('Browser session launched', 'success');
      setCreateOpen(false);
      await loadAll();
    } catch (err: any) {
      toast.push('Session launch failed', 'error', err?.message);
    } finally {
      setLaunching(false);
    }
  };

  const handleCloseSession = async (session: BrowserSession) => {
    setClosingId(session.id);
    try {
      await api.closeSession(session.id);
      toast.push(
        session.runtime_state === 'stale' ? 'Stale session marked closed' : 'Session closed & persisted',
        'info',
      );
      await loadAll();
    } catch (err: any) {
      toast.push('Could not close session', 'error', err?.message);
    } finally {
      setClosingId(null);
    }
  };

  const filteredSessions = sessions.filter((s) => {
    if (sessionFilter === 'all') return true;
    if (sessionFilter === 'live') return s.runtime_state === 'live';
    if (sessionFilter === 'stale') return s.runtime_state === 'stale';
    return s.runtime_state === 'closed' || s.status === 'closed';
  });

  const liveCount = sessions.filter((s) => s.runtime_state === 'live').length;
  const staleCount = capacity ? capacity.stale_active_count : sessions.filter((s) => s.runtime_state === 'stale').length;
  const closedCount = capacity ? capacity.closed_count : sessions.filter((s) => s.runtime_state === 'closed' || s.status === 'closed').length;

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-hidden">
      <div className="glass-panel rounded-2xl px-5 py-3.5 flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div>
          <h1 className="heading-page text-[20px]">Browser Studio</h1>
          <p className="text-[12.5px] text-[var(--text-muted)] mt-0.5">
            Manage isolated Playwright Chromium sessions and inspect real captured execution evidence.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="secondary" size="sm" disabled={loading} onClick={loadAll}>
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
          <Button variant="primary" size="sm" onClick={() => setCreateOpen(true)}>
            <Plus className="h-3.5 w-3.5" />
            New Session
          </Button>
        </div>
      </div>

      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-3 overflow-hidden">
        <div className="lg:col-span-4 flex flex-col gap-3 min-h-0 overflow-y-auto">
          <div className="glass-panel rounded-2xl overflow-hidden shrink-0 flex flex-col max-h-[55%]">
            <div className="px-4 py-3 border-b border-[var(--border-hairline)] space-y-2 shrink-0">
              <div className="flex items-center justify-between gap-2">
                <span className="heading-section text-[13px]">Browser Sessions</span>
                <span className="text-[11px] text-[var(--text-muted)] tabular-nums">
                  {capacity
                    ? `${capacity.total_live_sessions} / ${capacity.max_sessions} live`
                    : `${sessions.length} persisted`}
                </span>
              </div>
              {capacity ? (
                <div className="text-[11px] text-[var(--text-muted)] flex flex-wrap gap-x-2 gap-y-0.5 tabular-nums">
                  <span>You: {capacity.own_live_sessions} live</span>
                  <span>· Others: {capacity.other_live_sessions} live</span>
                  <span>· Free: {capacity.available_slots}</span>
                  <span>· Stale DB: {capacity.stale_active_count}</span>
                </div>
              ) : (
                <p className="text-[11px] text-[var(--text-muted)]">
                  Persisted history only — restart backend to inspect live in-memory capacity.
                </p>
              )}
              <div className="flex items-center gap-1 pt-0.5">
                {(
                  [
                    ['all', `All (${sessions.length})`],
                    ['live', `Live (${liveCount})`],
                    ['stale', `Stale (${staleCount})`],
                    ['closed', `Closed (${closedCount})`],
                  ] as const
                ).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setSessionFilter(key)}
                    className={`px-2 py-0.5 rounded-md text-[10.5px] font-medium cursor-pointer transition-colors ${
                      sessionFilter === key
                        ? 'bg-[var(--accent-soft)] text-[var(--text-primary)]'
                        : 'text-[var(--text-muted)] hover:bg-[var(--surface-hover)]'
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
            {loading ? (
              <SkeletonRows count={2} />
            ) : filteredSessions.length === 0 ? (
              <EmptyState
                icon={Globe}
                title={sessions.length === 0 ? 'No browser sessions' : `No ${sessionFilter} sessions`}
                description={
                  sessions.length === 0
                    ? 'Launch an isolated Chromium context or run a task to create one automatically.'
                    : 'Switch filters to inspect other persisted session records.'
                }
              />
            ) : (
              <div className="divide-y divide-[var(--border-hairline)] overflow-y-auto">
                {filteredSessions.map((s) => (
                  <div key={s.id} className="px-4 py-3 flex items-center justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <p className="text-[13px] font-medium truncate">{s.name}</p>
                        <SessionRuntimeBadge session={s} />
                      </div>
                      <p className="text-[11px] font-mono-code text-[var(--text-muted)] truncate mt-0.5">
                        {s.current_url || (s.headless ? 'Headless · persistent' : 'Headed · persistent')}
                      </p>
                    </div>
                    {s.status === 'active' && (
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-7 w-7 shrink-0"
                        loading={closingId === s.id}
                        onClick={() => handleCloseSession(s)}
                        aria-label={s.runtime_state === 'stale' ? 'Mark stale session closed' : 'Close session'}
                        title={s.runtime_state === 'stale' ? 'Mark stale record closed' : 'Close live session'}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="glass-panel rounded-2xl overflow-hidden flex-1 min-h-[200px] flex flex-col">
            <div className="px-4 py-3 border-b border-[var(--border-hairline)]">
              <span className="heading-section text-[13px]">Recent Execution Evidence</span>
            </div>
            <div className="flex-1 overflow-y-auto divide-y divide-[var(--border-hairline)]">
              {tasks.length === 0 ? (
                <p className="text-[12.5px] text-[var(--text-muted)] p-5 text-center">No task evidence yet.</p>
              ) : (
                tasks.map((t) => (
                  <button
                    key={t.id}
                    onClick={() => handleSelectTask(t)}
                    className={`w-full px-4 py-2.5 text-left hover:bg-[var(--surface-hover)] cursor-pointer flex items-center justify-between gap-2 ${
                      selectedTask?.id === t.id ? 'bg-[var(--accent-soft)]' : ''
                    }`}
                  >
                    <span className="text-[12.5px] font-medium truncate">{t.instruction}</span>
                    <StatusBadge status={t.status} />
                  </button>
                ))
              )}
            </div>
          </div>
        </div>

        <div className="lg:col-span-8 min-h-[360px] min-w-0 flex flex-col">
          <LoadingBar active={evidenceLoading} />
          <BrowserPreviewPane
            task={selectedTask}
            screenshots={review?.screenshots || []}
            liveUrl={review?.extractions?.[0]?.source_url || selectedTask?.target_url}
            onRefresh={selectedTask ? () => handleSelectTask(selectedTask) : undefined}
          />
        </div>
      </div>

      <Modal open={createOpen} onClose={() => setCreateOpen(false)} title="Launch Browser Session" subtitle="Isolated persistent Playwright Chromium profile">
        <div className="space-y-4">
          <div className="space-y-1.5">
            <label className="text-[12px] font-medium text-[var(--text-secondary)]">Session Name</label>
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. demo-crm" />
          </div>
          <label className="flex items-center gap-2 text-[13px] cursor-pointer">
            <input type="checkbox" checked={headless} onChange={(e) => setHeadless(e.target.checked)} className="rounded" />
            Run headless
          </label>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="secondary" disabled={launching} onClick={() => setCreateOpen(false)}>Cancel</Button>
            <Button variant="primary" loading={launching} onClick={handleCreateSession}>
              {launching ? 'Launching…' : 'Launch Session'}
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
