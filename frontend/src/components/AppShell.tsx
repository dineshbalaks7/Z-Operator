import React, { useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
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
  TrendingDown,
  PanelLeftClose,
  PanelLeftOpen,
  Sun,
  Moon,
  Search,
  LogOut,
  Menu,
  X,
  Command,
} from 'lucide-react';
import type { NavRoute } from './CommandPalette';
import { useTheme } from '../context/ThemeContext';
import { Button } from './ui/Glass';

interface NavGroup {
  label: string;
  items: {
    id: NavRoute;
    label: string;
    icon: React.ComponentType<{ className?: string; strokeWidth?: number }>;
    iconColor: string;
    badge?: number;
  }[];
}

export function AppShell({
  route,
  onNavigate,
  pendingApprovals,
  unreadNotifications,
  backendOnline,
  onOpenPalette,
  onSignOut,
  children,
}: {
  route: NavRoute;
  onNavigate: (r: NavRoute) => void;
  pendingApprovals: number;
  unreadNotifications: number;
  backendOnline: boolean;
  onOpenPalette: () => void;
  onSignOut: () => void;
  children: React.ReactNode;
}) {
  const { resolvedTheme, setTheme } = useTheme();
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);

  const groups: NavGroup[] = [
    {
      label: 'Workspace',
      items: [
        { id: 'ask', label: 'Ask Z-Operator', icon: Sparkles, iconColor: 'text-blue-600 dark:text-blue-400' },
        { id: 'browser', label: 'Browser Studio', icon: Globe, iconColor: 'text-teal-600 dark:text-teal-400' },
      ],
    },
    {
      label: 'Automation',
      items: [
        { id: 'workflows', label: 'My Workflows', icon: WorkflowIcon, iconColor: 'text-indigo-600 dark:text-indigo-400' },
        { id: 'teach', label: 'Teach Mode', icon: CircleDot, iconColor: 'text-rose-600 dark:text-rose-400' },
        { id: 'bulk', label: 'Bulk Operator', icon: Layers, iconColor: 'text-amber-600 dark:text-amber-400' },
        { id: 'reports', label: 'Report Studio', icon: FileSpreadsheet, iconColor: 'text-emerald-600 dark:text-emerald-400' },
      ],
    },
    {
      label: 'Operations',
      items: [
        { id: 'scheduler', label: 'Scheduler', icon: CalendarClock, iconColor: 'text-sky-600 dark:text-sky-400' },
        { id: 'radar', label: 'Leak Radar', icon: TrendingDown, iconColor: 'text-rose-600 dark:text-rose-400' },
        { id: 'watcher', label: 'Website Watcher', icon: Radar, iconColor: 'text-violet-600 dark:text-violet-400' },
        { id: 'approvals', label: 'Approval Inbox', icon: ShieldCheck, iconColor: 'text-orange-600 dark:text-orange-400', badge: pendingApprovals },
        { id: 'notifications', label: 'Notifications', icon: Bell, iconColor: 'text-yellow-600 dark:text-yellow-400', badge: unreadNotifications },
      ],
    },
    {
      label: 'Insights',
      items: [
        { id: 'history', label: 'Task History', icon: History, iconColor: 'text-slate-600 dark:text-slate-400' },
        { id: 'analytics', label: 'Analytics', icon: BarChart3, iconColor: 'text-cyan-600 dark:text-cyan-400' },
        { id: 'team', label: 'Team Contacts', icon: Users, iconColor: 'text-pink-600 dark:text-pink-400' },
        { id: 'settings', label: 'Settings', icon: Settings, iconColor: 'text-zinc-600 dark:text-zinc-400' },
      ],
    },
  ];

  const renderSidebarContent = (isCollapsed: boolean, closeMobile?: () => void) => (
    <div className="flex flex-col h-full select-none">
      {/* Brand header */}
      <div className={`flex items-center ${isCollapsed ? 'justify-center px-2' : 'justify-between px-3.5'} h-14 shrink-0`}>
        <button
          onClick={() => {
            onNavigate('ask');
            closeMobile?.();
          }}
          className="flex items-center gap-2.5 cursor-pointer"
        >
          <div className="h-7 w-7 rounded-xl bg-[var(--text-primary)] text-[var(--text-inverted)] flex items-center justify-center font-semibold text-[13px] tracking-tight shrink-0 shadow-[var(--shadow-subtle)]">
            Z
          </div>
          {!isCollapsed && (
            <span className="text-[14px] font-semibold tracking-[-0.02em] text-[var(--text-primary)] whitespace-nowrap">
              Z-Operator
            </span>
          )}
        </button>
        {!isCollapsed && !closeMobile && (
          <Button
            variant="ghost"
            size="icon"
            onClick={() => setCollapsed(true)}
            aria-label="Collapse sidebar"
            className="h-7 w-7"
          >
            <PanelLeftClose className="h-3.5 w-3.5" strokeWidth={1.6} />
          </Button>
        )}
        {closeMobile && (
          <Button variant="ghost" size="icon" onClick={closeMobile} aria-label="Close navigation">
            <X className="h-4 w-4" />
          </Button>
        )}
      </div>

      {/* Quick command search trigger */}
      <div className={`${isCollapsed ? 'px-2' : 'px-3'} mb-2`}>
        <button
          onClick={onOpenPalette}
          className={`pressable w-full flex items-center ${isCollapsed ? 'justify-center h-9' : 'justify-between px-2.5 h-8'} rounded-xl bg-[var(--surface-subtle)] hover:bg-[var(--surface-hover)] border border-[var(--border-hairline)] text-[var(--text-muted)] cursor-pointer`}
          aria-label="Open command palette"
        >
          <span className="flex items-center gap-2 text-[12px]">
            <Search className="h-3.5 w-3.5 shrink-0" strokeWidth={1.7} />
            {!isCollapsed && <span>Jump to...</span>}
          </span>
          {!isCollapsed && (
            <span className="flex items-center gap-0.5 text-[10px] font-medium px-1.5 py-0.5 rounded bg-[var(--surface-solid)] border border-[var(--border-hairline)]">
              <Command className="h-2.5 w-2.5" />K
            </span>
          )}
        </button>
      </div>

      {/* Nav groups */}
      <nav className="flex-1 overflow-y-auto px-2.5 py-1 space-y-4" aria-label="Primary navigation">
        {groups.map((group) => (
          <div key={group.label}>
            {!isCollapsed && <p className="label-eyebrow px-2.5 mb-1.5">{group.label}</p>}
            <div className="space-y-0.5">
              {group.items.map((item) => {
                const Icon = item.icon;
                const active = route === item.id;
                return (
                  <button
                    key={item.id}
                    onClick={() => {
                      onNavigate(item.id);
                      closeMobile?.();
                    }}
                    title={isCollapsed ? item.label : undefined}
                    className={`pressable relative w-full flex items-center ${
                      isCollapsed ? 'justify-center h-9 px-0' : 'justify-between px-2.5 h-8'
                    } rounded-xl text-[13px] font-medium cursor-pointer ${
                      active
                        ? 'text-[var(--text-primary)]'
                        : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--surface-hover)]'
                    }`}
                  >
                    {active && (
                      <motion.span
                        layoutId={closeMobile ? 'mobile-nav-pill' : 'desktop-nav-pill'}
                        transition={{ type: 'spring', bounce: 0, duration: 0.28 }}
                        className="absolute inset-0 rounded-xl bg-[var(--surface-solid)] border border-[var(--border-hairline)] shadow-[var(--shadow-subtle)]"
                      />
                    )}
                    <span className="relative z-10 flex items-center gap-2.5 min-w-0">
                      <Icon
                        className={`h-4 w-4 shrink-0 ${item.iconColor}`}
                        strokeWidth={1.75}
                      />
                      {!isCollapsed && <span className="truncate">{item.label}</span>}
                    </span>
                    {!isCollapsed && item.badge !== undefined && item.badge > 0 && (
                      <span className="relative z-10 min-w-[18px] h-[18px] px-1 rounded-full bg-[var(--accent)] text-white text-[10px] font-semibold flex items-center justify-center tabular-nums">
                        {item.badge > 99 ? '99+' : item.badge}
                      </span>
                    )}
                    {isCollapsed && item.badge !== undefined && item.badge > 0 && (
                      <span className="absolute top-1.5 right-1.5 z-10 h-1.5 w-1.5 rounded-full bg-[var(--accent)]" />
                    )}
                  </button>
                );
              })}
            </div>
          </div>
        ))}
      </nav>

      {/* Bottom utilities */}
      <div className={`shrink-0 border-t border-[var(--border-hairline)] p-2.5 ${isCollapsed ? 'flex flex-col items-center gap-1.5' : 'space-y-2'}`}>
        {isCollapsed && (
          <Button variant="ghost" size="icon" onClick={() => setCollapsed(false)} aria-label="Expand sidebar">
            <PanelLeftOpen className="h-4 w-4" strokeWidth={1.6} />
          </Button>
        )}
        <div className={`flex items-center ${isCollapsed ? 'flex-col gap-1.5' : 'justify-between px-1'}`}>
          {!isCollapsed && (
            <div className="flex items-center gap-1.5 text-[11px] text-[var(--text-muted)]">
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  backendOnline ? 'bg-[var(--status-success)]' : 'bg-[var(--status-danger)]'
                }`}
              />
              <span>{backendOnline ? 'Groq · gpt-oss-20b' : 'Offline'}</span>
            </div>
          )}
          <div className={`flex items-center ${isCollapsed ? 'flex-col gap-1' : 'gap-0.5'}`}>
            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7"
              onClick={() => setTheme(resolvedTheme === 'dark' ? 'light' : 'dark')}
              aria-label="Toggle theme"
              title="Toggle theme"
            >
              {resolvedTheme === 'dark' ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
            </Button>
            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7"
              onClick={onSignOut}
              aria-label="Sign out"
              title="Sign out"
            >
              <LogOut className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>
      </div>
    </div>
  );

  return (
    <div className="h-full w-full flex flex-col lg:flex-row p-2.5 lg:p-3 gap-2.5 lg:gap-3 overflow-hidden">
      {/* Mobile top bar */}
      <header className="lg:hidden glass-chrome rounded-2xl h-12 px-3 flex items-center justify-between shrink-0">
        <div className="flex items-center gap-2.5">
          <Button variant="ghost" size="icon" onClick={() => setMobileOpen(true)} aria-label="Open menu">
            <Menu className="h-4 w-4" />
          </Button>
          <span className="text-[14px] font-semibold tracking-[-0.02em]">Z-Operator</span>
        </div>
        <div className="flex items-center gap-1">
          <Button variant="ghost" size="icon" onClick={onOpenPalette} aria-label="Command palette">
            <Search className="h-4 w-4" />
          </Button>
          <Button
            variant="ghost"
            size="icon"
            onClick={() => setTheme(resolvedTheme === 'dark' ? 'light' : 'dark')}
            aria-label="Toggle theme"
          >
            {resolvedTheme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </Button>
        </div>
      </header>

      {/* Desktop floating translucent sidebar */}
      <motion.aside
        animate={{ width: collapsed ? 68 : 240 }}
        transition={{ type: 'spring', bounce: 0, duration: 0.3 }}
        className="hidden lg:flex flex-col glass-chrome rounded-2xl shrink-0 overflow-hidden"
      >
        {renderSidebarContent(collapsed)}
      </motion.aside>

      {/* Mobile drawer navigation */}
      <AnimatePresence>
        {mobileOpen && (
          <div className="fixed inset-0 z-50 lg:hidden flex">
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              className="absolute inset-0 bg-black/35 backdrop-blur-[3px]"
              onClick={() => setMobileOpen(false)}
            />
            <motion.aside
              initial={{ x: '-100%' }}
              animate={{ x: 0 }}
              exit={{ x: '-100%' }}
              transition={{ type: 'spring', bounce: 0, duration: 0.3 }}
              className="glass-popover relative z-10 h-full w-64 rounded-r-2xl"
            >
              {renderSidebarContent(false, () => setMobileOpen(false))}
            </motion.aside>
          </div>
        )}
      </AnimatePresence>

      {/* Main view canvas */}
      <main className="flex-1 min-w-0 min-h-0 flex flex-col overflow-hidden">
        <AnimatePresence mode="wait">
          <motion.div
            key={route}
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.18, ease: [0.23, 1, 0.32, 1] }}
            className="flex-1 min-w-0 min-h-0 flex flex-col overflow-hidden"
          >
            {children}
          </motion.div>
        </AnimatePresence>
      </main>
    </div>
  );
}
