"""Direct Z-CRM REST API execution path for authenticated read-only Z-Ask queries.

When a user is signed in to Z-Operator with a Z-CRM API key (`zcrm_*`), read-only CRM
queries (leads, enquiries, customers, quotations, opportunities, follow-ups) can be
answered straight from `ZCRM_API_URL` without launching Playwright Chromium or prompting
for CRM username/password. Every call uses the caller's own API key (never persisted or
logged) and reuses Z-Operator's verified date, column, and ranking filters.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.events import event_bus
from app.core.exceptions import ValidationFailedError
from app.core.logging import get_logger
from app.db.models import (
    ActionLogRecord,
    ConversationMessageRecord,
    ExtractionResultRecord,
    TaskRecord,
)
from app.extraction.column_filter import apply_column_filters
from app.extraction.date_filter import (
    apply_relative_date_filter,
    extract_date_filter_from_text,
)
from app.extraction.exporter import export_records_to_excel, process_extracted_table
from app.extraction.proof_receipt import build_proof_receipt
from app.extraction.ranking import amount_value, rank_amount_rows
from app.planner.outcomes import (
    ambiguous_ranking_request,
    amount_ranking_request,
    ranking_direction,
)

logger = get_logger("app.productivity.zcrm_direct")

_WRITE_OR_NON_API_RE = re.compile(
    r"\b(?:"
    r"create|add|insert|update|edit|modify|delete|remove|submit|convert|"
    r"approve|reject|bulk|upload|import|send|email|mail|whatsapp|telegram|"
    r"schedule|watch|login|log\s*in|sign\s*in|logout|screenshot|teach|record|"
    r"change|rename|assign|duplicate|clone|save\s+workflow|run\s+workflow|"
    r"make\s+(?:a\s+)?new|a\s+new\s+(?:lead|enquir(?:y|ies)|customer|quotation|quote|opportunity|follow[ -]?up)|"
    r"new\s+enquir(?:y|ies)\s+for"
    r")\b",
    re.I,
)
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
_FOLLOWUP_RE = re.compile(
    r"\b(?:of\s+those|from\s+those|filter\s+(?:those|them|the\s+previously|previous)|"
    r"narrow\s+(?:those|them|that|down)|where\s+the\s+\w+|only\s+the\s+\w+)\b",
    re.I,
)
_EXPLICIT_COL_FILTER_RE = re.compile(
    r"\b(?:where|filter)\s+(?:the\s+)?(?P<col>[A-Za-z][A-Za-z_-]{0,24}(?:\s+[A-Za-z_-]{1,16})?)\s+column\s+(?:equals|is|=)\s+[\"']?(?P<val>[A-Za-z0-9 _./@+-]{1,60}?)[\"']?(?:\.|$)",
    re.I,
)
_SEARCH_FOR_RE = re.compile(
    r"\b(?:search|find|lookup|look\s+up|matching)\s+"
    r"(?:(?:leads|lead|enquiries|enquiry|inquiries|inquiry|customers|customer|quotations|quotation|quotes|quote)\s+)?"
    r"(?:for\s+)?(?:company\s+)?[\"']?"
    r"(?P<q>[A-Za-z0-9][A-Za-z0-9 .&'_-]{1,60}?)[\"']?(?:\s+and\b|\s+from\b|\s+with\b|\s+in\b|[.,;]|$)",
    re.I,
)
_SEARCH_IGNORE = {
    "all", "new", "pending", "contacted", "qualified", "converted", "closed", "lost",
    "high", "low", "medium", "urgent", "accepted", "draft", "sent", "rejected",
    "overdue", "upcoming", "completed", "won", "proposal", "negotiation",
    "the", "crm", "today", "yesterday", "last", "past", "this", "top", "bottom",
    "value", "amount", "total", "status", "priority", "stage", "company",
    "leads", "lead", "enquiries", "enquiry", "customers", "customer",
    "quotations", "quotation", "quotes", "quote", "opportunities", "opportunity",
    "follow", "ups", "followup", "followups",
}
_PRIORITIES = ("Urgent", "High", "Medium", "Low")
_ENTITY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("quotations", re.compile(r"\b(?:quotations?|quotes?)\b", re.I)),
    ("opportunities", re.compile(r"\b(?:opportunities|opportunity|pipeline|deals?)\b", re.I)),
    ("follow_ups", re.compile(r"\bfollow[ -]?ups?\b", re.I)),
    ("enquiries", re.compile(r"\b(?:enquir(?:y|ies)|inquir(?:y|ies))\b", re.I)),
    ("customers", re.compile(r"\bcustomers?\b", re.I)),
    ("leads", re.compile(r"\bleads?\b", re.I)),
]
_ENTITY_STATUSES: dict[str, tuple[str, ...]] = {
    "leads": ("Contacted", "Qualified", "Converted", "Lost", "New"),
    "enquiries": ("Pending", "Contacted", "Qualified", "Converted", "Closed"),
    "quotations": ("Accepted", "Rejected", "Sent", "Draft"),
    "opportunities": ("Qualified", "Proposal", "Negotiation", "Won", "Lost", "New"),
    "follow_ups": ("Overdue", "Upcoming", "Completed"),
}


@dataclass
class ZCRMQuerySpec:
    entity: str
    status: str | None = None
    priority: str | None = None
    stage: str | None = None
    bucket: str | None = None
    search_q: str | None = None
    date_filter: str | None = None
    date_column: str | None = None
    column_filters: dict[str, str] = field(default_factory=dict)
    rank_limit: int | None = None
    rank_reverse: bool = True
    clarification_question: str | None = None


def _split_instruction(instruction: str) -> tuple[str, str]:
    marker = "\n\nConversation context:"
    if marker in instruction:
        head, tail = instruction.split(marker, 1)
        return head.strip(), tail.strip()
    return instruction.strip(), ""


def _last_user_turn(context: str) -> str:
    if not context:
        return ""
    matches = re.findall(r"^User:\s*(.+)$", context, flags=re.M)
    return matches[-1].strip() if matches else ""


def _is_zcrm_host(url: str | None, settings: Settings) -> bool:
    if not url:
        return True
    host = (urlsplit(url).hostname or "").lower()
    if not host:
        return False
    allowed: set[str] = set()
    for candidate in (
        os.getenv("ZCRM_API_URL", ""),
        os.getenv("ZCRM_FRONTEND_URL", ""),
        settings.zcrm_frontend_url,
    ):
        if candidate:
            h = (urlsplit(candidate).hostname or "").lower()
            if h:
                allowed.add(h)
                if h in {"127.0.0.1", "localhost"}:
                    allowed.update({"127.0.0.1", "localhost"})
    return host in allowed


def _detect_entity(text: str) -> str | None:
    for entity, pattern in _ENTITY_PATTERNS:
        if pattern.search(text):
            return entity
    return None


def _detect_status(entity: str, text: str) -> str | None:
    candidates = _ENTITY_STATUSES.get(entity, ())
    for st in candidates:
        if entity == "leads" and st == "New":
            if re.search(r"\bnew\s+leads?\b|\bstatus\s*(?:is|=|equals)\s*new\b|\bnew\s+status\b", text, re.I):
                return "New"
            continue
        if re.search(rf"\b{re.escape(st)}\b", text, re.I):
            return st
    return None


def _detect_priority(text: str) -> str | None:
    for p in _PRIORITIES:
        if re.search(rf"\b{re.escape(p)}(?:\s+priority)?\b", text, re.I):
            return p
    return None


def _detect_search_q(text: str) -> str | None:
    explicit_company = re.search(
        r"\bcompany\s+[\"']?([A-Za-z0-9][A-Za-z0-9 .&'_-]{1,60}?)[\"']?(?:\s+and\b|\s+from\b|[.,;]|$)",
        text,
        re.I,
    )
    if explicit_company:
        cand = explicit_company.group(1).strip()
        if cand.lower() not in _SEARCH_IGNORE:
            return cand
    m = _SEARCH_FOR_RE.search(text)
    if m:
        cand = m.group("q").strip()
        words = [w.lower() for w in cand.split()]
        if words and not all(w in _SEARCH_IGNORE for w in words):
            return cand
    return None


def _detect_date_column(text: str) -> str | None:
    m = re.search(
        r"\b(created(?:\s+at|\s+date)?|last\s+contacted|due(?:\s+date)?|updated(?:\s+at)?)\s+column\b",
        text,
        re.I,
    )
    if not m:
        return None
    raw = m.group(1).lower()
    if "last" in raw:
        return "LAST CONTACTED"
    if "due" in raw:
        return "DUE"
    return "CREATED"


def parse_zcrm_read_query(
    instruction: str,
    *,
    target_url: str | None = None,
    settings: Settings,
) -> ZCRMQuerySpec | None:
    """Return a ZCRMQuerySpec for safe read-only Z-CRM requests, else None."""
    current, context = _split_instruction(instruction)
    if not current:
        return None
    if not _is_zcrm_host(target_url, settings):
        return None
    for m in _URL_RE.finditer(current):
        if not _is_zcrm_host(m.group(0), settings):
            return None
    if _WRITE_OR_NON_API_RE.search(current):
        return None

    is_followup = bool(_FOLLOWUP_RE.search(current))
    prev_user = _last_user_turn(context) if is_followup else ""

    entity = _detect_entity(current) or (_detect_entity(prev_user) if prev_user else None)
    if not entity:
        return None

    # Honor ambiguous ranking clarification guard before fetching anything.
    clarify = ambiguous_ranking_request(current)
    if clarify:
        limit, subject = clarify
        question = (
            f"How should I rank the top {limit} {subject} "
            "(for example: by Value descending, Value ascending, or newest Created date)?"
        )
        return ZCRMQuerySpec(entity=entity, clarification_question=question)

    status = _detect_status(entity, current)
    if status is None and prev_user:
        status = _detect_status(entity, prev_user)

    priority = _detect_priority(current)
    if priority is None and prev_user:
        priority = _detect_priority(prev_user)

    stage = status if entity == "opportunities" else None
    bucket = status.lower() if entity == "follow_ups" and status else None
    if entity in ("opportunities", "follow_ups"):
        status = None

    search_q = _detect_search_q(current)
    if search_q is None and prev_user:
        search_q = _detect_search_q(prev_user)

    col_filters: dict[str, str] = {}
    cf_match = _EXPLICIT_COL_FILTER_RE.search(current)
    if cf_match:
        col_filters[cf_match.group("col").strip()] = cf_match.group("val").strip()

    date_spec = extract_date_filter_from_text(current)
    date_filter = date_spec["raw"] if isinstance(date_spec, dict) else None
    date_column = _detect_date_column(current)

    rank_limit = amount_ranking_request(current)
    # Also handle short follow-ups like "Of those, show only the top 3 by Value descending".
    if rank_limit is None and re.search(r"\b(?:value|amount|total)\b", current, re.I):
        m_lim = re.search(r"\b(?:top|bottom|highest|lowest)\s+(\d{1,3})\b", current, re.I)
        if m_lim:
            rank_limit = int(m_lim.group(1))
    rank_reverse = ranking_direction(current) == "desc"

    return ZCRMQuerySpec(
        entity=entity,
        status=status,
        priority=priority,
        stage=stage,
        bucket=bucket,
        search_q=search_q,
        date_filter=date_filter,
        date_column=date_column,
        column_filters=col_filters,
        rank_limit=rank_limit,
        rank_reverse=rank_reverse,
    )


def _fmt_date(value: Any) -> str:
    if not value:
        return "—"
    raw = str(value).strip()
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return f"{dt.strftime('%b')} {dt.day}, {dt.year}"
    except Exception:
        return raw


def _fmt_money(value: Any) -> str:
    if value is None or value == "":
        return "$0"
    try:
        num = float(value)
        if num.is_integer():
            return f"${int(num):,}"
        return f"${num:,.2f}"
    except Exception:
        return str(value)


def _format_entity_rows(entity: str, items: list[dict[str, Any]]) -> tuple[list[str], list[dict[str, Any]]]:
    if entity == "leads":
        cols = ["CODE", "LEAD", "COMPANY", "SOURCE", "STATUS", "PRIORITY", "VALUE", "LAST CONTACTED", "CREATED"]
        rows = [
            {
                "CODE": i.get("code") or "",
                "LEAD": f"{i.get('name') or ''} {i.get('email') or ''}".strip(),
                "COMPANY": i.get("company") or "",
                "SOURCE": i.get("source") or "",
                "STATUS": i.get("status") or "",
                "PRIORITY": i.get("priority") or "",
                "VALUE": _fmt_money(i.get("estimated_value")),
                "LAST CONTACTED": _fmt_date(i.get("last_contacted_at")),
                "CREATED": _fmt_date(i.get("created_at")),
            }
            for i in items
        ]
        return cols, rows
    if entity == "enquiries":
        cols = ["CODE", "CUSTOMER", "EMAIL", "COMPANY", "SOURCE", "STATUS", "PRIORITY", "VALUE", "CREATED"]
        rows = [
            {
                "CODE": i.get("code") or "",
                "CUSTOMER": i.get("customer_name") or "",
                "EMAIL": i.get("email") or "",
                "COMPANY": i.get("company") or "",
                "SOURCE": i.get("source") or "",
                "STATUS": i.get("status") or "",
                "PRIORITY": i.get("priority") or "",
                "VALUE": _fmt_money(i.get("estimated_value")),
                "CREATED": _fmt_date(i.get("created_at")),
            }
            for i in items
        ]
        return cols, rows
    if entity == "customers":
        cols = ["CUSTOMER", "EMAIL", "PHONE", "COMPANY", "CITY", "INDUSTRY", "PRIORITY", "CREATED"]
        rows = [
            {
                "CUSTOMER": i.get("name") or "",
                "EMAIL": i.get("email") or "",
                "PHONE": i.get("phone") or "",
                "COMPANY": i.get("company") or "",
                "CITY": i.get("city") or "",
                "INDUSTRY": i.get("industry") or "",
                "PRIORITY": i.get("priority") or "",
                "CREATED": _fmt_date(i.get("created_at")),
            }
            for i in items
        ]
        return cols, rows
    if entity == "quotations":
        cols = ["QUOTE", "CUSTOMER", "STATUS", "TOTAL", "CREATED"]
        rows = [
            {
                "QUOTE": i.get("quote_number") or "",
                "CUSTOMER": i.get("customer_name") or "",
                "STATUS": i.get("status") or "",
                "TOTAL": _fmt_money(i.get("total")),
                "CREATED": _fmt_date(i.get("created_at")),
            }
            for i in items
        ]
        return cols, rows
    if entity == "opportunities":
        cols = ["OPPORTUNITY", "CUSTOMER", "STAGE", "VALUE", "PROBABILITY", "CREATED"]
        rows = [
            {
                "OPPORTUNITY": i.get("title") or "",
                "CUSTOMER": i.get("customer_name") or "",
                "STAGE": i.get("stage") or "",
                "VALUE": _fmt_money(i.get("expected_revenue")),
                "PROBABILITY": f"{i.get('probability', 0)}%",
                "CREATED": _fmt_date(i.get("created_at")),
            }
            for i in items
        ]
        return cols, rows
    # follow_ups
    cols = ["TITLE", "TYPE", "RELATED", "DUE", "STATUS", "CREATED"]
    rows = [
        {
            "TITLE": i.get("title") or "",
            "TYPE": i.get("activity_type") or "",
            "RELATED": i.get("related_name") or "",
            "DUE": _fmt_date(i.get("due_at")),
            "STATUS": i.get("status") or "",
            "CREATED": _fmt_date(i.get("created_at")),
        }
        for i in items
    ]
    return cols, rows


def _fetch_zcrm_items(
    *,
    base_url: str,
    api_key: str,
    spec: ZCRMQuerySpec,
) -> tuple[list[dict[str, Any]], bool, str]:
    headers = {"X-API-Key": api_key}
    endpoint_map = {
        "leads": "/api/leads",
        "enquiries": "/api/enquiries",
        "customers": "/api/customers",
        "quotations": "/api/quotations",
        "opportunities": "/api/opportunities",
        "follow_ups": "/api/follow-ups",
    }
    endpoint = endpoint_map[spec.entity]
    url = f"{base_url.rstrip('/')}{endpoint}"

    with httpx.Client(timeout=30.0) as client:
        if spec.entity in ("leads", "enquiries", "customers"):
            all_items: list[dict[str, Any]] = []
            page = 1
            page_size = 200
            total: int | None = None
            while True:
                params: dict[str, Any] = {"page": page, "page_size": page_size}
                if spec.search_q:
                    params["q"] = spec.search_q
                if spec.status and spec.entity in ("leads", "enquiries"):
                    params["status"] = spec.status
                if spec.priority:
                    params["priority"] = spec.priority
                resp = client.get(url, headers=headers, params=params)
                resp.raise_for_status()
                payload = resp.json()
                batch = payload.get("items") or []
                total = int(payload.get("total", len(batch)))
                all_items.extend(batch)
                if not batch or len(all_items) >= total or len(batch) < page_size:
                    break
                page += 1
            pagination_complete = total is None or len(all_items) >= total
            return all_items, pagination_complete, url

        params = {}
        if spec.entity == "follow_ups" and spec.bucket:
            params["bucket"] = spec.bucket
        resp = client.get(url, headers=headers, params=params)
        resp.raise_for_status()
        items = resp.json()
        if not isinstance(items, list):
            items = []
        if spec.entity == "quotations" and spec.status:
            items = [i for i in items if str(i.get("status") or "").lower() == spec.status.lower()]
        if spec.entity == "opportunities" and spec.stage:
            items = [i for i in items if str(i.get("stage") or "").lower() == spec.stage.lower()]
        if spec.search_q:
            q_low = spec.search_q.lower()
            items = [
                i for i in items
                if any(q_low in str(v or "").lower() for v in i.values())
            ]
        return items, True, url


def _rank_rows(entity: str, cols: list[str], rows: list[dict[str, Any]], limit: int, reverse: bool) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if entity == "quotations" and "TOTAL" in cols:
        ranked = sorted(rows, key=lambda r: amount_value(r.get("TOTAL", "")), reverse=reverse)
        return ranked[:limit], {
            "sort_column": "TOTAL",
            "sort_order": "desc" if reverse else "asc",
            "limit": limit,
            "source_record_count": len(rows),
            "ranking_verified": True,
        }
    return rank_amount_rows(cols, rows, limit, reverse=reverse)


def _finalize_direct_task(db: Session, task: TaskRecord) -> None:
    """Sync any attached assistant message and publish SSE completion for UI callers."""
    from app.core.task_summary import task_summary_text

    assistant = (
        db.query(ConversationMessageRecord)
        .filter_by(task_id=task.id, user_id=task.user_id, role="assistant")
        .first()
    )
    if assistant is not None:
        assistant.content = task_summary_text(task)
    db.commit()
    db.refresh(task)
    event_type = (
        "task_completed"
        if task.status == "completed"
        else "task_failed"
        if task.status == "failed"
        else "task_paused"
    )
    event_bus.publish(
        task.id,
        event_type,
        {
            "status": task.status,
            "verification": task.verification_json,
            "error": task.error_message,
        },
    )


def try_execute_zcrm_direct(
    db: Session,
    *,
    task: TaskRecord,
    raw_api_key: str,
    settings: Settings,
) -> bool:
    """Attempt to answer a read-only Z-CRM task directly via Z-CRM REST API.

    Returns True when the task was fully handled (completed, needs_clarification, or
    failed safely on validation). Returns False to fall back to the Playwright executor.
    """
    if not raw_api_key.startswith("zcrm_") or not task.user_id.startswith("zcrm-"):
        return False

    base_url = os.getenv("ZCRM_API_URL", "").strip().rstrip("/")
    if not base_url:
        return False

    spec = parse_zcrm_read_query(
        task.instruction,
        target_url=task.target_url,
        settings=settings,
    )
    if spec is None:
        return False

    now = datetime.now(timezone.utc)
    if spec.clarification_question:
        task.status = "needs_clarification"
        task.current_node = "finalize"
        task.started_at = task.started_at or now
        task.clarification_question = spec.clarification_question
        task.plan_json = {
            "planner_source": "zcrm_direct",
            "intent": {
                "intent": "clarification_needed",
                "clarification_question": spec.clarification_question,
            },
            "steps": [],
        }
        _finalize_direct_task(db, task)
        return True

    t0 = datetime.now(timezone.utc)
    try:
        items, pagination_complete, source_url = _fetch_zcrm_items(
            base_url=base_url,
            api_key=raw_api_key,
            spec=spec,
        )
    except Exception as exc:
        logger.warning("Direct Z-CRM API read failed for task %s (%s); falling back to browser.", task.id, type(exc).__name__)
        return False

    cols, rows = _format_entity_rows(spec.entity, items)
    meta: dict[str, Any] = {
        "execution_mode": "zcrm_direct_api",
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
        task.started_at = task.started_at or t0
        task.completed_at = datetime.now(timezone.utc)
        task.error_message = exc.message
        task.verification_json = {"verified": False, "source": "zcrm_direct_api", "checks": {}}
        _finalize_direct_task(db, task)
        return True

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
        execution_mode="zcrm_direct_api",
        metadata=meta,
        extracted_at=extracted_at,
    )
    excel_path = settings.storage_path / f"task_{task.id}_{uuid4().hex[:8]}.xlsx"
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
        user_id=task.user_id,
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

    duration_ms = int((extracted_at - t0).total_seconds() * 1000)
    from app.workflows.compiler import build_savings_payload
    savings = build_savings_payload(
        mode="zcrm_direct_api",
        actual_llm_calls=0,
        actual_tokens=0,
        actual_duration_ms=float(duration_ms),
    )
    db.add(
        ActionLogRecord(
            task_id=task.id,
            step_index=0,
            action_type="zcrm_api_extract",
            target=source_url,
            parameters_json={
                "entity": spec.entity,
                "status": spec.status,
                "priority": spec.priority,
                "stage": spec.stage,
                "bucket": spec.bucket,
                "q": spec.search_q,
                "date_filter": spec.date_filter,
                "column_filters": spec.column_filters,
                "rank_limit": spec.rank_limit,
                "rank_reverse": spec.rank_reverse,
            },
            risk_level="low",
            status="success",
            result_json={
                "rows": processed["deduped_row_count"],
                "count_verified": processed["count_verified"],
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

    task.status = "completed"
    task.current_node = "finalize"
    task.started_at = task.started_at or t0
    task.completed_at = extracted_at
    task.llm_calls_used = 0
    task.llm_tokens_used = 0
    task.plan_json = {
        "planner_source": "zcrm_direct",
        "intent": {"intent": "extract_data", "entity": spec.entity},
        "steps": [
            {
                "step_index": 0,
                "action_type": "zcrm_api_extract",
                "target": source_url,
                "description": f"Fetch {spec.entity} directly from Z-CRM API using your authenticated key",
            }
        ],
        "savings": savings,
    }
    task.verification_json = {
        "verified": all(checks.values()),
        "source": "zcrm_direct_api",
        "checks": checks,
        "checked_at": extracted_at.isoformat(),
    }
    db.flush()
    task.checkpoint_json = {
        **(task.checkpoint_json or {}),
        "latest_extraction_id": ext.id,
        "excel_file_path": str(excel_path),
    }
    _finalize_direct_task(db, task)
    return True
