import React, { useEffect, useState } from 'react';
import { FileSpreadsheet, Download, Send, Plus } from 'lucide-react';
import type { DeliveryRecord, ReportRecord, TaskResponse } from '../types/api';
import { api, downloadAuthenticatedBlob } from '../lib/api';
import { Button, EmptyState, Input, LoadingBar, Modal, Select, SkeletonRows, StatusBadge, Textarea } from '../components/ui/Glass';
import { useToast } from '../context/ToastContext';

export function ReportStudioPage() {
  const toast = useToast();
  const [reports, setReports] = useState<ReportRecord[]>([]);
  const [deliveries, setDeliveries] = useState<DeliveryRecord[]>([]);
  const [tasks, setTasks] = useState<TaskResponse[]>([]);
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [delivering, setDelivering] = useState(false);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [taskId, setTaskId] = useState('');
  const [repName, setRepName] = useState('Pending Enquiries Report');
  const [fmt, setFmt] = useState<'xlsx' | 'csv'>('xlsx');

  const [sendReport, setSendReport] = useState<ReportRecord | null>(null);
  const [channel, setChannel] = useState<'email' | 'whatsapp' | 'telegram'>('email');
  const [recipients, setRecipients] = useState('');
  const [subject, setSubject] = useState('Z-Operator Report');
  const [body, setBody] = useState('Attached is the latest verified report from Z-Operator.');

  const load = async () => {
    setLoading(true);
    try {
      const [r, d, t] = await Promise.all([api.listReports(), api.listDeliveries(), api.listTasks('completed', 30, true)]);
      setReports(r);
      setDeliveries(d);
      setTasks(t);
      setTaskId(current => t.some(task => task.id === current) ? current : t[0]?.id || '');
    } catch (err: any) {
      toast.push('Failed to load reports', 'error', err?.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleGenerate = async () => {
    if (!taskId) return;
    setGenerating(true);
    try {
      await api.createReportFromTask({ task_id: taskId, name: repName.trim() || 'Report', file_format: fmt });
      toast.push('Report generated', 'success', 'Zero LLM calls used.');
      setCreateOpen(false);
      await load();
    } catch (err: any) {
      toast.push('Report generation failed', 'error', err?.message);
    } finally {
      setGenerating(false);
    }
  };

  const handlePreviewDelivery = async () => {
    if (!sendReport) return;
    setDelivering(true);
    if (channel === 'telegram') {
      try {
        const res = await api.sendTelegramReport({
          report_id: sendReport.id,
          caption: body.trim() || sendReport.name,
          chat_id: recipients.trim() || undefined,
        });
        toast.push('Sent to Telegram', 'success', `${res.report_name} → chat ${res.chat_id}`);
        setSendReport(null);
        setRecipients('');
        return;
      } catch (err: any) {
        toast.push('Telegram send failed', 'error', err?.message);
        return;
      } finally {
        setDelivering(false);
      }
    }
    if (!recipients.trim()) {
      setDelivering(false);
      return;
    }
    try {
      await api.previewDelivery({
        channel,
        recipients: recipients.split(',').map((r) => r.trim()).filter(Boolean),
        subject: channel === 'email' ? subject : undefined,
        message_template: body,
        report_id: sendReport.id,
        task_id: sendReport.task_id,
      });
      toast.push('Delivery preview queued', 'info', 'Approve in Approval Inbox or below to send.');
      setSendReport(null);
      setRecipients('');
      await load();
    } catch (err: any) {
      toast.push('Delivery preview failed', 'error', err?.message);
    } finally {
      setDelivering(false);
    }
  };
  const sourceTask = tasks.find(task => task.id === taskId);
  const taskLabel = (task: TaskResponse) => {
    const text = task.instruction.replace(/\s+/g, ' ').trim();
    return `${text.length > 36 ? text.slice(0, 35) + '…' : text} · ${task.id.slice(0, 8)}`;
  };

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-hidden">
      <div className="glass-panel rounded-2xl px-5 py-3.5 flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div>
          <h1 className="heading-page text-[20px]">Report Studio</h1>
          <p className="text-[12.5px] text-[var(--text-muted)] mt-0.5">
            Generate styled Excel and CSV reports deterministically and track approved deliveries.
          </p>
        </div>
        <Button variant="primary" size="sm" onClick={() => setCreateOpen(true)}>
          <Plus className="h-3.5 w-3.5" />
          Generate Report
        </Button>
      </div>

      <div className="flex-1 min-h-0 overflow-y-auto space-y-3">
        <div className="glass-panel rounded-2xl overflow-hidden">
          <LoadingBar active={loading && reports.length > 0} />
          <div className="px-4 py-3 border-b border-[var(--border-hairline)] flex items-center justify-between">
            <span className="heading-section text-[13px]">Generated Reports</span>
            <span className="text-[11px] text-[var(--text-muted)] tabular-nums">{reports.length}</span>
          </div>
          {loading && reports.length === 0 ? (
            <SkeletonRows count={3} />
          ) : reports.length === 0 ? (
            <EmptyState
              icon={FileSpreadsheet}
              title="No reports yet"
              description="Generate a multi-sheet XLSX or CSV report from any completed extraction task."
            />
          ) : (
            <div className="divide-y divide-[var(--border-hairline)]">
              {reports.map((rep) => (
                <div key={rep.id} className="px-4 py-3 flex flex-wrap items-center justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <FileSpreadsheet className="h-4 w-4 text-[var(--accent)] shrink-0" />
                      <p className="text-[13px] font-medium truncate">{rep.name}</p>
                      <span className="text-[10px] uppercase px-1.5 py-0.5 rounded bg-[var(--surface-subtle)] border border-[var(--border-hairline)] font-mono-code">
                        {rep.file_format}
                      </span>
                    </div>
                    <p className="text-[11.5px] text-[var(--text-muted)] mt-0.5 tabular-nums">
                      {rep.record_count} records · {new Date(rep.created_at).toLocaleString()}
                    </p>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <Button variant="secondary" size="sm" onClick={() => setSendReport(rep)}>
                      <Send className="h-3 w-3" /> Deliver
                    </Button>
                    <Button
                      variant="primary"
                      size="sm"
                      loading={downloadingId === rep.id}
                      onClick={async () => {
                        setDownloadingId(rep.id);
                        try {
                          await downloadAuthenticatedBlob(rep.download_url, `${rep.name.replace(/\s+/g, '_')}.${rep.file_format}`);
                        } catch (err: any) {
                          toast.push('Download failed', 'error', err?.message);
                        } finally {
                          setDownloadingId(null);
                        }
                      }}
                    >
                      {downloadingId !== rep.id && <Download className="h-3 w-3" />} Download
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="glass-panel rounded-2xl overflow-hidden">
          <div className="px-4 py-3 border-b border-[var(--border-hairline)]">
            <span className="heading-section text-[13px]">Delivery History</span>
          </div>
          {loading && deliveries.length === 0 ? (
            <SkeletonRows count={2} />
          ) : deliveries.length === 0 ? (
            <p className="text-[12.5px] text-[var(--text-muted)] p-5 text-center">No deliveries recorded yet.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-[12px]">
                <thead>
                  <tr className="border-b border-[var(--border-hairline)] bg-[var(--surface-subtle)]/50">
                    <th className="px-4 py-2 font-medium text-[var(--text-secondary)]">Channel</th>
                    <th className="px-4 py-2 font-medium text-[var(--text-secondary)]">Recipients</th>
                    <th className="px-4 py-2 font-medium text-[var(--text-secondary)]">Transport</th>
                    <th className="px-4 py-2 font-medium text-[var(--text-secondary)]">Approval</th>
                    <th className="px-4 py-2 font-medium text-[var(--text-secondary)]">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-hairline)]">
                  {deliveries.map((d) => (
                    <tr key={d.id}>
                      <td className="px-4 py-2.5 capitalize font-medium">{d.channel}</td>
                      <td className="px-4 py-2.5 text-[var(--text-secondary)]">{d.recipients_json.join(', ')}</td>
                      <td className="px-4 py-2.5 font-mono-code text-[11px]">{d.transport_mode}</td>
                      <td className="px-4 py-2.5"><StatusBadge status={d.approval_status} /></td>
                      <td className="px-4 py-2.5"><StatusBadge status={d.status} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      <Modal open={createOpen} onClose={() => setCreateOpen(false)} title="Generate Report" subtitle="Zero-LLM deterministic export via OpenPyXL">
        <div className="space-y-3.5">
          <div className="space-y-1">
            <label htmlFor="report-source-task" className="text-[12px] font-medium text-[var(--text-secondary)]">Source Task</label>
            <Select id="report-source-task" className="min-w-0 max-w-full" value={taskId} onChange={(e) => setTaskId(e.target.value)}>
              <option value="">Select extraction task...</option>
              {tasks.map((t) => (
                <option key={t.id} value={t.id}>{taskLabel(t)}</option>
              ))}
            </Select>
            {sourceTask && <div className="rounded-xl p-3 bg-[var(--surface-subtle)] text-[12px] text-[var(--text-secondary)] [overflow-wrap:anywhere]" aria-label="Selected source task">
              <p>{sourceTask.instruction}</p>
              <p className="mt-1 text-[11px] text-[var(--text-muted)]">Task {sourceTask.id.slice(0, 8)} · {new Date(sourceTask.created_at).toLocaleString()}</p>
            </div>}
            {tasks.length === 0 && <p role="status" className="text-[12px] text-[var(--text-muted)]">No completed extraction tasks available. Extract data from a website before generating a report.</p>}
          </div>
          <div className="space-y-1">
            <label className="text-[12px] font-medium text-[var(--text-secondary)]">Report Name</label>
            <Input value={repName} onChange={(e) => setRepName(e.target.value)} />
          </div>
          <div className="space-y-1">
            <label className="text-[12px] font-medium text-[var(--text-secondary)]">Format</label>
            <Select value={fmt} onChange={(e) => setFmt(e.target.value as any)}>
              <option value="xlsx">Excel (.xlsx)</option>
              <option value="csv">CSV (.csv)</option>
            </Select>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="secondary" disabled={generating} onClick={() => setCreateOpen(false)}>Cancel</Button>
            <Button variant="primary" loading={generating} onClick={handleGenerate} disabled={!taskId}>
              {generating ? 'Generating…' : 'Generate'}
            </Button>
          </div>
        </div>
      </Modal>

      <Modal open={Boolean(sendReport)} onClose={() => setSendReport(null)} title="Create Delivery Preview" subtitle={sendReport?.name}>
        <div className="space-y-3.5">
          <div className="space-y-1">
            <label className="text-[12px] font-medium text-[var(--text-secondary)]">Channel</label>
            <Select value={channel} onChange={(e) => setChannel(e.target.value as any)}>
              <option value="email">Email (SMTP / Mock)</option>
              <option value="telegram">Telegram Bot (Free / Instant)</option>
              <option value="whatsapp">WhatsApp (Official API / Mock)</option>
            </Select>
          </div>
          <div className="space-y-1">
            <label className="text-[12px] font-medium text-[var(--text-secondary)]">
              {channel === 'email'
                ? 'Recipients (comma-separated emails)'
                : channel === 'telegram'
                  ? 'Chat ID (optional — uses default from .env)'
                  : 'Recipients (E.164 numbers)'}
            </label>
            <Input
              value={recipients}
              onChange={(e) => setRecipients(e.target.value)}
              placeholder={
                channel === 'email'
                  ? 'ops@example.com'
                  : channel === 'telegram'
                    ? 'Leave blank for default chat ID'
                    : '+919876543210'
              }
            />
          </div>
          {channel === 'email' && (
            <div className="space-y-1">
              <label className="text-[12px] font-medium text-[var(--text-secondary)]">Subject</label>
              <Input value={subject} onChange={(e) => setSubject(e.target.value)} />
            </div>
          )}
          <div className="space-y-1">
            <label className="text-[12px] font-medium text-[var(--text-secondary)]">Message</label>
            <Textarea rows={3} value={body} onChange={(e) => setBody(e.target.value)} />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="secondary" disabled={delivering} onClick={() => setSendReport(null)}>Cancel</Button>
            <Button variant="primary" loading={delivering} onClick={handlePreviewDelivery}>
              {delivering
                ? channel === 'telegram'
                  ? 'Sending…'
                  : 'Queuing…'
                : channel === 'telegram'
                  ? 'Send to Telegram'
                  : 'Queue Preview'}
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
