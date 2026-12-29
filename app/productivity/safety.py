"""Deterministic scope validation and durable operation claims."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import PolicyViolationError, ValidationFailedError
from app.core.security import canonical_hash
from app.db.models import OperationClaimRecord, WorkflowRecord
from app.schemas.workflow import WorkflowActionStep
from app.workflows.service import validate_and_substitute_params


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def claim(db: Session, *, key: str, user_id: str, operation: str, entity_id: str) -> None:
    try:
        db.add(OperationClaimRecord(key=key, user_id=user_id, operation=operation, entity_id=entity_id))
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise PolicyViolationError("Operation already claimed; duplicate execution prevented.") from exc


def workflow_digest(wf: WorkflowRecord) -> str:
    return canonical_hash({"id": wf.id, "version": wf.version, "actions": wf.actions_json,
                           "parameters": wf.parameters_schema_json, "domains": wf.allowed_domains_json,
                           "preconditions": wf.preconditions_json, "postconditions": wf.postconditions_json})


def validated_params(wf: WorkflowRecord, params: dict[str, Any]) -> tuple[dict, list]:
    resolved, steps = validate_and_substitute_params(wf, params)
    for definition in wf.parameters_schema_json or []:
        key = definition["name"]
        value = resolved.get(key)
        if definition.get("required", True) and (value is None or str(value).strip() == ""):
            raise ValidationFailedError(f"Missing required workflow parameter '{key}'.")
        if value is None:
            continue
        kind = definition.get("param_type", "string")
        if kind == "number" and (isinstance(value, bool) or not isinstance(value, (int, float))):
            raise ValidationFailedError(f"Workflow parameter '{key}' must be a number.")
        if kind == "boolean" and not isinstance(value, bool):
            raise ValidationFailedError(f"Workflow parameter '{key}' must be a boolean.")
    import json
    import re
    if re.search(r"\{\{\s*[a-zA-Z_]\w*\s*\}\}", json.dumps(steps)):
        raise ValidationFailedError("Unresolved workflow parameter placeholder.")
    for step in steps:
        WorkflowActionStep.model_validate(step)
    return resolved, steps


def is_readonly_filter_click(step: dict[str, Any]) -> bool:
    """Return True strictly for benign UI filter/dropdown option clicks with no side effects."""
    action_type = str(step.get("action_type") or "")
    if hasattr(step.get("action_type"), "value"):
        action_type = step["action_type"].value
    if action_type != "click" or step.get("has_side_effect") or step.get("requires_approval"):
        return False
    target_l = str(step.get("target") or "").lower()
    desc_l = str(step.get("description") or "").lower()
    if any(w in desc_l for w in ("delete", "remove", "submit", "send", "save", "create", "update")):
        return False
    return (
        'role="option"' in target_l
        or "filter" in target_l
        or "data-value=" in target_l
        or "filter" in desc_l
        or desc_l.startswith("click choose ")
    )


def needs_authorization(wf: WorkflowRecord) -> bool:
    from app.schemas.plan import ActionStep
    from app.security.approval import classify_action_risk
    return wf.risk_level == "high" or any(
        s.get("has_side_effect")
        or s.get("requires_approval")
        or (
            not is_readonly_filter_click(s)
            and classify_action_risk(ActionStep.model_validate(s))[1]
        )
        for s in wf.actions_json or []
    )
