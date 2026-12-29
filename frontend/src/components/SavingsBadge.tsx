import React from 'react';
import { Zap } from 'lucide-react';
import type { SavingsInfo } from '../types/api';

export function formatSavingsUsd(amount: number): string {
  if (!amount || amount <= 0) return '$0';
  if (amount < 0.01) return `$${amount.toFixed(4)}`;
  return `$${amount.toFixed(2)}`;
}

export function formatSavingsDuration(ms: number): string {
  const secs = Math.max(0, ms) / 1000;
  if (secs < 0.1) return '0s';
  if (secs < 10) return `${secs.toFixed(1)}s`;
  if (secs < 90) return `${Math.round(secs)}s`;
  const mins = secs / 60;
  return `${mins.toFixed(1)}m`;
}

export function SavingsBadge({
  savings,
  compact = false,
}: {
  savings?: SavingsInfo | null;
  compact?: boolean;
}) {
  if (!savings) return null;

  const modeLabel = savings.mode === 'zcrm_direct_api' ? 'Direct REST API' : 'Browser Zero-AI';
  const baselineLabel =
    savings.baseline_source === 'observed'
      ? 'observed from your prior runs'
      : savings.baseline_source === 'hybrid'
        ? 'observed duration + est. LLM tokens'
        : 'estimated LLM + browser baseline';

  const tooltip = [
    savings.skill_name ? `Skill: ${savings.skill_name} (${modeLabel})` : `Mode: ${modeLabel}`,
    `Actual: ${savings.actual_tokens.toLocaleString()} tokens · ${savings.actual_llm_calls} LLM call(s) · ${formatSavingsDuration(savings.actual_duration_ms)}`,
    `Baseline (${baselineLabel}): ${savings.baseline_tokens.toLocaleString()} tokens · ${savings.baseline_llm_calls} LLM call(s) · ${formatSavingsDuration(savings.baseline_duration_ms)}`,
    `Saved: ${savings.tokens_saved.toLocaleString()} tokens (~${formatSavingsUsd(savings.usd_saved)} at $${savings.usd_rate_per_1k_tokens}/1k tok) · ${formatSavingsDuration(savings.duration_saved_ms)}`,
  ].join('\n');

  const isZero = savings.actual_tokens === 0 && savings.actual_llm_calls === 0;
  const colorClasses = isZero
    ? 'bg-emerald-500/12 text-emerald-700 dark:text-emerald-300 border-emerald-500/25'
    : 'bg-amber-500/12 text-amber-700 dark:text-amber-300 border-amber-500/25';

  return (
    <span
      title={tooltip}
      className={`inline-flex items-center gap-1 rounded-full border font-medium tabular-nums ${colorClasses} ${
        compact ? 'px-2 py-0.5 text-[10.5px]' : 'px-2.5 py-0.5 text-[11px]'
      }`}
    >
      <Zap className={compact ? 'h-2.5 w-2.5 shrink-0' : 'h-3 w-3 shrink-0'} strokeWidth={2.2} />
      <span className="truncate max-w-[420px]">
        {compact
          ? `${savings.actual_tokens === 0 ? '0 tok' : `${savings.actual_tokens.toLocaleString()} tok`} · Saved ~${formatSavingsUsd(savings.usd_saved)}`
          : savings.label}
      </span>
    </span>
  );
}
