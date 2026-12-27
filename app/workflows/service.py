"""Module 1: Workflow Memory — CRUD, versioning, promotion, sanitization & parameter substitution."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.exceptions import AuthorizationError, NotFoundError, PolicyViolationError, ValidationFailedError
from app.core.security import redact_obj
from app.db.models import (
    ExtractionResultRecord,
    LocatorProposalRecord,
    TaskRecord,
    WorkflowRecord,
    WorkflowVersionRecord,
)
from app.extraction.date_filter import (
    is_extraction_action,
    resolve_task_date_filter,
)
from app.schemas.plan import RiskLevel
from app.schemas.workflow import (
    WorkflowActionStep,
    WorkflowCreateRequest,
    WorkflowParameterDef,
    WorkflowUpdateRequest,
)

_SENSITIVE_KEY_WORDS = ("password", "passwd", "pwd", "otp", "mfa", "token", "secret", "api_key", "ssn", "card", "cvv", "cookie")
_PARAM_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")


def _is_sensitive_action_field(action: dict[str, Any]) -> bool:
    combined = " ".join(
        str(action.get(k) or "")
        for k in ("target", "label", "placeholder", "accessible_name", "description")
    ).lower()
    attrs = str(action.get("attributes") or "").lower()
    return any(w in combined or w in attrs for w in _SENSITIVE_KEY_WORDS)


def sanitize_workflow_actions(actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Never persist passwords, OTPs, session tokens, or sensitive inputs in workflow definitions."""
    sanitized: list[dict[str, Any]] = []
    for raw in actions:
        item = dict(raw)
        if _is_sensitive_action_field(item):
            item["value"] = None
            item["parameters"] = {
                k: v for k, v in (item.get("parameters") or {}).items()
                if not any(w in k.lower() for w in _SENSITIVE_KEY_WORDS)
            }
        else:
            if item.get("value") is not None:
                item["value"] = redact_obj(item["value"])
            if item.get("parameters"):
                item["parameters"] = redact_obj(item["parameters"])
        sanitized.append(item)
    return sanitized


def _snapshot_workflow(wf: WorkflowRecord) -> dict[str, Any]:
    return {
        "name": wf.name,
        "description": wf.description,
        "allowed_domains": wf.allowed_domains_json,
        "parameters_schema": wf.parameters_schema_json,
        "actions": wf.actions_json,
        "preconditions": wf.preconditions_json,
        "postconditions": wf.postconditions_json,
        "risk_level": wf.risk_level,
        "version": wf.version,
    }


def _highest_risk(actions: list[dict[str, Any]], fallback: str = "low") -> str:
    levels = {a.get("risk_level", "low") for a in actions}
    if "high" in levels:
        return RiskLevel.HIGH.value
    if "medium" in levels:
        return RiskLevel.MEDIUM.value
    return fallback


def get_owned_workflow(db: Session, workflow_id: str, user_id: str) -> WorkflowRecord:
    wf = db.query(WorkflowRecord).filter(WorkflowRecord.id == workflow_id).first()
    if not wf:
        raise NotFoundError(f"Workflow '{workflow_id}' not found.")
    if wf.user_id != user_id:
        raise AuthorizationError("Access denied for this workflow.")
    return wf


def create_workflow(
    db: Session,
    *,
    user_id: str,
    payload: WorkflowCreateRequest,
    source_task_id: str | None = None,
    source_recording_id: str | None = None,
) -> WorkflowRecord:
    clean_actions = sanitize_workflow_actions([a.model_dump(mode="json") for a in payload.actions])
    wf = WorkflowRecord(
        user_id=user_id,
        name=payload.name,
        description=payload.description,
        allowed_domains_json=[d.strip().lower() for d in payload.allowed_domains if d.strip()],
        parameters_schema_json=[p.model_dump(mode="json") for p in payload.parameters_schema],
        actions_json=clean_actions,
        preconditions_json=payload.preconditions,
        postconditions_json=payload.postconditions,
        risk_level=_highest_risk(clean_actions, payload.risk_level.value),
        version=1,
        source_task_id=source_task_id,
        source_recording_id=source_recording_id,
    )
    db.add(wf)
    db.commit()
    db.refresh(wf)

    db.add(
        WorkflowVersionRecord(
            workflow_id=wf.id,
            version=1,
            change_note="Initial version",
            snapshot_json=_snapshot_workflow(wf),
            created_by=user_id,
        )
    )
    db.commit()
    return wf


