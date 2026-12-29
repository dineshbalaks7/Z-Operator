import React, { useEffect, useMemo, useRef, useState } from 'react';
import { clsx } from 'clsx';
import { motion, AnimatePresence } from 'framer-motion';
import { X, ChevronDown, Check, Loader2 } from 'lucide-react';

export function Button({
  variant = 'secondary',
  size = 'md',
  loading = false,
  disabled,
  className,
  children,
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: 'primary' | 'secondary' | 'ghost' | 'danger' | 'glass';
  size?: 'sm' | 'md' | 'icon';
  loading?: boolean;
}) {
  const base =
    'pressable inline-flex items-center justify-center gap-1.5 font-medium rounded-xl whitespace-nowrap disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer select-none';
  const sizes = {
    sm: 'text-xs px-2.5 py-1.5 h-7',
    md: 'text-[13px] px-3.5 py-2 h-9',
    icon: 'h-8 w-8 p-0',
  };
  const variants = {
    primary:
      'bg-[var(--accent-btn)] text-[var(--accent-btn-text)] hover:bg-[var(--accent-btn-hover)] shadow-[0_2px_12px_-2px_var(--accent-ring)]',
    secondary:
      'bg-[var(--btn-secondary-bg)] text-[var(--text-primary)] border border-[var(--border-hairline)] hover:bg-[var(--btn-secondary-hover)] shadow-[var(--shadow-subtle)]',
    glass:
      'glass-panel text-[var(--text-primary)] hover:bg-[var(--surface-hover)]',
    ghost:
      'text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--surface-hover)]',
    danger:
      'bg-[var(--status-danger-soft)] text-[var(--status-danger)] border border-[var(--status-danger)]/20 hover:bg-[var(--status-danger)] hover:text-white',
  };
  return (
    <button
      className={clsx(base, sizes[size], variants[variant], className)}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      {...props}
    >
      {loading ? (
        <>
          <Loader2
            className={clsx(
              'animate-spin shrink-0',
              size === 'sm' ? 'h-3 w-3' : 'h-3.5 w-3.5',
            )}
            strokeWidth={2.2}
          />
          {size !== 'icon' && children}
        </>
      ) : (
        children
      )}
    </button>
  );
}

export function StatusBadge({ status }: { status: string }) {
  const normalized = (status || '').toLowerCase();
  let tone = 'bg-[var(--surface-subtle)] text-[var(--text-secondary)] border-[var(--border-hairline)]';
  let dot = 'bg-[var(--text-muted)]';

  if (['completed', 'succeeded', 'approved', 'active', 'verified', 'ok', 'accepted', 'delivered', 'promoted', 'saved', 'resumed'].includes(normalized)) {
    tone = 'bg-[var(--status-success-soft)] text-[var(--status-success)] border-transparent';
    dot = 'bg-[var(--status-success)]';
  } else if (['pending', 'running', 'planning', 'awaiting_approval', 'awaiting_manual_intervention', 'manual_takeover', 'paused', 'recording', 'preview', 'proposed', 'needs_clarification', 'suspended_budget', 'suspended_rate_limit', 'unconfirmed'].includes(normalized)) {
    tone = 'bg-[var(--status-warning-soft)] text-[var(--status-warning)] border-transparent';
    dot = 'bg-[var(--status-warning)]';
  } else if (['failed', 'error', 'cancelled', 'rejected', 'invalidated', 'blocked', 'completed_with_errors', 'ambiguous'].includes(normalized)) {
    tone = 'bg-[var(--status-danger-soft)] text-[var(--status-danger)] border-transparent';
    dot = 'bg-[var(--status-danger)]';
  }

  return (
    <span className={clsx('inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-medium border capitalize whitespace-nowrap', tone)}>
      <span className={clsx('h-1.5 w-1.5 rounded-full', dot)} />
      {normalized.replace(/_/g, ' ')}
    </span>
  );
}

export function GlassPanel({
  children,
  className,
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return <div className={clsx('glass-panel rounded-2xl', className)}>{children}</div>;
}

export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
}: {
  icon: React.ComponentType<{ className?: string; strokeWidth?: number }>;
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center text-center py-14 px-6">
      <div className="h-11 w-11 rounded-2xl bg-[var(--surface-subtle)] border border-[var(--border-hairline)] flex items-center justify-center mb-4">
        <Icon className="h-5 w-5 text-[var(--text-muted)]" strokeWidth={1.6} />
      </div>
      <h3 className="text-[14px] font-semibold text-[var(--text-primary)] mb-1">{title}</h3>
      <p className="text-[13px] text-[var(--text-muted)] max-w-sm leading-relaxed mb-5">{description}</p>
      {action}
    </div>
  );
}

