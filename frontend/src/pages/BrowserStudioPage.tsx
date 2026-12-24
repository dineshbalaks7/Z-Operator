import React, { useEffect, useState } from 'react';
import { Globe, Plus, Trash2, RefreshCw } from 'lucide-react';
import type { BrowserSession, TaskResponse, TaskReview } from '../types/api';
import { api } from '../lib/api';
import { BrowserPreviewPane } from '../components/BrowserPreviewPane';
import { Button, EmptyState, Input, Modal, SkeletonRows, StatusBadge } from '../components/ui/Glass';
import { useToast } from '../context/ToastContext';

export function BrowserStudioPage() {
  const toast = useToast();
  const [sessions, setSessions] = useState<BrowserSession[]>([]);
  const [tasks, setTasks] = useState<TaskResponse[]>([]);
  const [selectedTask, setSelectedTask] = useState<TaskResponse | null>(null);
  const [review, setReview] = useState<TaskReview | null>(null);
  const [loading, setLoading] = useState(true);
  const [createOpen, setCreateOpen] = useState(false);
  const [name, setName] = useState('crm-session');
  const [headless, setHeadless] = useState(true);

  const loadAll = async () => {
    setLoading(true);
    try {
      const [s, t] = await Promise.all([api.listSessions(), api.listTasks(undefined, 15)]);
      setSessions(s);
      setTasks(t);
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
    try {
      setReview(await api.reviewTask(t.id));
    } catch {
      setReview(null);
    }
  };

  const handleCreateSession = async () => {
    try {
      await api.createSession({ name: name.trim() || 'session', headless, persistent: true });
      toast.push('Browser session launched', 'success');
      setCreateOpen(false);
      await loadAll();
    } catch (err: any) {
      toast.push('Session launch failed', 'error', err?.message);
    }
  };

  const handleCloseSession = async (id: string) => {
    try {
      await api.closeSession(id);
      toast.push('Session closed & persisted', 'info');
      await loadAll();
    } catch (err: any) {
      toast.push('Could not close session', 'error', err?.message);
    }
  };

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
          <Button variant="secondary" size="sm" onClick={loadAll}>
            <RefreshCw className="h-3.5 w-3.5" />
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
          <div className="glass-panel rounded-2xl overflow-hidden shrink-0">
            <div className="px-4 py-3 border-b border-[var(--border-hairline)] flex items-center justify-between">
              <span className="heading-section text-[13px]">Active Sessions</span>
              <span className="text-[11px] text-[var(--text-muted)] tabular-nums">{sessions.length}</span>
            </div>
            {loading ? (
              <SkeletonRows count={2} />
            ) : sessions.length === 0 ? (
              <EmptyState
                icon={Globe}
                title="No browser sessions"
                description="Launch an isolated Chromium context or run a task to create one automatically."
              />
            ) : (
              <div className="divide-y divide-[var(--border-hairline)]">
                {sessions.map((s) => (
                  <div key={s.id} className="px-4 py-3 flex items-center justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <p className="text-[13px] font-medium truncate">{s.name}</p>
                        <StatusBadge status={s.status} />
                      </div>
                      <p className="text-[11px] font-mono-code text-[var(--text-muted)] truncate mt-0.5">
                        {s.current_url || (s.headless ? 'Headless · persistent' : 'Headed · persistent')}
                      </p>
                    </div>
                    {s.status === 'active' && (
                      <Button variant="ghost" size="icon" className="h-7 w-7" onClick={() => handleCloseSession(s.id)} aria-label="Close session">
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

        <div className="lg:col-span-8 min-h-[360px] min-w-0">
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
            <Button variant="secondary" onClick={() => setCreateOpen(false)}>Cancel</Button>
            <Button variant="primary" onClick={handleCreateSession}>Launch Session</Button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
