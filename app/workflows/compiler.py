"""Cost-to-Zero Compiler: detect repeated Z-Ask prompts and compile instant Zero-AI skills.

Repeated prompts are normalized into deterministic fingerprints while preserving filters,
numbers, dates, and entity names so distinct queries are never merged. When a prompt is a
safe read-only Z-CRM query, compilation upgrades slow browser scraping to the direct
Z-CRM REST API (`zcrm_direct_api`) using the caller's own API key. Otherwise it compiles
into a deterministic zero-LLM `browser_replay` workflow with sanitized steps.

Compiled skill metadata lives inside `WorkflowRecord.preconditions_json["compiled_skill"]`
so existing SQLite and Neon PostgreSQL tables work with zero destructive schema changes and
every edit versions cleanly in `workflow_versions`.
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import (
    AuthorizationError,
    NotFoundError,
    PolicyViolationError,
    ValidationFailedError,
)
from app.core.logging import get_logger
from app.db.models import (
    ActionLogRecord,
    ConversationMessageRecord,
    ExtractionResultRecord,
    TaskRecord,
    WorkflowRecord,
)
from app.extraction.column_filter import apply_column_filters
from app.extraction.date_filter import (
    apply_relative_date_filter,
    is_extraction_action,
    resolve_task_date_filter,
)
from app.extraction.exporter import export_records_to_excel, process_extracted_table
from app.extraction.proof_receipt import build_proof_receipt
from app.productivity.zcrm_direct import (
    ZCRMQuerySpec,
    _fetch_zcrm_items,
    _finalize_direct_task,
    _format_entity_rows,
    _is_zcrm_host,
    _rank_rows,
    parse_zcrm_read_query,
)
from app.schemas.plan import ActionType
from app.schemas.workflow import WorkflowCreateRequest
from app.workflows.service import (
    create_workflow,
    get_owned_workflow,
    promote_verified_task_to_workflow,
)

logger = get_logger("app.workflows.compiler")

# Transparent, modest blended estimate for Groq openai/gpt-oss-20b ($0.20 / 1M tokens).
BLENDED_USD_PER_1K_TOKENS = 0.0002
DEFAULT_ESTIMATED_LLM_CALLS = 1
DEFAULT_ESTIMATED_TOKENS = 2400
DEFAULT_ESTIMATED_BROWSER_DURATION_MS = 18000.0
DEFAULT_ESTIMATED_API_DURATION_MS = 650.0
DEFAULT_ESTIMATED_REPLAY_DURATION_MS = 4500.0

_CONTEXT_MARKER = "\n\nConversation context:"
_LEAD_FILLER_RE = re.compile(
    r"^(?:(?:hey|hi|hello|please|kindly|z[- ]?operator)\s+|"
    r"(?:can|could|would|will)\s+you\s+(?:please\s+)?|"
    r"help\s+me\s+(?:to\s+)?)+",
    re.I,
)
_TRAIL_FILLER_RE = re.compile(
    r"(?:\s+(?:please|thanks|thank\s+you|for\s+me))+$",
    re.I,
)
# Keep alphanumerics, slashes, hyphens, dots, and spaces so dates/numbers/IDs remain distinct.
_PUNCT_TO_SPACE_RE = re.compile(r"[^a-z0-9/\-.\s]+")
_MULTI_SPACE_RE = re.compile(r"\s+")

_FOLLOWUP_OR_CONTEXTUAL_RE = re.compile(
    r"\b(?:of\s+those|from\s+those|among\s+those|rank\s+those|filter\s+(?:those|them|the\s+previously|previous)|"
    r"narrow\s+(?:those|them|that|down)|these\s+records|those\s+(?:leads|enquiries|records|rows|customers|quotations|quotes)|"
    r"send\s+(?:it|them|this|that|the\s+report)|email\s+(?:it|them|this|that)|whatsapp\s+(?:it|them|this|that)|"
    r"telegram\s+(?:it|them|this|that))\b",
    re.I,
)
_MUTATING_ACTION_TYPES = {
    ActionType.TYPE.value,
    ActionType.FILL_FORM.value,
    ActionType.SUBMIT.value,
    ActionType.DELETE.value,
    ActionType.SEND_COMMUNICATION.value,
    ActionType.BATCH.value,
}


def strip_conversation_context(instruction: str) -> str:
    """Return only the current turn's prompt without appended memory context."""
    text = (instruction or "").strip()
    if _CONTEXT_MARKER in text:
        text = text.split(_CONTEXT_MARKER, 1)[0].strip()
    return text


def normalize_prompt(instruction: str) -> str:
    """Normalize casing, whitespace, and polite fillers while preserving all filters & numbers."""
    text = strip_conversation_context(instruction).lower().strip()
    # Clean outer punctuation before stripping polite prefixes/suffixes.
    text = _PUNCT_TO_SPACE_RE.sub(" ", text)
    text = _MULTI_SPACE_RE.sub(" ", text).strip(" .-/")
    # Strip polite filler words repeatedly in case they are stacked ("hi please can you...").
    for _ in range(3):
        updated = _LEAD_FILLER_RE.sub("", text).strip()
        updated = _TRAIL_FILLER_RE.sub("", updated).strip()
        if updated == text:
            break
        text = updated
    # Remove standalone trailing periods from sentence endings, keeping decimals/dates intact.
    text = re.sub(r"\.(?=\s|$)", "", text)
    text = _MULTI_SPACE_RE.sub(" ", text).strip()
    return text


def prompt_fingerprint(instruction: str) -> str:
    """Deterministic SHA-256 fingerprint (24 hex chars) of a normalized prompt."""
    norm = normalize_prompt(instruction)
    if not norm:
        return ""
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:24]


def _is_contextual_followup(instruction: str) -> bool:
    clean = strip_conversation_context(instruction)
    if not clean:
        return True
    if _FOLLOWUP_OR_CONTEXTUAL_RE.search(clean):
        return True
    # Very short fragments like "to founder" or "value" are conversation replies, not skills.
    if len(normalize_prompt(clean).split()) < 3:
        return True
    return False


def _task_duration_ms(task: TaskRecord) -> float | None:
    if task.started_at and task.completed_at:
        start = task.started_at if task.started_at.tzinfo else task.started_at.replace(tzinfo=timezone.utc)
        end = task.completed_at if task.completed_at.tzinfo else task.completed_at.replace(tzinfo=timezone.utc)
        delta = (end - start).total_seconds() * 1000.0
        if delta >= 0:
            return delta
    return None


def _spec_to_dict(spec: ZCRMQuerySpec) -> dict[str, Any]:
    return {
        "entity": spec.entity,
        "status": spec.status,
        "priority": spec.priority,
        "stage": spec.stage,
        "bucket": spec.bucket,
        "search_q": spec.search_q,
        "date_filter": spec.date_filter,
        "date_column": spec.date_column,
        "column_filters": dict(spec.column_filters or {}),
        "rank_limit": spec.rank_limit,
        "rank_reverse": bool(spec.rank_reverse),
    }


