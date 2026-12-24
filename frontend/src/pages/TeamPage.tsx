import React, { useEffect, useState } from 'react';
import {
  Users,
  Plus,
  Mail,
  MessageCircle,
  Send,
  Copy,
  Pencil,
  Trash2,
  Search,
} from 'lucide-react';
import { Button, Input, Modal } from '../components/ui/Glass';
import { useToast } from '../context/ToastContext';

export interface TeamContact {
  id: string;
  name: string;
  role: string;
  email: string;
  whatsapp: string;
  telegram_chat_id?: string;
  telegram_access?: boolean;
  department: string;
}

const STORAGE_KEY = 'zop_team_contacts';

const DEFAULT_CONTACTS: TeamContact[] = [
  {
    id: 'ceo-1',
    name: 'Chief Executive Officer',
    role: 'CEO',
    email: 'ceo@meridiancrm.demo',
    whatsapp: '+91 98765 00001',
    department: 'Executive',
  },
  {
    id: 'lead-1',
    name: 'Team Lead',
    role: 'Team Lead',
    email: 'teamlead@meridiancrm.demo',
    whatsapp: '+91 98765 00002',
    department: 'Sales Operations',
  },
  {
    id: 'mgr-1',
    name: 'Sales Manager',
    role: 'Sales Manager',
    email: 'manager@meridiancrm.demo',
    whatsapp: '+91 98765 00003',
    department: 'Sales',
  },
  {
    id: 'ops-1',
    name: 'Operations Head',
    role: 'Operations',
    email: 'ops@meridiancrm.demo',
    whatsapp: '+91 98765 00004',
    department: 'Operations',
  },
];

const EMPTY_FORM = {
  name: '',
  role: '',
  email: '',
  whatsapp: '',
  telegram_chat_id: '',
  telegram_access: false,
  department: '',
};

