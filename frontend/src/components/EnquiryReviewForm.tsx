import { useId, useState } from 'react';
import { Button, Select } from './ui/Glass';
import type { EnquiryDraft, EnquiryFields } from '../lib/api';

export function EnquiryReviewForm({ fields, defaultedFields, original, question, onConfirm, onCancel }: {
  fields: EnquiryDraft;
  defaultedFields: string[];
  original: string;
  question?: string | null;
  onConfirm: (fields: EnquiryFields) => void;
  onCancel: () => void;
}) {
  const id = useId();
  const [draft, setDraft] = useState({ customer: fields.customer || '', email: fields.email || '',
    subject: fields.subject || '', status: fields.status || '' });
  const errors = {
    customer: !draft.customer.trim() ? 'Enter the customer name.' : '',
    email: !/^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/.test(draft.email.trim()) ? 'Enter a valid email address.' : '',
    subject: !draft.subject.trim() ? 'Enter the enquiry subject.' : '',
    status: !['Pending', 'Open', 'Resolved'].includes(draft.status) ? 'Choose a supported status.' : '',
  };
  const inputClass = 'w-full rounded-lg px-3 py-2 text-[13px] bg-[var(--surface-solid)] text-[var(--text-primary)] border border-[var(--border-hairline)] focus:outline-none focus:ring-2 focus:ring-[var(--accent)]';
  const update = (key: keyof typeof draft, value: string) => setDraft(current => ({ ...current, [key]: value }));
  return (
    <form aria-label="Review enquiry details" className="mx-1 rounded-xl p-3 bg-[var(--surface-subtle)] space-y-3 max-h-[55vh] overflow-y-auto"
      onSubmit={event => {
        event.preventDefault();
        if (Object.values(errors).some(Boolean)) return;
        onConfirm({ customer: draft.customer.trim(), email: draft.email.trim(), subject: draft.subject.trim(),
          status: draft.status as EnquiryFields['status'] });
      }}>
      <div>
        <h2 className="text-[13px] font-semibold text-[var(--text-primary)]">Review enquiry details</h2>
        <p className="text-[11px] text-[var(--text-muted)]">New enquiry · CRM</p>
        <p className="text-[12px] text-[var(--text-secondary)] mt-1">Check each extracted value and correct anything that looks wrong. Nothing has been submitted.</p>
      </div>
      {question && <p role="status" className="text-[12px] text-[var(--text-secondary)]">{question} You can fill in the details below.</p>}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        {(['customer', 'email'] as const).map(key => (
          <div key={key} className="space-y-1">
            <label htmlFor={`${id}-${key}`} className="text-[12px] font-medium text-[var(--text-secondary)]">{key === 'customer' ? 'Name' : 'Email'}</label>
            <input id={`${id}-${key}`} type={key === 'email' ? 'email' : 'text'} value={draft[key]} required
              maxLength={key === 'email' ? 254 : 160} autoComplete={key === 'email' ? 'email' : 'name'}
              aria-invalid={!!errors[key]} aria-describedby={errors[key] ? `${id}-${key}-error` : undefined}
              onChange={event => update(key, event.target.value)} className={inputClass} />
            {errors[key] && <p id={`${id}-${key}-error`} className="text-[11px] text-[var(--status-danger)]">{errors[key]}</p>}
          </div>
        ))}
        <div className="space-y-1 sm:col-span-2">
          <label htmlFor={`${id}-subject`} className="text-[12px] font-medium text-[var(--text-secondary)]">Subject</label>
          <textarea id={`${id}-subject`} rows={2} value={draft.subject} required maxLength={1000}
            aria-invalid={!!errors.subject} aria-describedby={errors.subject ? `${id}-subject-error` : undefined}
            onChange={event => update('subject', event.target.value)} className={inputClass} />
          {errors.subject && <p id={`${id}-subject-error`} className="text-[11px] text-[var(--status-danger)]">{errors.subject}</p>}
        </div>
        <div className="space-y-1">
          <label htmlFor={`${id}-status`} className="text-[12px] font-medium text-[var(--text-secondary)]">Status</label>
          <Select id={`${id}-status`} value={draft.status} aria-invalid={!!errors.status}
            onChange={event => update('status', event.target.value)}>
            <option value="">Choose status</option>
            {draft.status && !['Pending', 'Open', 'Resolved'].includes(draft.status) && <option value={draft.status}>Unrecognized: {draft.status}</option>}
            <option value="Pending">Pending</option><option value="Open">Open</option><option value="Resolved">Resolved</option>
          </Select>
          {errors.status && <p className="text-[11px] text-[var(--status-danger)]">{errors.status}</p>}
          {defaultedFields.includes('status') && draft.status === fields.status && <p className="text-[11px] text-[var(--text-muted)]">Pending is the CRM default. Change it if needed.</p>}
        </div>
      </div>
      <details className="text-[12px] text-[var(--text-secondary)]">
        <summary className="cursor-pointer">Original query</summary>
        <p className="whitespace-pre-wrap mt-1">{original}</p>
      </details>
      <p className="text-[11px] text-[var(--text-muted)]">After confirming, press Send to open the CRM. Submission still requires approval.</p>
      <div className="flex gap-2">
        <Button type="submit" size="sm" variant="primary" disabled={Object.values(errors).some(Boolean)}>Confirm details</Button>
        <Button type="button" size="sm" variant="ghost" onClick={onCancel}>Keep original</Button>
      </div>
    </form>
  );
}
