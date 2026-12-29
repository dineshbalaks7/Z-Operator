"""Persistent lifecycle notifications with an atomic deduplication cooldown."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from app.core.security import canonical_hash
from app.db.models import NotificationRecord, OperationClaimRecord


def _upsert_insert(dialect_name: str, model):
    if dialect_name == "postgresql":
        return pg_insert(model)
    return sqlite_insert(model)


def _queue(db, *, user_id, category, title, message, severity='info', related_task_id=None,
           related_entity_id=None, dedup_window_seconds=300, metadata=None):
    key = canonical_hash(dict(user=user_id, category=category, title=title, message=message,
                               task=related_task_id, entity=related_entity_id))
    now = datetime.now(timezone.utc)
    if dedup_window_seconds > 0:
        cutoff = now - timedelta(seconds=dedup_window_seconds)
        conn = db.connection()
        statement = _upsert_insert(conn.dialect.name, OperationClaimRecord).values(
            key=key, user_id=user_id, operation='notification',
            entity_id=related_entity_id or '', created_at=now,
        )
        statement = statement.on_conflict_do_update(
            index_elements=['key'],
            set_={'created_at': now},
            where=OperationClaimRecord.created_at <= cutoff,
        ).returning(OperationClaimRecord.key)
        if conn.execute(statement).scalar_one_or_none() is None:
            return None
    record = NotificationRecord(user_id=user_id, category=category, severity=severity,
        title=title[:200], message=message, dedup_key=key, related_task_id=related_task_id,
        related_entity_id=related_entity_id, metadata_json=metadata or {})
    db.add(record)
    return record


def emit_notification(db, **values):
    record = _queue(db, **values)
    db.commit()
    if record:
        db.refresh(record)
    return record


def capture_lifecycle_notifications(db, flush_context, instances):
    """Called before flush; records notifications in the same transaction as the event."""
    from app.db.models import TaskRecord, ReportRecord, DeliveryLogRecord, ApprovalRequestRecord, BulkBatchRecord, new_id
    for entity in list(db.new) + list(db.dirty):
        if not isinstance(entity, (TaskRecord, ReportRecord, DeliveryLogRecord, ApprovalRequestRecord, BulkBatchRecord)):
            continue
        is_new = entity in db.new
        if not is_new and (not hasattr(entity, 'status') or not inspect(entity).attrs.status.history.has_changes()):
            continue
        if not entity.id:
            entity.id = new_id()
        category, title, message, task_id = None, '', '', None
        if isinstance(entity, TaskRecord):
            task_id = entity.id
            if entity.status == 'completed':
                category, title = 'task_completion', 'Task completed'
            elif entity.status == 'suspended_budget':
                category, title = 'llm_budget_exhaustion', 'LLM budget exhausted'
            elif entity.status in {'failed', 'unconfirmed'}:
                category, title = 'task_failure', 'Task needs attention'
                if 'budget' in (entity.error_message or '').lower():
                    category, title = 'llm_budget_exhaustion', 'LLM budget exhausted'
            message = f'Task {entity.id} has status {entity.status}.'
        elif isinstance(entity, ReportRecord) and is_new:
            category, title, message = 'report_generation', 'Report generated', f'Report {entity.name} is ready.'
            task_id = entity.task_id
        elif isinstance(entity, DeliveryLogRecord) and entity.status in {'failed', 'unconfirmed'}:
            category, title = 'delivery_failure', 'Delivery needs attention'
            message, task_id = f'Delivery {entity.id} has status {entity.status}.', entity.task_id
        elif isinstance(entity, DeliveryLogRecord) and is_new and entity.approval_status == 'pending':
            category, title, message, task_id = 'approval_required', 'Delivery approval required', 'Review delivery recipients, message and attachment.', entity.task_id
        elif isinstance(entity, BulkBatchRecord) and is_new:
            category, title, message = 'approval_required', 'Batch approval required', 'Review the exact workflow and record scope.'
        elif isinstance(entity, ApprovalRequestRecord) and entity.status == 'pending' and not getattr(entity, '_suppress_notification', False):
            category, title, message, task_id = 'approval_required', 'Action approval required', 'Review the pending action.', entity.task_id
        if category:
            _queue(db, user_id=entity.user_id, category=category, title=title, message=message,
                   related_task_id=task_id, related_entity_id=entity.id,
                   severity='warning' if category in {'task_failure', 'delivery_failure', 'llm_budget_exhaustion'} else 'info')
