"""Persistent conversation history & memory APIs for Ask Z-Operator."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_executor
from app.api.tasks import _to_task_response
from app.core.config import Settings, get_settings
from app.core.exceptions import AuthorizationError, NotFoundError
from app.core.security import get_current_user, get_raw_api_key
from app.db.models import ConversationMessageRecord, ConversationRecord, TaskRecord
from app.executor.graph import TaskExecutorService
from app.schemas.task import TaskResponse

router = APIRouter(prefix="/api/v1/conversations", tags=["Conversations"])


class ConversationCreateRequest(BaseModel):
    title: str = Field(default="New chat", max_length=200)


class ConversationSummaryResponse(BaseModel):
    id: str
    title: str
    message_count: int
    created_at: datetime
    updated_at: datetime


class ConversationMessageResponse(BaseModel):
    id: str
    conversation_id: str
    role: str
    content: str
    task_id: str | None = None
    task: TaskResponse | None = None
    created_at: datetime


class ConversationDetailResponse(BaseModel):
    id: str
    title: str
    created_at: datetime
    updated_at: datetime
    messages: list[ConversationMessageResponse]


class ConversationMessageCreateRequest(BaseModel):
    content: str = Field(min_length=1, max_length=2000)
    target_url: str | None = Field(default=None, max_length=1024)
    browser_session_id: str | None = None
    execute_immediately: bool = True


class ConversationTurnResponse(BaseModel):
    conversation: ConversationSummaryResponse
    user_message: ConversationMessageResponse
    assistant_message: ConversationMessageResponse
    task: TaskResponse


def _get_owned_conversation(db: Session, conversation_id: str, user_id: str) -> ConversationRecord:
    conv = db.query(ConversationRecord).filter(ConversationRecord.id == conversation_id).first()
    if not conv:
        raise NotFoundError(f"Conversation '{conversation_id}' not found.")
    if conv.user_id != user_id:
        raise AuthorizationError("Access denied for this conversation.")
    return conv


from app.core.task_summary import task_summary_text as _assistant_summary_text


def _build_memory_instruction(
    db: Session,
    *,
    conversation_id: str,
    new_content: str,
    max_history_messages: int = 6,
) -> str:
    """Attach compact recent conversation turns as persistent memory without bloating token budgets."""
    recent = (
        db.query(ConversationMessageRecord)
        .filter(ConversationMessageRecord.conversation_id == conversation_id)
        .order_by(ConversationMessageRecord.created_at.desc())
        .limit(max_history_messages)
        .all()
    )
    if not recent:
        return new_content
    recent.reverse()
    lines = []
    for m in recent:
        role_label = "User" if m.role == "user" else "Assistant"
        snippet = m.content.strip().replace("\n", " ")[:240]
        lines.append(f"{role_label}: {snippet}")
    return f"{new_content}\n\nConversation context:\n" + "\n".join(lines)


@router.get("", response_model=list[ConversationSummaryResponse])
def list_conversations(
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ConversationSummaryResponse]:
    convs = (
        db.query(ConversationRecord)
        .filter(ConversationRecord.user_id == user_id)
        .order_by(ConversationRecord.updated_at.desc())
        .all()
    )
    return [
        ConversationSummaryResponse(
            id=c.id,
            title=c.title,
            message_count=len(c.messages),
            created_at=c.created_at,
            updated_at=c.updated_at,
        )
        for c in convs
    ]


@router.post("", response_model=ConversationSummaryResponse, status_code=status.HTTP_201_CREATED)
def create_conversation(
    payload: ConversationCreateRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationSummaryResponse:
    conv = ConversationRecord(
        user_id=user_id,
        title=payload.title.strip() or "New chat",
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return ConversationSummaryResponse(
        id=conv.id,
        title=conv.title,
        message_count=0,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
    )


@router.get("/{conversation_id}", response_model=ConversationDetailResponse)
def get_conversation(
    conversation_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ConversationDetailResponse:
    conv = _get_owned_conversation(db, conversation_id, user_id)
    msg_responses: list[ConversationMessageResponse] = []
    for m in conv.messages:
        task_resp = None
        if m.task_id:
            t = db.query(TaskRecord).filter(TaskRecord.id == m.task_id).first()
            if t and t.user_id == user_id:
                task_resp = _to_task_response(t, db, settings)
        msg_responses.append(
            ConversationMessageResponse(
                id=m.id,
                conversation_id=m.conversation_id,
                role=m.role,
                content=m.content,
                task_id=m.task_id,
                task=task_resp,
                created_at=m.created_at,
            )
        )
    return ConversationDetailResponse(
        id=conv.id,
        title=conv.title,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        messages=msg_responses,
    )


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(
    conversation_id: str,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    conv = _get_owned_conversation(db, conversation_id, user_id)
    db.delete(conv)
    db.commit()


@router.post("/{conversation_id}/messages", response_model=ConversationTurnResponse)
async def send_message(
    conversation_id: str,
    payload: ConversationMessageCreateRequest,
    user_id: str = Depends(get_current_user),
    raw_api_key: str = Depends(get_raw_api_key),
    db: Session = Depends(get_db),
    executor: TaskExecutorService = Depends(get_executor),
    settings: Settings = Depends(get_settings),
) -> ConversationTurnResponse:
    conv = _get_owned_conversation(db, conversation_id, user_id)
    clean_content = payload.content.strip()

    # Build persistent memory instruction BEFORE inserting the current user message
    contextual_instruction = _build_memory_instruction(
        db,
        conversation_id=conv.id,
        new_content=clean_content,
    )

    # Auto-title conversation from the very first message
    if len(conv.messages) == 0 or conv.title == "New chat":
        conv.title = clean_content[:56] + ("..." if len(clean_content) > 56 else "")

    user_msg = ConversationMessageRecord(
        conversation_id=conv.id,
        user_id=user_id,
        role="user",
        content=clean_content,
    )
    db.add(user_msg)
    conv.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(user_msg)

    from app.core.destinations import resolve_crm_target
    resolved_url = resolve_crm_target(clean_content, payload.target_url, user_id=user_id, settings=settings)
    from app.core.destinations import CRM_REQUEST
    if not resolved_url and CRM_REQUEST.search(clean_content):
        # Old conversation URLs must not choose the CRM for a new unbound request.
        contextual_instruction = clean_content

    # Execute task with compact conversation memory attached
    task = TaskRecord(
        user_id=user_id,
        browser_session_id=payload.browser_session_id,
        instruction=contextual_instruction,
        target_url=resolved_url,
        status="pending",
        max_llm_calls=settings.max_llm_calls_per_task,
        max_total_tokens=settings.max_total_tokens_per_task,
        checkpoint_json={"redact_screenshots": False, "conversation_id": conv.id},
    )
    db.add(task)
    db.commit()
    db.refresh(task)

    user_msg.task_id = task.id
    db.commit()

    if payload.execute_immediately:
        from app.productivity.zcrm_direct import try_execute_zcrm_direct
        handled = try_execute_zcrm_direct(
            db,
            task=task,
            raw_api_key=raw_api_key,
            settings=settings,
        )
        if not handled:
            await executor.run_task(task.id)
            db.refresh(task)

    assistant_msg = ConversationMessageRecord(
        conversation_id=conv.id,
        user_id=user_id,
        role="assistant",
        content=_assistant_summary_text(task),
        task_id=task.id,
    )
    db.add(assistant_msg)
    conv.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(assistant_msg)
    db.refresh(conv)

    task_resp = _to_task_response(task, db, settings)
    return ConversationTurnResponse(
        conversation=ConversationSummaryResponse(
            id=conv.id,
            title=conv.title,
            message_count=len(conv.messages),
            created_at=conv.created_at,
            updated_at=conv.updated_at,
        ),
        user_message=ConversationMessageResponse(
            id=user_msg.id,
            conversation_id=user_msg.conversation_id,
            role=user_msg.role,
            content=user_msg.content,
            task_id=user_msg.task_id,
            task=None,
            created_at=user_msg.created_at,
        ),
        assistant_message=ConversationMessageResponse(
            id=assistant_msg.id,
            conversation_id=assistant_msg.conversation_id,
            role=assistant_msg.role,
            content=assistant_msg.content,
            task_id=assistant_msg.task_id,
            task=task_resp,
            created_at=assistant_msg.created_at,
        ),
        task=task_resp,
    )
