import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Sparkles,
  Globe,
  Workflow as WorkflowIcon,
  CircleDot,
  Layers,
  FileSpreadsheet,
  CalendarClock,
  Radar,
  ShieldCheck,
  Bell,
  History,
  BarChart3,
  Settings,
  Users,
  Search,
  Sun,
  Moon,
  ArrowRight,
} from 'lucide-react';
import { useTheme } from '../context/ThemeContext';

export type NavRoute =
  | 'ask'
  | 'browser'
  | 'workflows'
  | 'teach'
  | 'bulk'
  | 'reports'
  | 'scheduler'
  | 'watcher'
  | 'radar'
  | 'approvals'
  | 'notifications'
  | 'history'
  | 'analytics'
  | 'team'
  | 'settings';

interface CommandItem {
  id: string;
  label: string;
  section: string;
  icon: React.ComponentType<{ className?: string; strokeWidth?: number }>;
  iconColor: string;
  keywords?: string;
  action: () => void;
}

export function CommandPalette({
  open,
  onClose,
  onNavigate,
}: {
  open: boolean;
  onClose: () => void;
  onNavigate: (route: NavRoute) => void;
}) {
  const { resolvedTheme, setTheme } = useTheme();
  const [query, setQuery] = useState('');
  const [activeIdx, setActiveIdx] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  const items: CommandItem[] = useMemo(
    () => [
      { id: 'ask', label: 'Ask Z-Operator', section: 'Workspace', icon: Sparkles, iconColor: 'text-blue-600 dark:text-blue-400', keywords: 'prompt agent chat run', action: () => onNavigate('ask') },
      { id: 'browser', label: 'Browser Studio', section: 'Workspace', icon: Globe, iconColor: 'text-teal-600 dark:text-teal-400', keywords: 'chromium session screenshot', action: () => onNavigate('browser') },
      { id: 'workflows', label: 'My Workflows', section: 'Automation', icon: WorkflowIcon, iconColor: 'text-indigo-600 dark:text-indigo-400', keywords: 'saved replay versions', action: () => onNavigate('workflows') },
      { id: 'teach', label: 'Teach Mode', section: 'Automation', icon: CircleDot, iconColor: 'text-rose-600 dark:text-rose-400', keywords: 'record actions demonstrate', action: () => onNavigate('teach') },
      { id: 'bulk', label: 'Bulk Operator', section: 'Automation', icon: Layers, iconColor: 'text-amber-600 dark:text-amber-400', keywords: 'excel csv batch upload', action: () => onNavigate('bulk') },
      { id: 'reports', label: 'Report Studio', section: 'Automation', icon: FileSpreadsheet, iconColor: 'text-emerald-600 dark:text-emerald-400', keywords: 'export xlsx download email', action: () => onNavigate('reports') },
      { id: 'scheduler', label: 'Scheduler', section: 'Operations', icon: CalendarClock, iconColor: 'text-sky-600 dark:text-sky-400', keywords: 'cron recurring timer', action: () => onNavigate('scheduler') },
      { id: 'watcher', label: 'Website Watcher', section: 'Operations', icon: Radar, iconColor: 'text-violet-600 dark:text-violet-400', keywords: 'monitor diff change alerts', action: () => onNavigate('watcher') },
      { id: 'radar', label: 'Revenue Leak Radar', section: 'Operations', icon: Radar, iconColor: 'text-rose-600 dark:text-rose-400', keywords: 'stale leads overdue followups duplicates risk', action: () => onNavigate('radar') },
      { id: 'approvals', label: 'Approval Inbox', section: 'Operations', icon: ShieldCheck, iconColor: 'text-orange-600 dark:text-orange-400', keywords: 'security preview approve reject', action: () => onNavigate('approvals') },
      { id: 'notifications', label: 'Notifications', section: 'Operations', icon: Bell, iconColor: 'text-yellow-600 dark:text-yellow-400', keywords: 'alerts unread bell updates', action: () => onNavigate('notifications') },
      { id: 'history', label: 'Task History', section: 'Insights', icon: History, iconColor: 'text-slate-600 dark:text-slate-400', keywords: 'evidence replay logs audit', action: () => onNavigate('history') },
      { id: 'analytics', label: 'Analytics', section: 'Insights', icon: BarChart3, iconColor: 'text-cyan-600 dark:text-cyan-400', keywords: 'llm tokens cache stats charts', action: () => onNavigate('analytics') },
      { id: 'settings', label: 'Settings', section: 'Insights', icon: Settings, iconColor: 'text-zinc-600 dark:text-zinc-400', keywords: 'api key theme notifications delivery', action: () => onNavigate('settings') },
      {
        id: 'toggle-theme',
        label: resolvedTheme === 'dark' ? 'Switch to Light Theme' : 'Switch to Dark Theme',
        section: 'Preferences',
        icon: resolvedTheme === 'dark' ? Sun : Moon,
        iconColor: resolvedTheme === 'dark' ? 'text-amber-400' : 'text-indigo-600',
        keywords: 'appearance dark light mode',
        action: () => setTheme(resolvedTheme === 'dark' ? 'light' : 'dark'),
      },
    ],
    [onNavigate, resolvedTheme, setTheme],
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return items;
    return items.filter(
      (i) =>
        i.label.toLowerCase().includes(q) ||
        i.section.toLowerCase().includes(q) ||
        (i.keywords || '').toLowerCase().includes(q),
    );
  }, [items, query]);

  useEffect(() => {
    if (open) {
      setQuery('');
      setActiveIdx(0);
      requestAnimationFrame(() => inputRef.current?.focus());
    }
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      } else if (e.key === 'ArrowDown') {
        e.preventDefault();
        setActiveIdx((i) => Math.min(i + 1, Math.max(0, filtered.length - 1)));
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setActiveIdx((i) => Math.max(0, i - 1));
      } else if (e.key === 'Enter' && filtered[activeIdx]) {
        e.preventDefault();
        filtered[activeIdx].action();
        onClose();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, filtered, activeIdx, onClose]);

  // Deliberately instant open/close for 100+/day keyboard command palette
  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center pt-[14vh] px-4"
      role="dialog"
      aria-modal="true"
      aria-label="Command palette"
    >
      <div className="absolute inset-0 bg-black/30 backdrop-blur-[3px]" onClick={onClose} />
      <div className="glass-popover relative z-10 w-full max-w-lg rounded-2xl overflow-hidden">
        <div className="flex items-center gap-2.5 px-4 h-12 border-b border-[var(--border-hairline)]">
          <Search className="h-4 w-4 text-[var(--text-muted)] shrink-0" strokeWidth={1.7} />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActiveIdx(0);
            }}
            placeholder="Jump to a screen or run an action..."
            className="cmd-input flex-1 bg-transparent text-[14px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none"
          />
          <kbd className="text-[10px] font-medium px-1.5 py-0.5 rounded-md bg-[var(--surface-subtle)] text-[var(--text-muted)] border border-[var(--border-hairline)]">
            ESC
          </kbd>
        </div>
        <div className="max-h-[340px] overflow-y-auto p-2">
          {filtered.length === 0 ? (
            <p className="text-[13px] text-[var(--text-muted)] text-center py-8">No matching commands</p>
          ) : (
            filtered.map((item, idx) => {
              const Icon = item.icon;
              const active = idx === activeIdx;
              return (
                <button
                  key={item.id}
                  onMouseEnter={() => setActiveIdx(idx)}
                  onClick={() => {
                    item.action();
                    onClose();
                  }}
                  className={`w-full flex items-center justify-between gap-3 px-3 py-2 rounded-xl text-left cursor-pointer ${active
                      ? 'bg-[var(--accent-soft)] text-[var(--text-primary)]'
                      : 'text-[var(--text-secondary)] hover:bg-[var(--surface-hover)]'
                    }`}
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <Icon
                      className={`h-4 w-4 shrink-0 ${item.iconColor}`}
                      strokeWidth={1.75}
                    />
                    <span className="text-[13px] font-medium truncate">{item.label}</span>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <span className="text-[11px] text-[var(--text-muted)]">{item.section}</span>
                    {active && <ArrowRight className="h-3.5 w-3.5 text-[var(--accent)]" />}
                  </div>
                </button>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
