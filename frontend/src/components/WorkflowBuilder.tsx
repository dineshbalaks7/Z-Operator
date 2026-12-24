import React, { useEffect, useState } from 'react';
import { api } from '../lib/api';
import type { TaskResponse } from '../types/api';
import { Button, Input, Textarea } from './ui/Glass';
import { useToast } from '../context/ToastContext';

export function WorkflowBuilder({ onSaved, onCancel }: { onSaved: () => void; onCancel?: () => void }) {
  const toast = useToast();
  const [name, setName] = useState('');
  const [instruction, setInstruction] = useState('');
  const [url, setUrl] = useState('');
  const [task, setTask] = useState<TaskResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    const id = sessionStorage.getItem('workflow-builder-task');
    const draft = sessionStorage.getItem('workflow-builder-draft');
    if (draft) { try { const d = JSON.parse(draft); setName(d.name || ''); setInstruction(d.instruction || ''); setUrl(d.url || ''); } catch { /* ignore invalid draft */ } }
    if (id) api.getTask(id).then(setTask).catch(() => sessionStorage.removeItem('workflow-builder-task'));
  }, []);
  useEffect(() => {
    if (!task || ['completed', 'failed', 'cancelled'].includes(task.status)) return;
    let cancelled = false;
    const timer = setInterval(() => {
      api.getTask(task.id).then(t => { if (!cancelled) setTask(t); }).catch(() => {});
    }, 2000);
    return () => { cancelled = true; clearInterval(timer); };
  }, [task?.id, task?.status]);
  const build = async () => {
    setBusy(true); setSaved(false);
    try {
      const result = await api.createTask({ instruction: instruction.trim(), target_url: url.trim() || undefined, fresh_plan: true });
      setTask(result); sessionStorage.setItem('workflow-builder-task', result.id);
      sessionStorage.setItem('workflow-builder-draft', JSON.stringify({ name, instruction, url }));
    } catch (e: any) { toast.push('Could not build workflow', 'error', e.message); }
    finally { setBusy(false); }
  };
  const save = async () => {
    if (!task) return;
    setBusy(true);
    try {
      await api.promoteTaskToWorkflow(task.id, name.trim(), instruction.trim(), true);
      setSaved(true); sessionStorage.removeItem('workflow-builder-task'); sessionStorage.removeItem('workflow-builder-draft');
      toast.push('Workflow saved', 'success', 'Run it again from My Workflows.'); onSaved();
    } catch (e: any) { toast.push('Could not save workflow', 'error', e.message); }
    finally { setBusy(false); }
  };
  const reset = () => {
    setName('');
    setInstruction('');
    setUrl('');
    setTask(null);
    setSaved(false);
    sessionStorage.removeItem('workflow-builder-task');
    sessionStorage.removeItem('workflow-builder-draft');
    onCancel?.();
  };
  const running = task && ['pending', 'planning', 'running', 'awaiting_approval'].includes(task.status);
  return <div className="space-y-4">
    <p className="text-sm text-[var(--text-muted)]">Describe the task. Z-Operator plans and runs it, then you can save the verified steps for reuse.</p>
    <label className="block text-sm" htmlFor="workflow-name">Workflow name</label>
    <Input id="workflow-name" value={name} onChange={e => setName(e.target.value)} placeholder="View New Leads" />
    <label className="block text-sm" htmlFor="workflow-instruction">What should it do?</label>
    <Textarea id="workflow-instruction" value={instruction} onChange={e => setInstruction(e.target.value)} placeholder="Open Leads and show leads with status New." />
    <details className="text-sm text-[var(--text-muted)]">
      <summary className="cursor-pointer">Website (optional)</summary>
      <div className="space-y-2 mt-2">
        <label className="block" htmlFor="workflow-url">Website URL</label>
        <Input id="workflow-url" value={url} onChange={e => setUrl(e.target.value)} placeholder="http://localhost:5174/leads" />
        <p>Include the website in your request or specify it here. If the destination is unclear, Z-Operator will ask.</p>
      </div>
    </details>
    <div className="flex items-center gap-2">
      <Button onClick={build} disabled={busy || !!running || instruction.trim().length < 3}>Build &amp; Run</Button>
      <Button variant="secondary" type="button" onClick={reset} disabled={busy}>Cancel</Button>
    </div>
    {task && <div className="space-y-2 text-sm" role="status">
      <p>Run status: {task.status.replace(/_/g, ' ')}</p>
      {task.status === 'awaiting_approval' && <p>Approve this run in Approval Inbox, then return here to save it.</p>}
      {task.clarification_question && <p>{task.clarification_question} Start a new run with the missing details.</p>}
      {task.error_message && <p className="text-[var(--status-danger)]">{task.error_message}</p>}
      {task.plan_json?.steps?.length > 0 && <details><summary>Review planned steps</summary><ol className="list-decimal pl-5">{task.plan_json?.steps?.map((s: any, i: number) => <li key={i}>{s.description || s.action_type}</li>)}</ol></details>}
      <Button onClick={save} disabled={busy || saved || name.trim().length < 2 || task.status !== 'completed' || !task.verification_json?.verified}>{saved ? 'Saved' : 'Save Workflow'}</Button>
    </div>}
  </div>;
}
