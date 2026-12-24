"""Module 2: Teach Mode — record manual browser actions & convert to parameterised workflows (0 LLM calls)."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from app.core.exceptions import AuthorizationError, NotFoundError, PolicyViolationError
from app.db.models import TeachRecordingRecord, WorkflowRecord
from app.schemas.plan import ActionType, RiskLevel
from app.schemas.workflow import (
    TeachRecordEventRequest,
    WorkflowActionStep,
    WorkflowCreateRequest,
    WorkflowParameterDef,
)
from app.workflows.service import create_workflow

_SECRET_HINT_RE = re.compile(
    r"(password|passwd|pwd|otp|one.?time|mfa|2fa|token|secret|cvv|pin|ssn|credit.?card)",
    re.IGNORECASE,
)

# JavaScript injected into Playwright pages during active Teach Mode recording.
TEACH_RECORDER_JS = """
(() => {
  if (window.__zopRecorderInstalled) return;
  window.__zopRecorderInstalled = true;

  const isSecret = (el) => {
    if (!el) return false;
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (type === 'password') return true;
    const meta = `${el.name || ''} ${el.id || ''} ${el.getAttribute('autocomplete') || ''} ${el.getAttribute('aria-label') || ''}`;
    return /password|passwd|otp|one-time|mfa|secret|token|cvv|ssn/i.test(meta);
  };

  const getSelector = (el) => {
    if (el.getAttribute && el.getAttribute('data-testid')) return `[data-testid="${el.getAttribute('data-testid')}"]`;
    if (el.id) return `#${CSS.escape(el.id)}`;
    if (el.getAttribute && el.getAttribute('aria-label')) return `${el.tagName.toLowerCase()}[aria-label="${el.getAttribute('aria-label')}"]`;
    if (el.name) return `${el.tagName.toLowerCase()}[name="${el.name}"]`;
    return el.tagName.toLowerCase();
  };

  const getLabel = (el) => {
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl && lbl.innerText) return lbl.innerText.trim();
    }
    return el.getAttribute('aria-label') || el.getAttribute('placeholder') || (el.innerText || '').trim().slice(0, 60) || '';
  };

  const send = (payload) => {
    if (typeof window.__zopRecordEvent === 'function') {
      window.__zopRecordEvent(payload);
    }
  };

  document.addEventListener('click', (e) => {
    const el = e.target.closest('a, button, input[type="submit"], [role="button"]');
    if (!el) return;
    send({
      event_type: 'click',
      url: window.location.href,
      selector: getSelector(el),
      tag: el.tagName.toLowerCase(),
      role: el.getAttribute('role') || (el.tagName === 'A' ? 'link' : 'button'),
      accessible_name: getLabel(el),
      label: getLabel(el),
      attributes: { name: el.name || '', id: el.id || '', 'data-testid': el.getAttribute('data-testid') || '' },
    });
  }, true);

  document.addEventListener('change', (e) => {
    const el = e.target;
    if (!el || !el.tagName) return;
    const tag = el.tagName.toLowerCase();
    const secret = isSecret(el);
    if (tag === 'select') {
      send({
        event_type: 'select',
        url: window.location.href,
        selector: getSelector(el),
        tag,
        label: getLabel(el),
        value: el.value,
      });
    } else if (tag === 'input' || tag === 'textarea') {
      send({
        event_type: 'input',
        url: window.location.href,
        selector: getSelector(el),
        tag,
        input_type: secret ? 'password' : (el.getAttribute('type') || 'text'),
        label: getLabel(el),
        placeholder: el.getAttribute('placeholder') || '',
        value: secret ? null : el.value,
      });
    }
  }, true);
})();
"""


def _is_sensitive_event(ev: dict[str, Any]) -> bool:
    if (ev.get("input_type") or "").lower() == "password":
        return True
    meta = " ".join(
        str(ev.get(k) or "")
        for k in ("selector", "label", "placeholder", "accessible_name", "attributes")
    )
    return bool(_SECRET_HINT_RE.search(meta))


def convert_events_to_workflow_actions(
    raw_events: list[dict[str, Any]],
    *,
    parameterize_inputs: bool = True,
) -> tuple[list[WorkflowActionStep], list[WorkflowParameterDef], list[str], int]:
    """Deterministically deduplicate, redact secrets, and parameterise recorded browser events."""
    deduped: list[dict[str, Any]] = []
    redacted_count = 0
    domains: list[str] = []

    for ev in raw_events:
        url = str(ev.get("url") or "")
        if url:
            host = urlparse(url).hostname
            if host and host.lower() not in domains:
                domains.append(host.lower())

        clean_ev = dict(ev)
        if _is_sensitive_event(clean_ev):
            # Never store passwords, OTPs, or secrets in workflow definitions!
            clean_ev["value"] = None
            clean_ev["__redacted"] = True
            redacted_count += 1
            continue

        # Remove redundant consecutive input/select on the exact same selector (keep latest)
        if (
            deduped
            and clean_ev.get("event_type") in {"input", "select"}
            and deduped[-1].get("event_type") == clean_ev.get("event_type")
            and deduped[-1].get("selector") == clean_ev.get("selector")
        ):
            deduped[-1] = clean_ev
            continue

        # Remove redundant consecutive identical navigations
        if (
            deduped
            and clean_ev.get("event_type") == "navigate"
            and deduped[-1].get("event_type") == "navigate"
            and deduped[-1].get("url") == clean_ev.get("url")
        ):
            continue

        deduped.append(clean_ev)

    actions: list[WorkflowActionStep] = []
    params: list[WorkflowParameterDef] = []
    used_param_names: set[str] = set()

    def _make_param_name(ev: dict[str, Any], idx: int) -> str:
        raw = ev.get("label") or ev.get("placeholder") or ev.get("selector") or f"param_{idx}"
        slug = re.sub(r"[^a-z0-9]+", "_", str(raw).lower()).strip("_")[:32] or f"param_{idx}"
        if slug[0].isdigit():
            slug = f"p_{slug}"
        candidate = slug
        counter = 2
        while candidate in used_param_names:
            candidate = f"{slug}_{counter}"
            counter += 1
        used_param_names.add(candidate)
        return candidate

    for idx, ev in enumerate(deduped):
        etype = ev.get("event_type")
        selector = ev.get("selector")
        value = ev.get("value")
        risk = RiskLevel.LOW
        requires_approval = False
        has_side_effect = False

        if etype == "navigate":
            action_type = ActionType.NAVIGATE
            target = ev.get("url")
            desc = f"Navigate to {target}"
            value = None
        elif etype == "click":
            action_type = ActionType.CLICK
            target = selector
            label = ev.get("accessible_name") or ev.get("label") or selector
            desc = f"Click {label}"
            if re.search(r"\b(submit|delete|remove|send|save|approve|confirm)\b", str(label), re.IGNORECASE):
                risk = RiskLevel.HIGH
                requires_approval = True
                has_side_effect = True
        elif etype == "input":
            action_type = ActionType.TYPE
            target = selector
            desc = f"Enter text in {ev.get('label') or selector}"
            if parameterize_inputs and value is not None:
                pname = _make_param_name(ev, idx)
                params.append(
                    WorkflowParameterDef(
                        name=pname,
                        description=f"Value for {ev.get('label') or selector}",
                        required=True,
                        default=str(value),
                        param_type="string",
                    )
                )
                value = f"{{{{{pname}}}}}"
            risk = RiskLevel.MEDIUM
        elif etype == "select":
            action_type = ActionType.SELECT_OPTION
            target = selector
            desc = f"Select option in {ev.get('label') or selector}"
            if parameterize_inputs and value is not None:
                pname = _make_param_name(ev, idx)
                params.append(
                    WorkflowParameterDef(
                        name=pname,
                        description=f"Option for {ev.get('label') or selector}",
                        required=True,
                        default=str(value),
                        param_type="select",
                    )
                )
                value = f"{{{{{pname}}}}}"
        elif etype == "submit":
            action_type = ActionType.SUBMIT
            target = selector
            desc = f"Submit form {selector}"
            risk = RiskLevel.HIGH
            requires_approval = True
            has_side_effect = True
        elif etype == "tab_change":
            action_type = ActionType.SWITCH_TAB
            target = None
            desc = "Switch browser tab"
            value = int(value or 0)
        else:
            continue

        actions.append(
            WorkflowActionStep(
                step_index=len(actions),
                action_type=action_type,
                description=desc,
                target=target,
                fallback_locators=list(ev.get("fallback_locators") or []),
                role=ev.get("role"),
                accessible_name=ev.get("accessible_name"),
                label=ev.get("label"),
                placeholder=ev.get("placeholder"),
                attributes={k: v for k, v in (ev.get("attributes") or {}).items() if v},
                value=value,
                risk_level=risk,
                requires_approval=requires_approval,
                has_side_effect=has_side_effect,
            )
        )

    return actions, params, domains, redacted_count


def get_owned_recording(db: Session, recording_id: str, user_id: str) -> TeachRecordingRecord:
    rec = db.query(TeachRecordingRecord).filter(TeachRecordingRecord.id == recording_id).first()
    if not rec:
        raise NotFoundError(f"Recording '{recording_id}' not found.")
    if rec.user_id != user_id:
        raise AuthorizationError("Access denied for this recording.")
    return rec


def start_recording(
    db: Session,
    *,
    user_id: str,
    name: str,
    start_url: str | None = None,
    browser_session_id: str | None = None,
) -> TeachRecordingRecord:
    rec = TeachRecordingRecord(
        user_id=user_id,
        browser_session_id=browser_session_id,
        name=name,
        start_url=start_url,
        status="recording",
        raw_events_json=(
            [{"event_type": "navigate", "url": start_url}] if start_url else []
        ),
        converted_actions_json=[],
        redacted_count=0,
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return rec


def append_recorded_event(
    db: Session,
    *,
    recording_id: str,
    user_id: str,
    event: TeachRecordEventRequest,
) -> TeachRecordingRecord:
    rec = get_owned_recording(db, recording_id, user_id)
    if rec.status != "recording":
        raise PolicyViolationError(f"Cannot record events while status is '{rec.status}'.")
    events = list(rec.raw_events_json or [])
    raw_ev = event.model_dump(mode="json")
    if _is_sensitive_event(raw_ev):
        raw_ev["value"] = None
        rec.redacted_count = (rec.redacted_count or 0) + 1
    else:
        events.append(raw_ev)
    rec.raw_events_json = events
    actions, _, _, _ = convert_events_to_workflow_actions(events)
    rec.converted_actions_json = [a.model_dump(mode="json") for a in actions]
    db.commit()
    db.refresh(rec)
    return rec


def set_recording_status(
    db: Session,
    *,
    recording_id: str,
    user_id: str,
    new_status: str,
) -> TeachRecordingRecord:
    rec = get_owned_recording(db, recording_id, user_id)
    rec.status = new_status
    if new_status == "stopped":
        actions, _, _, _ = convert_events_to_workflow_actions(rec.raw_events_json or [])
        rec.converted_actions_json = [a.model_dump(mode="json") for a in actions]
    db.commit()
    db.refresh(rec)
    return rec


def save_recording_as_workflow(
    db: Session,
    *,
    recording_id: str,
    user_id: str,
    name: str | None = None,
    description: str = "Recorded via Teach Mode",
    parameterize_inputs: bool = True,
    postconditions: dict[str, Any] | None = None,
) -> tuple[TeachRecordingRecord, WorkflowRecord]:
    rec = get_owned_recording(db, recording_id, user_id)
    actions, params, domains, _ = convert_events_to_workflow_actions(
        rec.raw_events_json or [], parameterize_inputs=parameterize_inputs
    )
    wf = create_workflow(
        db,
        user_id=user_id,
        payload=WorkflowCreateRequest(
            name=name or rec.name,
            description=description,
            allowed_domains=domains,
            parameters_schema=params,
            actions=actions,
            postconditions=postconditions or {},
        ),
        source_recording_id=rec.id,
    )
    rec.status = "saved"
    rec.saved_workflow_id = wf.id
    rec.converted_actions_json = [a.model_dump(mode="json") for a in actions]
    db.commit()
    db.refresh(rec)
    return rec, wf
