"""Proactive Revenue Leak Radar — detects stale high-value deals, overdue follow-ups,
unassigned urgent enquiries, duplicate lead emails, and stalled quotations."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx


def _parse_iso(raw: Any) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _money_float(val: Any) -> float:
    try:
        return float(val or 0.0)
    except (TypeError, ValueError):
        return 0.0


def compute_radar_findings(
    *,
    leads: list[dict[str, Any]],
    enquiries: list[dict[str, Any]],
    overdue_followups: list[dict[str, Any]],
    quotations: list[dict[str, Any]],
    duplicate_leads: list[dict[str, Any]] | None = None,
    stale_days: int = 7,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Pure, deterministic leak calculation (shared by Web API and Telegram Bot)."""
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff = current - timedelta(days=max(1, stale_days))
    findings: list[dict[str, Any]] = []

    # 1. Stale active leads (never contacted or last contact older than stale_days)
    stale_leads: list[dict[str, Any]] = []
    for lead in leads:
        status = str(lead.get("status") or "").strip().lower()
        if status in {"converted", "lost", "won", "closed"}:
            continue
        last_dt = _parse_iso(lead.get("last_contacted_at"))
        created_dt = _parse_iso(lead.get("created_at"))
        if last_dt is not None:
            if last_dt < cutoff:
                stale_leads.append(lead)
        elif created_dt is None or created_dt < cutoff:
            stale_leads.append(lead)
    stale_leads.sort(key=lambda x: _money_float(x.get("estimated_value")), reverse=True)
    stale_value = round(sum(_money_float(x.get("estimated_value")) for x in stale_leads), 2)
    if stale_leads:
        findings.append({
            "id": "stale_high_value_leads",
            "title": "Stale Active Leads",
            "severity": "critical" if stale_value >= 100000 or len(stale_leads) >= 10 else "warning",
            "count": len(stale_leads),
            "amount_at_risk": stale_value,
            "summary": f"{len(stale_leads)} active lead(s) have had no contact for {stale_days}+ days (${stale_value:,.0f} at risk).",
            "suggested_prompt": "Open the CRM and show all leads",
            "samples": [
                {
                    "label": f"{l.get('code') or ''} {l.get('name') or 'Lead'}".strip(),
                    "detail": f"{l.get('company') or '—'} · ${(_money_float(l.get('estimated_value'))):,.0f} · {l.get('status') or '—'}",
                }
                for l in stale_leads[:5]
            ],
        })

    # 2. Unassigned urgent / high-priority pending enquiries
    unassigned_urgent = [
        e for e in enquiries
        if str(e.get("status") or "").lower() == "pending"
        and str(e.get("priority") or "").lower() in {"urgent", "high"}
        and not e.get("assigned_to_id")
    ]
    unassigned_urgent.sort(key=lambda x: _money_float(x.get("estimated_value")), reverse=True)
    unassigned_val = round(sum(_money_float(x.get("estimated_value")) for x in unassigned_urgent), 2)
    if unassigned_urgent:
        findings.append({
            "id": "unassigned_urgent_enquiries",
            "title": "Unassigned Urgent/High Enquiries",
            "severity": "critical",
            "count": len(unassigned_urgent),
            "amount_at_risk": unassigned_val,
            "summary": f"{len(unassigned_urgent)} high/urgent pending enquiry(ies) have no owner assigned (${unassigned_val:,.0f}).",
            "suggested_prompt": "Show pending high priority enquiries",
            "samples": [
                {
                    "label": f"{e.get('code') or ''} {e.get('customer_name') or 'Customer'}".strip(),
                    "detail": f"{e.get('company') or '—'} · {e.get('priority')} · ${(_money_float(e.get('estimated_value'))):,.0f}",
                }
                for e in unassigned_urgent[:5]
            ],
        })

    # 3. Overdue follow-ups
    if overdue_followups:
        findings.append({
            "id": "overdue_followups",
            "title": "Overdue Follow-ups",
            "severity": "warning" if len(overdue_followups) < 10 else "critical",
            "count": len(overdue_followups),
            "amount_at_risk": 0.0,
            "summary": f"{len(overdue_followups)} scheduled follow-up(s) are past due.",
            "suggested_prompt": "Show all overdue follow-ups",
            "samples": [
                {
                    "label": str(f.get("title") or "Follow-up"),
                    "detail": f"{f.get('related_name') or '—'} · {f.get('activity_type') or 'Call'}",
                }
                for f in overdue_followups[:5]
            ],
        })

    # 4. Stalled Sent quotations older than stale_days
    stalled_quotes = []
    for q in quotations:
        if str(q.get("status") or "").lower() != "sent":
            continue
        created_dt = _parse_iso(q.get("created_at"))
        if created_dt is None or created_dt < cutoff:
            stalled_quotes.append(q)
    stalled_quotes.sort(key=lambda x: _money_float(x.get("total")), reverse=True)
    stalled_val = round(sum(_money_float(x.get("total")) for x in stalled_quotes), 2)
    if stalled_quotes:
        findings.append({
            "id": "stalled_quotations",
            "title": "Stalled Sent Quotations",
            "severity": "warning",
            "count": len(stalled_quotes),
            "amount_at_risk": stalled_val,
            "summary": f"{len(stalled_quotes)} quotation(s) have been sitting in 'Sent' for {stale_days}+ days (${stalled_val:,.0f}).",
            "suggested_prompt": "Open the CRM and show all quotations",
            "samples": [
                {
                    "label": f"{q.get('quote_number') or ''} {q.get('customer_name') or 'Customer'}".strip(),
                    "detail": f"${(_money_float(q.get('total'))):,.2f} · Sent",
                }
                for q in stalled_quotes[:5]
            ],
        })

    # 5. Duplicate lead emails
    dups = duplicate_leads
    if dups is None:
        email_counts: dict[str, int] = {}
        for l in leads:
            em = str(l.get("email") or "").strip().lower()
            if em:
                email_counts[em] = email_counts.get(em, 0) + 1
        dup_emails = {em for em, cnt in email_counts.items() if cnt > 1}
        dups = [l for l in leads if str(l.get("email") or "").strip().lower() in dup_emails]
    if dups:
        findings.append({
            "id": "duplicate_leads",
            "title": "Duplicate Lead Emails",
            "severity": "info",
            "count": len(dups),
            "amount_at_risk": 0.0,
            "summary": f"{len(dups)} lead record(s) share duplicate email addresses.",
            "suggested_prompt": "Open the CRM and show all leads",
            "samples": [
                {
                    "label": f"{d.get('code') or ''} {d.get('name') or 'Lead'}".strip(),
                    "detail": str(d.get("email") or ""),
                }
                for d in dups[:5]
            ],
        })

    sev_order = {"critical": 0, "warning": 1, "info": 2}
    findings.sort(key=lambda f: (sev_order.get(f["severity"], 9), -float(f["amount_at_risk"]), -int(f["count"])))
    total_at_risk = round(sum(float(f["amount_at_risk"]) for f in findings), 2)
    return {
        "configured": True,
        "generated_at": current.isoformat(),
        "stale_days": stale_days,
        "total_amount_at_risk": total_at_risk,
        "total_alerts": sum(int(f["count"]) for f in findings),
        "finding_count": len(findings),
        "findings": findings,
    }


