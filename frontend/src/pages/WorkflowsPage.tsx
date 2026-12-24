import React, { useEffect, useState } from 'react';
import {
  Workflow as WorkflowIcon,
  Plus,
  Play,
  Copy,
  Trash2,
  History,
  Zap,
  Sparkles,
} from 'lucide-react';
import type { LocatorProposal, Workflow, WorkflowVersion } from '../types/api';
import { api } from '../lib/api';
import { WorkflowBuilder } from '../components/WorkflowBuilder';
import { Button, Drawer, EmptyState, Input, Modal, SkeletonRows, StatusBadge, Textarea } from '../components/ui/Glass';
import { useToast } from '../context/ToastContext';

export function WorkflowsPage({ onChanged }: { onChanged?: () => void }) {
  const toast = useToast();
  const [items, setItems] = useState<Workflow[]>([]);
  const [loading, setLoading] = useState(true);
  const [createOpen, setCreateOpen] = useState(false);
  const [detailWf, setDetailWf] = useState<Workflow | null>(null);
  const [versions, setVersions] = useState<WorkflowVersion[]>([]);
  const [proposals, setProposals] = useState<LocatorProposal[]>([]);

  const load = async () => {
    setLoading(true);
    try {
      const list = await api.listWorkflows();
      setItems(list);
      onChanged?.();
    } catch (err: any) {
      toast.push('Failed to load workflows', 'error', err?.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const openDetails = async (wf: Workflow) => {
    setDetailWf(wf);
    try {
      const [vs, ps] = await Promise.all([api.listWorkflowVersions(wf.id), api.listProposals(wf.id)]);
      setVersions(vs);
      setProposals(ps);
    } catch {
      setVersions([]);
      setProposals([]);
    }
  };

  const [runWf, setRunWf] = useState<Workflow | null>(null);
  const [runParams, setRunParams] = useState<Record<string, any>>({});
  const [running, setRunning] = useState(false);
  const handleRun = async (wf: Workflow, params: Record<string, any> = {}) => {
    setRunning(true);
    try {
      const res = await api.executeWorkflow(wf.id, params, false);
      toast.push(`Workflow ${res.status}`, res.status === 'completed' ? 'success' : 'info', `${res.llm_usage.calls_used} LLM calls used.`);
      setRunWf(null);
      await load();
    } catch (err: any) {
      toast.push('Execution failed', 'error', err?.message);
    } finally { setRunning(false); }
  };

  const handleDuplicate = async (id: string) => {
    try {
      await api.duplicateWorkflow(id);
      toast.push('Workflow duplicated', 'success');
      await load();
    } catch (err: any) {
      toast.push('Duplicate failed', 'error', err?.message);
    }
  };

  const handleDelete = async (id: string) => {
    try {
      await api.deleteWorkflow(id);
      toast.push('Workflow deleted', 'info');
      await load();
    } catch (err: any) {
      toast.push('Delete failed', 'error', err?.message);
    }
  };

  const handlePromote = async (proposalId: string) => {
    try {
      await api.promoteProposal(proposalId);
      toast.push('Recovered locator promoted', 'success');
      if (detailWf) await openDetails(detailWf);
      await load();
    } catch (err: any) {
      toast.push('Promotion failed', 'error', err?.message);
    }
  };

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-hidden">
      <div className="glass-panel rounded-2xl px-5 py-3.5 flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div>
          <h1 className="heading-page text-[20px]">My Workflows</h1>
          <p className="text-[12.5px] text-[var(--text-muted)] mt-0.5">
            Reusable parameterised automations with version history, zero-AI replay, and self-healing proposals.
          </p>
        </div>
        <Button variant="primary" size="sm" onClick={() => setCreateOpen(true)}>
          <Plus className="h-3.5 w-3.5" />
          Create Workflow with AI
        </Button>
      </div>

      <div className="flex-1 min-h-0 glass-panel rounded-2xl overflow-y-auto p-4">
        {loading ? (
          <SkeletonRows count={4} />
        ) : items.length === 0 ? (
          <EmptyState
            icon={WorkflowIcon}
            title="No saved workflows yet"
            description="Describe a task to build and run it, then save the verified steps for reuse."
            action={<Button variant="primary" size="sm" onClick={() => setCreateOpen(true)}><Plus className="h-3.5 w-3.5" /> Create Workflow with AI</Button>}
          />
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
            {items.map((wf) => (
              <div key={wf.id} className="surface-card hover-lift rounded-2xl p-4 flex flex-col gap-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <h3 className="text-[14px] font-semibold tracking-[-0.015em] truncate">{wf.name}</h3>
                    <p className="text-[12px] text-[var(--text-muted)] line-clamp-2 mt-0.5">
                      {wf.description || 'Reusable browser workflow'}
                    </p>
                  </div>
                  <StatusBadge status={wf.risk_level} />
                </div>

                <div className="grid grid-cols-3 gap-2 text-center">
                  <div className="rounded-xl bg-[var(--surface-subtle)] py-1.5 px-2">
                    <p className="text-[10px] text-[var(--text-muted)]">Version</p>
                    <p className="text-[12.5px] font-semibold tabular-nums">v{wf.version}</p>
                  </div>
                  <div className="rounded-xl bg-[var(--surface-subtle)] py-1.5 px-2">
                    <p className="text-[10px] text-[var(--text-muted)]">Runs</p>
                    <p className="text-[12.5px] font-semibold tabular-nums">{wf.total_runs}</p>
                  </div>
                  <div className="rounded-xl bg-[var(--surface-subtle)] py-1.5 px-2">
                    <p className="text-[10px] text-[var(--text-muted)] flex items-center justify-center gap-0.5">
                      <Zap className="h-2.5 w-2.5 text-[var(--status-success)]" /> Zero-AI
                    </p>
                    <p className="text-[12.5px] font-semibold tabular-nums">{wf.zero_llm_runs}</p>
                  </div>
                </div>

                <div className="flex items-center justify-between gap-1.5 pt-2 border-t border-[var(--border-hairline)]">
                  <Button variant="primary" size="sm" disabled={running} onClick={() => { if (wf.parameters_schema_json.length) { setRunParams(Object.fromEntries(wf.parameters_schema_json.map(p => [p.name, p.default ?? '']))); setRunWf(wf); } else { void handleRun(wf); } }}>
                    <Play className="h-3 w-3" />
                    Run
                  </Button>
                  <div className="flex items-center gap-0.5">
                    <Button variant="ghost" size="icon" className="h-7 w-7" onClick={() => openDetails(wf)} title="Versions & proposals" aria-label="View versions">
                      <History className="h-3.5 w-3.5" />
                    </Button>
                    <Button variant="ghost" size="icon" className="h-7 w-7" onClick={() => handleDuplicate(wf.id)} title="Duplicate" aria-label="Duplicate workflow">
                      <Copy className="h-3.5 w-3.5" />
                    </Button>
                    <Button variant="ghost" size="icon" className="h-7 w-7 text-[var(--status-danger)]" onClick={() => handleDelete(wf.id)} title="Delete" aria-label="Delete workflow">
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <Modal
        open={createOpen}
        onClose={() => {
          sessionStorage.removeItem('workflow-builder-task');
          sessionStorage.removeItem('workflow-builder-draft');
          setCreateOpen(false);
        }}
        title="Create Workflow with AI"
        subtitle="Plan once, verify, save and reuse"
      >
        {createOpen && (
          <WorkflowBuilder
            onSaved={() => { setCreateOpen(false); void load(); }}
            onCancel={() => setCreateOpen(false)}
          />
        )}
      </Modal>

      <Modal open={!!runWf} onClose={() => { if (!running) setRunWf(null); }} title="Run Workflow" subtitle="Review the inputs for this run">
        <form className="space-y-3" onSubmit={e => { e.preventDefault(); if (runWf) void handleRun(runWf, runParams); }}>
          {runWf?.parameters_schema_json.map(p => <div key={p.name}>
            <label htmlFor={'run-' + p.name} className="block text-sm mb-1">{p.description || p.name}</label>
            <Input id={'run-' + p.name} type={p.param_type === 'number' ? 'number' : 'text'} required={p.required} value={String(runParams[p.name] ?? '')} onChange={e => setRunParams({ ...runParams, [p.name]: p.param_type === 'number' ? Number(e.target.value) : p.param_type === 'boolean' ? e.target.value === 'true' : e.target.value })} />
          </div>)}
          <Button type="submit" disabled={running}>{running ? 'Running?' : 'Run Workflow'}</Button>
        </form>
      </Modal>

      <Drawer
        open={Boolean(detailWf)}
        onClose={() => setDetailWf(null)}
        title={detailWf?.name || 'Workflow Details'}
        subtitle={detailWf ? `Version ${detailWf.version} · ${detailWf.actions_json.length} actions` : ''}
      >
        <div className="space-y-6">
          <div>
            <p className="label-eyebrow mb-2 flex items-center gap-1.5">
              <Sparkles className="h-3 w-3 text-[var(--accent)]" /> Self-Healed Locator Proposals
            </p>
            {proposals.length === 0 ? (
              <p className="text-[12.5px] text-[var(--text-muted)]">No recovery proposals recorded for this workflow.</p>
            ) : (
              <div className="space-y-2">
                {proposals.map((p) => (
                  <div key={p.id} className="surface-card rounded-xl p-3 space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[12px] font-medium">Step {p.step_index} · {p.recovery_layer}</span>
                      <StatusBadge status={p.status} />
                    </div>
                    <p className="text-[11px] font-mono-code text-[var(--text-muted)] break-all">
                      {p.original_locator} → {p.proposed_locator}
                    </p>
                    {p.status === 'proposed' && (
                      <Button variant="primary" size="sm" onClick={() => handlePromote(p.id)}>
                        Promote to Workflow
                      </Button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          <div>
            <p className="label-eyebrow mb-2">Version History</p>
            <div className="space-y-2">
              {versions.map((v) => (
                <div key={v.id} className="surface-card rounded-xl p-3">
                  <div className="flex items-center justify-between">
                    <span className="text-[13px] font-semibold">v{v.version}</span>
                    <span className="text-[11px] text-[var(--text-muted)]">
                      {new Date(v.created_at).toLocaleString()}
                    </span>
                  </div>
                  <p className="text-[12px] text-[var(--text-secondary)] mt-1">{v.change_note}</p>
                </div>
              ))}
            </div>
          </div>
        </div>
      </Drawer>
    </div>
  );
}