def _spec_from_dict(data: dict[str, Any]) -> ZCRMQuerySpec:
    return ZCRMQuerySpec(
        entity=str(data["entity"]),
        status=data.get("status") or None,
        priority=data.get("priority") or None,
        stage=data.get("stage") or None,
        bucket=data.get("bucket") or None,
        search_q=data.get("search_q") or None,
        date_filter=data.get("date_filter") or None,
        date_column=data.get("date_column") or None,
        column_filters=dict(data.get("column_filters") or {}),
        rank_limit=int(data["rank_limit"]) if data.get("rank_limit") is not None else None,
        rank_reverse=bool(data.get("rank_reverse", True)),
    )


def _format_usd(amount: float) -> str:
    if amount <= 0:
        return "$0"
    if amount < 0.01:
        return f"${amount:.4f}"
    return f"${amount:.2f}"


def _format_seconds(ms: float) -> str:
    secs = ms / 1000.0
    if secs < 0.1:
        return "0s"
    if secs < 10:
        return f"{secs:.1f}s"
    return f"{round(secs)}s"


def format_savings_label(
    *,
    actual_tokens: int,
    usd_saved: float,
    duration_saved_ms: float,
    mode: str,
) -> str:
    """Build the concise Savings Badge label displayed on every Zero-AI run."""
    usd_txt = _format_usd(usd_saved)
    sec_txt = _format_seconds(duration_saved_ms)
    if actual_tokens == 0:
        saved_bits = []
        if usd_saved > 0:
            saved_bits.append(f"~{usd_txt}")
        if duration_saved_ms >= 100:
            saved_bits.append(sec_txt)
        suffix = f" · Saved {' & '.join(saved_bits)}" if saved_bits else ""
        return f"0 LLM tokens · 100% deterministic{suffix}"
    saved_bits = []
    if usd_saved > 0:
        saved_bits.append(f"~{usd_txt}")
    if duration_saved_ms >= 100:
        saved_bits.append(sec_txt)
    suffix = f" · Saved {' & '.join(saved_bits)}" if saved_bits else ""
    mode_tag = "Direct API" if mode == "zcrm_direct_api" else "Self-healed"
    return f"{actual_tokens:,} LLM tokens · {mode_tag}{suffix}"


def compute_baseline_from_tasks(tasks: list[TaskRecord]) -> dict[str, Any]:
    """Compute honest baseline calls/tokens/duration from historical runs in a prompt group."""
    llm_tasks = [t for t in tasks if (t.llm_tokens_used or 0) > 0]
    browser_tasks = [
        t for t in tasks if (t.plan_json or {}).get("planner_source") != "zcrm_direct"
    ]

    if llm_tasks:
        avg_tokens = round(sum(t.llm_tokens_used or 0 for t in llm_tasks) / len(llm_tasks))
        avg_calls = max(
            1,
            round(sum(max(1, t.llm_calls_used or 0) for t in llm_tasks) / len(llm_tasks)),
        )
        durations = [d for d in (_task_duration_ms(t) for t in browser_tasks or llm_tasks) if d and d >= 1500.0]
        avg_duration = round(sum(durations) / len(durations), 1) if durations else DEFAULT_ESTIMATED_BROWSER_DURATION_MS
        return {
            "baseline_llm_calls": int(avg_calls),
            "baseline_tokens": int(avg_tokens),
            "baseline_duration_ms": float(avg_duration),
            "baseline_source": "observed",
        }

    browser_durations = [d for d in (_task_duration_ms(t) for t in browser_tasks) if d and d >= 1500.0]
    if browser_durations:
        return {
            "baseline_llm_calls": DEFAULT_ESTIMATED_LLM_CALLS,
            "baseline_tokens": DEFAULT_ESTIMATED_TOKENS,
            "baseline_duration_ms": round(sum(browser_durations) / len(browser_durations), 1),
            "baseline_source": "hybrid",
        }

    return {
        "baseline_llm_calls": DEFAULT_ESTIMATED_LLM_CALLS,
        "baseline_tokens": DEFAULT_ESTIMATED_TOKENS,
        "baseline_duration_ms": DEFAULT_ESTIMATED_BROWSER_DURATION_MS,
        "baseline_source": "estimated",
    }


def build_savings_payload(
    *,
    mode: str,
    actual_llm_calls: int,
    actual_tokens: int,
    actual_duration_ms: float,
    baseline_llm_calls: int = DEFAULT_ESTIMATED_LLM_CALLS,
    baseline_tokens: int = DEFAULT_ESTIMATED_TOKENS,
    baseline_duration_ms: float = DEFAULT_ESTIMATED_BROWSER_DURATION_MS,
    baseline_source: str = "estimated",
    skill_id: str | None = None,
    skill_name: str | None = None,
) -> dict[str, Any]:
    """Compute per-run savings telemetry attached to `task.plan_json['savings']`."""
    tokens_saved = max(0, int(baseline_tokens) - int(actual_tokens))
    calls_saved = max(0, int(baseline_llm_calls) - int(actual_llm_calls))
    duration_saved_ms = max(0.0, float(baseline_duration_ms) - float(actual_duration_ms))
    usd_saved = round((tokens_saved / 1000.0) * BLENDED_USD_PER_1K_TOKENS, 6)
    deterministic = int(actual_tokens) == 0 and int(actual_llm_calls) == 0

    return {
        "mode": mode,
        "deterministic": deterministic,
        "actual_llm_calls": int(actual_llm_calls),
        "actual_tokens": int(actual_tokens),
        "actual_duration_ms": round(float(actual_duration_ms), 1),
        "baseline_llm_calls": int(baseline_llm_calls),
        "baseline_tokens": int(baseline_tokens),
        "baseline_duration_ms": round(float(baseline_duration_ms), 1),
        "baseline_source": baseline_source,
        "calls_saved": calls_saved,
        "tokens_saved": tokens_saved,
        "usd_saved": usd_saved,
        "usd_rate_per_1k_tokens": BLENDED_USD_PER_1K_TOKENS,
        "duration_saved_ms": round(duration_saved_ms, 1),
        "skill_id": skill_id,
        "skill_name": skill_name,
        "label": format_savings_label(
            actual_tokens=actual_tokens,
            usd_saved=usd_saved,
            duration_saved_ms=duration_saved_ms,
            mode=mode,
        ),
    }


def _suggested_skill_name(prompt: str, spec: ZCRMQuerySpec | None) -> str:
    if spec is not None:
        parts: list[str] = []
        if spec.rank_limit is not None:
            parts.append(f"Top {spec.rank_limit}")
        if spec.priority:
            parts.append(spec.priority)
        if spec.status:
            parts.append(spec.status)
        if spec.stage:
            parts.append(spec.stage)
        if spec.bucket:
            parts.append(spec.bucket.capitalize())
        entity_label = spec.entity.replace("_", " ").title()
        parts.append(entity_label)
        if spec.search_q:
            parts.append(f"({spec.search_q})")
        if spec.date_filter:
            parts.append(f"— {spec.date_filter}")
        if spec.column_filters:
            cf_str = ", ".join(f"{k}={v}" for k, v in spec.column_filters.items())
            parts.append(f"[{cf_str}]")
        name = " ".join(parts).strip()
        return name[:120]
    cleaned = strip_conversation_context(prompt).strip()
    if len(cleaned) > 64:
        return cleaned[:61].rstrip() + "..."
    return cleaned[:120] or "Compiled Zero-AI Skill"


