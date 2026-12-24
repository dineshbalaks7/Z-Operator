import React, { useEffect, useState } from 'react';
import { Sun, Moon, Monitor, ShieldCheck, LogOut } from 'lucide-react';
import type { DeliveryConfigStatus } from '../types/api';
import { api } from '../lib/api';
import { useTheme, type ThemePref } from '../context/ThemeContext';
import { Button, StatusBadge } from '../components/ui/Glass';

export function SettingsPage({
  onSignOut,
}: {
  onSignOut: () => void;
}) {
  const { theme, setTheme, reducedTransparency, setReducedTransparency } = useTheme();
  const [configStatus, setConfigStatus] = useState<DeliveryConfigStatus | null>(null);

  useEffect(() => {
    api
      .deliveryConfigStatus()
      .then(setConfigStatus)
      .catch(() => {});
  }, []);

  const themes: { id: ThemePref; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
    { id: 'light', label: 'Light', icon: Sun },
    { id: 'dark', label: 'Dark', icon: Moon },
    { id: 'system', label: 'System', icon: Monitor },
  ];

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-y-auto">
      <div className="glass-panel rounded-2xl px-5 py-3.5 shrink-0">
        <h1 className="heading-page text-[20px]">Settings</h1>
        <p className="text-[12.5px] text-[var(--text-muted)] mt-0.5">
          Appearance, accessibility preferences, delivery transport readiness, and account controls.
        </p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
        <div className="glass-panel rounded-2xl p-5 space-y-4">
          <p className="heading-section text-[14px]">Appearance</p>
          <div className="grid grid-cols-3 gap-2">
            {themes.map((t) => {
              const Icon = t.icon;
              const active = theme === t.id;
              return (
                <button
                  key={t.id}
                  onClick={() => setTheme(t.id)}
                  className={`pressable h-10 rounded-xl border text-[13px] font-medium flex items-center justify-center gap-2 cursor-pointer ${
                    active
                      ? 'bg-[var(--accent-soft)] text-[var(--accent)] border-[var(--accent)]/40'
                      : 'bg-[var(--surface-solid)] text-[var(--text-secondary)] border-[var(--border-hairline)] hover:bg-[var(--surface-hover)]'
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  {t.label}
                </button>
              );
            })}
          </div>
          <label className="flex items-center justify-between gap-3 pt-2 border-t border-[var(--border-hairline)] cursor-pointer">
            <div>
              <p className="text-[13px] font-medium">Reduce transparency</p>
              <p className="text-[11.5px] text-[var(--text-muted)]">Use solid frosted surfaces for higher contrast.</p>
            </div>
            <input
              type="checkbox"
              checked={reducedTransparency}
              onChange={(e) => setReducedTransparency(e.target.checked)}
              className="h-4 w-4 accent-[var(--accent)]"
            />
          </label>
        </div>

        <div className="glass-panel rounded-2xl p-5 space-y-3">
          <p className="heading-section text-[14px]">Delivery Transports</p>
          <div className="surface-card rounded-xl p-3 flex items-center justify-between">
            <div>
              <p className="text-[13px] font-medium">Email</p>
              <p className="text-[11.5px] text-[var(--text-muted)]">
                {configStatus ? `${configStatus.email.transport} · ${configStatus.email.from_address}` : 'Loading...'}
              </p>
            </div>
            <StatusBadge status={configStatus?.email.smtp_configured ? 'active' : 'preview'} />
          </div>
          <div className="surface-card rounded-xl p-3 flex items-center justify-between">
            <div>
              <p className="text-[13px] font-medium">WhatsApp Business API</p>
              <p className="text-[11.5px] text-[var(--text-muted)]">
                {configStatus?.whatsapp.limitation || configStatus?.whatsapp.transport || 'Loading...'}
              </p>
            </div>
            <StatusBadge status={configStatus?.whatsapp.official_api_configured ? 'active' : 'preview'} />
          </div>
          <div className="pt-2 border-t border-[var(--border-hairline)] flex items-center justify-between">
            <span className="flex items-center gap-1.5 text-[12px] text-[var(--text-muted)]">
              <ShieldCheck className="h-3.5 w-3.5 text-[var(--status-success)]" />
              Credentials never exposed to client
            </span>
            <Button variant="danger" size="sm" onClick={onSignOut}>
              <LogOut className="h-3 w-3" /> Sign Out
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
