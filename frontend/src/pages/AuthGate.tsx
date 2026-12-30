import React, { useState } from 'react';
import { motion } from 'framer-motion';
import { ArrowRight, ExternalLink, KeyRound, ShieldCheck, Sun, Moon } from 'lucide-react';
import { api, setStoredApiKey } from '../lib/api';
import { Button, Input } from '../components/ui/Glass';
import { useTheme } from '../context/ThemeContext';

export function AuthGate({ onAuthenticated }: { onAuthenticated: (key: string) => void }) {
  const { resolvedTheme, setTheme } = useTheme();
  const [apiKey, setApiKey] = useState('');
  const [loading, setLoading] = useState(false);
  const [demoLoading, setDemoLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = apiKey.trim();
    if (!trimmed) {
      setError('Enter your Z-Operator API key to continue.');
      return;
    }
    setLoading(true);
    setError(null);
    try {
      await api.validateKey(trimmed);
      setStoredApiKey(trimmed);
      onAuthenticated(trimmed);
    } catch (err: any) {
      setError(err?.message || 'Unable to authenticate with backend. Verify the server and key.');
    } finally {
      setLoading(false);
    }
  };

  const handleUseDemoKey = async () => {
    setDemoLoading(true);
    setError(null);
    try {
      const demo = await api.getDemoKey();
      setApiKey(demo.api_key);
      await api.validateKey(demo.api_key);
      setStoredApiKey(demo.api_key);
      onAuthenticated(demo.api_key);
    } catch (err: any) {
      setError(
        err?.message ||
          'Unable to sign in with the Z-CRM demo account. Ensure both backends are awake.',
      );
    } finally {
      setDemoLoading(false);
    }
  };

  return (
    <div className="min-h-full w-full flex flex-col items-center justify-center p-6 relative">
      <div className="fixed top-4 right-4">
        <Button
          variant="glass"
          size="icon"
          onClick={() => setTheme(resolvedTheme === 'dark' ? 'light' : 'dark')}
          aria-label="Toggle theme"
        >
          {resolvedTheme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
        </Button>
      </div>

      <motion.div
        initial={{ opacity: 0, y: 12, scale: 0.98 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        transition={{ duration: 0.32, ease: [0.23, 1, 0.32, 1] }}
        className="w-full max-w-[410px]"
      >
        <div className="flex flex-col items-center text-center mb-7">
          <div className="h-12 w-12 rounded-[18px] bg-[var(--text-primary)] text-[var(--text-inverted)] flex items-center justify-center font-semibold text-xl tracking-tight shadow-[var(--shadow-floating)] mb-4">
            Z
          </div>
          <h1 className="text-[24px] font-semibold tracking-[-0.03em] text-[var(--text-primary)]">
            Z-Operator
          </h1>
          <p className="text-[13px] text-[var(--text-secondary)] mt-1.5 max-w-xs leading-relaxed">
            Autonomous browser productivity with human approvals, zero-AI workflow replay, and verifiable evidence.
          </p>
        </div>

        <form onSubmit={handleSubmit} className="glass-chrome rounded-3xl p-6 space-y-4">
          <div className="space-y-1.5">
            <label htmlFor="zop-api-key" className="text-[12px] font-medium text-[var(--text-secondary)] flex items-center gap-1.5">
              <KeyRound className="h-3.5 w-3.5 text-[var(--text-muted)]" strokeWidth={1.6} />
              Workspace API Key
            </label>
            <Input
              id="zop-api-key"
              type="password"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder="Paste your zcrm_* or workspace API key"
              autoFocus
            />
          </div>

          {error && (
            <div className="rounded-xl px-3 py-2 text-[12px] bg-[var(--status-danger-soft)] text-[var(--status-danger)]">
              {error}
            </div>
          )}

          <Button type="submit" variant="primary" loading={loading} disabled={demoLoading} className="w-full h-10">
            {loading ? 'Connecting…' : 'Enter Workspace'}
            {!loading && <ArrowRight className="h-3.5 w-3.5" />}
          </Button>

          <Button
            type="button"
            variant="glass"
            loading={demoLoading}
            disabled={loading}
            onClick={handleUseDemoKey}
            className="w-full h-9 text-[12.5px]"
          >
            {demoLoading ? 'Connecting Z-CRM demo…' : 'Use demo key (Z-CRM)'}
          </Button>

          <div className="pt-2 border-t border-[var(--border-hairline)] flex items-center justify-between text-[11px] text-[var(--text-muted)]">
            <span className="flex items-center gap-1.5">
              <ShieldCheck className="h-3.5 w-3.5 text-[var(--status-success)]" strokeWidth={1.6} />
              User-isolated session
            </span>
            <a
              href="https://z-crm-snowy.vercel.app/admin"
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 text-[var(--accent)] hover:underline font-medium"
            >
              Manage keys
              <ExternalLink className="h-3 w-3 shrink-0" />
            </a>
          </div>
        </form>

        <p className="text-center text-[11px] text-[var(--text-muted)] mt-5">
          Autonomous execution · Human-approved · Zero-AI replay
        </p>
      </motion.div>

      <div className="fixed bottom-4 right-4 z-10 w-[260px] max-w-[calc(100vw-2rem)] rounded-2xl border border-[var(--border-hairline)] glass-chrome px-3.5 py-2.5 text-[11px] text-[var(--text-secondary)] space-y-1">
        <p className="font-medium text-[var(--text-primary)]">
          Ensure Render backends are awake
        </p>
        <p className="text-[var(--text-muted)] leading-snug">
          Free instances sleep when idle:
        </p>
        <div className="flex flex-col gap-1 pt-0.5">
          <a
            href="https://z-operator-backend-j8zz.onrender.com/health"
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-[var(--accent)] hover:underline font-medium"
          >
            Z-Operator Backend
            <ExternalLink className="h-3 w-3 shrink-0" />
          </a>
          <a
            href="https://z-crm-backend.onrender.com/health"
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-[var(--accent)] hover:underline font-medium"
          >
            Z-CRM Backend
            <ExternalLink className="h-3 w-3 shrink-0" />
          </a>
        </div>
      </div>
    </div>
  );
}
