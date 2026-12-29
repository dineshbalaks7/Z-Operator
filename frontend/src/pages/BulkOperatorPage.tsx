import React, { useRef, useState } from 'react';
import { Upload, Layers, ShieldCheck, Play, Download, Square, CheckCircle2 } from 'lucide-react';
import type { BulkBatch, BulkBatchItem, UploadRecord, Workflow } from '../types/api';
import { api, downloadAuthenticatedBlob } from '../lib/api';
import { Button, EmptyState, Input, Select, StatusBadge } from '../components/ui/Glass';
import { useToast } from '../context/ToastContext';

export function BulkOperatorPage({ workflows }: { workflows: Workflow[] }) {
  const toast = useToast();
  const fileRef = useRef<HTMLInputElement>(null);
  const [upload, setUpload] = useState<UploadRecord | null>(null);
  const [workflowId, setWorkflowId] = useState(workflows[0]?.id || '');
  const [batchName, setBatchName] = useState('Bulk Customer Import');
  const [batchSize, setBatchSize] = useState(25);
  const [batch, setBatch] = useState<BulkBatch | null>(null);
  const [items, setItems] = useState<BulkBatchItem[]>([]);
  const [busyAction, setBusyAction] = useState<'upload' | 'preview' | 'approve' | 'execute' | 'cancel' | null>(null);
  const busy = busyAction !== null;

  const handleFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setBusyAction('upload');
    try {
      const rec = await api.uploadSpreadsheet(file, {
        workflow_id: workflowId || undefined,
      });
      setUpload(rec);
      setBatch(null);
      setItems([]);
      toast.push('Spreadsheet validated', 'success', `${rec.valid_count} valid, ${rec.invalid_count} invalid, ${rec.duplicate_count} duplicate.`);
    } catch (err: any) {
      toast.push('Upload failed', 'error', err?.message);
    } finally {
      setBusyAction(null);
      e.target.value = '';
    }
  };

  const handlePreviewBatch = async () => {
    if (!upload || !workflowId) {
      toast.push('Select an uploaded file and workflow', 'info');
      return;
    }
    setBusyAction('preview');
    try {
      const b = await api.createBatch({
        upload_id: upload.id,
        workflow_id: workflowId,
        name: batchName,
        batch_size: batchSize,
        concurrency: 1,
      });
      setBatch(b);
      setItems(await api.getBatchItems(b.id));
      toast.push('Batch preview ready', 'success', 'Review and approve the scope hash before running.');
    } catch (err: any) {
      toast.push('Could not create batch', 'error', err?.message);
    } finally {
      setBusyAction(null);
    }
  };

  const handleApprove = async () => {
    if (!batch) return;
    setBusyAction('approve');
    try {
      const b = await api.approveBatch(batch.id, batch.scope_hash);
      setBatch(b);
      toast.push('Batch scope approved', 'success');
    } catch (err: any) {
      toast.push('Approval failed', 'error', err?.message);
    } finally {
      setBusyAction(null);
    }
  };

  const handleExecute = async () => {
    if (!batch) return;
    setBusyAction('execute');
    try {
      const b = await api.executeBatch(batch.id);
      setBatch(b);
      setItems(await api.getBatchItems(b.id));
      toast.push(`Batch ${b.status}`, b.failed_count > 0 ? 'info' : 'success', `${b.succeeded_count} succeeded, ${b.failed_count} failed.`);
    } catch (err: any) {
      toast.push('Batch execution failed', 'error', err?.message);
    } finally {
      setBusyAction(null);
    }
  };

  const handleCancel = async () => {
    if (!batch) return;
    setBusyAction('cancel');
    try {
      const b = await api.cancelBatch(batch.id);
      setBatch(b);
      setItems(await api.getBatchItems(b.id));
      toast.push('Batch cancelled', 'info');
    } catch (err: any) {
      toast.push('Cancel failed', 'error', err?.message);
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-hidden">
      <div className="glass-panel rounded-2xl px-5 py-3.5 flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div>
          <h1 className="heading-page text-[20px]">Bulk Operator</h1>
          <p className="text-[12.5px] text-[var(--text-muted)] mt-0.5">
            Upload XLSX or CSV files, validate records, approve exact batch scope, and run saved workflows deterministically.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <input ref={fileRef} type="file" accept=".xlsx,.csv" onChange={handleFile} className="hidden" />
          <Button variant="primary" size="sm" loading={busyAction === 'upload'} onClick={() => fileRef.current?.click()} disabled={busy}>
            {busyAction !== 'upload' && <Upload className="h-3.5 w-3.5" />}
            {busyAction === 'upload' ? 'Validating…' : 'Upload Excel / CSV'}
          </Button>
        </div>
      </div>

      <div className="flex-1 min-h-0 overflow-y-auto space-y-3">
        {!upload ? (
          <div className="glass-panel rounded-2xl p-6">
            <EmptyState
              icon={Layers}
              title="Upload a spreadsheet to begin"
              description="Formula injection is automatically neutralized, empty rows skipped, and duplicate records isolated before execution."
              action={<Button variant="primary" size="sm" onClick={() => fileRef.current?.click()}><Upload className="h-3.5 w-3.5" /> Choose File</Button>}
            />
          </div>
        ) : (
          <>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-2.5">
              <div className="glass-panel rounded-2xl p-3.5">
                <p className="label-eyebrow mb-1">Valid Rows</p>
                <p className="text-[22px] font-semibold tabular-nums text-[var(--status-success)]">{upload.valid_count}</p>
              </div>
              <div className="glass-panel rounded-2xl p-3.5">
                <p className="label-eyebrow mb-1">Invalid</p>
                <p className="text-[22px] font-semibold tabular-nums text-[var(--status-danger)]">{upload.invalid_count}</p>
              </div>
              <div className="glass-panel rounded-2xl p-3.5">
                <p className="label-eyebrow mb-1">Duplicates</p>
                <p className="text-[22px] font-semibold tabular-nums text-[var(--status-warning)]">{upload.duplicate_count}</p>
              </div>
              <div className="glass-panel rounded-2xl p-3.5">
                <p className="label-eyebrow mb-1">Empty Skipped</p>
                <p className="text-[22px] font-semibold tabular-nums">{upload.empty_rows_skipped}</p>
              </div>
            </div>

            <div className="glass-panel rounded-2xl p-4 grid grid-cols-1 md:grid-cols-4 gap-3 items-end">
              <div className="space-y-1">
                <label className="text-[12px] font-medium text-[var(--text-secondary)]">Batch Name</label>
                <Input value={batchName} onChange={(e) => setBatchName(e.target.value)} />
              </div>
              <div className="space-y-1">
                <label className="text-[12px] font-medium text-[var(--text-secondary)]">Saved Workflow</label>
                <Select value={workflowId} onChange={(e) => setWorkflowId(e.target.value)}>
                  <option value="">Select workflow...</option>
                  {workflows.map((w) => (
                    <option key={w.id} value={w.id}>{w.name} (v{w.version})</option>
                  ))}
                </Select>
              </div>
              <div className="space-y-1">
                <label className="text-[12px] font-medium text-[var(--text-secondary)]">Batch Size</label>
                <Input type="number" min={1} max={500} value={batchSize} onChange={(e) => setBatchSize(Number(e.target.value) || 25)} />
              </div>
              <Button variant="primary" loading={busyAction === 'preview'} onClick={handlePreviewBatch} disabled={busy || !workflowId}>
                {busyAction === 'preview' ? 'Creating…' : 'Create Batch Preview'}
              </Button>
            </div>

            {batch && (
              <div className="glass-panel rounded-2xl p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="heading-section text-[14px]">{batch.name}</span>
                    <StatusBadge status={batch.status} />
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {batch.approval_status !== 'approved' ? (
                      <Button variant="primary" size="sm" loading={busyAction === 'approve'} disabled={busy} onClick={handleApprove}>
                        {busyAction !== 'approve' && <ShieldCheck className="h-3.5 w-3.5" />} Approve Scope
                      </Button>
                    ) : (
                      <span className="inline-flex items-center gap-1 text-[11px] text-[var(--status-success)] px-2">
                        <CheckCircle2 className="h-3.5 w-3.5" /> Approved
                      </span>
                    )}
                    {batch.approval_status === 'approved' && !['completed', 'completed_with_errors', 'cancelled'].includes(batch.status) && (
                      <>
                        <Button variant="primary" size="sm" loading={busyAction === 'execute'} disabled={busy} onClick={handleExecute}>
                          {busyAction !== 'execute' && <Play className="h-3.5 w-3.5" />} {busyAction === 'execute' ? 'Executing…' : 'Execute Batch'}
                        </Button>
                        <Button variant="danger" size="sm" loading={busyAction === 'cancel'} disabled={busy} onClick={handleCancel}>
                          {busyAction !== 'cancel' && <Square className="h-3 w-3" />} Cancel
                        </Button>
                      </>
                    )}
                    {batch.report_download_url && (
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() =>
                          downloadAuthenticatedBlob(batch.report_download_url!, `bulk_${batch.id.slice(0, 8)}.xlsx`)
                        }
                      >
                        <Download className="h-3.5 w-3.5" /> Batch Report
                      </Button>
                    )}
                  </div>
                </div>
                <p className="text-[11px] font-mono-code text-[var(--text-muted)] truncate">
                  scope_hash: {batch.scope_hash} · LLM calls: {batch.llm_calls_used}
                </p>

                {items.length > 0 && (
                  <div className="surface-card rounded-xl overflow-x-auto">
                    <table className="w-full text-left border-collapse text-[12px]">
                      <thead>
                        <tr className="border-b border-[var(--border-hairline)] bg-[var(--surface-subtle)]/50">
                          <th className="px-3 py-2 font-medium text-[var(--text-secondary)]">Row</th>
                          <th className="px-3 py-2 font-medium text-[var(--text-secondary)]">Status</th>
                          <th className="px-3 py-2 font-medium text-[var(--text-secondary)]">Duration</th>
                          <th className="px-3 py-2 font-medium text-[var(--text-secondary)]">Error</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--border-hairline)]">
                        {items.map((item) => (
                          <tr key={item.row_number}>
                            <td className="px-3 py-2 tabular-nums">#{item.row_number}</td>
                            <td className="px-3 py-2"><StatusBadge status={item.status} /></td>
                            <td className="px-3 py-2 tabular-nums text-[var(--text-muted)]">
                              {item.duration_ms ? `${Math.round(item.duration_ms)} ms` : '—'}
                            </td>
                            <td className="px-3 py-2 text-[var(--status-danger)]">{item.error_message || '—'}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