def _fetch_paginated(client: httpx.Client, url: str, headers: dict[str, str]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    page = 1
    page_size = 200
    while True:
        resp = client.get(url, headers=headers, params={"page": page, "page_size": page_size})
        resp.raise_for_status()
        payload = resp.json()
        batch = payload.get("items") or []
        total = int(payload.get("total", len(batch)))
        items.extend(batch)
        if not batch or len(items) >= total or len(batch) < page_size:
            break
        page += 1
    return items


def fetch_live_radar(
    *,
    raw_api_key: str,
    stale_days: int = 7,
) -> dict[str, Any]:
    """Fetch live Z-CRM data with the caller's own zcrm_* API key and compute leaks."""
    if not raw_api_key.startswith("zcrm_"):
        return {
            "configured": False,
            "message": "Sign in with a Z-CRM API key (zcrm_...) to enable live Revenue Leak Radar.",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "stale_days": stale_days,
            "total_amount_at_risk": 0.0,
            "total_alerts": 0,
            "finding_count": 0,
            "findings": [],
        }

    base_url = os.getenv("ZCRM_API_URL", "").strip().rstrip("/")
    if not base_url:
        return {
            "configured": False,
            "message": "ZCRM_API_URL is not configured on the server.",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "stale_days": stale_days,
            "total_amount_at_risk": 0.0,
            "total_alerts": 0,
            "finding_count": 0,
            "findings": [],
        }

    headers = {"X-API-Key": raw_api_key}
    with httpx.Client(timeout=30.0) as client:
        leads = _fetch_paginated(client, f"{base_url}/api/leads", headers)
        enquiries = _fetch_paginated(client, f"{base_url}/api/enquiries", headers)
        fu_resp = client.get(f"{base_url}/api/follow-ups", headers=headers, params={"bucket": "overdue"})
        fu_resp.raise_for_status()
        overdue_followups = fu_resp.json() if isinstance(fu_resp.json(), list) else []
        q_resp = client.get(f"{base_url}/api/quotations", headers=headers)
        q_resp.raise_for_status()
        quotations = q_resp.json() if isinstance(q_resp.json(), list) else []
        dup_resp = client.get(f"{base_url}/api/leads/duplicates", headers=headers)
        duplicate_leads = (dup_resp.json().get("items") or []) if dup_resp.status_code == 200 else None

    return compute_radar_findings(
        leads=leads,
        enquiries=enquiries,
        overdue_followups=overdue_followups,
        quotations=quotations,
        duplicate_leads=duplicate_leads,
        stale_days=stale_days,
    )
