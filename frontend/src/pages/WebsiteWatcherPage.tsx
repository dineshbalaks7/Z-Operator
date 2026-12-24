import React, { useEffect, useState } from 'react';
import { Radar, Plus, Pause, Play, Trash2 } from 'lucide-react';
import type { WatcherRecord, Workflow } from '../types/api';
import { api } from '../lib/api';
import { Button, EmptyState, Input, Modal, Select, StatusBadge } from '../components/ui/Glass';
import { useToast } from '../context/ToastContext';

export function WebsiteWatcherPage({ workflows }: { workflows: Workflow[] }) {
  const toast = useToast();
  const [watchers, setWatchers] = useState<WatcherRecord[]>([]);
  const [createOpen, setCreateOpen] = useState(false);
  const [name, setName] = useState('Pending Enquiries Monitor');
  const [targetUrl, setTargetUrl] = useState('http://127.0.0.1:8000/demo-crm/enquiries');
  const [wfId, setWfId] = useState('');
  const [keyField, setKeyField] = useState('ID');
  const [watchFields, setWatchFields] = useState('Status');

  const load = async () => {
    try {
      setWatchers(await api.listWatchers());
    } catch (err: any) {
      toast.push('Failed to load watchers', 'error', err?.message);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleCreate = async () => {
    try {
      await api.createWatcher({
        name: name.trim(),
        target_url: targetUrl.trim(),
        workflow_id: wfId || null,
        key_field: keyField.trim() || 'ID',
        watch_fields: watchFields.split(',').map((f) => f.trim()).filter(Boolean),
        ignore_fields: ['CheckedAt', 'updated_at'],
        threshold_count_delta: 1,
      });
      toast.push('Watcher created', 'success', 'Zero-LLM snapshot diffing enabled.');
      setCreateOpen(false);
      await load();
    } catch (err: any) {
      toast.push('Create failed', 'error', err?.message);
    }
  };

  const handleRun = async (w: WatcherRecord) => {
    try {
      const res = await api.runWatcher(w.id, {});
      toast.push(`Watcher executed (${res.status})`, 'info');
      await load();
    } catch (err: any) {
      toast.push('Watcher run failed', 'error', err?.message);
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
        <Button variant="primary" size="sm" onClick={() => setCreateOpen(true)}>
          <Plus className="h-3.5 w-3.5" />
          New Watcher
        </Button>
      </div>

      <div className="flex-1 min-h-0 glass-panel rounded-2xl overflow-y-auto">
        {watchers.length === 0 ? (
          <EmptyState
            icon={Radar}
            title="No active watchers"
            description="Create a watcher to detect new records, status shifts, and threshold changes deterministically."
          />
        ) : (
          <div className="divide-y divide-[var(--border-hairline)]">
            {watchers.map((w) => (
              <div key={w.id} className="px-5 py-3.5 flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <p className="text-[13.5px] font-medium truncate">{w.name}</p>
                    <StatusBadge status={w.status} />
                  </div>
                  <p className="text-[11.5px] font-mono-code text-[var(--text-muted)] truncate mt-0.5">
                    {w.target_url} · key={w.key_field}
                    {w.last_checked_at ? ` · checked ${new Date(w.last_checked_at).toLocaleString()}` : ''}
                  </p>
                </div>
                <div className="flex items-center gap-1">
                  {w.workflow_id && w.status === 'active' && (
                    <Button variant="primary" size="sm" onClick={() => handleRun(w)}>
                      <Play className="h-3 w-3" /> Check Now
                    </Button>
                  )}
                  {w.status === 'active' ? (
                    <Button variant="ghost" size="icon" className="h-8 w-8" onClick={() => api.pauseWatcher(w.id).then(load)} aria-label="Pause watcher">
                      <Pause className="h-3.5 w-3.5" />
                    </Button>
                  ) : w.status === 'paused' ? (
                    <Button variant="ghost" size="icon" className="h-8 w-8" onClick={() => api.resumeWatcher(w.id).then(load)} aria-label="Resume watcher">
                      <Play className="h-3.5 w-3.5" />
                    </Button>
                  ) : null}
                  <Button variant="ghost" size="icon" className="h-8 w-8 text-[var(--status-danger)]" onClick={() => api.deleteWatcher(w.id).then(load)} aria-label="Delete watcher">
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <Modal open={createOpen} onClose={() => setCreateOpen(false)} title="Create Website Watcher">
        <div className="space-y-3.5">
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Watcher name" />
          <Input value={targetUrl} onChange={(e) => setTargetUrl(e.target.value)} placeholder="Authorised URL" />
          <Select value={wfId} onChange={(e) => setWfId(e.target.value)}>
            <option value="">Optional extraction workflow...</option>
            {workflows.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
          </Select>
          <div className="grid grid-cols-2 gap-2">
            <Input value={keyField} onChange={(e) => setKeyField(e.target.value)} placeholder="Key field (ID)" />
            <Input value={watchFields} onChange={(e) => setWatchFields(e.target.value)} placeholder="Watch fields (Status)" />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="secondary" onClick={() => setCreateOpen(false)}>Cancel</Button>
            <Button variant="primary" onClick={handleCreate}>Create Watcher</Button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