def _allowed_hosts_for_zcrm(target_url: str | None, settings: Settings) -> list[str]:
    hosts: list[str] = []
    for candidate in (
        target_url,
        os.getenv("ZCRM_API_URL", ""),
        os.getenv("ZCRM_FRONTEND_URL", ""),
        settings.zcrm_frontend_url,
    ):
        if candidate:
            h = (urlsplit(candidate).hostname or "").lower()
            if h and h not in hosts:
                hosts.append(h)
    return hosts


def _safe_zcrm_spec_for_task(task: TaskRecord, settings: Settings) -> ZCRMQuerySpec | None:
    """Return a non-ambiguous read-only ZCRMQuerySpec when a task is safely API-upgradeable."""
    # Never upgrade tasks that executed mutating browser actions.
    raw_steps = (task.plan_json or {}).get("steps") or []
    for step in raw_steps:
        atype = str(step.get("action_type") or "")
        if atype in _MUTATING_ACTION_TYPES:
            return None
        if step.get("has_side_effect") or step.get("requires_approval"):
            return None
    spec = parse_zcrm_read_query(
        strip_conversation_context(task.instruction),
        target_url=task.target_url,
        settings=settings,
    )
    if spec is None or spec.clarification_question:
        return None
    return spec


def _detect_missing_source_date_filter(
    db: Session,
    wf: WorkflowRecord,
    user_id: str,
) -> dict[str, Any] | None:
    """Return the source task's date_filter spec if a legacy promoted workflow dropped it."""
    wf_date = resolve_task_date_filter(
        steps=wf.actions_json or [],
        postconditions=wf.postconditions_json or {},
    )
    if wf_date is not None or not wf.source_task_id:
        return None
    source_task = db.get(TaskRecord, wf.source_task_id)
    if source_task is None or source_task.user_id != user_id:
        return None
    src_plan = source_task.plan_json or {}
    src_intent_params = (src_plan.get("intent") or {}).get("parameters") or {}
    return resolve_task_date_filter(
        instruction=source_task.instruction,
        intent_params=src_intent_params if isinstance(src_intent_params, dict) else None,
        steps=src_plan.get("steps") or [],
        postconditions=src_plan.get("verification_rules") or {},
    )


def _infer_param_bindings(
    wf: WorkflowRecord,
    spec: ZCRMQuerySpec,
) -> tuple[bool, dict[str, str]]:
    """Verify any workflow parameter maps strictly to a read-only status/priority filter."""
    params = wf.parameters_schema_json or []
    if not params:
        return True, {}
    bindings: dict[str, str] = {}
    for pdef in params:
        name = str(pdef.get("name") or "")
        desc = str(pdef.get("description") or "").lower()
        default = str(pdef.get("default") or "").strip()
        if "status" in name.lower() or "status" in desc:
            if spec.status and default and default.lower() != spec.status.lower():
                return False, {}
            if not spec.status and default:
                spec.status = default
            bindings[name] = "status"
        elif "priority" in name.lower() or "priority" in desc:
            if spec.priority and default and default.lower() != spec.priority.lower():
                return False, {}
            if not spec.priority and default:
                spec.priority = default
            bindings[name] = "priority"
        else:
            # Unknown runtime parameter — do not drop it silently during API upgrade.
            return False, {}
    return True, bindings


def _safe_zcrm_spec_for_workflow(
    db: Session,
    wf: WorkflowRecord,
    user_id: str,
    settings: Settings,
) -> tuple[ZCRMQuerySpec | None, str | None]:
    """Check if an existing non-API workflow can be safely upgraded to direct REST API."""
    compiled = (wf.preconditions_json or {}).get("compiled_skill") or {}
    if compiled.get("mode") == "zcrm_direct_api":
        return None, None
    actions = wf.actions_json or []
    for step in actions:
        atype = str(step.get("action_type") or "")
        if atype in _MUTATING_ACTION_TYPES or step.get("has_side_effect") or step.get("requires_approval"):
            return None, None
    if wf.allowed_domains_json:
        if not all(_is_zcrm_host(f"https://{d}", settings) for d in wf.allowed_domains_json):
            return None, None

    candidate_prompt = compiled.get("canonical_prompt") or ""
    source_task: TaskRecord | None = None
    if wf.source_task_id:
        source_task = db.get(TaskRecord, wf.source_task_id)
        if source_task and source_task.user_id == user_id and not candidate_prompt:
            candidate_prompt = strip_conversation_context(source_task.instruction)
    if not candidate_prompt:
        # Only infer from workflow name when it explicitly contains a read-only extraction step.
        if not any(is_extraction_action(s.get("action_type")) for s in actions):
            return None, None
        candidate_prompt = wf.name

    spec = parse_zcrm_read_query(
        candidate_prompt,
        target_url=source_task.target_url if source_task else None,
        settings=settings,
    )
    if spec is None or spec.clarification_question:
        return None, candidate_prompt

    # Never drop an explicit non-parameterized select_option filter value.
    param_ok, _ = _infer_param_bindings(wf, spec)
    if not param_ok:
        return None, candidate_prompt
    for step in actions:
        if str(step.get("action_type") or "") == ActionType.SELECT_OPTION.value:
            val = str(step.get("value") or "").strip()
            if val and not val.startswith("{{"):
                target_l = f"{step.get('target') or ''} {step.get('description') or ''}".lower()
                if "priority" in target_l:
                    if spec.priority and spec.priority.lower() != val.lower():
                        return None, candidate_prompt
                    spec.priority = spec.priority or val
                elif "status" in target_l:
                    if spec.status and spec.status.lower() != val.lower():
                        return None, candidate_prompt
                    spec.status = spec.status or val

    # Preserve date filter semantics if workflow OR its legacy source task required a date_filter.
    wf_date = resolve_task_date_filter(
        steps=actions,
        postconditions=wf.postconditions_json or {},
    ) or _detect_missing_source_date_filter(db, wf, user_id)
    if wf_date and not spec.date_filter:
        spec.date_filter = wf_date["raw"]
    return spec, candidate_prompt


def _compiled_skill_dict(wf: WorkflowRecord) -> dict[str, Any] | None:
    meta = (wf.preconditions_json or {}).get("compiled_skill")
    if isinstance(meta, dict) and meta.get("compiled"):
        return meta
    return None