export function LoadingBar({ active, className }: { active: boolean; className?: string }) {
  if (!active) return null;
  return (
    <div
      role="progressbar"
      aria-label="Loading"
      className={clsx('loading-bar-track pointer-events-none', className)}
    >
      <div className="loading-bar-indicator" />
    </div>
  );
}

export function SkeletonRows({ count = 4 }: { count?: number }) {
  return (
    <div className="space-y-3 p-4" role="status" aria-label="Loading content">
      {Array.from({ length: count }).map((_, i) => (
        <div
          key={i}
          className="skeleton h-12 w-full rounded-xl"
          style={{ opacity: Math.max(0.55, 1 - i * 0.08) }}
        />
      ))}
    </div>
  );
}

export function Modal({
  open,
  onClose,
  title,
  subtitle,
  children,
  width = 'max-w-lg',
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  children: React.ReactNode;
  width?: string;
}) {
  return (
    <AnimatePresence>
      {open && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label={title}>
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.16 }}
            className="absolute inset-0 bg-black/35 backdrop-blur-[4px]"
            onClick={onClose}
          />
          <motion.div
            initial={{ opacity: 0, scale: 0.96, y: 6 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.96, y: 4 }}
            transition={{ duration: 0.2, ease: [0.23, 1, 0.32, 1] }}
            className={clsx('glass-popover relative z-10 w-full rounded-2xl overflow-hidden', width)}
          >
            <div className="flex items-start justify-between gap-4 px-5 py-4 border-b border-[var(--border-hairline)]">
              <div>
                <h2 className="text-[15px] font-semibold tracking-[-0.015em] text-[var(--text-primary)]">{title}</h2>
                {subtitle && <p className="text-[12px] text-[var(--text-muted)] mt-0.5">{subtitle}</p>}
              </div>
              <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close modal">
                <X className="h-4 w-4" />
              </Button>
            </div>
            <div className="p-5 max-h-[75vh] overflow-y-auto">{children}</div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  );
}

export function Drawer({
  open,
  onClose,
  title,
  subtitle,
  children,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  children: React.ReactNode;
}) {
  return (
    <AnimatePresence>
      {open && (
        <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true" aria-label={title}>
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.18 }}
            className="absolute inset-0 bg-black/30 backdrop-blur-[3px]"
            onClick={onClose}
          />
          <motion.aside
            initial={{ x: '100%' }}
            animate={{ x: 0 }}
            exit={{ x: '100%' }}
            transition={{ type: 'spring', bounce: 0, duration: 0.32 }}
            className="glass-popover relative z-10 h-full w-full max-w-xl flex flex-col border-l border-[var(--border-hairline)]"
          >
            <div className="flex items-start justify-between gap-4 px-6 py-4 border-b border-[var(--border-hairline)]">
              <div>
                <h2 className="text-[15px] font-semibold tracking-[-0.015em] text-[var(--text-primary)]">{title}</h2>
                {subtitle && <p className="text-[12px] text-[var(--text-muted)] mt-0.5">{subtitle}</p>}
              </div>
              <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close drawer">
                <X className="h-4 w-4" />
              </Button>
            </div>
            <div className="flex-1 overflow-y-auto p-6">{children}</div>
          </motion.aside>
        </div>
      )}
    </AnimatePresence>
  );
}

export function Input({ className, ...props }: React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      className={clsx(
        'w-full h-9 px-3 rounded-xl text-[13px] bg-[var(--surface-solid)] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] border border-[var(--border-hairline)] focus:border-[var(--accent)] focus:outline-none transition-colors',
        className,
      )}
      {...props}
    />
  );
}

interface SelectOption {
  value: string;
  label: React.ReactNode;
  text: string;
  disabled?: boolean;
}

