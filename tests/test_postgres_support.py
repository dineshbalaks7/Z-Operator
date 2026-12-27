"""Unit tests for PostgreSQL support and the SQLite-to-Postgres migration script."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import func, select

from app.db.migrations import _migration_005_column_additions, run_migrations
from app.db.models import (
    BrowserSessionRecord,
    ConversationMessageRecord,
    ConversationRecord,
    ScheduleRecord,
    TaskRecord,
    WorkflowRecord,
    WorkflowVersionRecord,
)
from app.db.session import DatabaseManager, create_db_engine, normalize_database_url
from scripts.migrate_sqlite_to_postgres import _safe_url, migrate_database


def test_normalize_database_url_handles_hosted_postgres_schemes():
    assert (
        normalize_database_url("postgres://user:pass@host.neon.tech/neondb?sslmode=require")
        == "postgresql+psycopg://user:pass@host.neon.tech/neondb?sslmode=require"
    )
    assert (
        normalize_database_url("  postgresql://user:pass@db.example/app  ")
        == "postgresql+psycopg://user:pass@db.example/app"
    )
    assert (
        normalize_database_url("postgresql+psycopg://user:pass@db.example/app")
        == "postgresql+psycopg://user:pass@db.example/app"
    )
    assert (
        normalize_database_url('"postgresql://user:pass@host.neon.tech/neondb?sslmode=require"')
        == "postgresql+psycopg://user:pass@host.neon.tech/neondb?sslmode=require"
    )
    assert (
        normalize_database_url("'postgres://user:pass@host.neon.tech/neondb'")
        == "postgresql+psycopg://user:pass@host.neon.tech/neondb"
    )
    assert normalize_database_url("sqlite:///./data/z_operator.db") == "sqlite:///./data/z_operator.db"


def test_safe_url_masks_credentials():
    masked = _safe_url("postgresql://alice:super-secret@host.example/app?sslmode=require")
    assert "super-secret" not in masked
    assert "alice" in masked
    assert "host.example" in masked


def test_migration_005_uses_postgres_safe_types():
    pg = _migration_005_column_additions("postgresql")
    assert pg["delivery_logs"]["accepted_at"] == "TIMESTAMP WITH TIME ZONE"
    assert pg["delivery_logs"]["provider_responses_json"] == "JSON DEFAULT '[]'::json"
    assert pg["delivery_logs"]["template_json"] == "JSON DEFAULT '{}'::json"
    assert pg["website_watchers"]["thresholds_json"] == "JSON DEFAULT '[]'::json"
    assert "DATETIME" not in str(pg)

    sq = _migration_005_column_additions("sqlite")
    assert sq["delivery_logs"]["accepted_at"] == "DATETIME"


def test_run_migrations_uses_advisory_lock_on_postgresql():
    fake_conn = MagicMock()
    fake_conn.__enter__.return_value = fake_conn
    fake_conn.__exit__.return_value = False
    # Pretend all migrations are already applied so no DDL executes.
    fake_conn.execute.return_value.scalars.return_value = [1, 2, 3, 4, 5, 6, 7]

    fake_engine = MagicMock()
    fake_engine.dialect.name = "postgresql"
    fake_engine.connect.return_value = fake_conn

    with patch("app.db.migrations.SchemaMigration.__table__.create"):
        applied = run_migrations(fake_engine)

    assert applied == []
    fake_conn.begin.assert_called_once()
    executed_sql = [str(call.args[0]) for call in fake_conn.execute.call_args_list if call.args]
    assert any("pg_advisory_xact_lock" in sql for sql in executed_sql)


def _seed_source_db(source_url: str) -> None:
    dm = DatabaseManager(source_url)
    run_migrations(dm.engine)
    with dm.SessionLocal() as db:
        wf = WorkflowRecord(id="wf-1", user_id="user-a", name="Daily Leads")
        bs = BrowserSessionRecord(id="bs-1", user_id="user-a", name="sess-1", status="closed")
        conv = ConversationRecord(id="c-1", user_id="user-a", title="Test chat")
        db.add_all([wf, bs, conv])
        db.flush()
        db.add_all(
            [
                WorkflowVersionRecord(
                    id="wfv-1",
                    workflow_id=wf.id,
                    version=1,
                    snapshot_json={"name": "Daily Leads"},
                    created_by="user-a",
                ),
                ScheduleRecord(
                    id="sch-1",
                    workflow_id=wf.id,
                    workflow_version=1,
                    user_id="user-a",
                    name="Morning run",
                    schedule_type="cron",
                ),
                TaskRecord(
                    id="t-1",
                    user_id="user-a",
                    browser_session_id=bs.id,
                    instruction="Open CRM",
                    status="completed",
                ),
                ConversationMessageRecord(
                    id="m-1",
                    conversation_id=conv.id,
                    user_id="user-a",
                    role="user",
                    content="hello",
                ),
            ]
        )
        db.commit()
    dm.dispose()


def test_migrate_database_full_dry_run_only_core_and_non_empty_guard(tmp_path):
    src_url = f"sqlite:///{(tmp_path / 'src.db').as_posix()}"
    dst_full_url = f"sqlite:///{(tmp_path / 'dst_full.db').as_posix()}"
    dst_core_url = f"sqlite:///{(tmp_path / 'dst_core.db').as_posix()}"
    _seed_source_db(src_url)

    # Reject identical source and target
    with pytest.raises(ValueError, match="different"):
        migrate_database(source_url=src_url, target_url=src_url)

    # Dry run does not create or populate target
    dry_reports = migrate_database(source_url=src_url, target_url=dst_full_url, dry_run=True)
    dry_by_table = {r.table: r.source_rows for r in dry_reports}
    assert dry_by_table["workflows"] == 1
    assert dry_by_table["tasks"] == 1
    assert not (tmp_path / "dst_full.db").exists()

    # Full copy transfers parent and child rows and verifies counts
    full_reports = migrate_database(source_url=src_url, target_url=dst_full_url, batch_size=2)
    by_table = {r.table: r for r in full_reports}
    assert by_table["workflows"].target_rows == 1
    assert by_table["workflow_versions"].target_rows == 1
    assert by_table["schedules"].target_rows == 1
    assert by_table["browser_sessions"].target_rows == 1
    assert by_table["tasks"].target_rows == 1
    assert by_table["conversations"].target_rows == 1
    assert by_table["conversation_messages"].target_rows == 1

    # Re-running against non-empty target fails safely
    with pytest.raises(RuntimeError, match="already contains data"):
        migrate_database(source_url=src_url, target_url=dst_full_url)

    # Core-only copy transfers reusable config tables and leaves run history empty
    core_reports = migrate_database(source_url=src_url, target_url=dst_core_url, only_core=True)
    core_names = {r.table for r in core_reports}
    assert core_names == {"workflows", "workflow_versions", "schedules", "website_watchers"}

    core_engine = create_db_engine(dst_core_url)
    try:
        with core_engine.connect() as conn:
            assert conn.execute(select(func.count()).select_from(WorkflowRecord)).scalar_one() == 1
            assert conn.execute(select(func.count()).select_from(ScheduleRecord)).scalar_one() == 1
            assert conn.execute(select(func.count()).select_from(TaskRecord)).scalar_one() == 0
            assert conn.execute(select(func.count()).select_from(ConversationRecord)).scalar_one() == 0
    finally:
        core_engine.dispose()


def test_team_contacts_db_crud_and_telegram_auth(test_settings, db_session, tmp_path, monkeypatch):
    import json
    from app.api import team_contacts as tc
    from app.api.instructions import _load_server_contacts

    # Legacy JSON grants access to chat 999 only while DB table is empty
    legacy_path = tmp_path / "team_contacts.json"
    legacy_path.write_text(
        json.dumps(
            {
                "user-a": [
                    {
                        "id": "founder-1",
                        "name": "Founder",
                        "role": "CEO",
                        "email": "founder@example.com",
                        "whatsapp": "+910000000001",
                        "telegram_chat_id": "999",
                        "telegram_access": True,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(tc, "_STORE_PATH", legacy_path)
    assert tc.is_telegram_chat_authorized(db_session, "999") is True

    # Saving to DB makes DB authoritative (disabling chat 999 blocks it even if legacy JSON had True)
    saved = tc.save_team_contacts(
        db_session,
        "user-a",
        [
            {
                "id": "founder-1",
                "name": "Founder",
                "role": "CEO",
                "email": "founder@example.com",
                "whatsapp": "+910000000001",
                "telegram_chat_id": "999",
                "telegram_access": False,
            },
            {
                "id": "ops-1",
                "name": "Ops",
                "role": "Operations",
                "email": "ops@example.com",
                "whatsapp": "+910000000002",
                "telegram_chat_id": "777",
                "telegram_access": True,
            },
        ],
    )
    assert len(saved) == 2
    assert tc.is_telegram_chat_authorized(db_session, "999") is False
    assert tc.is_telegram_chat_authorized(db_session, "777") is True
    assert tc.is_telegram_chat_authorized(db_session, "123") is False

    # _load_server_contacts reads DB row (including single-tenant fallback)
    summary = _load_server_contacts(db_session, "user-a", [])
    assert [c["name"] for c in summary] == ["Founder", "Ops"]
    fallback_summary = _load_server_contacts(db_session, "other-user", [])
    assert [c["name"] for c in fallback_summary] == ["Founder", "Ops"]


def test_notifications_upsert_compiles_for_postgresql():
    from datetime import datetime, timedelta, timezone
    from sqlalchemy.dialects import postgresql
    from app.db.models import OperationClaimRecord
    from app.productivity.notifications import _upsert_insert

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=300)
    stmt = (
        _upsert_insert("postgresql", OperationClaimRecord)
        .values(key="k1", user_id="u1", operation="notification", entity_id="e1", created_at=now)
        .on_conflict_do_update(
            index_elements=["key"],
            set_={"created_at": now},
            where=OperationClaimRecord.created_at <= cutoff,
        )
        .returning(OperationClaimRecord.key)
    )
    compiled = str(stmt.compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT (key) DO UPDATE SET" in compiled
    assert "operation_claims.created_at <=" in compiled
    assert "RETURNING operation_claims.key" in compiled
