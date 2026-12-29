import React, { useEffect, useState } from 'react';
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
} from 'recharts';
import { BarChart3, Zap } from 'lucide-react';
import type { CompilerSummary, CompileSuggestion, LLMStats, RecoveryStats, TaskResponse } from '../types/api';
import { api } from '../lib/api';
import { formatSavingsDuration, formatSavingsUsd } from '../components/SavingsBadge';
import { Button, EmptyState, SkeletonRows } from '../components/ui/Glass';
import { useToast } from '../context/ToastContext';

export function AnalyticsPage() {
  const toast = useToast();
  const [llm, setLlm] = useState<LLMStats | null>(null);
  const [recovery, setRecovery] = useState<RecoveryStats | null>(null);
  const [tasks, setTasks] = useState<TaskResponse[]>([]);
  const [compiler, setCompiler] = useState<CompilerSummary | null>(null);
  const [compilingFp, setCompilingFp] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const loadAll = () =>
    Promise.all([
      api.getLLMStats(),
      api.getRecoveryStats(),
      api.listTasks(undefined, 100),
      api.getCompilerSummary(2).catch(() => null),
    ])
      .then(([l, r, t, c]) => {
        setLlm(l);
        setRecovery(r);
        setTasks(t);
        setCompiler(c);
      })
      .finally(() => setLoading(false));

  useEffect(() => {
    loadAll();
  }, []);

  const handleCompile = async (s: CompileSuggestion) => {
    setCompilingFp(s.prompt_fingerprint);
    try {
      const wf = await api.compileSkill({ task_id: s.source_task_id, name: s.suggested_name, upgrade_to_api: true });
      toast.push(`Compiled "${wf.name}"`, 'success', wf.compiler?.mode === 'zcrm_direct_api' ? 'Direct REST API · 0 tokens' : 'Zero-AI Browser Replay');
      await loadAll();
    } catch (err: any) {
      toast.push('Compile failed', 'error', err?.message);
    } finally {
      setCompilingFp(null);
    }
  };

  if (loading) {
    return (
      <div className="glass-panel rounded-2xl p-4 flex-1">
        <SkeletonRows count={5} />
      </div>
    );
  }

  const statusCounts = tasks.reduce<Record<string, number>>((acc, t) => {
    acc[t.status] = (acc[t.status] || 0) + 1;
    return acc;
  }, {});
  const taskChartData = Object.entries(statusCounts).map(([status, count]) => ({
    name: status.replace(/_/g, ' '),
    count,
  }));

  const recoveryChartData = Object.entries(recovery?.by_layer || {}).map(([layer, count]) => ({
    name: layer.replace(/_/g, ' '),
    count,
  }));

  const zeroAiTasks = tasks.filter((t) => t.llm_usage.calls_used === 0).length;

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-y-auto">
      <div className="glass-panel rounded-2xl px-5 py-3.5 shrink-0">
        <h1 className="heading-page text-[20px]">Analytics</h1>
        <p className="text-[12.5px] text-[var(--text-muted)] mt-0.5">
          Live telemetry from Groq (<span className="font-mono-code">openai/gpt-oss-20b</span>), task executions, and self-healing layers.
        </p>
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 shrink-0">
        <div className="glass-panel rounded-2xl p-4">
          <p className="label-eyebrow mb-1.5">Total Tasks</p>
          <p className="text-[26px] font-semibold tracking-tight tabular-nums">{tasks.length}</p>
        </div>
        <div className="glass-panel rounded-2xl p-4">
          <p className="label-eyebrow mb-1.5 flex items-center gap-1">
            <Zap className="h-3 w-3 text-[var(--status-success)]" /> Zero-AI Tasks
          </p>
          <p className="text-[26px] font-semibold tracking-tight tabular-nums text-[var(--status-success)]">{zeroAiTasks}</p>
        </div>
        <div className="glass-panel rounded-2xl p-4">
          <p className="label-eyebrow mb-1.5">LLM Calls</p>
          <p className="text-[26px] font-semibold tracking-tight tabular-nums">{llm?.total_calls ?? 0}</p>
          <p className="text-[11px] text-[var(--text-muted)] mt-0.5 tabular-nums">{llm?.cache_hits ?? 0} cache hits</p>
        </div>
        <div className="glass-panel rounded-2xl p-4">
          <p className="label-eyebrow mb-1.5">Tokens Used</p>
          <p className="text-[26px] font-semibold tracking-tight tabular-nums">{(llm?.total_tokens ?? 0).toLocaleString()}</p>
          <p className="text-[11px] text-[var(--text-muted)] mt-0.5 tabular-nums">
            {(llm?.tokens_saved_by_cache ?? 0).toLocaleString()} saved
          </p>
        </div>
      </div>

      {compiler && (
        <div className="glass-panel rounded-2xl p-4 space-y-3 shrink-0 border border-emerald-500/20">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="heading-section text-[14px] flex items-center gap-1.5">
                <Zap className="h-4 w-4 text-emerald-500" />
                Cost-to-Zero Compiler Savings
              </h2>
              <p className="text-[12px] text-[var(--text-muted)] mt-0.5">
                Z-Operator gets cheaper, faster, and more deterministic the more you repeat tasks.
              </p>
            </div>
            <div className="flex items-center gap-4 tabular-nums text-[12.5px]">
              <div>
                <p className="label-eyebrow">Compiled</p>
                <p className="font-semibold">{compiler.compiled_skill_count} ({compiler.direct_api_skill_count} API)</p>
              </div>
              <div>
                <p className="label-eyebrow">USD Saved</p>
                <p className="font-semibold text-emerald-600 dark:text-emerald-400">~{formatSavingsUsd(compiler.total_usd_saved)}</p>
              </div>
              <div>
                <p className="label-eyebrow">Time Saved</p>
                <p className="font-semibold">{formatSavingsDuration(compiler.total_duration_saved_ms)}</p>
              </div>
              <div>
                <p className="label-eyebrow">Tokens Saved</p>
                <p className="font-semibold">{compiler.total_tokens_saved.toLocaleString()}</p>
              </div>
            </div>
          </div>
          {compiler.suggestions.length > 0 && (
            <div className="divide-y divide-[var(--border-hairline)] rounded-xl border border-[var(--border-hairline)] bg-[var(--surface-solid)]/60">
              {compiler.suggestions.slice(0, 4).map((s) => (
                <div key={s.prompt_fingerprint} className="px-3.5 py-2 flex flex-wrap items-center justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    <p className="text-[12.5px] font-medium truncate">
                      {s.suggested_name}
                      <span className="ml-2 text-[10.5px] text-[var(--text-muted)] tabular-nums">({s.repeat_count}× in Z-Ask)</span>
                    </p>
                    <p className="text-[11px] text-[var(--text-muted)] truncate">{s.savings_preview_label}</p>
                  </div>
                  <Button
                    variant="primary"
                    size="sm"
                    loading={compilingFp === s.prompt_fingerprint}
                    onClick={() => handleCompile(s)}
                  >
                    {compilingFp !== s.prompt_fingerprint && <Zap className="h-3 w-3" />}
                    {s.can_upgrade_to_api ? 'Upgrade to API' : 'Compile'}
                  </Button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3 flex-1 min-h-[280px]">
        <div className="glass-panel rounded-2xl p-5 flex flex-col">
          <p className="heading-section text-[13.5px] mb-3">Tasks by Status</p>
          {taskChartData.length === 0 ? (
            <EmptyState
              icon={BarChart3}
              title="No task data yet"
              description="Execute tasks to view real status distribution."
            />
          ) : (
            <div className="flex-1 min-h-[220px]">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={taskChartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border-hairline)" vertical={false} />
                  <XAxis dataKey="name" tick={{ fill: 'var(--text-muted)', fontSize: 11 }} axisLine={false} tickLine={false} />
                  <YAxis allowDecimals={false} tick={{ fill: 'var(--text-muted)', fontSize: 11 }} axisLine={false} tickLine={false} />
                  <Tooltip
                    contentStyle={{
                      background: 'var(--surface-solid)',
                      border: '1px solid var(--border-strong)',
                      borderRadius: '12px',
                      fontSize: '12px',
                    }}
                  />
                  <Bar dataKey="count" fill="var(--accent-btn)" radius={[8, 8, 0, 0]} maxBarSize={48} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        <div className="glass-panel rounded-2xl p-5 flex flex-col">
          <p className="heading-section text-[13.5px] mb-3">Self-Healing Recovery Layers</p>
          {recoveryChartData.length === 0 ? (
            <EmptyState
              icon={BarChart3}
              title="No recovery attempts yet"
              description="When a webpage changes selectors, layered recovery statistics will appear here."
            />
          ) : (
            <div className="flex-1 min-h-[220px]">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={recoveryChartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border-hairline)" vertical={false} />
                  <XAxis dataKey="name" tick={{ fill: 'var(--text-muted)', fontSize: 11 }} axisLine={false} tickLine={false} />
                  <YAxis allowDecimals={false} tick={{ fill: 'var(--text-muted)', fontSize: 11 }} axisLine={false} tickLine={false} />
                  <Tooltip
                    contentStyle={{
                      background: 'var(--surface-solid)',
                      border: '1px solid var(--border-strong)',
                      borderRadius: '12px',
                      fontSize: '12px',
                    }}
                  />
                  <Bar dataKey="count" fill="var(--accent-btn)" radius={[8, 8, 0, 0]} maxBarSize={48} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
