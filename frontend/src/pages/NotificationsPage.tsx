import React, { useEffect, useState } from 'react';
import { Bell, Check, CheckCheck } from 'lucide-react';
import type { NotificationItem } from '../types/api';
import { api } from '../lib/api';
import { Button, EmptyState, LoadingBar, SkeletonRows, StatusBadge } from '../components/ui/Glass';
import { useToast } from '../context/ToastContext';

export function NotificationsPage({
  onNotificationsChanged,
}: {
  onNotificationsChanged?: () => void;
}) {
  const toast = useToast();
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [filter, setFilter] = useState<'all' | 'unread'>('all');
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [markingAll, setMarkingAll] = useState(false);

  const load = async () => {
    setLoading(true);
    try {
      const list = await api.listNotifications(filter === 'unread');
      setItems(list);
      onNotificationsChanged?.();
    } catch (err: any) {
      toast.push('Failed to load notifications', 'error', err?.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, [filter]);

  const markRead = async (id: string) => {
    setBusyId(id);
    try {
      await api.markNotificationRead(id);
      toast.push('Marked as read', 'info');
      await load();
    } catch (err: any) {
      toast.push('Failed to update notification', 'error', err?.message);
    } finally {
      setBusyId(null);
    }
  };

  const markAllRead = async () => {
    const unread = items.filter((n) => !n.is_read);
    if (unread.length === 0) return;
    setMarkingAll(true);
    try {
      await Promise.all(unread.map((n) => api.markNotificationRead(n.id)));
      toast.push(`Marked ${unread.length} as read`, 'success');
      await load();
    } catch (err: any) {
      toast.push('Failed to mark all read', 'error', err?.message);
    } finally {
      setMarkingAll(false);
    }
  };

  const unreadCount = items.filter((n) => !n.is_read).length;

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-hidden">
      <div className="glass-panel rounded-2xl px-5 py-3.5 flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div>
          <h1 className="heading-page text-[20px]">Notifications</h1>
          <p className="text-[12.5px] text-[var(--text-muted)] mt-0.5">
            Task alerts, website changes, scheduled run updates, and approval notices.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <div className="flex items-center p-0.5 rounded-xl bg-[var(--surface-subtle)] border border-[var(--border-hairline)]">
            {(['all', 'unread'] as const).map((tab) => (
              <button
                key={tab}
                onClick={() => setFilter(tab)}
                className={`pressable px-3 py-1 rounded-lg text-[12px] font-medium capitalize cursor-pointer ${
                  filter === tab
                    ? 'bg-[var(--surface-solid)] text-[var(--text-primary)] shadow-[var(--shadow-subtle)]'
                    : 'text-[var(--text-muted)] hover:text-[var(--text-primary)]'
                }`}
              >
                {tab}
              </button>
            ))}
          </div>
          {unreadCount > 0 && (
            <Button variant="secondary" size="sm" loading={markingAll} onClick={markAllRead}>
              {!markingAll && <CheckCheck className="h-3.5 w-3.5" />}
              {markingAll ? 'Updating…' : 'Mark all read'}
            </Button>
          )}
        </div>
      </div>

      <div className="flex-1 min-h-0 glass-panel rounded-2xl overflow-y-auto">
        <LoadingBar active={loading && items.length > 0} />
        {loading && items.length === 0 ? (
          <SkeletonRows count={4} />
        ) : items.length === 0 ? (
          <EmptyState
            icon={Bell}
            title={filter === 'unread' ? 'No unread notifications' : 'All quiet here'}
            description={
              filter === 'unread'
                ? 'You have caught up on every alert.'
                : 'Notifications for completed tasks, approvals, and website changes will appear here.'
            }
          />
        ) : (
          <div className="divide-y divide-[var(--border-hairline)]">
            {items.map((n) => (
              <div
                key={n.id}
                className={`px-5 py-4 flex items-start justify-between gap-4 transition-colors ${
                  n.is_read ? 'opacity-65' : 'bg-[var(--accent-soft)]/25'
                }`}
              >
                <div className="min-w-0 space-y-1">
                  <div className="flex items-center gap-2 flex-wrap">
                    {!n.is_read && (
                      <span className="h-2 w-2 rounded-full bg-[var(--accent)] shrink-0" />
                    )}
                    <p className="text-[13.5px] font-semibold text-[var(--text-primary)]">{n.title}</p>
                    <StatusBadge status={n.category} />
                  </div>
                  <p className="text-[12.5px] text-[var(--text-secondary)] leading-relaxed">{n.message}</p>
                  <p className="text-[11px] text-[var(--text-muted)] tabular-nums">
                    {new Date(n.created_at).toLocaleString()}
                  </p>
                </div>
                {!n.is_read && (
                  <Button variant="ghost" size="sm" loading={busyId === n.id} onClick={() => markRead(n.id)} className="shrink-0">
                    {busyId !== n.id && <Check className="h-3.5 w-3.5" />} Read
                  </Button>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