def update_workflow(
    db: Session,
    *,
    workflow_id: str,
    user_id: str,
    payload: WorkflowUpdateRequest,
) -> WorkflowRecord:
    wf = get_owned_workflow(db, workflow_id, user_id)
    if payload.name is not None:
        wf.name = payload.name
    if payload.description is not None:
        wf.description = payload.description
    if payload.allowed_domains is not None:
        wf.allowed_domains_json = [d.strip().lower() for d in payload.allowed_domains if d.strip()]
    if payload.parameters_schema is not None:
        wf.parameters_schema_json = [p.model_dump(mode="json") for p in payload.parameters_schema]
    if payload.actions is not None:
        wf.actions_json = sanitize_workflow_actions([a.model_dump(mode="json") for a in payload.actions])
        wf.risk_level = _highest_risk(wf.actions_json, wf.risk_level)
    if payload.preconditions is not None:
        wf.preconditions_json = payload.preconditions
    if payload.postconditions is not None:
        wf.postconditions_json = payload.postconditions
    if payload.risk_level is not None:
        wf.risk_level = payload.risk_level.value

    wf.version += 1
    db.commit()
    db.refresh(wf)

    db.add(
        WorkflowVersionRecord(
            workflow_id=wf.id,
            version=wf.version,
            change_note=payload.change_note,
            snapshot_json=_snapshot_workflow(wf),
            created_by=user_id,
        )
    )
    db.commit()
    return wf


def duplicate_workflow(db: Session, *, workflow_id: str, user_id: str) -> WorkflowRecord:
    src = get_owned_workflow(db, workflow_id, user_id)
    payload = WorkflowCreateRequest(
        name=f"{src.name} (Copy)",
        description=src.description,
        allowed_domains=list(src.allowed_domains_json),
        parameters_schema=[WorkflowParameterDef.model_validate(p) for p in src.parameters_schema_json],
        actions=[WorkflowActionStep.model_validate(a) for a in src.actions_json],
        preconditions=dict(src.preconditions_json),
        postconditions=dict(src.postconditions_json),
        risk_level=RiskLevel(src.risk_level),
    )
    return create_workflow(db, user_id=user_id, payload=payload)


def delete_workflow(db: Session, *, workflow_id: str, user_id: str) -> None:
    wf = get_owned_workflow(db, workflow_id, user_id)
    db.delete(wf)
    db.commit()


def promote_verified_task_to_workflow(
    db: Session,
    *,
    task_id: str,
    user_id: str,
    name: str,
    description: str = "",
    allowed_domains: list[str] | None = None,
    parameterize_inputs: bool = False,
) -> WorkflowRecord:
    """Only promote verified successful task executions into reusable workflows."""
    task = db.query(TaskRecord).filter(TaskRecord.id == task_id).first()
    if not task:
        raise NotFoundError(f"Task '{task_id}' not found.")
    if task.user_id != user_id:
        raise AuthorizationError("Access denied for this task.")
    if task.status != "completed" or not (task.verification_json or {}).get("verified"):
        raise PolicyViolationError(
            "Only verified, completed task executions can be promoted into reusable workflows."
        )
    raw_steps = (task.plan_json or {}).get("steps", [])
    if not raw_steps:
        raise ValidationFailedError("Task plan has no steps to promote.")

    plan_dict = task.plan_json or {}
    intent_params = (plan_dict.get("intent") or {}).get("parameters") or {}
    postconditions = dict(plan_dict.get("verification_rules") or {})
    date_spec = resolve_task_date_filter(
        instruction=task.instruction,
        intent_params=intent_params if isinstance(intent_params, dict) else None,
        steps=raw_steps,
        postconditions=postconditions,
    )
    if date_spec is not None and not any(is_extraction_action(s.get("action_type")) for s in raw_steps):
        raise ValidationFailedError(
            f"Cannot promote task with relative date filter '{date_spec['raw']}': "
            "plan contains no table extraction step to enforce it."
        )
    source_date_column: str | None = None
    if date_spec is not None:
        latest_ext = (
            db.query(ExtractionResultRecord)
            .filter(
                ExtractionResultRecord.task_id == task.id,
                ExtractionResultRecord.user_id == user_id,
            )
            .order_by(ExtractionResultRecord.extracted_at.desc())
            .first()
        )
        if latest_ext and isinstance(latest_ext.metadata_json, dict):
            df_meta = latest_ext.metadata_json.get("date_filter")
            if isinstance(df_meta, dict) and df_meta.get("column"):
                source_date_column = str(df_meta["column"])

    wf_actions = []
    for idx, s in enumerate(raw_steps):
        wf_actions.append(
            WorkflowActionStep(
                step_index=idx,
                action_type=s["action_type"],
                description=s.get("description", ""),
                target=s.get("target"),
                value=s.get("value"),
                parameters=s.get("parameters") or {},
                risk_level=RiskLevel(s.get("risk_level", "low")),
                requires_approval=bool(s.get("requires_approval", False)),
            )
        )
    param_defs = []
    if parameterize_inputs:
        values = {}
        for action in wf_actions:
            if _is_sensitive_action_field(action.model_dump(mode='json')):
                continue
            candidates = action.value if action.action_type.value == 'fill_form' and isinstance(action.value, dict) else {action.target: action.value} if action.action_type.value in {'type', 'select_option'} else {}
            for selector, value in candidates.items():
                if not isinstance(value, str) or not value or '{{' in value:
                    continue
                if _is_sensitive_action_field({'target': selector}):
                    continue
                if value in values:
                    continue
                key = re.sub(r'[^a-z0-9]+', '_', str(selector).lower()).strip('_')[:40] or 'input'
                if key[0].isdigit(): key = 'input_' + key
                base = key
                while key in {p.name for p in param_defs}: key = base + '_' + str(len(param_defs))
                values[value] = key
                param_defs.append(WorkflowParameterDef(name=key, description=f'Value for {selector}', default=value))
        def replace_value(value):
            if isinstance(value, str): return '{{' + values[value] + '}}' if value in values else value
            if isinstance(value, dict): return {k: replace_value(v) for k, v in value.items()}
            if isinstance(value, list): return [replace_value(v) for v in value]
            return value
        for action in wf_actions:
            action.value = replace_value(action.value)
            action.parameters = replace_value(action.parameters)

    # Persist relative date filter semantics explicitly on extraction steps and postconditions
    # AFTER parameter substitution so replay enforces the rolling window without LLM calls.
    if date_spec is not None:
        for action in wf_actions:
            if is_extraction_action(action.action_type):
                params = dict(action.parameters or {})
                params["date_filter"] = date_spec["raw"]
                if source_date_column and not params.get("date_column"):
                    params["date_column"] = source_date_column
                action.parameters = params
        postconditions["date_filter"] = dict(date_spec)

    domains = allowed_domains or []
    if not domains and task.target_url:
        from urllib.parse import urlparse
        host = urlparse(task.target_url).hostname
        if host:
            domains = [host.lower()]

    return create_workflow(
        db,
        user_id=user_id,
        payload=WorkflowCreateRequest(
            name=name,
            description=description or f"Promoted from verified task {task.id[:8]}",
            allowed_domains=domains,
            actions=wf_actions,
            parameters_schema=param_defs,
            postconditions=postconditions,
        ),
        source_task_id=task.id,
    )


