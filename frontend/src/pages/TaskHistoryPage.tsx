import React, { useEffect, useState } from 'react';
import { History, Download, Zap, Eye } from 'lucide-react';
import type { ExecutionReplay, TaskResponse, TaskReview } from '../types/api';
import { api, downloadAuthenticatedBlob } from '../lib/api';
import { SavingsBadge } from '../components/SavingsBadge';
import { Button, Drawer, EmptyState, LoadingBar, Select, SkeletonRows, StatusBadge } from '../components/ui/Glass';
import { useToast } from '../context/ToastContext';

export function TaskHistoryPage() {
  const toast = useToast();
  const [tasks, setTasks] = useState<TaskResponse[]>([]);
  const [statusFilter, setStatusFilter] = useState('');
  const [loading, setLoading] = useState(true);
  const [reviewLoading, setReviewLoading] = useState(false);
  const [reviewTaskId, setReviewTaskId] = useState<string | null>(null);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);
  const [review, setReview] = useState<TaskReview | null>(null);
  const [replay, setReplay] = useState<ExecutionReplay | null>(null);

  const load = async () => {
    setLoading(true);
    try {
      setTasks(await api.listTasks(statusFilter || undefined, 50));
    } catch (err: any) {
      toast.push('Failed to load history', 'error', err?.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, [statusFilter]);

  const openTask = async (t: TaskResponse) => {
    setReviewTaskId(t.id);
    setReviewLoading(true);
    setReview(null);
    setReplay(null);
    try {
      const [rev, rep] = await Promise.all([api.reviewTask(t.id), api.replayEvidence(t.id)]);
      setReview(rev);
      setReplay(rep);
    } catch (err: any) {
      toast.push('Failed to load task review', 'error', err?.message);
      setReviewTaskId(null);
    } finally {
      setReviewLoading(false);
    }
  };

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-hidden">
      <div className="glass-panel rounded-2xl px-5 py-3.5 flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div>
          <h1 className="heading-page text-[20px]">Task History</h1>
          <p className="text-[12.5px] text-[var(--text-muted)] mt-0.5">
            Inspect recorded executions, LLM telemetry, and historical evidence replay (never re-executes browser actions).
          </p>
        </div>
        <Select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} className="w-40">
          <option value="">All statuses</option>
          <option value="completed">Completed</option>
          <option value="failed">Failed</option>
          <option value="awaiting_approval">Awaiting Approval</option>
          <option value="cancelled">Cancelled</option>
        </Select>
      </div>

      <div className="flex-1 min-h-0 glass-panel rounded-2xl overflow-y-auto">
        <LoadingBar active={loading && tasks.length > 0} />
        {loading && tasks.length === 0 ? (
          <SkeletonRows count={5} />
        ) : tasks.length === 0 ? (
          <EmptyState
            icon={History}
            title="No tasks recorded"
            description="Submit an instruction in Ask Z-Operator to build a verifiable execution audit trail."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-[12.5px]">
              <thead>
                <tr className="border-b border-[var(--border-hairline)] bg-[var(--surface-subtle)]/40">
                  <th className="px-4 py-2.5 font-medium text-[var(--text-secondary)]">Instruction</th>
                  <th className="px-4 py-2.5 font-medium text-[var(--text-secondary)]">Status</th>
                  <th className="px-4 py-2.5 font-medium text-[var(--text-secondary)]">LLM Calls</th>
                  <th className="px-4 py-2.5 font-medium text-[var(--text-secondary)]">Tokens</th>
                  <th className="px-4 py-2.5 font-medium text-[var(--text-secondary)]">Created</th>
                  <th className="px-4 py-2.5 font-medium text-[var(--text-secondary)] text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-hairline)]">
                {tasks.map((t) => (
                  <tr key={t.id} className="hover:bg-[var(--surface-hover)]/50">
                    <td className="px-4 py-3 font-medium max-w-[340px] truncate">{t.instruction}</td>
                    <td className="px-4 py-3"><StatusBadge status={t.status} /></td>
                    <td className="px-4 py-3 tabular-nums">
                      <span className="inline-flex items-center gap-1">
                        {t.llm_usage.calls_used}
                        {t.llm_usage.calls_used === 0 && <Zap className="h-3 w-3 text-[var(--status-success)]" />}
                      </span>
                    </td>
                    <td className="px-4 py-3 tabular-nums text-[var(--text-secondary)]">
                      <div className="flex flex-col gap-1 items-start">
                        <span>{t.llm_usage.tokens_used.toLocaleString()}</span>
                        {t.plan_json?.savings && <SavingsBadge savings={t.plan_json.savings} compact />}
                      </div>
                    </td>
                    <td className="px-4 py-3 text-[var(--text-muted)] whitespace-nowrap">{new Date(t.created_at).toLocaleString()}</td>
                    <td className="px-4 py-3 text-right whitespace-nowrap">
                      <div className="inline-flex items-center gap-1">
                        {t.excel_download_url && (
                          <Button
                            variant="ghost"
                            size="icon"
                            className="h-7 w-7"
                            loading={downloadingId === t.id}
                            onClick={async () => {
                              setDownloadingId(t.id);
                              try {
                                await downloadAuthenticatedBlob(t.excel_download_url!, `report_${t.id.slice(0, 8)}.xlsx`);
                              } catch (err: any) {
                                toast.push('Download failed', 'error', err?.message);
                              } finally {
                                setDownloadingId(null);
                              }
                            }}
                            title="Download Excel"
                            aria-label="Download Excel"
                          >
                            <Download className="h-3.5 w-3.5" />
                          </Button>
                        )}
                        <Button variant="secondary" size="sm" loading={reviewLoading && reviewTaskId === t.id} onClick={() => openTask(t)}>
                          {!(reviewLoading && reviewTaskId === t.id) && <Eye className="h-3 w-3" />} Review
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <Drawer
        open={Boolean(reviewTaskId)}
        onClose={() => {
          setReviewTaskId(null);
          setReview(null);
          setReplay(null);
        }}
        title="Execution Review & Replay"
        subtitle={reviewTaskId ? `${reviewTaskId.slice(0, 12)} · Historical replay (re_executed: false)` : ''}
      >
        {reviewLoading && !review ? (
          <SkeletonRows count={4} />
        ) : review && (
          <div className="space-y-5">
            <div className="surface-card rounded-xl p-3.5 space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="label-eyebrow">Instruction</span>
                <StatusBadge status={review.task.status} />
              </div>
              <p className="text-[13px] text-[var(--text-primary)]">{review.task.instruction}</p>
              {review.task.plan_json?.savings && (
                <div className="pt-1">
                  <SavingsBadge savings={review.task.plan_json.savings} />
                </div>
              )}
            </div>

            {replay && replay.timeline.length > 0 && (
              <div>
                <p className="label-eyebrow mb-2">Chronological Evidence Replay</p>
                <div className="space-y-2 border-l border-[var(--border-strong)] pl-3.5 ml-1">
                  {replay.timeline.map((evt) => (
                    <div key={evt.id} className="surface-card rounded-xl p-3">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[12.5px] font-medium">{evt.action_performed}</span>
                        <span className="text-[10.5px] text-[var(--text-muted)] tabular-nums">
                          {new Date(evt.created_at).toLocaleTimeString()}
                        </span>
                      </div>
                      {evt.source_url && (
                        <p className="text-[11px] font-mono-code text-[var(--text-muted)] truncate mt-0.5">{evt.source_url}</p>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div>
              <p className="label-eyebrow mb-2">Recorded Browser Actions ({review.actions.length})</p>
              <div className="space-y-1.5">
                {review.actions.map((a) => (
                  <div key={a.id} className="surface-card rounded-xl px-3 py-2 flex items-center justify-between gap-2">
                    <div className="min-w-0">
                      <p className="text-[12.5px] font-medium capitalize">{a.action_type.replace(/_/g, ' ')}</p>
                      <p className="text-[11px] font-mono-code text-[var(--text-muted)] truncate">{a.target}</p>
                    </div>
                    <StatusBadge status={a.status} />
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
