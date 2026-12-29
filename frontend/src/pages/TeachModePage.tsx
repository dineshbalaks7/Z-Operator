import React, { useEffect, useState } from 'react';
import { CircleDot, Pause, Play, Square, Save, Plus, ShieldCheck } from 'lucide-react';
import type { TeachRecording } from '../types/api';
import { api } from '../lib/api';
import { Button, EmptyState, Input, Select, SkeletonRows, StatusBadge } from '../components/ui/Glass';
import { useToast } from '../context/ToastContext';

export function TeachModePage({ onWorkflowSaved }: { onWorkflowSaved?: () => void }) {
  const toast = useToast();
  const [recordings, setRecordings] = useState<TeachRecording[]>([]);
  const [loading, setLoading] = useState(true);
  const [starting, setStarting] = useState(false);
  const [recordingStep, setRecordingStep] = useState(false);
  const [controlling, setControlling] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [active, setActive] = useState<TeachRecording | null>(null);
  const [name, setName] = useState('CRM Filter Workflow');
  const [startUrl, setStartUrl] = useState('http://127.0.0.1:8000/demo-crm/enquiries');

  const [evType, setEvType] = useState<'navigate' | 'click' | 'input' | 'select'>('select');
  const [evSelector, setEvSelector] = useState('#status-filter');
  const [evLabel, setEvLabel] = useState('Status Filter');
  const [evValue, setEvValue] = useState('Pending');

  const load = async () => {
    setLoading(true);
    try {
      const list = await api.listRecordings();
      setRecordings(list);
      if (active) {
        const refreshed = list.find((r) => r.id === active.id);
        if (refreshed) setActive(refreshed);
      }
    } catch {
      // silent
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleStart = async () => {
    setStarting(true);
    try {
      const rec = await api.startRecording({ name: name.trim() || 'Recording', start_url: startUrl.trim() || undefined });
      setActive(rec);
      toast.push('Recording started', 'success', 'Zero LLM calls required.');
      await load();
    } catch (err: any) {
      toast.push('Failed to start recording', 'error', err?.message);
    } finally {
      setStarting(false);
    }
  };

  const handleAddEvent = async () => {
    if (!active) return;
    setRecordingStep(true);
    try {
      const updated = await api.appendRecordingEvent(active.id, {
        event_type: evType,
        url: startUrl,
        selector: evSelector,
        label: evLabel,
        accessible_name: evLabel,
        role: evType === 'select' ? 'combobox' : evType === 'click' ? 'button' : 'textbox',
        value: evType === 'click' || evType === 'navigate' ? undefined : evValue,
      });
      setActive(updated);
      toast.push('Step recorded', 'success');
    } catch (err: any) {
      toast.push('Could not record step', 'error', err?.message);
    } finally {
      setRecordingStep(false);
    }
  };

  const handleControl = async (action: 'pause' | 'resume' | 'stop') => {
    if (!active) return;
    setControlling(action);
    try {
      const fn = action === 'pause' ? api.pauseRecording : action === 'resume' ? api.resumeRecording : api.stopRecording;
      const updated = await fn(active.id);
      setActive(updated);
      toast.push(`Recording ${updated.status}`, 'info');
      await load();
    } catch (err: any) {
      toast.push('Control failed', 'error', err?.message);
    } finally {
      setControlling(null);
    }
  };

  const handleSave = async () => {
    if (!active) return;
    setSaving(true);
    try {
      const wf = await api.saveRecording(active.id, {
        name: active.name,
        parameterize_inputs: true,
        description: 'Demonstrated in Teach Mode',
      });
      toast.push(`Saved workflow "${wf.name}"`, 'success', 'Ready for zero-AI replay.');
      onWorkflowSaved?.();
      await load();
    } catch (err: any) {
      toast.push('Save failed', 'error', err?.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-hidden">
      <div className="glass-panel rounded-2xl px-5 py-3.5 flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div>
          <h1 className="heading-page text-[20px]">Teach Mode</h1>
          <p className="text-[12.5px] text-[var(--text-muted)] mt-0.5">
            Capture demonstrations and convert them into parameterised, secret-redacted workflows with zero LLM calls.
          </p>
        </div>
        <div className="flex items-center gap-1.5 text-[11px] text-[var(--status-success)] bg-[var(--status-success-soft)] px-2.5 py-1 rounded-full font-medium">
          <ShieldCheck className="h-3.5 w-3.5" />
          Passwords &amp; OTPs never recorded
        </div>
      </div>

      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-3 overflow-hidden">
        <div className="lg:col-span-5 flex flex-col gap-3 overflow-y-auto">
          <div className="glass-panel rounded-2xl p-4 space-y-3">
            <p className="heading-section text-[13px]">Start New Demonstration</p>
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Recording name" />
            <Input value={startUrl} onChange={(e) => setStartUrl(e.target.value)} placeholder="Start URL" />
            <Button variant="primary" size="sm" loading={starting} onClick={handleStart} className="w-full">
              {!starting && <CircleDot className="h-3.5 w-3.5" />}
              {starting ? 'Starting…' : 'Start Recording'}
            </Button>
          </div>

          {active && (
            <div className="glass-panel rounded-2xl p-4 space-y-3">
              <div className="flex items-center justify-between">
                <p className="heading-section text-[13px] truncate">{active.name}</p>
                <StatusBadge status={active.status} />
              </div>
              <div className="flex flex-wrap gap-1.5">
                {active.status === 'recording' && (
                  <Button variant="secondary" size="sm" loading={controlling === 'pause'} disabled={Boolean(controlling)} onClick={() => handleControl('pause')}>
                    {controlling !== 'pause' && <Pause className="h-3 w-3" />} Pause
                  </Button>
                )}
                {active.status === 'paused' && (
                  <Button variant="secondary" size="sm" loading={controlling === 'resume'} disabled={Boolean(controlling)} onClick={() => handleControl('resume')}>
                    {controlling !== 'resume' && <Play className="h-3 w-3" />} Resume
                  </Button>
                )}
                {['recording', 'paused'].includes(active.status) && (
                  <Button variant="danger" size="sm" loading={controlling === 'stop'} disabled={Boolean(controlling)} onClick={() => handleControl('stop')}>
                    {controlling !== 'stop' && <Square className="h-3 w-3" />} Stop
                  </Button>
                )}
                <Button variant="primary" size="sm" loading={saving} onClick={handleSave}>
                  {!saving && <Save className="h-3 w-3" />} {saving ? 'Saving…' : 'Save Workflow'}
                </Button>
              </div>

              {active.status === 'recording' && (
                <div className="pt-3 border-t border-[var(--border-hairline)] space-y-2">
                  <p className="label-eyebrow">Add Demonstrated Step</p>
                  <div className="grid grid-cols-2 gap-2">
                    <Select value={evType} onChange={(e) => setEvType(e.target.value as any)}>
                      <option value="select">Select Option</option>
                      <option value="click">Click</option>
                      <option value="input">Text Input</option>
                      <option value="navigate">Navigate</option>
                    </Select>
                    <Input value={evLabel} onChange={(e) => setEvLabel(e.target.value)} placeholder="Label / name" />
                  </div>
                  <Input value={evSelector} onChange={(e) => setEvSelector(e.target.value)} placeholder="Selector (e.g. #status-filter)" />
                  {(evType === 'select' || evType === 'input') && (
                    <Input value={evValue} onChange={(e) => setEvValue(e.target.value)} placeholder="Value" />
                  )}
                  <Button variant="secondary" size="sm" loading={recordingStep} onClick={handleAddEvent} className="w-full">
                    {!recordingStep && <Plus className="h-3.5 w-3.5" />} {recordingStep ? 'Recording…' : 'Record Step'}
                  </Button>
                </div>
              )}
            </div>
          )}

          <div className="glass-panel rounded-2xl overflow-hidden flex-1 min-h-[160px] flex flex-col">
            <div className="px-4 py-2.5 border-b border-[var(--border-hairline)]">
              <span className="heading-section text-[13px]">Saved Recordings</span>
            </div>
            <div className="flex-1 overflow-y-auto divide-y divide-[var(--border-hairline)]">
              {loading && recordings.length === 0 ? (
                <SkeletonRows count={2} />
              ) : recordings.length === 0 ? (
                <p className="text-[12px] text-[var(--text-muted)] p-4 text-center">No recordings yet.</p>
              ) : (
                recordings.map((r) => (
                  <button
                    key={r.id}
                    onClick={() => setActive(r)}
                    className={`w-full px-4 py-2.5 text-left flex items-center justify-between gap-2 hover:bg-[var(--surface-hover)] cursor-pointer ${
                      active?.id === r.id ? 'bg-[var(--accent-soft)]' : ''
                    }`}
                  >
                    <span className="text-[12.5px] font-medium truncate">{r.name}</span>
                    <StatusBadge status={r.status} />
                  </button>
                ))
              )}
            </div>
          </div>
        </div>

        <div className="lg:col-span-7 glass-panel rounded-2xl flex flex-col overflow-hidden">
          <div className="px-4 py-3 border-b border-[var(--border-hairline)] flex items-center justify-between">
            <span className="heading-section text-[13px]">Converted Workflow Steps</span>
            {active && (
              <span className="text-[11px] text-[var(--text-muted)] tabular-nums">
                {active.converted_actions_json.length} actions · {active.redacted_count} redacted
              </span>
            )}
          </div>
          <div className="flex-1 overflow-y-auto p-4">
            {!active || active.converted_actions_json.length === 0 ? (
              <EmptyState
                icon={CircleDot}
                title="No steps captured yet"
                description="Start a recording and add browser actions. Redundant steps are deduplicated and inputs are automatically parameterised."
              />
            ) : (
              <div className="space-y-2">
                {active.converted_actions_json.map((act, i) => (
                  <div key={i} className="surface-card rounded-xl p-3 flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <p className="text-[13px] font-medium capitalize">
                        {i + 1}. {String(act.action_type).replace(/_/g, ' ')}
                      </p>
                      <p className="text-[11.5px] font-mono-code text-[var(--text-muted)] truncate mt-0.5">
                        {act.target}
                        {act.value !== null && act.value !== undefined ? ` = ${String(act.value)}` : ''}
                      </p>
                    </div>
                    <StatusBadge status={act.risk_level || 'low'} />
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
