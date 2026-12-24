"""Deterministic versioned SQLite migration runner."""

from __future__ import annotations

from contextlib import nullcontext
from sqlalchemy import Engine, inspect, text, select, insert

from app.core.logging import get_logger
from app.db import models  # noqa: F401
from app.db.models import SchemaMigration
from app.db.session import Base

logger = get_logger("app.db.migrations")


def _connection(target):
    return target.begin() if isinstance(target, Engine) else nullcontext(target)


def _migration_001_initial_schema(engine: Engine) -> None:
    Base.metadata.create_all(bind=engine)


def _migration_002_add_indexes(engine: Engine) -> None:
    statements = [
        "CREATE INDEX IF NOT EXISTS ix_tasks_user_status ON tasks (user_id, status)",
        "CREATE INDEX IF NOT EXISTS ix_approvals_task_status ON approval_requests (task_id, status)",
        "CREATE INDEX IF NOT EXISTS ix_llm_usage_user_created ON llm_usage_logs (user_id, created_at)",
    ]
    with _connection(engine) as conn:
        for stmt in statements:
            conn.execute(text(stmt))


def _migration_003_phase2_schema(engine: Engine) -> None:
    """Create Phase 2 Intelligent Automation tables & composite indexes."""
    Base.metadata.create_all(bind=engine)
    statements = [
        "CREATE INDEX IF NOT EXISTS ix_workflows_user_name ON workflows (user_id, name)",
        "CREATE INDEX IF NOT EXISTS ix_teach_user_status ON teach_recordings (user_id, status)",
        "CREATE INDEX IF NOT EXISTS ix_checkpoints_task_step ON execution_checkpoints (task_id, step_index)",
        "CREATE INDEX IF NOT EXISTS ix_evidence_task_created ON evidence_timeline (task_id, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_previews_task_status ON change_previews (task_id, status)",
    ]
    with _connection(engine) as conn:
        for stmt in statements:
            conn.execute(text(stmt))


def _migration_004_phase3_schema(engine: Engine) -> None:
    """Create Phase 3 Business Productivity tables & composite indexes."""
    Base.metadata.create_all(bind=engine)
    statements = [
        "CREATE INDEX IF NOT EXISTS ix_bulk_batches_user_status ON bulk_batches (user_id, status)",
        "CREATE INDEX IF NOT EXISTS ix_delivery_user_channel ON delivery_logs (user_id, channel)",
        "CREATE INDEX IF NOT EXISTS ix_schedules_user_status ON schedules (user_id, status)",
        "CREATE INDEX IF NOT EXISTS ix_notifications_user_read ON notifications (user_id, is_read)",
    ]
    with _connection(engine) as conn:
        for stmt in statements:
            conn.execute(text(stmt))


def _migration_005_productivity_safety(engine: Engine) -> None:
    Base.metadata.create_all(bind=engine)
    additions = {
        "delivery_logs": {
            "accepted_at": "DATETIME", "approved_scope_hash": "VARCHAR(128)",
            "attachment_hash": "VARCHAR(128)", "provider_responses_json": "JSON DEFAULT '[]'",
            "template_json": "JSON DEFAULT '{}'",
        },
        "schedules": {"misfire_policy": "VARCHAR(20) DEFAULT 'coalesce'",
                      "misfire_grace_seconds": "INTEGER DEFAULT 300"},
        "website_watchers": {"thresholds_json": "JSON DEFAULT '[]'"},
    }
    for table, columns in additions.items():
        existing = {c["name"] for c in inspect(engine).get_columns(table)}
        with _connection(engine) as conn:
            for column, definition in columns.items():
                if column not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}"))


def _migration_006_conversations(engine: Engine) -> None:
    """Create persistent conversation history & memory tables."""
    Base.metadata.create_all(bind=engine)
    statements = [
        "CREATE INDEX IF NOT EXISTS ix_conversations_user_updated ON conversations (user_id, updated_at)",
        "CREATE INDEX IF NOT EXISTS ix_conv_messages_conv_created ON conversation_messages (conversation_id, created_at)",
    ]
    with _connection(engine) as conn:
        for stmt in statements:
            conn.execute(text(stmt))


MIGRATIONS: list[tuple[int, str, callable]] = [
    (1, "initial_schema", _migration_001_initial_schema),
    (2, "add_composite_indexes", _migration_002_add_indexes),
    (3, "phase2_intelligent_automation", _migration_003_phase2_schema),
    (4, "phase3_business_productivity", _migration_004_phase3_schema),
    (5, "productivity_safety_and_runtime", _migration_005_productivity_safety),
    (6, "conversation_history_and_memory", _migration_006_conversations),
]


def run_migrations(engine: Engine) -> list[int]:
    """Apply all pending migrations in order. Returns list of newly applied versions."""
    applied_versions: list[int] = []
    # Serialize SQLite startup workers and keep DDL + version records atomic.
    with engine.connect() as connection:
        if engine.dialect.name == 'sqlite':
            connection.exec_driver_sql('BEGIN IMMEDIATE')
        else:
            connection.begin()
        SchemaMigration.__table__.create(bind=connection, checkfirst=True)
        existing = set(connection.execute(select(SchemaMigration.version)).scalars())
        for version, name, fn in MIGRATIONS:
            if version in existing:
                continue
            logger.info("Applying database migration %s: %s", version, name)
            fn(connection)
            connection.execute(insert(SchemaMigration).values(version=version, name=name))
            applied_versions.append(version)
        connection.commit()
    return applied_versions
