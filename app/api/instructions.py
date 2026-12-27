"""Authenticated instruction previews & LLM execution routing."""
from pathlib import Path
from typing import Any
import json as _json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_gateway
from app.core.config import Settings, get_settings
from app.core.exceptions import ValidationFailedError
from app.core.security import get_current_user
from app.extraction.column_filter import apply_column_filters
from app.extraction.date_filter import apply_relative_date_filter
from app.llm.gateway import LLMGateway, LLMTaskRequest
from app.planner.instruction_cleanup import clean_instruction
from app.schemas.instruction import InstructionCleanupRequest, InstructionCleanupResponse

router = APIRouter(prefix='/api/v1/instructions', tags=['Instruction cleanup'])


class RouteDecisionRequest(BaseModel):
    message: str
    has_extraction: bool = False
    columns: list[str] = Field(default_factory=list)
    row_count: int = 0
    last_assistant_message: str = ''
    source_instruction: str = ''
    recent_turns: list[str] = Field(default_factory=list)
    team_contacts: list[dict[str, Any]] = Field(default_factory=list)


class RouteDecisionResponse(BaseModel):
    action: str = 'browser_task'  # browser_task | send_email | send_whatsapp | send_telegram | rank_table | filter_table | ask_clarification
    recipient_name: str = ''
    recipient_value: str = ''
    subject: str = ''
    body: str = ''
    date_filter: str = ''
    date_column: str = ''
    column_filters: dict[str, str] = Field(default_factory=dict)
    rank_by: str = ''
    rank_direction: str = 'desc'
    rank_limit: int | None = None
    reason: str = ''


class FilterTableDateRequest(BaseModel):
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    date_filter: str
    date_column: str | None = None


class FilterTableDateResponse(BaseModel):
    columns: list[str]
    rows: list[dict[str, Any]]
    raw_row_count: int
    deduped_row_count: int
    date_filter_meta: dict[str, Any]


class FilterTableRowsRequest(BaseModel):
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    column_filters: dict[str, Any] = Field(default_factory=dict)
    date_filter: str | None = None
    date_column: str | None = None


class FilterTableRowsResponse(BaseModel):
    columns: list[str]
    rows: list[dict[str, Any]]
    raw_row_count: int
    deduped_row_count: int
    column_filter_meta: dict[str, Any] = Field(default_factory=dict)
    date_filter_meta: dict[str, Any] = Field(default_factory=dict)


