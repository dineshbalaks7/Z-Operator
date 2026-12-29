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
  ArrowUpRight,
} from 'lucide-react';
import type { CompilerSummary, CompileSuggestion, LocatorProposal, Workflow, WorkflowVersion } from '../types/api';
import { api } from '../lib/api';
import { formatSavingsDuration, formatSavingsUsd } from '../components/SavingsBadge';
import { WorkflowBuilder } from '../components/WorkflowBuilder';
import { Button, Drawer, EmptyState, Input, LoadingBar, Modal, SkeletonRows, StatusBadge, Textarea } from '../components/ui/Glass';
import { useToast } from '../context/ToastContext';

export function WorkflowsPage({ onChanged }: { onChanged?: () => void }) {
  const toast = useToast();
  const [items, setItems] = useState<Workflow[]>([]);
  const [compilerSummary, setCompilerSummary] = useState<CompilerSummary | null>(null);
  const [compilingFp, setCompilingFp] = useState<string | null>(null);
  const [upgradingId, setUpgradingId] = useState<string | null>(null);
  const [busyWfId, setBusyWfId] = useState<string | null>(null);
  const [detailsLoading, setDetailsLoading] = useState(false);
  const [promotingId, setPromotingId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [createOpen, setCreateOpen] = useState(false);
  const [detailWf, setDetailWf] = useState<Workflow | null>(null);
  const [versions, setVersions] = useState<WorkflowVersion[]>([]);
  const [proposals, setProposals] = useState<LocatorProposal[]>([]);

  const load = async () => {
    setLoading(true);
    try {
      const [list, summary] = await Promise.all([
        api.listWorkflows(),
        api.getCompilerSummary(2).catch(() => null),
      ]);
      setItems(list);
      setCompilerSummary(summary);
      onChanged?.();
    } catch (err: any) {
      toast.push('Failed to load workflows', 'error', err?.message);
    } finally {
      setLoading(false);
    }
  };

  const handleCompileSuggestion = async (s: CompileSuggestion) => {
    setCompilingFp(s.prompt_fingerprint);
    try {
      const wf = await api.compileSkill({
        task_id: s.source_task_id,
        name: s.suggested_name,
        upgrade_to_api: true,
      });
      toast.push(
        `Compiled "${wf.name}"`,
        'success',
        wf.compiler?.mode === 'zcrm_direct_api' ? 'Upgraded to Direct REST API (0 tokens).' : 'Zero-AI browser replay ready.',
      );
      await load();
    } catch (err: any) {
      toast.push('Compile failed', 'error', err?.message);
    } finally {
      setCompilingFp(null);
    }
  };

  const handleUpgradeToApi = async (wf: Workflow) => {
    setUpgradingId(wf.id);
    try {
      const upgraded = await api.upgradeWorkflowToApi(wf.id);
      toast.push(
        `Upgraded "${upgraded.name}"`,
        'success',
        wf.compiler?.missing_date_filter
          ? `Restored '${wf.compiler.missing_date_filter}' filter & switched to Direct REST API (0 tokens).`
          : 'Now runs via Direct Z-CRM REST API with 0 tokens.',
      );
      await load();
    } catch (err: any) {
      toast.push('Upgrade failed', 'error', err?.message);
    } finally {
      setUpgradingId(null);
    }
  };

  const handleRepairDateFilter = async (wf: Workflow) => {
    setUpgradingId(wf.id);
    try {
      const fixed = await api.repairWorkflowDateFilter(wf.id);
      toast.push(
        `Repaired "${fixed.name}"`,
        'success',
        `Restored '${wf.compiler?.missing_date_filter}' filter from source task.`,
      );
      await load();
    } catch (err: any) {
      toast.push('Repair failed', 'error', err?.message);
    } finally {
      setUpgradingId(null);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const openDetails = async (wf: Workflow) => {
    setDetailWf(wf);
    setDetailsLoading(true);
    try {
      const [vs, ps] = await Promise.all([api.listWorkflowVersions(wf.id), api.listProposals(wf.id)]);
      setVersions(vs);
      setProposals(ps);
    } catch {
      setVersions([]);
      setProposals([]);
    } finally {
      setDetailsLoading(false);
    }
  };

  const [runWf, setRunWf] = useState<Workflow | null>(null);
  const [runParams, setRunParams] = useState<Record<string, any>>({});
  const [running, setRunning] = useState(false);
  const handleRun = async (wf: Workflow, params: Record<string, any> = {}) => {
    setRunning(true);
    try {
      const res = await api.executeWorkflow(wf.id, params, false);
      const detail = res.plan_json?.savings?.label || `${res.llm_usage.calls_used} LLM calls used.`;
      toast.push(`Workflow ${res.status}`, res.status === 'completed' ? 'success' : 'info', detail);
      setRunWf(null);
      await load();
    } catch (err: any) {
      toast.push('Execution failed', 'error', err?.message);
    } finally { setRunning(false); }
  };

  const handleDuplicate = async (id: string) => {
    setBusyWfId(id);
    try {
      await api.duplicateWorkflow(id);
      toast.push('Workflow duplicated', 'success');
      await load();
    } catch (err: any) {
      toast.push('Duplicate failed', 'error', err?.message);
    } finally {
      setBusyWfId(null);
    }
  };

  const handleDelete = async (id: string) => {
    setBusyWfId(id);
    try {
      await api.deleteWorkflow(id);
      toast.push('Workflow deleted', 'info');
      await load();
    } catch (err: any) {
      toast.push('Delete failed', 'error', err?.message);
    } finally {
      setBusyWfId(null);
    }
  };

  const handlePromote = async (proposalId: string) => {
    setPromotingId(proposalId);
    try {
      await api.promoteProposal(proposalId);
      toast.push('Recovered locator promoted', 'success');
      if (detailWf) await openDetails(detailWf);
      await load();
    } catch (err: any) {
      toast.push('Promotion failed', 'error', err?.message);
    } finally {
      setPromotingId(null);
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

      <div className="flex-1 min-h-0 glass-panel rounded-2xl overflow-y-auto p-4 space-y-4">
        <LoadingBar active={loading && items.length > 0} />
        {compilerSummary && (compilerSummary.total_zero_llm_runs > 0 || compilerSummary.suggestions.length > 0) && (
          <div className="surface-card rounded-2xl p-4 border border-emerald-500/20 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Zap className="h-4 w-4 text-emerald-500" />
                <h2 className="heading-section text-[14px]">Cost-to-Zero Compiler</h2>
                <span className="text-[11px] px-2 py-0.5 rounded-full bg-emerald-500/12 text-emerald-700 dark:text-emerald-300 border border-emerald-500/25 font-medium tabular-nums">
                  {compilerSummary.compiled_skill_count} compiled · {compilerSummary.direct_api_skill_count} Direct API
                </span>
              </div>
              <p className="text-[12px] text-[var(--text-secondary)] tabular-nums">
                Saved <span className="font-semibold text-emerald-600 dark:text-emerald-400">~{formatSavingsUsd(compilerSummary.total_usd_saved)}</span>
                {' · '}
                {compilerSummary.total_tokens_saved.toLocaleString()} tokens
                {' · '}
                {formatSavingsDuration(compilerSummary.total_duration_saved_ms)}
              </p>
            </div>
            {compilerSummary.suggestions.length > 0 && (
              <div className="divide-y divide-[var(--border-hairline)] rounded-xl border border-[var(--border-hairline)] bg-[var(--surface-solid)]/60">
                {compilerSummary.suggestions.slice(0, 4).map((s) => (
                  <div key={s.prompt_fingerprint} className="px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2">
                    <div className="min-w-0 flex-1">
                      <p className="text-[12.5px] font-medium truncate">
                        {s.suggested_name}
                        <span className="ml-2 text-[10.5px] font-normal text-[var(--text-muted)] tabular-nums">
                          Asked {s.repeat_count}×
                        </span>
                      </p>
                      <p className="text-[11px] text-[var(--text-muted)] truncate">{s.savings_preview_label}</p>
                    </div>
                    <Button
                      variant="primary"
                      size="sm"
                      loading={compilingFp === s.prompt_fingerprint}
                      onClick={() => handleCompileSuggestion(s)}
                    >
                      {compilingFp !== s.prompt_fingerprint && <Zap className="h-3 w-3" />}
                      {s.can_upgrade_to_api ? 'Compile (Direct API)' : 'Compile to Zero-AI'}
                    </Button>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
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
                    <div className="flex flex-wrap items-center gap-1.5 mt-1.5">
                      {wf.compiler?.mode === 'zcrm_direct_api' ? (
                        <span className="inline-flex items-center gap-1 text-[10px] font-medium px-2 py-0.5 rounded-full bg-emerald-500/12 text-emerald-700 dark:text-emerald-300 border border-emerald-500/25">
                          <Zap className="h-2.5 w-2.5" /> Direct REST API · 0 tok
                        </span>
                      ) : wf.compiler?.compiled ? (
                        <span className="inline-flex items-center gap-1 text-[10px] font-medium px-2 py-0.5 rounded-full bg-indigo-500/12 text-indigo-700 dark:text-indigo-300 border border-indigo-500/25">
                          <Zap className="h-2.5 w-2.5" /> Zero-AI Skill
                        </span>
                      ) : null}
                      {wf.compiler?.missing_date_filter && (
                        <span className="inline-flex items-center gap-1 text-[10px] font-medium px-2 py-0.5 rounded-full bg-amber-500/12 text-amber-700 dark:text-amber-300 border border-amber-500/25">
                          Missing filter: {wf.compiler.missing_date_filter}
                        </span>
                      )}
                      {wf.compiler && wf.compiler.total_usd_saved > 0 && (
                        <span className="text-[10px] text-[var(--text-muted)] tabular-nums">
                          Saved ~{formatSavingsUsd(wf.compiler.total_usd_saved)}
                          {wf.compiler.total_duration_saved_ms >= 100 ? ` · ${formatSavingsDuration(wf.compiler.total_duration_saved_ms)}` : ''}
                        </span>
                      )}
                    </div>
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
                  <div className="flex items-center gap-1.5">
                    <Button variant="primary" size="sm" loading={running && runWf?.id === wf.id} disabled={running} onClick={() => { if (wf.parameters_schema_json.length) { setRunParams(Object.fromEntries(wf.parameters_schema_json.map(p => [p.name, p.default ?? '']))); setRunWf(wf); } else { setRunWf(wf); void handleRun(wf); } }}>
                      {!(running && runWf?.id === wf.id) && <Play className="h-3 w-3" />}
                      Run
                    </Button>
                    {wf.compiler?.can_upgrade_to_api ? (
                      <Button
                        variant="secondary"
                        size="sm"
                        loading={upgradingId === wf.id}
                        onClick={() => handleUpgradeToApi(wf)}
                        title={
                          wf.compiler.missing_date_filter
                            ? `Restore '${wf.compiler.missing_date_filter}' filter and upgrade to Direct Z-CRM REST API`
                            : 'Upgrade from browser scraping to instant Direct Z-CRM REST API'
                        }
                      >
                        {upgradingId !== wf.id && <ArrowUpRight className="h-3 w-3 text-emerald-500" />}
                        {wf.compiler.missing_date_filter ? 'Repair & API' : 'API'}
                      </Button>
                    ) : wf.compiler?.missing_date_filter ? (
                      <Button
                        variant="secondary"
                        size="sm"
                        loading={upgradingId === wf.id}
                        onClick={() => handleRepairDateFilter(wf)}
                        title={`Restore missing '${wf.compiler.missing_date_filter}' date filter from source task`}
                      >
                        Repair Filter
                      </Button>
                    ) : null}
                  </div>
                  <div className="flex items-center gap-0.5">
                    <Button variant="ghost" size="icon" className="h-7 w-7" onClick={() => openDetails(wf)} title="Versions & proposals" aria-label="View versions">
                      <History className="h-3.5 w-3.5" />
                    </Button>
                    <Button variant="ghost" size="icon" className="h-7 w-7" loading={busyWfId === wf.id} onClick={() => handleDuplicate(wf.id)} title="Duplicate" aria-label="Duplicate workflow">
                      <Copy className="h-3.5 w-3.5" />
                    </Button>
                    <Button variant="ghost" size="icon" className="h-7 w-7 text-[var(--status-danger)]" loading={busyWfId === wf.id} onClick={() => handleDelete(wf.id)} title="Delete" aria-label="Delete workflow">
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
          <Button type="submit" variant="primary" loading={running}>
            {running ? 'Running…' : 'Run Workflow'}
          </Button>
        </form>
      </Modal>

      <Drawer
        open={Boolean(detailWf)}
        onClose={() => setDetailWf(null)}
        title={detailWf?.name || 'Workflow Details'}
        subtitle={detailWf ? `Version ${detailWf.version} · ${detailWf.actions_json.length} actions` : ''}
      >
        {detailsLoading ? (
          <SkeletonRows count={4} />
        ) : (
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
                      <Button variant="primary" size="sm" loading={promotingId === p.id} onClick={() => handlePromote(p.id)}>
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
        )}
      </Drawer>
    </div>
  );
}