def enrich_workflow_compiler_info(
    db: Session,
    wf: WorkflowRecord,
    settings: Settings,
) -> dict[str, Any]:
    """Build compiler metadata + upgrade eligibility + cumulative savings for a workflow."""
    compiled = _compiled_skill_dict(wf)
    missing_date_spec = _detect_missing_source_date_filter(db, wf, wf.user_id)
    missing_date_filter = str(missing_date_spec["raw"]) if missing_date_spec else None
    can_upgrade = False
    upgrade_preview_entity: str | None = None
    if not compiled or compiled.get("mode") != "zcrm_direct_api":
        spec, _ = _safe_zcrm_spec_for_workflow(db, wf, wf.user_id, settings)
        if spec is not None:
            can_upgrade = True
            upgrade_preview_entity = spec.entity

    if compiled:
        mode = str(compiled.get("mode") or "browser_replay")
        base_tokens = int(compiled.get("baseline_tokens") or DEFAULT_ESTIMATED_TOKENS)
        base_calls = int(compiled.get("baseline_llm_calls") or DEFAULT_ESTIMATED_LLM_CALLS)
        base_dur_ms = float(compiled.get("baseline_duration_ms") or DEFAULT_ESTIMATED_BROWSER_DURATION_MS)
        zero_runs = int(wf.zero_llm_runs or 0)
        total_tokens_saved = zero_runs * base_tokens
        total_calls_saved = zero_runs * base_calls
        total_usd_saved = round((total_tokens_saved / 1000.0) * BLENDED_USD_PER_1K_TOKENS, 6)
        avg_dur = float(wf.avg_duration_ms or 0.0)
        per_run_ms_saved = max(0.0, base_dur_ms - avg_dur) if avg_dur > 0 else max(
            0.0,
            base_dur_ms - (DEFAULT_ESTIMATED_API_DURATION_MS if mode == "zcrm_direct_api" else DEFAULT_ESTIMATED_REPLAY_DURATION_MS),
        )
        total_duration_saved_ms = round(zero_runs * per_run_ms_saved, 1)
        return {
            "compiled": True,
            "mode": mode,
            "prompt_fingerprint": compiled.get("prompt_fingerprint"),
            "canonical_prompt": compiled.get("canonical_prompt"),
            "upgraded_from_browser": bool(compiled.get("upgraded_from_browser")),
            "can_upgrade_to_api": can_upgrade,
            "upgrade_entity": upgrade_preview_entity,
            "missing_date_filter": missing_date_filter,
            "baseline_tokens": base_tokens,
            "baseline_duration_ms": base_dur_ms,
            "baseline_source": compiled.get("baseline_source", "estimated"),
            "estimated_tokens_saved_per_run": base_tokens,
            "estimated_usd_saved_per_run": round((base_tokens / 1000.0) * BLENDED_USD_PER_1K_TOKENS, 6),
            "estimated_duration_saved_ms_per_run": round(per_run_ms_saved, 1),
            "total_calls_saved": total_calls_saved,
            "total_tokens_saved": total_tokens_saved,
            "total_usd_saved": total_usd_saved,
            "total_duration_saved_ms": total_duration_saved_ms,
        }

    return {
        "compiled": False,
        "mode": "browser_replay",
        "prompt_fingerprint": None,
        "canonical_prompt": None,
        "upgraded_from_browser": False,
        "can_upgrade_to_api": can_upgrade,
        "upgrade_entity": upgrade_preview_entity,
        "missing_date_filter": missing_date_filter,
        "baseline_tokens": DEFAULT_ESTIMATED_TOKENS,
        "baseline_duration_ms": DEFAULT_ESTIMATED_BROWSER_DURATION_MS,
        "baseline_source": "estimated",
        "estimated_tokens_saved_per_run": DEFAULT_ESTIMATED_TOKENS,
        "estimated_usd_saved_per_run": round((DEFAULT_ESTIMATED_TOKENS / 1000.0) * BLENDED_USD_PER_1K_TOKENS, 6),
        "estimated_duration_saved_ms_per_run": round(DEFAULT_ESTIMATED_BROWSER_DURATION_MS - DEFAULT_ESTIMATED_API_DURATION_MS, 1) if can_upgrade else 0.0,
        "total_calls_saved": int(wf.zero_llm_runs or 0) * DEFAULT_ESTIMATED_LLM_CALLS,
        "total_tokens_saved": int(wf.zero_llm_runs or 0) * DEFAULT_ESTIMATED_TOKENS,
        "total_usd_saved": round(((int(wf.zero_llm_runs or 0) * DEFAULT_ESTIMATED_TOKENS) / 1000.0) * BLENDED_USD_PER_1K_TOKENS, 6),
        "total_duration_saved_ms": 0.0,
    }