def _load_server_contacts(db: Session, user_id: str, client_contacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Prefer authoritative team_contacts DB rows, falling back to legacy JSON then client payload."""
    from app.api.team_contacts import load_team_contacts

    merged = load_team_contacts(
        db,
        user_id,
        default_if_missing=False,
        single_tenant_fallback=True,
    )
    if not merged:
        merged = client_contacts
    return [
        {
            'name': c.get('name', ''),
            'role': c.get('role', ''),
            'email': c.get('email', ''),
            'whatsapp': c.get('whatsapp', ''),
            'telegram_chat_id': c.get('telegram_chat_id', ''),
        }
        for c in merged[:20]
    ]


@router.post('/clean', response_model=InstructionCleanupResponse)
async def preview_clean_instruction(payload: InstructionCleanupRequest,
        user_id: str = Depends(get_current_user), db: Session = Depends(get_db),
        gateway: LLMGateway = Depends(get_gateway), settings: Settings = Depends(get_settings)):
    """Rewrite dictation for review. Does not create, approve or execute a task."""
    return await clean_instruction(db, user_id=user_id, payload=payload, gateway=gateway, settings=settings)


@router.post('/route', response_model=RouteDecisionResponse)
async def route_execution_with_llm(
    payload: RouteDecisionRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    gateway: LLMGateway = Depends(get_gateway),
) -> RouteDecisionResponse:
    """Use Groq LLM (via LLMGateway) to choose the right execution handler."""
    contacts_summary = _load_server_contacts(db, user_id, payload.team_contacts)

    system_prompt = (
        "You are Z-Operator's execution router. Decide which handler should execute the user's message.\n"
        "Allowed actions:\n"
        "1. \"send_email\": User wants to email/mail a report, result, or reply (including follow-ups like 'to founder' after an email prompt, or 'subject: ... body: ...'). "
        "Pick the matching contact email from Team Contacts (or an explicit email in the message) into recipient_value, set recipient_name, and write a clean executive subject + short body.\n"
        "2. \"send_whatsapp\": User explicitly asks to send via WhatsApp to a contact. Set recipient_value to their whatsapp number.\n"
        "3. \"send_telegram\": User asks to send/share/post via Telegram, OR is replying with a contact/role like 'to founder' right after a Telegram question. "
        "Pick the matching contact's telegram_chat_id from Team Contacts into recipient_value (or leave empty to use the default Telegram chat).\n"
        "4. \"rank_table\": ONLY when has_extraction=true AND the user wants to sort/slice/top/bottom the ALREADY extracted rows (without sending email/telegram/whatsapp) AND the sort/filter field is clear — including phrasings like 'of those, show only the top 3 by Value descending', 'rank those leads by Value descending and show only the top 5', 'top 5 by amount', 'highest 3', 'lowest 5'. Set rank_by (exact column name from columns or 'amount'/'date'), rank_direction ('desc' or 'asc'), and rank_limit (integer).\n"
        "5. \"filter_table\": ONLY when has_extraction=true AND the user wants to narrow/filter the ALREADY extracted rows by a relative/explicit date OR an exact column value (e.g. 'of those, show only leads created in the last 7 days', 'last month', 'November 1 through November 30, 2026', 'of those, show only the Accepted quotations', 'where the Status column equals Accepted'). Set date_filter/date_column for date filters and/or column_filters (e.g. {\"Status\": \"Accepted\"}) for exact column matches. NEVER ask for a UI selector or search box when the column already exists in columns.\n"
        "6. \"ask_clarification\": ONLY when has_extraction=true and the user asks to filter/top/sort records WITHOUT specifying by which field/metric (e.g. 'filter top 5 and send to founder' or 'give top 5' when they did NOT mention value/amount/price/highest/lowest/date/newest/oldest/status). Put a short friendly question in body listing 2-3 key columns from columns (e.g. 'Filter top 5 by which field — Value, Created Date, or Status?').\n"
        "7. \"browser_task\": Everything else — opening CRM, searching/filtering leads/enquiries/customers, creating or converting records, generating fresh reports from CRM.\n"
        "Important rules:\n"
        "- Look closely at Recent chat turns! If the user IS replying to a clarification question (e.g. bot asked 'Filter top 5 by which field...' and user replied 'by created date' or 'value', OR bot asked about filtering previously extracted rows by date/Created column), you MUST carry forward the earlier turn's full intent — INCLUDING delivery channel ('send_telegram'/'send_email'), recipient_name, recipient_value (from Team Contacts), rank_limit, and date_filter — and combine them with the user's new reply!\n"
        "- If the user says 'of those' / 'previously extracted' / 'by their Created column' with a relative date on an active table, ALWAYS choose 'filter_table' so existing filters (like Status=New) are preserved exactly.\n"
        "- If the user clearly mentions the criterion (e.g. 'by value', 'with amount', 'highest 5', 'lowest 3', 'newest 5', 'latest 5', 'by date') AND combines it with sending (e.g. 'top 5 by amount and send to founder through telegram'), choose 'send_telegram'/'send_email' AND set rank_by, rank_direction, and rank_limit!\n"
        "- NEVER write placeholder lists like '1. ...' in body/subject. Just write one crisp sentence like 'Attached are the top 5 leads by value.'\n"
        "Respond ONLY with JSON matching: "
        '{"action":"...","recipient_name":"...","recipient_value":"...","subject":"...","body":"...","date_filter":"...","date_column":"...","column_filters":{},"rank_by":"...","rank_direction":"desc","rank_limit":null,"reason":"..."}'
    )
    history_block = "\n".join(payload.recent_turns[-6:]) if payload.recent_turns else "None"
    user_prompt = (
        f"User message: {payload.message.strip()}\n"
        f"Has extracted table on screen: {payload.has_extraction} ({payload.row_count} rows, columns={payload.columns})\n"
        f"Previous task instruction: {payload.source_instruction or 'None'}\n"
        f"Last assistant reply: {payload.last_assistant_message[:300] or 'None'}\n"
        f"Recent chat turns:\n{history_block}\n"
        f"Team Contacts: {_json.dumps(contacts_summary)}"
    )

    try:
        res = await gateway.complete_json(
            db,
            user_id=user_id,
            task_id=None,
            request=LLMTaskRequest(
                operation="execution_route",
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                response_schema=RouteDecisionResponse,
                reasoning_effort="low",
                max_output_tokens=900,
                temperature=0.0,
                use_cache=False,
            ),
        )
        return RouteDecisionResponse.model_validate(res.data)
    except Exception:
        return RouteDecisionResponse(action='browser_task', reason='fallback')


@router.post('/filter-date', response_model=FilterTableDateResponse)
def filter_table_by_date_endpoint(
    payload: FilterTableDateRequest,
    user_id: str = Depends(get_current_user),
) -> FilterTableDateResponse:
    """Deterministically filter already-extracted rows by relative date using the shared backend helper."""
    try:
        filtered, meta = apply_relative_date_filter(
            columns=payload.columns,
            rows=payload.rows,
            date_filter=payload.date_filter,
            column_hint=payload.date_column or None,
        )
    except ValidationFailedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return FilterTableDateResponse(
        columns=payload.columns,
        rows=filtered,
        raw_row_count=len(payload.rows),
        deduped_row_count=len(filtered),
        date_filter_meta=meta,
    )


@router.post('/filter-rows', response_model=FilterTableRowsResponse)
def filter_table_rows_endpoint(
    payload: FilterTableRowsRequest,
    user_id: str = Depends(get_current_user),
) -> FilterTableRowsResponse:
    """Deterministically filter already-extracted rows by exact column values and/or date."""
    if not payload.column_filters and not (payload.date_filter and payload.date_filter.strip()):
        raise HTTPException(status_code=400, detail="Provide column_filters and/or date_filter.")
    rows = payload.rows
    col_meta: dict[str, Any] = {}
    date_meta: dict[str, Any] = {}
    try:
        if payload.column_filters:
            rows, col_meta = apply_column_filters(
                columns=payload.columns,
                rows=rows,
                filters=payload.column_filters,
            )
        if payload.date_filter and payload.date_filter.strip():
            rows, date_meta = apply_relative_date_filter(
                columns=payload.columns,
                rows=rows,
                date_filter=payload.date_filter.strip(),
                column_hint=payload.date_column or None,
            )
    except ValidationFailedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return FilterTableRowsResponse(
        columns=payload.columns,
        rows=rows,
        raw_row_count=len(payload.rows),
        deduped_row_count=len(rows),
        column_filter_meta=col_meta,
        date_filter_meta=date_meta,
    )
