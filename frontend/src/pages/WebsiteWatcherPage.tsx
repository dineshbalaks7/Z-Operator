import React, { useEffect, useState } from 'react';
import { Radar, Plus, Pause, Play, Trash2, Zap, Pencil } from 'lucide-react';
import type { WatcherRecord, Workflow } from '../types/api';
import { api } from '../lib/api';
import { Button, EmptyState, Input, LoadingBar, Modal, Select, SkeletonRows, StatusBadge } from '../components/ui/Glass';
import { useToast } from '../context/ToastContext';

export function WebsiteWatcherPage({ workflows }: { workflows: Workflow[] }) {
  const toast = useToast();
  const [watchers, setWatchers] = useState<WatcherRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [editingWatcher, setEditingWatcher] = useState<WatcherRecord | null>(null);
  const [lastResults, setLastResults] = useState<Record<string, { label: string; changed: boolean }>>({});
  const [name, setName] = useState('Pending Enquiries Monitor');
  const [targetUrl, setTargetUrl] = useState('http://127.0.0.1:5174/enquiries');
  const [wfId, setWfId] = useState('');
  const [keyField, setKeyField] = useState('CODE');
  const [watchFields, setWatchFields] = useState('STATUS, PRIORITY');

  const load = async () => {
    setLoading(true);
    try {
      setWatchers(await api.listWatchers());
    } catch (err: any) {
      toast.push('Failed to load watchers', 'error', err?.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const openEdit = (w: WatcherRecord) => {
    setEditingWatcher(w);
    setName(w.name);
    setTargetUrl(w.target_url);
    setWfId(w.workflow_id || '');
    setKeyField(w.key_field);
    setWatchFields((w.watch_fields_json || []).join(', '));
    setCreateOpen(true);
  };

  const handleSave = async () => {
    setCreating(true);
    try {
      const payload = {
        name: name.trim(),
        target_url: targetUrl.trim(),
        workflow_id: wfId || null,
        key_field: keyField.trim() || 'CODE',
        watch_fields: watchFields.split(',').map((f) => f.trim()).filter(Boolean),
        ignore_fields: ['CheckedAt', 'updated_at'],
        threshold_count_delta: 1,
      };
      if (editingWatcher) {
        await api.updateWatcher(editingWatcher.id, payload);
        toast.push('Watcher updated', 'success', 'Linked workflow & snapshot settings saved.');
      } else {
        await api.createWatcher(payload);
        toast.push('Watcher created', 'success', 'Zero-LLM snapshot diffing enabled.');
      }
      setEditingWatcher(null);
      setCreateOpen(false);
      await load();
    } catch (err: any) {
      toast.push(editingWatcher ? 'Update failed' : 'Create failed', 'error', err?.message);
    } finally {
      setCreating(false);
    }
  };

  const handleRun = async (w: WatcherRecord) => {
    setBusyId(w.id);
    try {
      const res = await api.runWatcher(w.id, {});
      if (res.status !== 'completed') {
        toast.push(`Watcher ${res.status}`, 'error', res.error_message || 'Check failed.');
      } else if (res.diff) {
        const d = res.diff;
        const summary = d.is_baseline
          ? `Baseline captured: ${d.count_current} rows`
          : d.changed
            ? `Change detected: +${d.added_keys?.length || 0} / -${d.removed_keys?.length || 0} · ${d.field_changes?.length || 0} field change(s)`
            : `No changes (${d.count_current} rows)`;
        setLastResults((prev) => ({ ...prev, [w.id]: { label: summary, changed: Boolean(d.changed && !d.is_baseline) } }));
        toast.push(summary, d.changed && !d.is_baseline ? 'info' : 'success', res.savings?.label || '0 LLM tokens');
      } else {
        toast.push(`Watcher executed (${res.status})`, 'info');
      }
      await load();
    } catch (err: any) {
      toast.push('Watcher run failed', 'error', err?.message);
    } finally {
      setBusyId(null);
    }
  };

  const runWatcherAction = async (id: string, fn: () => Promise<unknown>) => {
    setBusyId(id);
    try {
      await fn();
      await load();
    } catch (err: any) {
      toast.push('Watcher action failed', 'error', err?.message);
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-hidden">
      <div className="glass-panel rounded-2xl px-5 py-3.5 flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div>
          <h1 className="heading-page text-[20px]">Website Watcher</h1>
          <p className="text-[12.5px] text-[var(--text-muted)] mt-0.5">
            Monitor authorised pages for structured data changes with zero LLM calls.
          </p>
        </div>
        <Button variant="primary" size="sm" onClick={() => { setEditingWatcher(null); setCreateOpen(true); }}>
          <Plus className="h-3.5 w-3.5" />
          New Watcher
        </Button>
      </div>

      <div className="flex-1 min-h-0 glass-panel rounded-2xl overflow-y-auto">
        <LoadingBar active={loading && watchers.length > 0} />
        {loading && watchers.length === 0 ? (
          <SkeletonRows count={3} />
        ) : watchers.filter((w) => w.status !== 'cancelled').length === 0 ? (
          <EmptyState
            icon={Radar}
            title="No active watchers"
            description="Create a watcher to detect new records, status shifts, and threshold changes deterministically."
          />
        ) : (
          <div className="divide-y divide-[var(--border-hairline)]">
            {watchers.filter((w) => w.status !== 'cancelled').map((w) => {
              const wf = workflows.find((item) => item.id === w.workflow_id);
              const isDirectApi = wf?.compiler?.mode === 'zcrm_direct_api';
              const lastRes = lastResults[w.id];
              return (
              <div key={w.id} className="px-5 py-3.5 flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <p className="text-[13.5px] font-medium truncate">{w.name}</p>
                    <StatusBadge status={w.status} />
                    {isDirectApi && (
                      <span className="inline-flex items-center gap-1 text-[10px] font-medium px-2 py-0.5 rounded-full bg-emerald-500/12 text-emerald-700 dark:text-emerald-300 border border-emerald-500/25">
                        <Zap className="h-2.5 w-2.5" /> Direct API · 0 tok
                      </span>
                    )}
                    {lastRes && (
                      <span className={`inline-flex items-center text-[10.5px] font-medium px-2 py-0.5 rounded-full border ${
                        lastRes.changed
                          ? 'bg-amber-500/12 text-amber-700 dark:text-amber-300 border-amber-500/25'
                          : 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 border-emerald-500/20'
                      }`}>
                        {lastRes.label}
                      </span>
                    )}
                  </div>
                  <p className="text-[11.5px] font-mono-code text-[var(--text-muted)] truncate mt-0.5">
                    {w.target_url} · key={w.key_field}
                    {wf ? ` · ${wf.name}` : ' · no workflow linked'}
                    {w.last_checked_at ? ` · checked ${new Date(w.last_checked_at).toLocaleTimeString()}` : ''}
                    {w.last_snapshot_hash ? ` · #${w.last_snapshot_hash.slice(0, 8)}` : ''}
                  </p>
                </div>
                <div className="flex items-center gap-1">
                  {w.workflow_id && w.status === 'active' && (
                    <Button variant="primary" size="sm" loading={busyId === w.id} onClick={() => handleRun(w)}>
                      {busyId !== w.id && <Play className="h-3 w-3" />} {busyId === w.id ? 'Checking…' : 'Check Now'}
                    </Button>
                  )}
                  <Button variant="ghost" size="icon" className="h-8 w-8" onClick={() => openEdit(w)} aria-label="Edit watcher" title="Edit / link workflow">
                    <Pencil className="h-3.5 w-3.5" />
                  </Button>
                  {w.status === 'active' ? (
                    <Button variant="ghost" size="icon" className="h-8 w-8" loading={busyId === w.id} onClick={() => runWatcherAction(w.id, () => api.pauseWatcher(w.id))} aria-label="Pause watcher">
                      <Pause className="h-3.5 w-3.5" />
                    </Button>
                  ) : w.status === 'paused' ? (
                    <Button variant="ghost" size="icon" className="h-8 w-8" loading={busyId === w.id} onClick={() => runWatcherAction(w.id, () => api.resumeWatcher(w.id))} aria-label="Resume watcher">
                      <Play className="h-3.5 w-3.5" />
                    </Button>
                  ) : null}
                  <Button variant="ghost" size="icon" className="h-8 w-8 text-[var(--status-danger)]" loading={busyId === w.id} onClick={() => runWatcherAction(w.id, () => api.deleteWatcher(w.id))} aria-label="Delete watcher">
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </div>
              );
            })}
          </div>
        )}
      </div>

      <Modal open={createOpen} onClose={() => { setCreateOpen(false); setEditingWatcher(null); }} title={editingWatcher ? 'Edit Website Watcher' : 'Create Website Watcher'}>
        <div className="space-y-3.5">
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Watcher name" />
          <Input value={targetUrl} onChange={(e) => setTargetUrl(e.target.value)} placeholder="Authorised URL" />
          <Select value={wfId} onChange={(e) => setWfId(e.target.value)}>
            <option value="">Optional extraction workflow...</option>
            {workflows.map((w) => {
              const hasExtract =
                w.compiler?.mode === 'zcrm_direct_api' ||
                w.actions_json.some((a) =>
                  a.action_type === 'extract_table' || a.action_type === 'paginate_and_extract',
                );
              return (
                <option key={w.id} value={w.id} disabled={!hasExtract}>
                  {w.name}{!hasExtract ? ' (no extraction step)' : w.compiler?.mode === 'zcrm_direct_api' ? ' (Direct API)' : ''}
                </option>
              );
            })}
          </Select>
          <div className="grid grid-cols-2 gap-2">
            <Input value={keyField} onChange={(e) => setKeyField(e.target.value)} placeholder="Key field (ID)" />
            <Input value={watchFields} onChange={(e) => setWatchFields(e.target.value)} placeholder="Watch fields (Status)" />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="secondary" disabled={creating} onClick={() => { setCreateOpen(false); setEditingWatcher(null); }}>Cancel</Button>
            <Button variant="primary" loading={creating} onClick={handleSave}>
              {creating ? 'Saving…' : editingWatcher ? 'Save Changes' : 'Create Watcher'}
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
