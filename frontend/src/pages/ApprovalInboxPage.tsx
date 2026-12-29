import React, { useEffect, useState } from 'react';
import { ShieldCheck, Check, X, Send } from 'lucide-react';
import type { ApprovalRequest, ChangePreview, DeliveryRecord } from '../types/api';
import { api } from '../lib/api';
import { Button, EmptyState, LoadingBar, SkeletonRows, StatusBadge } from '../components/ui/Glass';
import { useToast } from '../context/ToastContext';

export function ApprovalInboxPage({ onChanged }: { onChanged?: () => void }) {
  const toast = useToast();
  const [approvals, setApprovals] = useState<ApprovalRequest[]>([]);
  const [previews, setPreviews] = useState<ChangePreview[]>([]);
  const [deliveries, setDeliveries] = useState<DeliveryRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyActionId, setBusyActionId] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    try {
      const [a, p, d] = await Promise.all([
        api.listApprovals('pending'),
        api.listPreviews(),
        api.listDeliveries(),
      ]);
      setApprovals(a);
      setPreviews(p);
      setDeliveries(d.filter((x) => x.approval_status === 'pending'));
      onChanged?.();
    } catch (err: any) {
      toast.push('Failed to load approvals', 'error', err?.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleActionApprove = async (a: ApprovalRequest) => {
    setBusyActionId(a.id);
    try {
      await api.approveAction(a.id, { expected_action_hash: a.action_hash }, true);
      toast.push('Action approved & resumed', 'success');
      await load();
    } catch (err: any) {
      toast.push('Approval failed', 'error', err?.message);
    } finally {
      setBusyActionId(null);
    }
  };

  const handleActionReject = async (a: ApprovalRequest) => {
    setBusyActionId(a.id);
    try {
      await api.rejectAction(a.id, { expected_action_hash: a.action_hash });
      toast.push('Action rejected', 'info');
      await load();
    } catch (err: any) {
      toast.push('Rejection failed', 'error', err?.message);
    } finally {
      setBusyActionId(null);
    }
  };

  const [sendingId, setSendingId] = useState<string | null>(null);

  const handleDeliveryApproveAndSend = async (d: DeliveryRecord) => {
    if (sendingId === d.id) return;
    setSendingId(d.id);
    try {
      await api.approveDelivery(d.id);
      const sent = await api.sendDelivery(d.id);
      toast.push(`Delivery ${sent.status}`, sent.status === 'failed' ? 'error' : 'success');
    } catch (err: any) {
      const msg = String(err?.message || '');
      if (/already claimed|duplicate/i.test(msg)) {
        toast.push('Already sent', 'info', 'This delivery was already processed.');
      } else {
        toast.push('Delivery failed', 'error', msg);
      }
    } finally {
      setSendingId(null);
      await load();
    }
  };

  const handleDeliveryReject = async (d: DeliveryRecord) => {
    if (sendingId === d.id) return;
    setSendingId(d.id);
    try {
      await api.rejectDelivery(d.id);
      toast.push('Delivery rejected', 'info');
    } catch (err: any) {
      toast.push('Rejection failed', 'error', err?.message);
    } finally {
      setSendingId(null);
      await load();
    }
  };

  const empty = approvals.length === 0 && deliveries.length === 0 && previews.length === 0;

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-hidden">
      <div className="glass-panel rounded-2xl px-5 py-3.5 shrink-0">
        <h1 className="heading-page text-[20px]">Approval Inbox</h1>
        <p className="text-[12.5px] text-[var(--text-muted)] mt-0.5">
          Hash-bound approvals for sensitive actions, change previews, and external report deliveries.
        </p>
      </div>

      <div className="flex-1 min-h-0 overflow-y-auto space-y-3">
        <LoadingBar active={loading && !empty} />
        {loading && empty ? (
          <div className="glass-panel rounded-2xl p-4">
            <SkeletonRows count={4} />
          </div>
        ) : empty ? (
          <div className="glass-panel rounded-2xl p-6">
            <EmptyState
              icon={ShieldCheck}
              title="All clear"
              description="No pending action approvals, state-change previews, or outbound deliveries require your review."
            />
          </div>
        ) : (
          <>
            {approvals.length > 0 && (
              <div className="glass-panel rounded-2xl p-4 space-y-2.5">
                <p className="label-eyebrow">Pending Action Approvals</p>
                {approvals.map((a) => (
                  <div key={a.id} className="surface-card rounded-2xl p-4 space-y-2.5">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <p className="text-[13.5px] font-semibold capitalize">{a.action_type.replace(/_/g, ' ')}</p>
                        <p className="text-[12.5px] text-[var(--text-secondary)] mt-0.5">{a.reason}</p>
                      </div>
                      <StatusBadge status={a.risk_level} />
                    </div>
                    <p className="text-[11px] font-mono-code text-[var(--text-muted)] break-all">
                      action_hash: {a.action_hash}
                    </p>
                    <div className="flex gap-2">
                      <Button variant="primary" size="sm" loading={busyActionId === a.id} onClick={() => handleActionApprove(a)}>
                        {busyActionId !== a.id && <Check className="h-3.5 w-3.5" />} Approve &amp; Resume
                      </Button>
                      <Button variant="danger" size="sm" disabled={busyActionId === a.id} onClick={() => handleActionReject(a)}>
                        <X className="h-3.5 w-3.5" /> Reject
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            )}

            {deliveries.length > 0 && (
              <div className="glass-panel rounded-2xl p-4 space-y-2.5">
                <p className="label-eyebrow">Pending Delivery Approvals</p>
                {deliveries.map((d) => (
                  <div key={d.id} className="surface-card rounded-2xl p-4 space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <p className="text-[13.5px] font-semibold capitalize">
                        {d.channel} → {d.recipients_json.join(', ')}
                      </p>
                      <StatusBadge status={d.transport_mode} />
                    </div>
                    {d.subject && <p className="text-[12.5px] font-medium">{d.subject}</p>}
                    <p className="text-[12px] text-[var(--text-muted)]">{d.body_preview}</p>
                    <div className="flex gap-2">
                      <Button variant="primary" size="sm" loading={sendingId === d.id} onClick={() => handleDeliveryApproveAndSend(d)}>
                        {sendingId !== d.id && <Send className="h-3.5 w-3.5" />} {sendingId === d.id ? 'Sending…' : 'Approve & Send'}
                      </Button>
                      <Button variant="danger" size="sm" disabled={sendingId === d.id} onClick={() => handleDeliveryReject(d)}>
                        <X className="h-3.5 w-3.5" /> Reject
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            )}

            {previews.length > 0 && (
              <div className="glass-panel rounded-2xl p-4 space-y-2.5">
                <p className="label-eyebrow">Recent Change Previews</p>
                {previews.slice(0, 10).map((p) => (
                  <div key={p.id} className="surface-card rounded-2xl p-4 space-y-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[13px] font-medium">{p.proposed_operation} · {p.target_record || p.target_application}</span>
                      <StatusBadge status={p.status} />
                    </div>
                    <ul className="text-[12px] text-[var(--text-secondary)] list-disc pl-4 space-y-0.5">
                      {p.consequences_json.map((c, idx) => <li key={idx}>{c}</li>)}
                    </ul>
                  </div>
                ))}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
