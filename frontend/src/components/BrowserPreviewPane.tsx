import React, { useEffect, useState } from 'react';
import {
  Globe,
  Camera,
  Maximize2,
  Minimize2,
  PanelRightClose,
  Pause,
  Play,
  ShieldAlert,
  ExternalLink,
  RefreshCw,
} from 'lucide-react';
import type { ScreenshotEvidence, TaskResponse } from '../types/api';
import { api, fetchAuthenticatedImageUrl } from '../lib/api';
import { Button, StatusBadge } from './ui/Glass';
import { useToast } from '../context/ToastContext';

export function BrowserPreviewPane({
  task,
  screenshots,
  liveUrl,
  expanded,
  onToggleExpand,
  onCollapse,
  onRefresh,
}: {
  task: TaskResponse | null;
  screenshots: ScreenshotEvidence[];
  liveUrl?: string | null;
  expanded?: boolean;
  onToggleExpand?: () => void;
  onCollapse?: () => void;
  onRefresh?: () => void;
}) {
  const toast = useToast();
  const [selectedIdx, setSelectedIdx] = useState(0);
  const [imgUrl, setImgUrl] = useState<string | null>(null);
  const [imgLoading, setImgLoading] = useState(false);
  const [takeoverBusy, setTakeoverBusy] = useState(false);

  const activeShot = screenshots[selectedIdx] || screenshots[screenshots.length - 1] || null;
  const displayUrl = activeShot?.source_url || liveUrl || task?.target_url || '';

  useEffect(() => {
    setSelectedIdx(Math.max(0, screenshots.length - 1));
  }, [screenshots.length]);

  useEffect(() => {
    let revoked = false;
    let objectUrl: string | null = null;
    if (!activeShot?.download_url) {
      setImgUrl(null);
      return;
    }
    setImgLoading(true);
    fetchAuthenticatedImageUrl(activeShot.download_url)
      .then((u) => {
        if (revoked) {
          URL.revokeObjectURL(u);
        } else {
          objectUrl = u;
          setImgUrl(u);
        }
      })
      .catch(() => {
        if (!revoked) setImgUrl(null);
      })
      .finally(() => {
        if (!revoked) setImgLoading(false);
      });
    return () => {
      revoked = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [activeShot?.download_url]);

  const handlePause = async () => {
    if (!task) return;
    setTakeoverBusy(true);
    try {
      await api.pauseTakeover(task.id, 'Paused from Browser Studio for manual review.');
      toast.push('Browser paused for takeover', 'info');
      onRefresh?.();
    } catch (err: any) {
      toast.push('Could not pause task', 'error', err?.message);
    } finally {
      setTakeoverBusy(false);
    }
  };

  const handleResume = async () => {
    if (!task) return;
    setTakeoverBusy(true);
    try {
      await api.resumeTakeover(task.id, 'Resumed from Browser Studio.');
      toast.push('Takeover ended, DOM refreshed', 'success');
      onRefresh?.();
    } catch (err: any) {
      toast.push('Could not resume takeover', 'error', err?.message);
    } finally {
      setTakeoverBusy(false);
    }
  };

  return (
    <div className="glass-panel rounded-2xl flex flex-col h-full min-h-0 overflow-hidden">
      {/* Studio Chrome Header */}
      <div className="h-12 px-3 border-b border-[var(--border-hairline)] flex items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-2 min-w-0">
          <div className="h-6 w-6 rounded-lg bg-[var(--surface-subtle)] border border-[var(--border-hairline)] flex items-center justify-center shrink-0">
            <Globe className="h-3.5 w-3.5 text-[var(--accent)]" strokeWidth={1.7} />
          </div>
          <span className="text-[13px] font-semibold tracking-[-0.01em] truncate">Browser Studio</span>
          {task && <StatusBadge status={task.status} />}
        </div>
        <div className="flex items-center gap-1 shrink-0">
          {onRefresh && (
            <Button variant="ghost" size="icon" className="h-7 w-7" onClick={onRefresh} aria-label="Refresh browser evidence">
              <RefreshCw className="h-3.5 w-3.5" />
            </Button>
          )}
          {onToggleExpand && (
            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7"
              onClick={onToggleExpand}
              aria-label={expanded ? 'Restore panel' : 'Expand Browser Studio'}
            >
              {expanded ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
            </Button>
          )}
          {onCollapse && (
            <Button variant="ghost" size="icon" className="h-7 w-7" onClick={onCollapse} aria-label="Collapse Browser Studio">
              <PanelRightClose className="h-3.5 w-3.5" />
            </Button>
          )}
        </div>
      </div>

      {/* Address bar */}
      <div className="px-3 py-2 border-b border-[var(--border-hairline)] flex items-center gap-2 shrink-0">
        <div className="flex-1 min-w-0 h-8 px-2.5 rounded-xl bg-[var(--surface-subtle)] border border-[var(--border-hairline)] flex items-center gap-2">
          <Globe className="h-3 w-3 text-[var(--text-muted)] shrink-0" />
          <span className="text-[12px] font-mono-code text-[var(--text-secondary)] truncate">
            {displayUrl || 'No active browser page'}
          </span>
        </div>
        {displayUrl.startsWith('http') && (
          <a
            href={displayUrl}
            target="_blank"
            rel="noreferrer"
            className="pressable h-8 w-8 rounded-xl bg-[var(--surface-solid)] border border-[var(--border-hairline)] flex items-center justify-center text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            aria-label="Open URL in new tab"
          >
            <ExternalLink className="h-3.5 w-3.5" />
          </a>
        )}
      </div>

      {/* Viewport area */}
      <div className="flex-1 min-h-0 p-3 flex flex-col gap-3 overflow-y-auto">
        {imgLoading ? (
          <div className="skeleton flex-1 min-h-[240px] rounded-xl" />
        ) : imgUrl ? (
          <div className="rounded-xl overflow-hidden border border-[var(--border-hairline)] bg-[var(--surface-solid)] shadow-[var(--shadow-subtle)]">
            <img
              src={imgUrl}
              alt={activeShot?.label || 'Browser evidence screenshot'}
              className="w-full h-auto block object-contain max-h-[520px]"
            />
          </div>
        ) : (
          <div className="flex-1 min-h-[240px] rounded-xl border border-dashed border-[var(--border-strong)] bg-[var(--surface-subtle)]/50 flex flex-col items-center justify-center p-6 text-center">
            <div className="h-10 w-10 rounded-2xl bg-[var(--surface-solid)] border border-[var(--border-hairline)] flex items-center justify-center mb-3">
              <Camera className="h-4 w-4 text-[var(--text-muted)]" strokeWidth={1.6} />
            </div>
            <p className="text-[13px] font-medium text-[var(--text-primary)]">No screenshot captured yet</p>
            <p className="text-[12px] text-[var(--text-muted)] mt-1 max-w-[260px] leading-relaxed">
              Run a task to view authentic Chromium evidence captured by Playwright during execution.
            </p>
          </div>
        )}

        {/* Screenshot filmstrip */}
        {screenshots.length > 1 && (
          <div className="flex items-center gap-1.5 overflow-x-auto pb-1">
            {screenshots.map((ss, idx) => (
              <button
                key={ss.id}
                onClick={() => setSelectedIdx(idx)}
                className={`pressable px-2.5 py-1 rounded-lg text-[11px] font-medium whitespace-nowrap cursor-pointer border ${
                  idx === selectedIdx
                    ? 'bg-[var(--accent-soft)] text-[var(--accent)] border-[var(--accent)]/30'
                    : 'bg-[var(--surface-solid)] text-[var(--text-secondary)] border-[var(--border-hairline)]'
                }`}
              >
                {ss.label}
              </button>
            ))}
          </div>
        )}

        {/* Honest stream capability notice */}
        <div className="rounded-xl px-3 py-2 bg-[var(--surface-subtle)] border border-[var(--border-hairline)] flex items-start gap-2 text-[11px] text-[var(--text-muted)] leading-relaxed">
          <ShieldAlert className="h-3.5 w-3.5 mt-0.5 shrink-0 text-[var(--text-muted)]" strokeWidth={1.6} />
          <span>
            Displays real step-captured Playwright screenshots. Live interactive pixel streaming is not exposed by the Phase 3 backend API.
          </span>
        </div>
      </div>

      {/* Takeover controls footer */}
      {task && (
        <div className="px-3 py-2.5 border-t border-[var(--border-hairline)] flex items-center justify-between gap-2 shrink-0">
          <span className="text-[11px] text-[var(--text-muted)] tabular-nums truncate">
            {screenshots.length} screenshot{screenshots.length === 1 ? '' : 's'}
            {activeShot?.redacted ? ' · redacted' : ''}
          </span>
          <div className="flex items-center gap-1.5">
            {task.status === 'manual_takeover' ? (
              <Button variant="primary" size="sm" onClick={handleResume} disabled={takeoverBusy}>
                <Play className="h-3 w-3" />
                Resume Control
              </Button>
            ) : (
              !['completed', 'cancelled', 'failed'].includes(task.status) && (
                <Button variant="secondary" size="sm" onClick={handlePause} disabled={takeoverBusy}>
                  <Pause className="h-3 w-3" />
                  Manual Takeover
                </Button>
              )
            )}
          </div>
        </div>
      )}
    </div>
  );
}