def validate_and_substitute_params(
    wf: WorkflowRecord,
    runtime_params: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Validate required runtime parameters and deterministically substitute {{param}} placeholders."""
    resolved_params: dict[str, Any] = {}
    missing: list[str] = []

    for pdef in wf.parameters_schema_json or []:
        name = pdef["name"]
        if name in runtime_params and runtime_params[name] is not None:
            resolved_params[name] = runtime_params[name]
        elif pdef.get("default") is not None:
            resolved_params[name] = pdef["default"]
        elif pdef.get("required", True):
            missing.append(name)

    if missing:
        raise ValidationFailedError(
            f"Missing required workflow parameter(s): {', '.join(missing)}",
            details={"missing_parameters": missing},
        )

    # Also pass through any extra explicit parameters
    for k, v in runtime_params.items():
        if k not in resolved_params:
            resolved_params[k] = v

    def _subst(val: Any) -> Any:
        if isinstance(val, str):
            def _repl(match: re.Match) -> str:
                key = match.group(1)
                return str(resolved_params[key]) if key in resolved_params else match.group(0)
            return _PARAM_PLACEHOLDER_RE.sub(_repl, val)
        if isinstance(val, dict):
            return {k: _subst(v) for k, v in val.items()}
        if isinstance(val, list):
            return [_subst(i) for i in val]
        return val

    substituted_actions = [_subst(a) for a in (wf.actions_json or [])]
    return resolved_params, substituted_actions


def match_workflow_exact(
    db: Session,
    *,
    user_id: str,
    instruction: str,
) -> WorkflowRecord | None:
    """Deterministic exact workflow name match before considering any LLM matching."""
    norm = instruction.strip().lower()
    workflows = db.query(WorkflowRecord).filter(WorkflowRecord.user_id == user_id).all()
    for wf in workflows:
        if wf.name.strip().lower() == norm:
            return wf
    return None


def promote_locator_proposal(
    db: Session,
    *,
    proposal_id: str,
    user_id: str,
) -> LocatorProposalRecord:
    """Promote a self-healed locator proposal into the workflow as a fallback/primary locator."""
    prop = db.query(LocatorProposalRecord).filter(LocatorProposalRecord.id == proposal_id).first()
    if not prop:
        raise NotFoundError(f"Locator proposal '{proposal_id}' not found.")
    wf = get_owned_workflow(db, prop.workflow_id, user_id)

    actions = [dict(a) for a in (wf.actions_json or [])]
    updated = False
    for a in actions:
        if a.get("step_index") == prop.step_index:
            fallbacks = list(a.get("fallback_locators") or [])
            if prop.original_locator and prop.original_locator not in fallbacks:
                fallbacks.insert(0, prop.original_locator)
            a["target"] = prop.proposed_locator
            a["fallback_locators"] = fallbacks
            updated = True
            break

    if updated:
        wf.actions_json = actions
        wf.version += 1
        db.add(
            WorkflowVersionRecord(
                workflow_id=wf.id,
                version=wf.version,
                change_note=f"Promoted self-healed locator for step {prop.step_index} ({prop.recovery_layer})",
                snapshot_json=_snapshot_workflow(wf),
                created_by=user_id,
            )
        )

    prop.status = "promoted"
    prop.promoted_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(prop)
    return prop