export function Select({
  className,
  children,
  value,
  defaultValue,
  onChange,
  disabled,
  id,
  name,
  'aria-label': ariaLabel,
  'aria-invalid': ariaInvalid,
}: React.SelectHTMLAttributes<HTMLSelectElement>) {
  const options = useMemo<SelectOption[]>(() => {
    const list: SelectOption[] = [];
    React.Children.forEach(children, (child) => {
      if (React.isValidElement<{ value?: string | number; children?: React.ReactNode; disabled?: boolean }>(child)) {
        if (child.type === 'option') {
          const text =
            typeof child.props.children === 'string'
              ? child.props.children
              : typeof child.props.children === 'number'
                ? String(child.props.children)
                : React.Children.toArray(child.props.children)
                    .map((c) => (typeof c === 'string' || typeof c === 'number' ? String(c) : ''))
                    .join('');
          list.push({
            value: child.props.value !== undefined ? String(child.props.value) : text,
            label: child.props.children,
            text,
            disabled: child.props.disabled,
          });
        }
      }
    });
    return list;
  }, [children]);

  const [open, setOpen] = useState(false);
  const [internalValue, setInternalValue] = useState<string>(
    defaultValue !== undefined ? String(defaultValue) : options[0]?.value ?? '',
  );
  const [highlightIdx, setHighlightIdx] = useState(0);
  const rootRef = useRef<HTMLDivElement>(null);

  const selectedValue = value !== undefined ? String(value) : internalValue;
  const selectedOpt = options.find((o) => o.value === selectedValue) || options[0];

  useEffect(() => {
    if (!open) return;
    const idx = Math.max(0, options.findIndex((o) => o.value === selectedValue));
    setHighlightIdx(idx);

    const onClickOutside = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        setOpen(false);
      } else if (e.key === 'ArrowDown') {
        e.preventDefault();
        setHighlightIdx((i) => Math.min(options.length - 1, i + 1));
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setHighlightIdx((i) => Math.max(0, i - 1));
      } else if (e.key === 'Enter') {
        e.preventDefault();
        const opt = options[highlightIdx];
        if (opt && !opt.disabled) {
          commit(opt.value);
        }
      }
    };
    document.addEventListener('mousedown', onClickOutside);
    window.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onClickOutside);
      window.removeEventListener('keydown', onKey);
    };
  }, [open, options, selectedValue, highlightIdx]);

  const commit = (nextVal: string) => {
    if (value === undefined) setInternalValue(nextVal);
    onChange?.({
      target: { value: nextVal, name: name || '' },
      currentTarget: { value: nextVal, name: name || '' },
    } as React.ChangeEvent<HTMLSelectElement>);
    setOpen(false);
  };

  return (
    <div ref={rootRef} className={clsx('relative w-full min-w-0', className)}>
      <button
        id={id}
        type="button"
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={ariaLabel}
        aria-invalid={ariaInvalid}
        onClick={() => !disabled && setOpen((v) => !v)}
        className={clsx(
          'pressable w-full h-9 px-3 rounded-xl text-[13px] bg-[var(--surface-solid)] text-[var(--text-primary)] border flex items-center justify-between gap-2 text-left cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed',
          open
            ? 'border-[var(--accent)] shadow-[0_0_0_3px_var(--accent-ring)]'
            : 'border-[var(--border-hairline)] hover:border-[var(--border-strong)]',
        )}
      >
        <span className="truncate">{selectedOpt ? selectedOpt.label : 'Select...'}</span>
        <ChevronDown
          className={clsx(
            'h-3.5 w-3.5 text-[var(--text-muted)] shrink-0 transition-transform duration-150',
            open && 'rotate-180 text-[var(--accent)]',
          )}
          strokeWidth={1.8}
        />
      </button>

      <AnimatePresence>
        {open && (
          <motion.ul
            role="listbox"
            initial={{ opacity: 0, y: -4, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -3, scale: 0.98 }}
            transition={{ duration: 0.14, ease: [0.23, 1, 0.32, 1] }}
            className="glass-popover absolute left-0 right-0 mt-1.5 z-50 rounded-xl p-1 max-h-60 overflow-y-auto origin-top"
          >
            {options.map((opt, idx) => {
              const isSelected = opt.value === selectedValue;
              const isHighlighted = idx === highlightIdx;
              return (
                <li
                  key={`${opt.value}-${idx}`}
                  role="option"
                  aria-selected={isSelected}
                  onMouseEnter={() => setHighlightIdx(idx)}
                  onClick={() => !opt.disabled && commit(opt.value)}
                  className={clsx(
                    'flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg text-[13px] cursor-pointer transition-colors',
                    opt.disabled && 'opacity-40 cursor-not-allowed',
                    isSelected
                      ? 'bg-[var(--accent-soft)] text-[var(--accent)] font-medium'
                      : isHighlighted
                        ? 'bg-[var(--surface-hover)] text-[var(--text-primary)]'
                        : 'text-[var(--text-secondary)]',
                  )}
                >
                  <span className="truncate">{opt.label}</span>
                  {isSelected && <Check className="h-3.5 w-3.5 shrink-0" strokeWidth={2} />}
                </li>
              );
            })}
          </motion.ul>
        )}
      </AnimatePresence>
    </div>
  );
}

export function Textarea({ className, ...props }: React.TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return (
    <textarea
      className={clsx(
        'w-full p-3 rounded-xl text-[13px] bg-[var(--surface-solid)] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] border border-[var(--border-hairline)] focus:border-[var(--accent)] focus:outline-none transition-colors resize-none',
        className,
      )}
      {...props}
    />
  );
}
