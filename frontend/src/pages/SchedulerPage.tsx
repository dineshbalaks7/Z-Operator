import React, { useEffect, useState } from 'react';
import { CalendarClock, Plus, Pause, Play, Trash2, History, Zap } from 'lucide-react';
import type { ScheduleRecord, Workflow } from '../types/api';
import { api } from '../lib/api';
import { Button, Drawer, EmptyState, Input, LoadingBar, Modal, Select, SkeletonRows, StatusBadge } from '../components/ui/Glass';
import { useToast } from '../context/ToastContext';

export function SchedulerPage({ workflows }: { workflows: Workflow[] }) {
  const toast = useToast();
  const [schedules, setSchedules] = useState<ScheduleRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [name, setName] = useState('Hourly CRM Check');
  const [wfId, setWfId] = useState(workflows[0]?.id || '');
  const [stype, setStype] = useState('interval');
  const [intervalMins, setIntervalMins] = useState(60);
  const [tz, setTz] = useState(() => Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC');
  const [authRecurring, setAuthRecurring] = useState(false);
  const [deliveryChannel, setDeliveryChannel] = useState<'none' | 'email' | 'whatsapp'>('none');
  const [selectedRecipients, setSelectedRecipients] = useState<string[]>([]);
  const teamContacts: Array<{ id: string; name: string; role: string; email: string; whatsapp: string }> = (() => {
    try {
      const saved = localStorage.getItem('zop_team_contacts');
      return saved ? JSON.parse(saved) : [];
    } catch {
      return [];
    }
  })();

  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyTitle, setHistoryTitle] = useState('');
  const [historyItems, setHistoryItems] = useState<any[]>([]);

  const load = async () => {
    setLoading(true);
    try {
      setSchedules(await api.listSchedules());
    } catch (err: any) {
      toast.push('Failed to load schedules', 'error', err?.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleCreate = async () => {
    if (!wfId) return;
    setCreating(true);
    try {
      await api.createSchedule({
        workflow_id: wfId,
        name: name.trim(),
        schedule_type: stype,
        interval_minutes: stype === 'interval' ? intervalMins : undefined,
        timezone: tz,
        authorize_recurring: authRecurring || deliveryChannel !== 'none',
        parameters:
          deliveryChannel !== 'none' && selectedRecipients.length > 0
            ? {
                auto_deliver: true,
                delivery_channel: deliveryChannel,
                recipients: selectedRecipients,
              }
            : {},
      });
      toast.push('Schedule created', 'success');
      setSelectedRecipients([]);
      setDeliveryChannel('none');
      setCreateOpen(false);
      await load();
    } catch (err: any) {
      toast.push('Could not create schedule', 'error', err?.message);
    } finally {
      setCreating(false);
    }
  };

  const runScheduleNow = async (s: ScheduleRecord) => {
    setBusyId(s.id);
    try {
      const res = await api.runScheduleNow(s.id);
      const detail = res.savings?.label || `${res.llm_tokens_used} LLM tokens used.`;
      toast.push(
        `Schedule run ${res.status}`,
        res.status === 'completed' ? 'success' : 'error',
        res.error_message || detail,
      );
      await load();
    } catch (err: any) {
      toast.push('Schedule run failed', 'error', err?.message);
    } finally {
      setBusyId(null);
    }
  };

  const runScheduleAction = async (id: string, fn: () => Promise<unknown>) => {
    setBusyId(id);
    try {
      await fn();
      await load();
    } catch (err: any) {
      toast.push('Schedule action failed', 'error', err?.message);
    } finally {
      setBusyId(null);
    }
  };

  const openHistory = async (s: ScheduleRecord) => {
    setHistoryTitle(s.name);
    setHistoryOpen(true);
    setHistoryLoading(true);
    try {
      setHistoryItems(await api.scheduleHistory(s.id));
    } catch {
      setHistoryItems([]);
    } finally {
      setHistoryLoading(false);
    }
  };

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-hidden">
      <div className="glass-panel rounded-2xl px-5 py-3.5 flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div>
          <h1 className="heading-page text-[20px]">Scheduler</h1>
          <p className="text-[12.5px] text-[var(--text-muted)] mt-0.5">
            Persistent, timezone-aware recurring workflow execution with overlap protection.
          </p>
        </div>
        <Button variant="primary" size="sm" onClick={() => setCreateOpen(true)}>
          <Plus className="h-3.5 w-3.5" />
          New Schedule
        </Button>
      </div>

      <div className="flex-1 min-h-0 glass-panel rounded-2xl overflow-y-auto">
        <LoadingBar active={loading && schedules.length > 0} />
        {loading && schedules.length === 0 ? (
          <SkeletonRows count={3} />
        ) : schedules.filter((s) => s.status !== 'cancelled').length === 0 ? (
          <EmptyState
            icon={CalendarClock}
            title="No schedules configured"
            description="Schedule any validated saved workflow to run daily, weekly, monthly, or at custom intervals."
          />
        ) : (
          <div className="divide-y divide-[var(--border-hairline)]">
            {schedules.filter((s) => s.status !== 'cancelled').map((s) => {
              const wf = workflows.find((w) => w.id === s.workflow_id);
              const isDirectApi = wf?.compiler?.mode === 'zcrm_direct_api';
              return (
              <div key={s.id} className="px-5 py-3.5 flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <p className="text-[13.5px] font-medium truncate">{s.name}</p>
                    <StatusBadge status={s.status} />
                    {isDirectApi && (
                      <span className="inline-flex items-center gap-1 text-[10px] font-medium px-2 py-0.5 rounded-full bg-emerald-500/12 text-emerald-700 dark:text-emerald-300 border border-emerald-500/25">
                        <Zap className="h-2.5 w-2.5" /> Direct API · 0 tok
                      </span>
                    )}
                  </div>
                  <p className="text-[11.5px] text-[var(--text-muted)] mt-0.5 tabular-nums">
                    {wf ? `${wf.name} · ` : ''}
                    {s.schedule_type} · {s.timezone} · Next:{' '}
                    {s.next_run_at ? new Date(s.next_run_at).toLocaleString() : '—'}
                    {s.last_run_at ? ` · Last: ${new Date(s.last_run_at).toLocaleTimeString()}` : ''}
                  </p>
                </div>
                <div className="flex items-center gap-1">
                  <Button variant="primary" size="sm" loading={busyId === s.id} onClick={() => runScheduleNow(s)}>
                    {busyId !== s.id && <Play className="h-3 w-3" />} {busyId === s.id ? 'Running…' : 'Run Now'}
                  </Button>
                  {s.status === 'active' ? (
                    <Button variant="secondary" size="sm" disabled={busyId === s.id} onClick={() => runScheduleAction(s.id, () => api.pauseSchedule(s.id))}>
                      <Pause className="h-3 w-3" /> Pause
                    </Button>
                  ) : s.status === 'paused' ? (
                    <Button variant="secondary" size="sm" disabled={busyId === s.id} onClick={() => runScheduleAction(s.id, () => api.resumeSchedule(s.id))}>
                      <Play className="h-3 w-3" /> Resume
                    </Button>
                  ) : null}
                  <Button variant="ghost" size="icon" className="h-8 w-8" onClick={() => openHistory(s)} aria-label="View history">
                    <History className="h-3.5 w-3.5" />
                  </Button>
                  <Button
                    variant="ghost"
                    size="icon"
                    className="h-8 w-8 text-[var(--status-danger)]"
                    disabled={busyId === s.id}
                    onClick={() => runScheduleAction(s.id, () => api.cancelSchedule(s.id))}
                    aria-label="Cancel schedule"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </div>
              );
            })}
          </div>
        )}
      </div>

      <Modal open={createOpen} onClose={() => setCreateOpen(false)} title="Create Schedule" subtitle="Reference a validated saved workflow">
        <div className="space-y-3.5">
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Schedule name" />
          <Select value={wfId} onChange={(e) => setWfId(e.target.value)}>
            <option value="">Select workflow...</option>
            {workflows.map((w) => <option key={w.id} value={w.id}>{w.name} (v{w.version})</option>)}
          </Select>
          <div className="grid grid-cols-2 gap-2">
            <Select value={stype} onChange={(e) => setStype(e.target.value)}>
              <option value="interval">Interval</option>
              <option value="daily">Daily</option>
              <option value="weekly">Weekly</option>
              <option value="monthly">Monthly</option>
            </Select>
            <Input value={tz} onChange={(e) => setTz(e.target.value)} placeholder="Timezone (e.g. Asia/Kolkata)" />
          </div>
          {stype === 'interval' && (
            <Input type="number" min={1} value={intervalMins} onChange={(e) => setIntervalMins(Number(e.target.value) || 60)} placeholder="Interval minutes" />
          )}
          <div className="space-y-2 pt-2 border-t border-[var(--border-hairline)]">
            <label className="block text-[12px] font-medium text-[var(--text-secondary)]">
              Auto-send report to Team Contacts
            </label>
            <Select
              value={deliveryChannel}
              onChange={(e) => {
                setDeliveryChannel(e.target.value as 'none' | 'email' | 'whatsapp');
                setSelectedRecipients([]);
              }}
            >
              <option value="none">Do not auto-send</option>
              <option value="email">Email (SMTP)</option>
              <option value="whatsapp">WhatsApp</option>
            </Select>
            {deliveryChannel !== 'none' && (
              <div className="flex flex-wrap gap-1.5 pt-1">
                {teamContacts.length === 0 ? (
                  <p className="text-[11.5px] text-[var(--text-muted)]">
                    Add members in Team Contacts first.
                  </p>
                ) : (
                  teamContacts.map((c) => {
                    const addr = deliveryChannel === 'whatsapp' ? c.whatsapp : c.email;
                    if (!addr) return null;
                    const active = selectedRecipients.includes(addr);
                    return (
                      <button
                        key={c.id}
                        type="button"
                        onClick={() =>
                          setSelectedRecipients((prev) =>
                            active ? prev.filter((r) => r !== addr) : [...prev, addr],
                          )
                        }
                        className={`px-2.5 py-1 rounded-full text-[11.5px] font-medium border cursor-pointer transition-colors ${
                          active
                            ? 'bg-[var(--accent)] text-[var(--text-inverted)] border-[var(--accent)]'
                            : 'glass-card text-[var(--text-secondary)] border-[var(--border-hairline)] hover:text-[var(--text-primary)]'
                        }`}
                      >
                        {c.role} · {c.name}
                      </button>
                    );
                  })
                )}
              </div>
            )}
          </div>
          <label className="flex items-center gap-2 text-[12.5px] cursor-pointer">
            <input type="checkbox" checked={authRecurring} onChange={(e) => setAuthRecurring(e.target.checked)} />
            Authorise recurring execution (required for high-risk workflows)
          </label>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="secondary" disabled={creating} onClick={() => setCreateOpen(false)}>Cancel</Button>
            <Button variant="primary" loading={creating} onClick={handleCreate} disabled={!wfId}>
              {creating ? 'Creating…' : 'Create Schedule'}
            </Button>
          </div>
        </div>
      </Modal>

      <Drawer open={historyOpen} onClose={() => setHistoryOpen(false)} title={`History · ${historyTitle}`}>
        {historyLoading ? (
          <SkeletonRows count={3} />
        ) : historyItems.length === 0 ? (
          <p className="text-[12.5px] text-[var(--text-muted)]">No occurrences executed yet.</p>
        ) : (
          <div className="space-y-2">
            {historyItems.map((r) => (
              <div key={r.id} className="surface-card rounded-xl p-3 flex items-center justify-between gap-2">
                <div>
                  <p className="text-[12px] font-mono-code">{r.occurrence_key}</p>
                  <p className="text-[11px] text-[var(--text-muted)]">{new Date(r.started_at).toLocaleString()}</p>
                </div>
                <StatusBadge status={r.status} />
              </div>
            ))}
          </div>
        )}
      </Drawer>
    </div>
  );
}
