import React, { useCallback, useEffect, useState } from 'react';
import { AlertTriangle, ArrowRight, CheckCircle2, RefreshCw, ShieldAlert, TrendingDown } from 'lucide-react';
import type { RadarFinding, RevenueLeakRadarResponse } from '../types/api';
import { api } from '../lib/api';
import { Button, EmptyState, LoadingBar, SkeletonRows } from '../components/ui/Glass';
import { useToast } from '../context/ToastContext';

function severityClasses(sev: RadarFinding['severity']) {
  if (sev === 'critical') {
    return 'bg-rose-500/12 text-rose-700 dark:text-rose-300 border-rose-500/25';
  }
  if (sev === 'warning') {
    return 'bg-amber-500/12 text-amber-700 dark:text-amber-300 border-amber-500/25';
  }
  return 'bg-sky-500/12 text-sky-700 dark:text-sky-300 border-sky-500/25';
}

export function RadarPage({ onInvestigate }: { onInvestigate: () => void }) {
  const toast = useToast();
  const [staleDays, setStaleDays] = useState(7);
  const [data, setData] = useState<RevenueLeakRadarResponse | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async (days: number) => {
    setLoading(true);
    try {
      const res = await api.getRevenueLeakRadar(days);
      setData(res);
    } catch (err: any) {
      toast.push('Failed to load Revenue Leak Radar', 'error', err?.message);
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    load(staleDays);
  }, [load, staleDays]);

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-hidden">
      <div className="glass-panel rounded-2xl px-5 py-3.5 flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div>
          <h1 className="heading-page text-[20px] flex items-center gap-2">
            <TrendingDown className="h-5 w-5 text-rose-500" />
            Revenue Leak Radar
          </h1>
          <p className="text-[12.5px] text-[var(--text-muted)] mt-0.5">
            Proactively detects stale deals, unassigned high-priority enquiries, overdue follow-ups, stalled quotes, and duplicates.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <div className="flex items-center gap-1 bg-[var(--surface-subtle)] border border-[var(--border-hairline)] rounded-xl p-0.5">
            {[7, 14, 30].map((d) => (
              <button
                key={d}
                type="button"
                onClick={() => setStaleDays(d)}
                className={`px-2.5 py-1 rounded-lg text-[11.5px] font-medium cursor-pointer transition-colors ${
                  staleDays === d
                    ? 'bg-[var(--surface-solid)] text-[var(--text-primary)] shadow-[var(--shadow-subtle)]'
                    : 'text-[var(--text-muted)] hover:text-[var(--text-primary)]'
                }`}
              >
                {d}d
              </button>
            ))}
          </div>
          <Button variant="secondary" size="sm" onClick={() => load(staleDays)} disabled={loading}>
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            Scan Now
          </Button>
        </div>
      </div>

      {/* KPI Summary */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 shrink-0">
        <div className="glass-panel rounded-2xl px-4 py-3.5">
          <p className="label-eyebrow">Value at Risk</p>
          <p className="text-[24px] font-semibold tracking-tight tabular-nums mt-1 text-rose-600 dark:text-rose-400">
            ${(data?.total_amount_at_risk || 0).toLocaleString()}
          </p>
        </div>
        <div className="glass-panel rounded-2xl px-4 py-3.5">
          <p className="label-eyebrow">Total Alerts</p>
          <p className="text-[24px] font-semibold tracking-tight tabular-nums mt-1">
            {data?.total_alerts ?? 0}
          </p>
        </div>
        <div className="glass-panel rounded-2xl px-4 py-3.5">
          <p className="label-eyebrow">Leak Categories</p>
          <p className="text-[24px] font-semibold tracking-tight tabular-nums mt-1">
            {data?.finding_count ?? 0}
          </p>
        </div>
      </div>

      {/* Findings List */}
      <div className="flex-1 min-h-0 overflow-y-auto space-y-3 pb-2">
        <LoadingBar active={loading && Boolean(data)} className="rounded-full" />
        {loading && !data ? (
          <div className="glass-panel rounded-2xl p-4">
            <SkeletonRows count={4} />
          </div>
        ) : !data?.configured ? (
          <div className="glass-panel rounded-2xl p-6">
            <EmptyState
              icon={ShieldAlert}
              title="Z-CRM API key required"
              description={data?.message || 'Sign in with a Z-CRM API key (zcrm_...) to run live Revenue Leak Radar.'}
            />
          </div>
        ) : data.findings.length === 0 ? (
          <div className="glass-panel rounded-2xl p-6">
            <EmptyState
              icon={CheckCircle2}
              title="No revenue leaks detected"
              description={`No stale leads, overdue follow-ups, unassigned urgent enquiries, or stalled quotes beyond ${staleDays} days.`}
            />
          </div>
        ) : (
          data.findings.map((finding) => (
            <div key={finding.id} className="glass-panel rounded-2xl p-4 space-y-3">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="space-y-1">
                  <div className="flex items-center gap-2 flex-wrap">
                    <AlertTriangle className="h-4 w-4 text-amber-500 shrink-0" />
                    <h2 className="heading-section text-[15px]">{finding.title}</h2>
                    <span className={`text-[10.5px] font-medium px-2 py-0.5 rounded-full border uppercase ${severityClasses(finding.severity)}`}>
                      {finding.severity}
                    </span>
                    <span className="text-[11.5px] text-[var(--text-muted)] tabular-nums">
                      {finding.count} item(s)
                      {finding.amount_at_risk > 0 ? ` · $${finding.amount_at_risk.toLocaleString()} at risk` : ''}
                    </span>
                  </div>
                  <p className="text-[13px] text-[var(--text-secondary)]">{finding.summary}</p>
                </div>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => {
                    navigator.clipboard?.writeText(finding.suggested_prompt).catch(() => {});
                    toast.push('Prompt copied — opening Z-Ask', 'info', finding.suggested_prompt);
                    onInvestigate();
                  }}
                >
                  Open in Z-Ask
                  <ArrowRight className="h-3.5 w-3.5" />
                </Button>
              </div>
              {finding.samples.length > 0 && (
                <div className="divide-y divide-[var(--border-hairline)] rounded-xl border border-[var(--border-hairline)] bg-[var(--surface-solid)]/60">
                  {finding.samples.map((s, idx) => (
                    <div key={idx} className="px-3.5 py-2 flex items-center justify-between gap-3 text-[12.5px]">
                      <span className="font-medium truncate">{s.label}</span>
                      <span className="text-[var(--text-muted)] truncate shrink-0">{s.detail}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          ))
        )}
      </div>
    </div>
  );
}