def detect_repeated_prompts(
    db: Session,
    *,
    user_id: str,
    settings: Settings,
    min_repeats: int = 2,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Detect repeated verified Z-Ask prompts not yet compiled into Zero-AI skills."""
    workflows = db.query(WorkflowRecord).filter(WorkflowRecord.user_id == user_id).all()
    compiled_fingerprints: set[str] = set()
    compiled_task_ids: set[str] = set()
    existing_browser_wf_by_fp: dict[str, WorkflowRecord] = {}
    for wf in workflows:
        meta = _compiled_skill_dict(wf)
        if meta:
            fp = str(meta.get("prompt_fingerprint") or "")
            if fp:
                compiled_fingerprints.add(fp)
            if wf.source_task_id:
                compiled_task_ids.add(wf.source_task_id)
        elif wf.source_task_id:
            src = db.get(TaskRecord, wf.source_task_id)
            if src and src.user_id == user_id:
                fp = prompt_fingerprint(src.instruction)
                if fp:
                    existing_browser_wf_by_fp[fp] = wf

    tasks = (
        db.query(TaskRecord)
        .filter(TaskRecord.user_id == user_id)
        .order_by(TaskRecord.created_at.desc())
        .limit(500)
        .all()
    )

    groups: dict[str, list[TaskRecord]] = defaultdict(list)
    for t in tasks:
        planner_src = (t.plan_json or {}).get("planner_source")
        if planner_src in {"workflow_replay", "compiled_skill_api"}:
            continue
        if _is_contextual_followup(t.instruction):
            continue
        fp = prompt_fingerprint(t.instruction)
        if not fp or fp in compiled_fingerprints or t.id in compiled_task_ids:
            continue
        groups[fp].append(t)

    suggestions: list[dict[str, Any]] = []
    for fp, group_tasks in groups.items():
        if len(group_tasks) < min_repeats:
            continue
        # Require at least one verified completed run with either browser steps or a valid Z-CRM API spec.
        verified_candidates = [
            t for t in group_tasks
            if t.status == "completed" and (t.verification_json or {}).get("verified")
        ]
        if not verified_candidates:
            continue

        chosen: TaskRecord | None = None
        chosen_spec: ZCRMQuerySpec | None = None
        for cand in verified_candidates:
            spec = _safe_zcrm_spec_for_task(cand, settings)
            raw_steps = (cand.plan_json or {}).get("steps") or []
            has_browser_steps = any(
                s.get("action_type") in {a.value for a in ActionType} for s in raw_steps
            )
            if spec is not None or has_browser_steps:
                chosen = cand
                chosen_spec = spec
                break
        if chosen is None:
            continue

        canonical_prompt = strip_conversation_context(chosen.instruction)
        baseline = compute_baseline_from_tasks(group_tasks)
        can_upgrade_api = chosen_spec is not None
        target_mode = "zcrm_direct_api" if can_upgrade_api else "browser_replay"
        est_new_ms = (
            DEFAULT_ESTIMATED_API_DURATION_MS
            if can_upgrade_api
            else DEFAULT_ESTIMATED_REPLAY_DURATION_MS
        )
        est_dur_saved_ms = max(0.0, baseline["baseline_duration_ms"] - est_new_ms)
        est_usd_saved = round(
            (baseline["baseline_tokens"] / 1000.0) * BLENDED_USD_PER_1K_TOKENS,
            6,
        )
        existing_wf = existing_browser_wf_by_fp.get(fp)
        source_used_browser = (chosen.plan_json or {}).get("planner_source") != "zcrm_direct"

        suggestions.append(
            {
                "prompt_fingerprint": fp,
                "canonical_prompt": canonical_prompt,
                "suggested_name": _suggested_skill_name(canonical_prompt, chosen_spec),
                "source_task_id": chosen.id,
                "existing_workflow_id": existing_wf.id if existing_wf else None,
                "repeat_count": len(group_tasks),
                "verified_count": len(verified_candidates),
                "last_run_at": group_tasks[0].created_at.isoformat() if group_tasks[0].created_at else None,
                "target_mode": target_mode,
                "upgraded_from_browser": bool(can_upgrade_api and (source_used_browser or existing_wf is not None)),
                "can_upgrade_to_api": can_upgrade_api,
                "entity": chosen_spec.entity if chosen_spec else None,
                "baseline_llm_calls": baseline["baseline_llm_calls"],
                "baseline_tokens": baseline["baseline_tokens"],
                "baseline_duration_ms": baseline["baseline_duration_ms"],
                "baseline_source": baseline["baseline_source"],
                "estimated_usd_saved_per_run": est_usd_saved,
                "estimated_duration_saved_ms_per_run": round(est_dur_saved_ms, 1),
                "savings_preview_label": format_savings_label(
                    actual_tokens=0,
                    usd_saved=est_usd_saved,
                    duration_saved_ms=est_dur_saved_ms,
                    mode=target_mode,
                ),
            }
        )

    suggestions.sort(
        key=lambda s: (
            s["repeat_count"],
            1 if s["can_upgrade_to_api"] else 0,
            s["last_run_at"] or "",
        ),
        reverse=True,
    )
    return suggestions[:limit]


def compile_task_to_skill(
    db: Session,
    *,
    task_id: str,
    user_id: str,
    settings: Settings,
    name: str | None = None,
    upgrade_to_api: bool = True,
    trigger_phrases: list[str] | None = None,
) -> tuple[WorkflowRecord, dict[str, Any]]:
    """Promote a verified task into a compiled Zero-AI skill (upgrading to REST API if safe)."""
    task = db.get(TaskRecord, task_id)
    if not task:
        raise NotFoundError(f"Task '{task_id}' not found.")
    if task.user_id != user_id:
        raise AuthorizationError("Access denied for this task.")
    if task.status != "completed" or not (task.verification_json or {}).get("verified"):
        raise PolicyViolationError(
            "Only verified, completed task executions can be compiled into Zero-AI skills."
        )

    canonical_prompt = strip_conversation_context(task.instruction)
    fp = prompt_fingerprint(canonical_prompt)
    if not fp:
        raise ValidationFailedError("Cannot compile an empty prompt.")

    # Return existing compiled skill idempotently if already compiled for this fingerprint.
    existing_wfs = db.query(WorkflowRecord).filter(WorkflowRecord.user_id == user_id).all()
    for wf in existing_wfs:
        meta = _compiled_skill_dict(wf)
        if meta and meta.get("prompt_fingerprint") == fp:
            return wf, enrich_workflow_compiler_info(db, wf, settings)

    # Gather matching historical runs to compute real observed baseline metrics.
    history = (
        db.query(TaskRecord)
        .filter(TaskRecord.user_id == user_id)
        .order_by(TaskRecord.created_at.desc())
        .limit(500)
        .all()
    )
    group = [
        t for t in history
        if (t.plan_json or {}).get("planner_source") not in {"workflow_replay", "compiled_skill_api"}
        and prompt_fingerprint(t.instruction) == fp
    ]
    if not group:
        group = [task]
    baseline = compute_baseline_from_tasks(group)

    spec = _safe_zcrm_spec_for_task(task, settings) if upgrade_to_api else None
    source_used_browser = (task.plan_json or {}).get("planner_source") != "zcrm_direct"
    skill_name = (name or "").strip() or _suggested_skill_name(canonical_prompt, spec)
    if len(skill_name) < 2:
        skill_name = "Compiled Skill"

    phrases = [normalize_prompt(canonical_prompt)]
    for extra in trigger_phrases or []:
        norm_extra = normalize_prompt(extra)
        if norm_extra and norm_extra not in phrases:
            phrases.append(norm_extra)

    compiled_at = datetime.now(timezone.utc).isoformat()
    mode = "zcrm_direct_api" if spec is not None else "browser_replay"

    compiled_meta: dict[str, Any] = {
        "compiled": True,
        "compiler_version": 1,
        "mode": mode,
        "prompt_fingerprint": fp,
        "canonical_prompt": canonical_prompt,
        "trigger_phrases": phrases,
        "upgraded_from_browser": bool(spec is not None and source_used_browser),
        "compiled_at": compiled_at,
        **baseline,
    }
    if spec is not None:
        compiled_meta["api_spec"] = _spec_to_dict(spec)

    # If upgrading to direct API from a task that has no valid ActionType browser steps
    # (e.g. already executed via zcrm_direct), create the workflow directly without Playwright steps.
    raw_steps = (task.plan_json or {}).get("steps") or []
    valid_action_types = {a.value for a in ActionType}
    has_valid_browser_steps = bool(raw_steps) and all(
        str(s.get("action_type") or "") in valid_action_types for s in raw_steps
    )

    if spec is not None and not has_valid_browser_steps:
        postconditions: dict[str, Any] = {"require_extraction": True}
        if spec.date_filter:
            date_spec = resolve_task_date_filter(instruction=canonical_prompt)
            if date_spec is not None:
                postconditions["date_filter"] = dict(date_spec)
        wf = create_workflow(
            db,
            user_id=user_id,
            payload=WorkflowCreateRequest(
                name=skill_name,
                description=f"Compiled Zero-AI direct API skill from: {canonical_prompt[:140]}",
                allowed_domains=_allowed_hosts_for_zcrm(task.target_url, settings),
                actions=[],
                preconditions={"compiled_skill": compiled_meta},
                postconditions=postconditions,
            ),
            source_task_id=task.id,
        )
        return wf, enrich_workflow_compiler_info(db, wf, settings)

    # Otherwise promote via the verified workflow service (preserves date filters & sanitization!).
    wf = promote_verified_task_to_workflow(
        db,
        task_id=task.id,
        user_id=user_id,
        name=skill_name,
        description=f"Compiled Zero-AI {'direct API' if mode == 'zcrm_direct_api' else 'instant replay'} skill from: {canonical_prompt[:140]}",
        parameterize_inputs=False,
    )
    pre = dict(wf.preconditions_json or {})
    pre["compiled_skill"] = compiled_meta
    wf.preconditions_json = pre

    if spec is not None and spec.date_filter:
        post = dict(wf.postconditions_json or {})
        if not post.get("date_filter"):
            date_spec = resolve_task_date_filter(instruction=canonical_prompt)
            if date_spec is not None:
                post["date_filter"] = dict(date_spec)
                wf.postconditions_json = post

    db.commit()
    db.refresh(wf)
    return wf, enrich_workflow_compiler_info(db, wf, settings)


def _apply_date_filter_to_workflow_steps(
    wf: WorkflowRecord,
    date_spec: dict[str, Any],
) -> None:
    """Persist recovered date filter onto extraction steps and postconditions."""
    actions = [dict(a) for a in (wf.actions_json or [])]
    for action in actions:
        if is_extraction_action(action.get("action_type")):
            params = dict(action.get("parameters") or {})
            params["date_filter"] = date_spec["raw"]
            action["parameters"] = params
    wf.actions_json = actions
    post = dict(wf.postconditions_json or {})
    post["date_filter"] = dict(date_spec)
    wf.postconditions_json = post


def repair_workflow_date_filter(
    db: Session,
    *,
    workflow_id: str,
    user_id: str,
    settings: Settings,
) -> WorkflowRecord:
    """Restore a legacy workflow's missing relative date_filter from its source task."""
    wf = get_owned_workflow(db, workflow_id, user_id)
    missing = _detect_missing_source_date_filter(db, wf, user_id)
    if missing is None:
        raise ValidationFailedError(
            "No missing source date filter detected for this workflow."
        )
    if not any(is_extraction_action(s.get("action_type")) for s in (wf.actions_json or [])):
        raise ValidationFailedError(
            f"Cannot repair date filter '{missing['raw']}': workflow has no extraction step."
        )
    _apply_date_filter_to_workflow_steps(wf, missing)
    wf.version += 1
    from app.db.models import WorkflowVersionRecord
    from app.workflows.service import _snapshot_workflow

    db.add(
        WorkflowVersionRecord(
            workflow_id=wf.id,
            version=wf.version,
            change_note=f"Restored missing relative date filter '{missing['raw']}' from source task",
            snapshot_json=_snapshot_workflow(wf),
            created_by=user_id,
        )
    )
    db.commit()
    db.refresh(wf)
    return wf


def upgrade_workflow_to_api(
    db: Session,
    *,
    workflow_id: str,
    user_id: str,
    settings: Settings,
) -> tuple[WorkflowRecord, dict[str, Any]]:
    """Upgrade an existing read-only Z-CRM browser workflow into an instant direct REST API skill."""
    wf = get_owned_workflow(db, workflow_id, user_id)
    spec, canonical_prompt = _safe_zcrm_spec_for_workflow(db, wf, user_id, settings)
    if spec is None:
        raise ValidationFailedError(
            "This workflow cannot be safely upgraded to a direct Z-CRM REST API skill "
            "(it either uses mutating actions, unmapped runtime parameters, a non-Z-CRM host, or already runs via Direct API)."
        )
    _, param_bindings = _infer_param_bindings(wf, spec)

    prompt = canonical_prompt or wf.name
    fp = prompt_fingerprint(prompt)
    existing_compiled = _compiled_skill_dict(wf) or {}

    baseline: dict[str, Any]
    if existing_compiled.get("baseline_tokens"):
        baseline = {
            "baseline_llm_calls": int(existing_compiled.get("baseline_llm_calls") or DEFAULT_ESTIMATED_LLM_CALLS),
            "baseline_tokens": int(existing_compiled.get("baseline_tokens") or DEFAULT_ESTIMATED_TOKENS),
            "baseline_duration_ms": float(existing_compiled.get("baseline_duration_ms") or DEFAULT_ESTIMATED_BROWSER_DURATION_MS),
            "baseline_source": str(existing_compiled.get("baseline_source") or "observed"),
        }
    else:
        baseline = {
            "baseline_llm_calls": DEFAULT_ESTIMATED_LLM_CALLS,
            "baseline_tokens": DEFAULT_ESTIMATED_TOKENS,
            "baseline_duration_ms": float(wf.avg_duration_ms) if (wf.avg_duration_ms or 0) >= 1500 else DEFAULT_ESTIMATED_BROWSER_DURATION_MS,
            "baseline_source": "observed" if (wf.avg_duration_ms or 0) >= 1500 else "estimated",
        }

    compiled_meta = {
        **existing_compiled,
        "compiled": True,
        "compiler_version": 1,
        "mode": "zcrm_direct_api",
        "prompt_fingerprint": fp,
        "canonical_prompt": prompt,
        "trigger_phrases": list(
            dict.fromkeys([*(existing_compiled.get("trigger_phrases") or []), normalize_prompt(prompt)])
        ),
        "api_spec": _spec_to_dict(spec),
        "param_bindings": param_bindings,
        "upgraded_from_browser": True,
        "compiled_at": datetime.now(timezone.utc).isoformat(),
        **baseline,
    }
    pre = dict(wf.preconditions_json or {})
    pre["compiled_skill"] = compiled_meta
    wf.preconditions_json = pre
    if spec.date_filter:
        date_spec = resolve_task_date_filter(instruction=prompt) or _detect_missing_source_date_filter(db, wf, user_id)
        if date_spec is not None:
            _apply_date_filter_to_workflow_steps(wf, date_spec)
    wf.version += 1
    from app.db.models import WorkflowVersionRecord
    from app.workflows.service import _snapshot_workflow

    db.add(
        WorkflowVersionRecord(
            workflow_id=wf.id,
            version=wf.version,
            change_note="Upgraded from browser scraping to Direct Z-CRM REST API (Cost-to-Zero Compiler)",
            snapshot_json=_snapshot_workflow(wf),
            created_by=user_id,
        )
    )
    db.commit()
    db.refresh(wf)
    return wf, enrich_workflow_compiler_info(db, wf, settings)


def match_compiled_skill(
    db: Session,
    *,
    user_id: str,
    message: str,
) -> WorkflowRecord | None:
    """Deterministically match a Z-Ask prompt against the user's compiled Zero-AI skills (0 LLM tokens)."""
    if _is_contextual_followup(message):
        return None
    norm = normalize_prompt(message)
    fp = prompt_fingerprint(message)
    if not fp:
        return None

    workflows = (
        db.query(WorkflowRecord)
        .filter(WorkflowRecord.user_id == user_id)
        .order_by(WorkflowRecord.updated_at.desc())
        .all()
    )
    for wf in workflows:
        meta = _compiled_skill_dict(wf)
        if not meta:
            continue
        if meta.get("prompt_fingerprint") == fp:
            return wf
        triggers = meta.get("trigger_phrases") or []
        if norm in {str(t).strip().lower() for t in triggers}:
            return wf
        if normalize_prompt(wf.name) == norm:
            return wf
    return None


def execute_compiled_api_workflow(
    db: Session,
    *,
    wf: WorkflowRecord,
    user_id: str,
    raw_api_key: str,
    settings: Settings,
    prepared_task: TaskRecord | None = None,
    instruction_override: str | None = None,
    runtime_params: dict[str, Any] | None = None,
) -> TaskRecord | None:
    """Execute a compiled `zcrm_direct_api` skill with 0 LLM tokens and attach live Savings Badge.

    Returns the completed/failed TaskRecord, or None if the API could not be called and the caller
    should fall back to Playwright replay.
    """
    compiled = _compiled_skill_dict(wf) or {}
    api_spec_dict = compiled.get("api_spec")
    if not isinstance(api_spec_dict, dict) or not api_spec_dict.get("entity"):
        return None
    if not raw_api_key.startswith("zcrm_") or not user_id.startswith("zcrm-"):
        return None

    base_url = os.getenv("ZCRM_API_URL", "").strip().rstrip("/")
    if not base_url:
        return None

    spec = _spec_from_dict(api_spec_dict)
    bindings = compiled.get("param_bindings") or {}
    if runtime_params and isinstance(bindings, dict):
        for param_name, field_name in bindings.items():
            val = runtime_params.get(param_name)
            if val is not None and str(val).strip():
                if field_name == "status":
                    spec.status = str(val).strip()
                elif field_name == "priority":
                    spec.priority = str(val).strip()
    # Double-check date filter preservation against workflow postconditions & legacy source task.
    wf_date_spec = resolve_task_date_filter(
        steps=wf.actions_json or [],
        postconditions=wf.postconditions_json or {},
    )
    if wf_date_spec is not None and not spec.date_filter:
        spec.date_filter = wf_date_spec["raw"]

    now = datetime.now(timezone.utc)
    if prepared_task is not None:
        task = prepared_task
        task.status = "running"
        task.started_at = now
        db.commit()
    else:
        task = TaskRecord(
            user_id=user_id,
            instruction=instruction_override or f"Execute skill: {wf.name}",
            status="running",
            max_llm_calls=settings.max_llm_calls_per_task,
            max_total_tokens=settings.max_total_tokens_per_task,
            started_at=now,
        )
        db.add(task)
        db.commit()
        db.refresh(task)

    t0 = time.perf_counter()
    try:
        items, pagination_complete, source_url = _fetch_zcrm_items(
            base_url=base_url,
            api_key=raw_api_key,
            spec=spec,
        )
    except Exception as exc:
        logger.warning(
            "Compiled API skill %s failed (%s); falling back if browser steps exist.",
            wf.id,
            type(exc).__name__,
        )
        if wf.actions_json:
            return None
        task.status = "failed"
        task.current_node = "finalize"
        task.completed_at = datetime.now(timezone.utc)
        task.error_message = f"Direct Z-CRM API call failed: {exc}"
        task.verification_json = {"verified": False, "source": "compiled_skill_api", "checks": {}}
        wf.total_runs += 1
        wf.failed_runs += 1
        wf.last_run_at = datetime.now(timezone.utc)
        _finalize_direct_task(db, task)
        return task

    cols, rows = _format_entity_rows(spec.entity, items)
    meta: dict[str, Any] = {
        "execution_mode": "compiled_skill_api",
        "compiled_skill_id": wf.id,
        "compiled_skill_name": wf.name,
        "entity": spec.entity,
        "source_api_url": source_url,
        "pagination_complete": pagination_complete,
    }
    if spec.status:
        meta["status_filter"] = spec.status
    if spec.priority:
        meta["priority_filter"] = spec.priority
    if spec.stage:
        meta["stage_filter"] = spec.stage
    if spec.bucket:
        meta["bucket_filter"] = spec.bucket
    if spec.search_q:
        meta["search_q"] = spec.search_q

    try:
        if spec.date_filter:
            rows, df_meta = apply_relative_date_filter(
                columns=cols,
                rows=rows,
                date_filter=spec.date_filter,
                column_hint=spec.date_column,
                pagination_complete=pagination_complete,
            )
            meta["date_filter"] = df_meta
        if spec.column_filters:
            rows, cf_meta = apply_column_filters(
                columns=cols,
                rows=rows,
                filters=spec.column_filters,
                pagination_complete=pagination_complete,
            )
            meta["column_filter"] = cf_meta
        if spec.rank_limit is not None:
            rows, rk_meta = _rank_rows(spec.entity, cols, rows, spec.rank_limit, spec.rank_reverse)
            meta.update(rk_meta)
    except ValidationFailedError as exc:
        task.status = "failed"
        task.current_node = "finalize"
        task.completed_at = datetime.now(timezone.utc)
        task.error_message = exc.message
        task.verification_json = {"verified": False, "source": "compiled_skill_api", "checks": {}}
        wf.total_runs += 1
        wf.failed_runs += 1
        wf.last_run_at = datetime.now(timezone.utc)
        _finalize_direct_task(db, task)
        return task

    processed = process_extracted_table(
        headers=cols,
        rows=rows,
        expected_row_count=len(rows) if pagination_complete else None,
        deduplicate=True,
    )
    extracted_at = datetime.now(timezone.utc)
    meta["proof_receipt"] = build_proof_receipt(
        source_url=source_url,
        columns=processed["columns"],
        rows=processed["rows"],
        raw_row_count=processed["raw_row_count"],
        deduped_row_count=processed["deduped_row_count"],
        count_verified=processed["count_verified"],
        execution_mode="compiled_skill_api",
        metadata=meta,
        extracted_at=extracted_at,
    )
    excel_path = settings.storage_path / f"skill_{task.id}_{uuid4().hex[:8]}.xlsx"
    export_records_to_excel(
        output_path=excel_path,
        columns=processed["columns"],
        rows=processed["rows"],
        source_url=source_url,
        extracted_at=extracted_at,
        metadata=meta,
    )

    ext = ExtractionResultRecord(
        task_id=task.id,
        user_id=user_id,
        source_url=source_url,
        columns_json=processed["columns"],
        rows_json=processed["rows"],
        raw_row_count=processed["raw_row_count"],
        deduped_row_count=processed["deduped_row_count"],
        expected_row_count=processed["expected_row_count"],
        count_verified=processed["count_verified"],
        duplicates_removed=processed["duplicates_removed"],
        excel_file_path=str(excel_path),
        metadata_json=meta,
        extracted_at=extracted_at,
    )
    db.add(ext)

    duration_ms = (time.perf_counter() - t0) * 1000.0
    db.add(
        ActionLogRecord(
            task_id=task.id,
            step_index=0,
            action_type="zcrm_api_extract",
            target=source_url,
            parameters_json=_spec_to_dict(spec),
            risk_level="low",
            status="success",
            result_json={
                "rows": processed["deduped_row_count"],
                "count_verified": processed["count_verified"],
                "compiled_skill_id": wf.id,
            },
            duration_ms=duration_ms,
        )
    )

    checks = {
        "api_authenticated": True,
        "extraction_present": True,
        "record_count_verified": bool(processed["count_verified"]),
        "excel_generated": excel_path.exists(),
    }
    if spec.date_filter:
        checks["date_filter_verified"] = bool((meta.get("date_filter") or {}).get("date_filter_verified"))
    if spec.column_filters:
        checks["column_filter_verified"] = bool((meta.get("column_filter") or {}).get("column_filter_verified"))
    if spec.rank_limit is not None:
        checks["ranking_verified"] = bool(meta.get("ranking_verified"))
        checks["ranking_limit_matches"] = meta.get("limit") == spec.rank_limit

    verified = all(checks.values())
    savings = build_savings_payload(
        mode="zcrm_direct_api",
        actual_llm_calls=0,
        actual_tokens=0,
        actual_duration_ms=duration_ms,
        baseline_llm_calls=int(compiled.get("baseline_llm_calls") or DEFAULT_ESTIMATED_LLM_CALLS),
        baseline_tokens=int(compiled.get("baseline_tokens") or DEFAULT_ESTIMATED_TOKENS),
        baseline_duration_ms=float(compiled.get("baseline_duration_ms") or DEFAULT_ESTIMATED_BROWSER_DURATION_MS),
        baseline_source=str(compiled.get("baseline_source") or "estimated"),
        skill_id=wf.id,
        skill_name=wf.name,
    )

    task.status = "completed" if verified else "failed"
    task.current_node = "finalize"
    task.completed_at = extracted_at
    task.llm_calls_used = 0
    task.llm_tokens_used = 0
    task.plan_json = {
        "planner_source": "compiled_skill_api",
        "workflow_id": wf.id,
        "workflow_version": wf.version,
        "compiled_skill_name": wf.name,
        "prepared_workflow": False,
        "intent": {"intent": "extract_data", "entity": spec.entity},
        "steps": [
            {
                "step_index": 0,
                "action_type": "zcrm_api_extract",
                "target": source_url,
                "description": f"Instant Zero-AI skill '{wf.name}' via Z-CRM REST API",
            }
        ],
        "savings": savings,
    }
    task.verification_json = {
        "verified": verified,
        "source": "compiled_skill_api",
        "checks": checks,
        "checked_at": extracted_at.isoformat(),
    }

    wf.total_runs += 1
    wf.last_run_at = extracted_at
    wf.avg_duration_ms = (
        ((float(wf.avg_duration_ms or 0.0) * (wf.total_runs - 1)) + duration_ms) / wf.total_runs
    )
    if verified:
        wf.successful_runs += 1
        wf.zero_llm_runs += 1
    else:
        wf.failed_runs += 1

    db.flush()
    task.checkpoint_json = {
        **(task.checkpoint_json or {}),
        "latest_extraction_id": ext.id,
        "excel_file_path": str(excel_path),
    }
    _finalize_direct_task(db, task)
    return task


def attach_workflow_replay_savings(
    db: Session,
    *,
    wf: WorkflowRecord,
    task: TaskRecord,
    duration_ms: float,
) -> None:
    """Attach live Savings Badge telemetry to a task replayed via WorkflowReplayService."""
    compiled = _compiled_skill_dict(wf)
    base_calls = int((compiled or {}).get("baseline_llm_calls") or DEFAULT_ESTIMATED_LLM_CALLS)
    base_tokens = int((compiled or {}).get("baseline_tokens") or DEFAULT_ESTIMATED_TOKENS)
    base_dur_ms = float((compiled or {}).get("baseline_duration_ms") or DEFAULT_ESTIMATED_BROWSER_DURATION_MS)
    base_src = str((compiled or {}).get("baseline_source") or "estimated")
    savings = build_savings_payload(
        mode="browser_replay",
        actual_llm_calls=int(task.llm_calls_used or 0),
        actual_tokens=int(task.llm_tokens_used or 0),
        actual_duration_ms=duration_ms,
        baseline_llm_calls=base_calls,
        baseline_tokens=base_tokens,
        baseline_duration_ms=base_dur_ms,
        baseline_source=base_src,
        skill_id=wf.id,
        skill_name=wf.name,
    )
    task.plan_json = {
        **(task.plan_json or {}),
        "compiled_skill_name": wf.name,
        "savings": savings,
    }


def try_execute_compiled_skill(
    db: Session,
    *,
    task: TaskRecord,
    raw_api_key: str,
    settings: Settings,
) -> WorkflowRecord | None:
    """If `task.instruction` matches a compiled `zcrm_direct_api` skill, execute it immediately.

    Returns the matched WorkflowRecord if executed (completed or failed), or None to continue
    normal routing (or `browser_replay`, which the async caller executes via WorkflowReplayService).
    """
    wf = match_compiled_skill(db, user_id=task.user_id, message=task.instruction)
    if wf is None:
        return None
    compiled = _compiled_skill_dict(wf) or {}
    if compiled.get("mode") != "zcrm_direct_api":
        return None
    executed = execute_compiled_api_workflow(
        db,
        wf=wf,
        user_id=task.user_id,
        raw_api_key=raw_api_key,
        settings=settings,
        prepared_task=task,
    )
    return wf if executed is not None else None


def get_compiler_summary(
    db: Session,
    *,
    user_id: str,
    settings: Settings,
    min_repeats: int = 2,
) -> dict[str, Any]:
    """Return workspace-wide Cost-to-Zero Compiler stats, compiled skills, and suggestions."""
    workflows = (
        db.query(WorkflowRecord)
        .filter(WorkflowRecord.user_id == user_id)
        .order_by(WorkflowRecord.updated_at.desc())
        .all()
    )
    compiled_count = 0
    direct_api_count = 0
    upgradeable_count = 0
    total_zero_llm_runs = 0
    total_tokens_saved = 0
    total_calls_saved = 0
    total_usd_saved = 0.0
    total_duration_saved_ms = 0.0

    for wf in workflows:
        info = enrich_workflow_compiler_info(db, wf, settings)
        if info["compiled"]:
            compiled_count += 1
            if info["mode"] == "zcrm_direct_api":
                direct_api_count += 1
        if info["can_upgrade_to_api"]:
            upgradeable_count += 1
        total_zero_llm_runs += int(wf.zero_llm_runs or 0)
        total_tokens_saved += int(info["total_tokens_saved"])
        total_calls_saved += int(info["total_calls_saved"])
        total_usd_saved += float(info["total_usd_saved"])
        total_duration_saved_ms += float(info["total_duration_saved_ms"])

    # Include non-compiled direct Z-CRM REST API tasks in live workspace savings too!
    direct_tasks = (
        db.query(TaskRecord)
        .filter(TaskRecord.user_id == user_id, TaskRecord.status == "completed")
        .order_by(TaskRecord.created_at.desc())
        .limit(500)
        .all()
    )
    for t in direct_tasks:
        plan = t.plan_json or {}
        if plan.get("planner_source") == "zcrm_direct" and isinstance(plan.get("savings"), dict):
            s = plan["savings"]
            total_zero_llm_runs += 1
            total_tokens_saved += int(s.get("tokens_saved") or 0)
            total_calls_saved += int(s.get("calls_saved") or 0)
            total_usd_saved += float(s.get("usd_saved") or 0.0)
            total_duration_saved_ms += float(s.get("duration_saved_ms") or 0.0)

    suggestions = detect_repeated_prompts(
        db,
        user_id=user_id,
        settings=settings,
        min_repeats=min_repeats,
        limit=10,
    )
    return {
        "compiled_skill_count": compiled_count,
        "direct_api_skill_count": direct_api_count,
        "upgradeable_workflow_count": upgradeable_count,
        "pending_suggestion_count": len(suggestions),
        "total_zero_llm_runs": total_zero_llm_runs,
        "total_calls_saved": total_calls_saved,
        "total_tokens_saved": total_tokens_saved,
        "total_usd_saved": round(total_usd_saved, 6),
        "total_duration_saved_ms": round(total_duration_saved_ms, 1),
        "suggestions": suggestions,
        "usd_rate_per_1k_tokens": BLENDED_USD_PER_1K_TOKENS,
    }