export function TeamPage() {
  const toast = useToast();
  const [contacts, setContacts] = useState<TeamContact[]>(() => {
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      if (saved) {
        const parsed = JSON.parse(saved);
        if (Array.isArray(parsed) && parsed.length > 0) return parsed;
      }
    } catch {
      // ignore invalid storage
    }
    return DEFAULT_CONTACTS;
  });
  const [search, setSearch] = useState('');
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<TeamContact | null>(null);
  const [form, setForm] = useState(EMPTY_FORM);

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(contacts));
    } catch {
      // ignore quota errors
    }
    const token = localStorage.getItem('z_operator_api_key') || localStorage.getItem('zop_api_key') || '';
    if (token) {
      fetch('/api/v1/team-contacts', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', 'X-API-Key': token },
        body: JSON.stringify(contacts),
      }).catch(() => {});
    }
  }, [contacts]);

  const copyValue = (label: string, value: string) => {
    if (!value) return;
    navigator.clipboard?.writeText(value);
    toast.push(`${label} copied`, 'success', value);
  };

  const openCreate = () => {
    setEditing(null);
    setForm(EMPTY_FORM);
    setModalOpen(true);
  };

  const openEdit = (c: TeamContact) => {
    setEditing(c);
    setForm({
      name: c.name,
      role: c.role,
      email: c.email,
      whatsapp: c.whatsapp,
      telegram_chat_id: c.telegram_chat_id || '',
      telegram_access: Boolean(c.telegram_access),
      department: c.department,
    });
    setModalOpen(true);
  };

  const toggleTelegramAccess = (c: TeamContact) => {
    const next = !c.telegram_access;
    if (next && !c.telegram_chat_id?.trim()) {
      openEdit(c);
      toast.push('Add Telegram Chat ID first', 'info', 'Paste their numeric Chat ID and enable access.');
      return;
    }
    setContacts((prev) =>
      prev.map((item) => (item.id === c.id ? { ...item, telegram_access: next } : item)),
    );
    toast.push(
      next ? 'Telegram access enabled' : 'Telegram access revoked',
      next ? 'success' : 'info',
      c.name,
    );
  };

  const handleSave = (e: React.FormEvent) => {
    e.preventDefault();
    if (!form.name.trim() || !form.email.trim()) return;
    if (editing) {
      setContacts((prev) =>
        prev.map((c) => (c.id === editing.id ? { ...c, ...form } : c)),
      );
      toast.push('Contact updated', 'success', form.name);
    } else {
      setContacts((prev) => [
        ...prev,
        { id: `contact-${Date.now()}`, ...form },
      ]);
      toast.push('Contact added', 'success', form.name);
    }
    setModalOpen(false);
  };

  const handleDelete = (c: TeamContact) => {
    setContacts((prev) => prev.filter((item) => item.id !== c.id));
    toast.push('Contact removed', 'success', c.name);
  };

  const filtered = contacts.filter((c) => {
    const q = search.trim().toLowerCase();
    if (!q) return true;
    return (
      c.name.toLowerCase().includes(q) ||
      c.role.toLowerCase().includes(q) ||
      c.email.toLowerCase().includes(q) ||
      c.whatsapp.toLowerCase().includes(q) ||
      (c.telegram_chat_id || '').toLowerCase().includes(q) ||
      c.department.toLowerCase().includes(q)
    );
  });

  return (
    <div className="h-full overflow-y-auto p-4 md:p-6 space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="heading-page text-[20px] flex items-center gap-2">
            <Users className="h-5 w-5 text-pink-600 dark:text-pink-400" strokeWidth={1.7} />
            Team Contacts
          </h1>
          <p className="text-[12.5px] text-[var(--text-muted)] mt-0.5">
            Stakeholder emails, WhatsApp numbers, and Telegram Bot access permissions.
          </p>
        </div>
        <Button variant="primary" size="sm" onClick={openCreate}>
          <Plus className="h-3.5 w-3.5" />
          Add Contact
        </Button>
      </div>

      <div className="max-w-md relative">
        <Search className="h-4 w-4 text-[var(--text-muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
        <Input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search name, role, email, or WhatsApp…"
          className="pl-9"
        />
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
        {filtered.map((c) => (
          <div key={c.id} className="surface-card rounded-2xl p-4 space-y-3">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="flex items-center gap-2 flex-wrap">
                  <h2 className="text-[14px] font-semibold text-[var(--text-primary)] truncate">
                    {c.name}
                  </h2>
                  <span className="text-[10.5px] font-medium px-2 py-0.5 rounded-full bg-[var(--accent-soft)] text-[var(--accent)]">
                    {c.role}
                  </span>
                </div>
                {c.department && (
                  <p className="text-[11.5px] text-[var(--text-muted)] mt-0.5">
                    {c.department}
                  </p>
                )}
              </div>
              <div className="flex items-center gap-1 shrink-0">
                <button
                  type="button"
                  onClick={() => openEdit(c)}
                  aria-label={`Edit ${c.name}`}
                  className="p-1.5 rounded-lg text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--surface-hover)] cursor-pointer"
                >
                  <Pencil className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  onClick={() => handleDelete(c)}
                  aria-label={`Delete ${c.name}`}
                  className="p-1.5 rounded-lg text-[var(--text-muted)] hover:text-[var(--status-danger)] hover:bg-[var(--status-danger-soft)] cursor-pointer"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>

            <div className="space-y-2 pt-1 border-t border-[var(--border-hairline)]">
              <div className="flex items-center justify-between gap-2 text-[12px]">
                <span className="flex items-center gap-2 min-w-0 text-[var(--text-secondary)]">
                  <Mail className="h-3.5 w-3.5 text-sky-600 dark:text-sky-400 shrink-0" />
                  <span className="truncate">{c.email}</span>
                </span>
                <button
                  type="button"
                  onClick={() => copyValue('Email', c.email)}
                  aria-label={`Copy email for ${c.name}`}
                  className="p-1 rounded-md text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--surface-hover)] cursor-pointer shrink-0"
                >
                  <Copy className="h-3.5 w-3.5" />
                </button>
              </div>

              <div className="flex items-center justify-between gap-2 text-[12px]">
                <span className="flex items-center gap-2 min-w-0 text-[var(--text-secondary)]">
                  <MessageCircle className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400 shrink-0" />
                  <span className="truncate tabular-nums">{c.whatsapp || '—'}</span>
                </span>
                {c.whatsapp && (
                  <button
                    type="button"
                    onClick={() => copyValue('WhatsApp number', c.whatsapp)}
                    aria-label={`Copy WhatsApp number for ${c.name}`}
                    className="p-1 rounded-md text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--surface-hover)] cursor-pointer shrink-0"
                  >
                    <Copy className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>

              <div className="flex items-center justify-between gap-2 text-[12px]">
                <span className="flex items-center gap-2 min-w-0 text-[var(--text-secondary)]">
                  <Send className="h-3.5 w-3.5 text-cyan-600 dark:text-cyan-400 shrink-0" />
                  <span className="truncate tabular-nums">
                    {c.telegram_chat_id || 'No Chat ID'}
                  </span>
                </span>
                <div className="flex items-center gap-1 shrink-0">
                  {c.telegram_chat_id && (
                    <button
                      type="button"
                      onClick={() => copyValue('Telegram Chat ID', c.telegram_chat_id || '')}
                      aria-label={`Copy Telegram Chat ID for ${c.name}`}
                      className="p-1 rounded-md text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--surface-hover)] cursor-pointer"
                    >
                      <Copy className="h-3.5 w-3.5" />
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => toggleTelegramAccess(c)}
                    className={`text-[10.5px] font-medium px-2 py-0.5 rounded-full border cursor-pointer transition-colors ${
                      c.telegram_access
                        ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/30'
                        : 'bg-[var(--surface-subtle)] text-[var(--text-muted)] border-[var(--border-hairline)] hover:text-[var(--text-primary)]'
                    }`}
                  >
                    {c.telegram_access ? 'Bot ON' : 'Bot OFF'}
                  </button>
                </div>
              </div>
            </div>
          </div>
        ))}
      </div>

      {filtered.length === 0 && (
        <div className="surface-card rounded-2xl p-8 text-center text-[13px] text-[var(--text-muted)]">
          No contacts match your search.
        </div>
      )}

      <Modal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        title={editing ? 'Edit Contact' : 'Add Team Contact'}
        subtitle="Saved locally for quick copy in Report Studio and approvals"
      >
        <form onSubmit={handleSave} className="space-y-3">
          <div>
            <label htmlFor="tc-name" className="block text-[12px] font-medium text-[var(--text-secondary)] mb-1">
              Full Name
            </label>
            <Input
              id="tc-name"
              required
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
              placeholder="e.g. Rajesh Kumar"
            />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="tc-role" className="block text-[12px] font-medium text-[var(--text-secondary)] mb-1">
                Role
              </label>
              <Input
                id="tc-role"
                required
                value={form.role}
                onChange={(e) => setForm({ ...form, role: e.target.value })}
                placeholder="CEO / Team Lead"
              />
            </div>
            <div>
              <label htmlFor="tc-dept" className="block text-[12px] font-medium text-[var(--text-secondary)] mb-1">
                Department
              </label>
              <Input
                id="tc-dept"
                value={form.department}
                onChange={(e) => setForm({ ...form, department: e.target.value })}
                placeholder="Executive / Sales"
              />
            </div>
          </div>
          <div>
            <label htmlFor="tc-email" className="block text-[12px] font-medium text-[var(--text-secondary)] mb-1">
              Email ID
            </label>
            <Input
              id="tc-email"
              type="email"
              required
              value={form.email}
              onChange={(e) => setForm({ ...form, email: e.target.value })}
              placeholder="ceo@company.com"
            />
          </div>
          <div>
            <label htmlFor="tc-wa" className="block text-[12px] font-medium text-[var(--text-secondary)] mb-1">
              WhatsApp Number
            </label>
            <Input
              id="tc-wa"
              value={form.whatsapp}
              onChange={(e) => setForm({ ...form, whatsapp: e.target.value })}
              placeholder="+91 98765 43210"
            />
          </div>
          <div className="pt-2 border-t border-[var(--border-hairline)] space-y-2.5">
            <div>
              <label htmlFor="tc-tg" className="block text-[12px] font-medium text-[var(--text-secondary)] mb-1">
                Telegram Chat ID
              </label>
              <Input
                id="tc-tg"
                value={form.telegram_chat_id}
                onChange={(e) => setForm({ ...form, telegram_chat_id: e.target.value.trim() })}
                placeholder="e.g. 123456789 (from @userinfobot)"
              />
            </div>
            <label htmlFor="tc-tg-access" className="flex items-center gap-2 text-[12.5px] text-[var(--text-secondary)] cursor-pointer select-none">
              <input
                id="tc-tg-access"
                type="checkbox"
                checked={form.telegram_access}
                onChange={(e) => setForm({ ...form, telegram_access: e.target.checked })}
                className="h-4 w-4 rounded accent-[var(--accent)]"
              />
              Allow this contact to access the Z-Operator Telegram Bot
            </label>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="secondary" onClick={() => setModalOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" variant="primary">
              {editing ? 'Save Changes' : 'Add Contact'}
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
