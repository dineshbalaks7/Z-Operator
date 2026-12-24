"""Safety regressions for Phase 3. All delivery transports are mocked."""
import asyncio
import io
import smtplib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from zipfile import ZipFile
import httpx
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from app.core.exceptions import PolicyViolationError, ValidationFailedError, AuthorizationError
from app.core.security import canonical_hash
from app.db.models import BulkBatchItemRecord, OperationClaimRecord, ScheduleRecord, ScheduleRunRecord, TaskRecord, NotificationRecord
from app.db.migrations import run_migrations
from app.main import create_app
from app.productivity.bulk import create_bulk_batch_preview, approve_bulk_batch, execute_bulk_batch, recover_bulk_batch
from app.productivity.delivery import create_delivery_preview, approve_delivery, execute_delivery
from app.productivity.excel_input import parse_spreadsheet_bytes, store_upload, validate_and_classify_rows
from app.productivity.notifications import emit_notification
from app.productivity.report_studio import generate_report
from app.productivity.scheduler import create_schedule, claim_schedule_occurrence, finish_schedule_occurrence, compute_next_run_at, SchedulerRuntime, validate_schedule_scope
from app.productivity.watcher import compare_snapshots
from app.schemas.workflow import WorkflowCreateRequest, WorkflowUpdateRequest
from app.workflows.service import create_workflow, update_workflow
from tests.conftest import FakeGroqClient


def workflow(db, **values):
    return create_workflow(db, user_id='user-a', payload=WorkflowCreateRequest(name='Saved workflow', **values))


def upload(db, tmp_path, content=b'name\nAlice\nBob\n'):
    return store_upload(db, user_id='user-a', storage_dir=tmp_path, filename='rows.csv', content=content)


def batch(db, tmp_path, concurrency=1):
    wf = workflow(db)
    up = upload(db, tmp_path)
    rec = create_bulk_batch_preview(db, user_id='user-a', upload_id=up.id, workflow_id=wf.id,
                                    concurrency=concurrency, batch_size=1)
    approve_bulk_batch(db, batch_id=rec.id, user_id='user-a', expected_scope_hash=rec.scope_hash)
    return rec, wf


def delivery(db, report=None, mode='mock', **values):
    defaults = dict(user_id='user-a', channel='email', recipients=['ops@example.com'],
                    message_template='Report ready', report_id=report.id if report else None, transport_mode=mode)
    defaults.update(values)
    rec = create_delivery_preview(db, **defaults)
    approve_delivery(db, delivery_id=rec.id, user_id='user-a')
    return rec


@pytest.mark.parametrize('filename,content', [('bad.xlsx', b'PKbroken'), ('bad.csv', b'Name,Name\nA,B'),
    ('bad.csv', b'Name\nA,B'), ('bad.csv', b'Name\nA\x00B'), ('bad.csv', b'__row_number\n2'), ('bad.xlsx', b'not a zip')])
def test_malformed_uploads_are_validation_errors(db_session, tmp_path, filename, content):
    with pytest.raises((PolicyViolationError, ValidationFailedError)):
        store_upload(db_session, user_id='user-a', storage_dir=tmp_path, filename=filename, content=content)


def test_macro_embedded_archive_and_zip_bomb_rejected():
    for member, payload in [('xl/vbaProject.bin', b'bad'), ('xl/embeddings/file.bin', b'bad'),
                            ('xl/worksheets/sheet1.xml', b'x' * (21 * 1024 * 1024))]:
        buffer = io.BytesIO()
        with ZipFile(buffer, 'w', compression=8) as archive:
            archive.writestr('[Content_Types].xml', '<Types/>')
            archive.writestr(member, payload)
        with pytest.raises(PolicyViolationError):
            parse_spreadsheet_bytes(content=buffer.getvalue(), filename='evil.xlsx', max_size_mb=1)


def test_sheet_selection_unique_paths_and_typed_negative_numbers(db_session, tmp_path):
    wb = Workbook()
    wb.active.title = 'Empty'
    ws = wb.create_sheet('Data')
    ws.append(['Value', 'Date'])
    ws.append([-3.5, datetime(2026, 12, 23)])
    stream = io.BytesIO()
    wb.save(stream)
    up = store_upload(db_session, user_id='user-a', storage_dir=tmp_path, filename='safe.xlsx',
                      content=stream.getvalue(), sheet_name='Data', field_types={'Value': 'number'})
    assert up.valid_rows_json[0]['data'] == {'Value': -3.5, 'Date': '2026-12-23T00:00:00'}
    first = upload(db_session, tmp_path, b'name\nAlice\n')
    second = upload(db_session, tmp_path, b'name\nCarol\n')
    assert first.file_path != second.file_path and Path(first.file_path).read_bytes() != Path(second.file_path).read_bytes()
    typed = store_upload(db_session, user_id='user-a', storage_dir=tmp_path, filename='numeric.csv',
                          content=b'Value\n-3.5\nNaN\n', field_types={'Value': 'number'})
    assert typed.valid_rows_json[0]['data']['Value'] == -3.5 and len(typed.invalid_rows_json) == 1
    with pytest.raises(ValidationFailedError):
        validate_and_classify_rows([{'A': 1, 'B': 2}], column_mapping={'A': 'B'})
    with pytest.raises(ValidationFailedError):
        parse_spreadsheet_bytes(content=b'name\nA', filename='rows.csv', max_rows=0)
    with pytest.raises(ValidationFailedError):
        parse_spreadsheet_bytes(content=b'x' * (1024 * 1024 + 1), filename='rows.csv', max_size_mb=1)


@pytest.mark.asyncio
async def test_changed_batch_scope_and_workflow_block_execution(db_session, tmp_path):
    rec, wf = batch(db_session, tmp_path)
    item = db_session.query(BulkBatchItemRecord).filter_by(batch_id=rec.id).first()
    item.params_json = {'name': 'Modified'}
    db_session.commit()
    async def forbidden(*args):
        pytest.fail('A changed batch scope executed')
    with pytest.raises(PolicyViolationError):
        await execute_bulk_batch(db_session, batch_id=rec.id, user_id='user-a', storage_dir=tmp_path, item_runner=forbidden)
    assert rec.approval_status == 'invalidated'
    rec2, wf2 = batch(db_session, tmp_path)
    update_workflow(db_session, workflow_id=wf2.id, user_id='user-a', payload=WorkflowUpdateRequest(description='New version'))
    with pytest.raises(PolicyViolationError):
        await execute_bulk_batch(db_session, batch_id=rec2.id, user_id='user-a', storage_dir=tmp_path, item_runner=forbidden)


@pytest.mark.asyncio
async def test_bulk_pause_resume_timeout_and_cross_batch_dedup(db_session, db_manager, tmp_path):
    rec, wf = batch(db_session, tmp_path)
    calls = []
    async def runner(_wf, params):
        calls.append(params['name'])
        if len(calls) == 1:
            with db_manager.SessionLocal() as other:
                active = other.get(type(rec), rec.id)
                active.status = 'paused'
                other.commit()
        return dict(status='succeeded')
    first = await execute_bulk_batch(db_session, batch_id=rec.id, user_id='user-a', storage_dir=tmp_path, item_runner=runner)
    assert first.status == 'paused' and calls == ['Alice']
    second = await execute_bulk_batch(db_session, batch_id=rec.id, user_id='user-a', storage_dir=tmp_path, item_runner=runner)
    assert second.status == 'completed' and calls == ['Alice', 'Bob']
    another = create_bulk_batch_preview(db_session, user_id='user-a', upload_id=rec.upload_id, workflow_id=wf.id)
    approve_bulk_batch(db_session, batch_id=another.id, user_id='user-a')
    duplicated = await execute_bulk_batch(db_session, batch_id=another.id, user_id='user-a', storage_dir=tmp_path, item_runner=runner)
    assert duplicated.skipped_count == 2 and calls == ['Alice', 'Bob']
    timeout_batch, _ = batch(db_session, tmp_path)
    async def uncertain(*args):
        await asyncio.sleep(1)
    interrupted = await execute_bulk_batch(db_session, batch_id=timeout_batch.id, user_id='user-a', storage_dir=tmp_path,
                                           item_runner=uncertain, item_timeout=.01)
    assert interrupted.unconfirmed_count == 2
    await execute_bulk_batch(db_session, batch_id=timeout_batch.id, user_id='user-a', storage_dir=tmp_path, item_runner=runner)
    assert calls == ['Alice', 'Bob']


def test_bulk_stale_checkpoint_recovery(db_session, tmp_path):
    rec, _ = batch(db_session, tmp_path)
    item = db_session.query(BulkBatchItemRecord).filter_by(batch_id=rec.id).first()
    item.status, rec.status = 'running', 'running'
    lock = OperationClaimRecord(key=canonical_hash({'batch_execution': rec.id}), user_id='user-a', operation='bulk', entity_id=rec.id)
    db_session.add(lock)
    db_session.commit()
    with pytest.raises(PolicyViolationError):
        recover_bulk_batch(db_session, batch_id=rec.id, user_id='user-a', stale_seconds=360)
    lock.created_at = datetime.now(timezone.utc) - timedelta(hours=1)
    db_session.commit()
    recovered = recover_bulk_batch(db_session, batch_id=rec.id, user_id='user-a', stale_seconds=360)
    assert recovered.status == 'paused' and item.status == 'unconfirmed' and recovered.unconfirmed_count == 1


@pytest.mark.parametrize('mutation', ['recipients', 'cc', 'bcc', 'body', 'attachment', 'transport'])
def test_delivery_approval_is_bound_to_exact_content(db_session, tmp_path, test_settings, mutation):
    report = generate_report(db_session, user_id='user-a', storage_dir=tmp_path, name='Attached', rows=[{'ID': 1}])
    rec = delivery(db_session, report)
    if mutation in {'recipients', 'cc', 'bcc'}:
        setattr(rec, mutation + '_json', ['changed@example.com'])
    elif mutation == 'body':
        rec.body_preview = 'Changed body'
    elif mutation == 'attachment':
        Path(report.file_path).write_bytes(b'changed')
    elif mutation == 'transport':
        test_settings.email_transport = 'smtp'
    db_session.commit()
    with pytest.raises(PolicyViolationError):
        execute_delivery(db_session, delivery_id=rec.id, user_id='user-a', settings=test_settings)
    assert rec.approval_status == 'invalidated'


def test_missing_attachment_and_header_injection_rejected(db_session, tmp_path):
    report = generate_report(db_session, user_id='user-a', storage_dir=tmp_path, name='Attachment', rows=[])
    Path(report.file_path).unlink()
    with pytest.raises(ValidationFailedError):
        delivery(db_session, report)
    for fields in [dict(recipients=['ops@example.com\r\nBcc:evil@example.com']), dict(subject='Hi\r\nBcc: evil@example.com')]:
        with pytest.raises(ValidationFailedError):
            delivery(db_session, **fields)


def test_smtp_partial_acceptance_bcc_and_bounded_retries(db_session, test_settings, monkeypatch):
    settings = test_settings.model_copy(update={'email_transport': 'smtp', 'smtp_host': 'smtp.example.com'})
    messages = []
    class SMTP:
        def __init__(self, *args, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def starttls(self, **kwargs):
            pass
        def send_message(self, message, to_addrs):
            messages.append((message, to_addrs))
            return {'hidden@example.com': (550, b'Refused')}
    monkeypatch.setattr(smtplib, 'SMTP', SMTP)
    rec = delivery(db_session, mode='smtp', bcc=['hidden@example.com'])
    result = execute_delivery(db_session, delivery_id=rec.id, user_id='user-a', settings=settings)
    assert result.status == 'unconfirmed' and result.delivered_at is None
    assert 'Bcc' not in messages[0][0] and 'hidden@example.com' in messages[0][1]
    assert len(messages) == 1 and result.retry_attempts == 1
    with pytest.raises(PolicyViolationError):
        execute_delivery(db_session, delivery_id=rec.id, user_id='user-a', settings=settings)
    attempts = []
    class Rejecting(SMTP):
        def send_message(self, *args, **kwargs):
            attempts.append(1)
            raise smtplib.SMTPDataError(451, b'transient')
    monkeypatch.setattr(smtplib, 'SMTP', Rejecting)
    another = delivery(db_session, mode='smtp', message_template='Different report')
    rejected = execute_delivery(db_session, delivery_id=another.id, user_id='user-a', settings=settings)
    assert rejected.status == 'failed' and len(attempts) == settings.email_max_retries + 1


def test_uncertain_email_is_never_automatically_retried(db_session, test_settings):
    rec = delivery(db_session)
    calls = []
    def sender(*args):
        calls.append(1)
        raise TimeoutError('Sensitive transport details must not leak')
    result = execute_delivery(db_session, delivery_id=rec.id, user_id='user-a', settings=test_settings, mock_email_sender=sender)
    assert result.status == 'unconfirmed' and result.retry_attempts == 1
    assert 'Sensitive' not in result.failure_reason
    duplicate = delivery(db_session)
    with pytest.raises(PolicyViolationError):
        execute_delivery(db_session, delivery_id=duplicate.id, user_id='user-a', settings=test_settings, mock_email_sender=sender)
    assert calls == [1]


def test_official_whatsapp_media_adapter_is_mocked(db_session, test_settings, tmp_path):
    settings = test_settings.model_copy(update={'whatsapp_transport': 'official_api', 'whatsapp_phone_number_id': '12345',
        'whatsapp_access_token': 'secret-token', 'whatsapp_api_url': 'https://graph.facebook.com/v27.0'})
    report = generate_report(db_session, user_id='user-a', storage_dir=tmp_path, name='WhatsApp report', rows=[{'ID': 1}])
    rec = delivery(db_session, report, mode='official_api', channel='whatsapp', recipients=['+919876543210'],
        whatsapp_template={'name': 'report_ready', 'language': 'en_US', 'body_parameters': ['Daily']})
    requests = []
    def handler(request):
        requests.append(request)
        assert request.headers['authorization'] == 'Bearer secret-token'
        return httpx.Response(200, json={'id': 'media-1'} if request.url.path.endswith('/media') else {'messages': [{'id': 'wamid.1'}]})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        sent = execute_delivery(db_session, delivery_id=rec.id, user_id='user-a', settings=settings, http_client=client)
    assert sent.status == 'accepted' and sent.provider_response_id == 'wamid.1' and sent.delivered_at is None
    assert len(requests) == 2 and b'media-1' in requests[1].content
    settings.whatsapp_access_token = ''
    other = delivery(db_session, mode='official_api', channel='whatsapp', recipients=['+919876543211'])
    with pytest.raises(PolicyViolationError, match='credentials'):
        execute_delivery(db_session, delivery_id=other.id, user_id='user-a', settings=settings)


def test_delivery_race_claim_is_atomic(db_manager, db_session, test_settings):
    left = delivery(db_session)
    right = delivery(db_session)
    barrier = Barrier(2)
    calls = []
    def send(delivery_id):
        with db_manager.SessionLocal() as db:
            barrier.wait()
            try:
                execute_delivery(db, delivery_id=delivery_id, user_id='user-a', settings=test_settings,
                                 mock_email_sender=lambda *args: calls.append(1) or 'mock-id')
                return 'sent'
            except PolicyViolationError:
                return 'blocked'
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, [left.id, right.id]))
    assert sorted(results) == ['blocked', 'sent'] and len(calls) == 1


def test_schedule_stale_workers_and_occurrences_are_atomic(db_session, db_manager):
    wf = workflow(db_session)
    sched = create_schedule(db_session, user_id='user-a', workflow_id=wf.id, name='Daily', schedule_type='daily')
    with db_manager.SessionLocal() as other:
        stale = other.get(ScheduleRecord, sched.id)
        run = claim_schedule_occurrence(db_session, schedule=sched, occurrence_key='first')
        with pytest.raises(PolicyViolationError):
            claim_schedule_occurrence(other, schedule=stale, occurrence_key='second')
        finish_schedule_occurrence(db_session, schedule=sched, run=run, status='completed')
        with pytest.raises(PolicyViolationError):
            claim_schedule_occurrence(other, schedule=stale, occurrence_key='first')


def test_scheduler_calendar_timezones_and_scope_expiry(db_session):
    january = datetime(2026, 1, 31, 12, tzinfo=timezone.utc)
    assert compute_next_run_at(schedule_type='monthly', day_of_month=31, now_utc=january).month == 3
    assert compute_next_run_at(schedule_type='daily', tz_name='Asia/Kolkata', hour=9, minute=30,
                               now_utc=january).hour == 4
    gap = compute_next_run_at(schedule_type='daily', tz_name='America/New_York', hour=2, minute=30,
                              now_utc=datetime(2026, 3, 8, 0, tzinfo=timezone.utc))
    assert gap.day == 9
    with pytest.raises(ValidationFailedError):
        compute_next_run_at(schedule_type='weekly', day_of_week='bad')
    wf = workflow(db_session, actions=[dict(step_index=0, action_type='submit', target='#create')])
    with pytest.raises(PolicyViolationError):
        create_schedule(db_session, user_id='user-a', workflow_id=wf.id, name='Unsafe', schedule_type='daily')
    sched = create_schedule(db_session, user_id='user-a', workflow_id=wf.id, name='Approved', schedule_type='daily', authorize_recurring=True)
    validate_schedule_scope(db_session, sched)
    sched.hour += 1
    db_session.commit()
    with pytest.raises(PolicyViolationError):
        validate_schedule_scope(db_session, sched)


@pytest.mark.asyncio
async def test_schedule_persistence_misfires_and_no_overlap(db_session, db_manager, test_settings):
    wf = workflow(db_session)
    sched = create_schedule(db_session, user_id='user-a', workflow_id=wf.id, name='Missed', schedule_type='interval', interval_minutes=60)
    sched.next_run_at = datetime.now(timezone.utc) - timedelta(hours=4)
    db_session.commit()
    calls = []
    async def runner(db, schedule, run):
        calls.append(run.occurrence_key)
        task = TaskRecord(user_id='user-a', instruction='Scheduled test', status='completed')
        db.add(task)
        db.commit()
        return task
    runtime = SchedulerRuntime(session_factory=db_manager.SessionLocal, runner=runner, settings=test_settings)
    restarted = SchedulerRuntime(session_factory=db_manager.SessionLocal, runner=runner, settings=test_settings)
    await asyncio.gather(runtime.tick(), restarted.tick())
    assert len(calls) == 1
    with db_manager.SessionLocal() as db:
        current = db.get(ScheduleRecord, sched.id)
        assert not current.is_running and current.next_run_at > datetime.now(timezone.utc).replace(tzinfo=None)
        current.misfire_policy, current.misfire_grace_seconds = 'skip', 0
        current.next_run_at = datetime.now(timezone.utc) - timedelta(hours=2)
        db.commit()
    await restarted.tick()
    assert len(calls) == 1
    assert db_session.query(ScheduleRunRecord).filter_by(status='skipped').count() == 1


def test_watcher_threshold_edges_and_normalized_order():
    old = [{'ID': '1', 'Value': 8, 'Timestamp': 'a'}, {'ID': '2', 'Value': 2, 'Timestamp': 'a'}]
    reordered = list(reversed(old))
    assert not compare_snapshots(previous_rows=old, current_rows=reordered)['changed']
    rules = [dict(field='Value', operator='gt', value=10)]
    current = [{'ID': '1', 'Value': 11}, {'ID': '2', 'Value': 2}]
    diff = compare_snapshots(previous_rows=old, current_rows=current, thresholds=rules, ignore_fields=['Timestamp'])
    assert diff['changed'] and diff['threshold_hits'] == rules
    assert not compare_snapshots(previous_rows=current, current_rows=current, thresholds=rules)['changed']


def test_notifications_dedup_lifecycle_and_report_formula_headers(db_session, db_manager, tmp_path):
    task = TaskRecord(user_id='user-a', instruction='Test', status='completed')
    db_session.add(task)
    db_session.commit()
    assert db_session.query(NotificationRecord).filter_by(category='task_completion').count() == 1
    barrier = Barrier(2)
    def notify(_):
        with db_manager.SessionLocal() as db:
            barrier.wait()
            return emit_notification(db, user_id='user-a', category='task_failure', title='Failure', message='Same') is not None
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(notify, range(2))) == 1
    one = generate_report(db_session, user_id='user-a', storage_dir=tmp_path, name='Same name',
        rows=[{'=HYPERLINK("evil")': '=1+1', 'Amount': 2.5}], column_formats={'Amount': '0.00'},
        sheets={'Details': [{'@header': '+formula'}]})
    two = generate_report(db_session, user_id='user-a', storage_dir=tmp_path, name='Same name', rows=[])
    assert one.file_path != two.file_path
    wb = load_workbook(one.file_path)
    assert wb['Records']['A1'].data_type == 's' and wb['Records']['A2'].data_type == 's'
    assert wb['Records']['B2'].number_format == '0.00'
    assert wb['Details']['A1'].data_type == 's' and one.summary_json['Amount_statistics']['sum'] == 2.5


def test_upload_api_json_errors_and_user_isolation(test_settings):
    app = create_app(settings=test_settings.model_copy(update={'scheduler_enabled': False}), llm_client=FakeGroqClient())
    with TestClient(app, headers={'X-API-Key': 'key-a'}) as client:
        bad = client.post('/api/v1/uploads', files={'file': ('records.csv', b'name\nA')}, data={'column_mapping_json': '{bad'})
        assert bad.status_code == 422
        up = client.post('/api/v1/uploads', files={'file': ('records.csv', b'name\nA')}).json()
        assert client.get('/api/v1/uploads/' + up['id'], headers={'X-API-Key': 'key-b'}).status_code == 403
        wf = client.post('/api/v1/workflows', json={'name': 'Owner workflow'}).json()
        assert client.post('/api/v1/watchers', headers={'X-API-Key': 'key-b'}, json={'name': 'Other watcher',
            'target_url': 'http://127.0.0.1/demo-crm', 'workflow_id': wf['id']}).status_code == 403
        assert client.post('/api/v1/watchers', json={'name': 'External watcher', 'target_url': 'http://evil.example.com'}).status_code == 403
        assert client.get('/api/v1/deliveries', headers={'X-API-Key': 'key-b'}).json() == []
        assert client.get('/api/v1/notifications', headers={'X-API-Key': 'key-b'}).json() == []
        assert client.get('/api/v1/schedules', headers={'X-API-Key': 'key-b'}).json() == []
        assert client.get('/openapi.json').status_code == 200


def test_migration_upgrade_from_legacy_v4_and_concurrent_startup(db_manager):
    from sqlalchemy import text, inspect
    additions = {'delivery_logs': ['accepted_at', 'approved_scope_hash', 'attachment_hash', 'provider_responses_json', 'template_json'],
                 'schedules': ['misfire_policy', 'misfire_grace_seconds'], 'website_watchers': ['thresholds_json']}
    with db_manager.engine.begin() as conn:
        conn.execute(text("DELETE FROM schema_migrations WHERE version = 5"))
        conn.execute(text("DROP TABLE operation_claims"))
        for table, columns in additions.items():
            for column in columns:
                conn.execute(text(f'ALTER TABLE {table} DROP COLUMN {column}'))
    barrier = Barrier(2)
    def upgrade(_):
        barrier.wait()
        return run_migrations(db_manager.engine)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(upgrade, range(2)))
    assert sorted(results, key=len) == [[], [5]]
    for table, columns in additions.items():
        assert set(columns) <= {c['name'] for c in inspect(db_manager.engine).get_columns(table)}
    assert run_migrations(db_manager.engine) == []


@pytest.mark.asyncio
async def test_cancel_during_batch_marks_unstarted_records_skipped(db_session, db_manager, tmp_path):
    rec, _ = batch(db_session, tmp_path)
    calls = []
    async def runner(*args):
        calls.append(1)
        with db_manager.SessionLocal() as db:
            current = db.get(type(rec), rec.id)
            current.cancel_requested = True
            current.status = 'cancelled'
            db.commit()
        return dict(status='succeeded')
    result = await execute_bulk_batch(db_session, batch_id=rec.id, user_id='user-a', storage_dir=tmp_path, item_runner=runner)
    assert result.status == 'cancelled' and result.succeeded_count == 1 and result.skipped_count == 1
    assert len(calls) == 1


def test_schedule_updates_require_new_scope_authorisation(test_settings):
    app = create_app(settings=test_settings.model_copy(update={'scheduler_enabled': False}), llm_client=FakeGroqClient())
    with TestClient(app, headers={'X-API-Key': 'key-a'}) as client:
        wf = client.post('/api/v1/workflows', json={'name': 'Update workflow',
            'actions': [{'step_index': 0, 'action_type': 'submit', 'target': '#save'}]}).json()
        payload = dict(name='Update schedule', workflow_id=wf['id'], schedule_type='daily', authorize_recurring=True)
        initial = client.post('/api/v1/schedules', json=payload)
        assert initial.status_code == 201, initial.text
        url = '/api/v1/schedules/' + initial.json()['id']
        payload.update(hour=11, authorize_recurring=False)
        assert client.put(url, json=payload).status_code == 403
        payload['authorize_recurring'] = True
        revised = client.put(url, json=payload)
        assert revised.status_code == 200, revised.text
        assert revised.json()['recurring_auth_scope_hash'] != initial.json()['recurring_auth_scope_hash']
        assert client.post(url + '/pause').status_code == 200
        assert client.post(url + '/resume').status_code == 200
        assert client.delete(url).status_code == 204
        assert client.post(url + '/resume').status_code == 403


def test_expired_schedule_and_budget_notifications(db_session):
    from app.productivity.scheduler import schedule_scope
    wf = workflow(db_session, actions=[dict(step_index=0, action_type='submit', target='#save')])
    sched = create_schedule(db_session, user_id='user-a', workflow_id=wf.id, name='Expiring',
                             schedule_type='daily', authorize_recurring=True)
    sched.recurring_auth_valid_until = datetime.now(timezone.utc) - timedelta(seconds=1)
    sched.recurring_auth_scope_hash = schedule_scope(sched, wf)
    db_session.commit()
    with pytest.raises(PolicyViolationError):
        validate_schedule_scope(db_session, sched)
    task = TaskRecord(user_id='user-a', instruction='Budget task', status='suspended_budget', error_message='LLM call budget exhausted')
    db_session.add(task)
    db_session.commit()
    assert db_session.query(NotificationRecord).filter_by(category='llm_budget_exhaustion', related_task_id=task.id).count() == 1


def test_stale_delivery_recovery_and_optional_notification_email(db_session, test_settings):
    from app.productivity.delivery import recover_delivery
    rec = delivery(db_session)
    rec.status = 'sending'
    key = canonical_hash({'delivery': rec.dedup_key})
    db_session.add(OperationClaimRecord(key=key, user_id='user-a', operation='delivery', entity_id=rec.id,
                                       created_at=datetime.now(timezone.utc) - timedelta(hours=1)))
    db_session.commit()
    recovered = recover_delivery(db_session, delivery_id=rec.id, user_id='user-a')
    assert recovered.status == 'unconfirmed' and db_session.get(OperationClaimRecord, key)
    app = create_app(settings=test_settings.model_copy(update={'scheduler_enabled': False}), llm_client=FakeGroqClient())
    with TestClient(app, headers={'X-API-Key': 'key-a'}) as client:
        notifications = client.get('/api/v1/notifications?category=delivery_failure').json()
        assert notifications
        preview = client.post('/api/v1/notifications/' + notifications[0]['id'] + '/email-preview',
                               json={'recipients': ['admin@example.com']})
        assert preview.status_code == 201 and preview.json()['approval_status'] == 'pending'
        assert client.post('/api/v1/deliveries/' + preview.json()['id'] + '/send').status_code == 403


def test_demo_crm_updates_and_removals_are_deterministic():
    from app.demo_crm.data import DemoCRMStore
    store = DemoCRMStore()
    record = store.add_enquiry('New', 'new@example.com', 'Demo', 'Pending', 'Low', '')
    store.update_enquiry(record['id'], status='Resolved')
    assert store.list_enquiries(query=record['id'])[0]['status'] == 'Resolved'
    assert store.remove_enquiry(record['id'])
    another = store.add_enquiry('Next', 'next@example.com', 'Demo', 'Pending', 'Low', '')
    assert record['id'] != another['id']


def test_uncertain_tasks_cannot_bypass_productivity_recovery(test_settings):
    fake = FakeGroqClient()
    app = create_app(settings=test_settings.model_copy(update={'scheduler_enabled': False}), llm_client=fake)
    with TestClient(app, headers={'X-API-Key': 'key-a'}) as client:
        with app.state.db_manager.SessionLocal() as db:
            task = TaskRecord(user_id='user-a', instruction='Interrupted submit', status='unconfirmed',
                plan_json={'deterministic_only': True})
            db.add(task)
            db.commit()
            task_id = task.id
        assert client.post('/api/v1/tasks/' + task_id + '/execute').status_code == 403
        assert client.post('/api/v1/tasks/' + task_id + '/checkpoint/resume').status_code == 403
        assert fake.calls == []


@pytest.mark.asyncio
async def test_scoped_modification_without_confirmation_is_unconfirmed(db_session, test_settings, tmp_path, monkeypatch):
    from app.workflows.replay import WorkflowReplayService
    import app.workflows.replay as replay
    wf = workflow(db_session, actions=[dict(step_index=0, action_type='submit')])
    up = upload(db_session, tmp_path)
    rec = create_bulk_batch_preview(db_session, user_id='user-a', upload_id=up.id, workflow_id=wf.id)
    approve_bulk_batch(db_session, batch_id=rec.id, user_id='user-a')
    item = db_session.query(BulkBatchItemRecord).filter_by(batch_id=rec.id).first()
    item.status, rec.status = 'running', 'running'
    db_session.commit()
    browser = SimpleNamespace(page=SimpleNamespace(url='http://127.0.0.1/demo-crm'), last_snapshot=None)
    async def create_session(**kwargs):
        return browser
    async def pretend_submit(*args, **kwargs):
        return {'executed': 'submit'}
    monkeypatch.setattr(replay, 'execute_browser_action', pretend_submit)
    service = WorkflowReplayService(settings=test_settings, browser_manager=SimpleNamespace(create_or_get_session=create_session),
                                     gateway=object())
    task = await service.execute_workflow(db_session, workflow_id=wf.id, user_id='user-a', params=item.params_json,
        allow_self_healing=False, deterministic_only=True, batch_item_id=item.id)
    assert task.status == 'unconfirmed' and not task.verification_json['verified']
    assert db_session.query(NotificationRecord).filter_by(category='approval_required', related_task_id=task.id).count() == 0


@pytest.mark.asyncio
@pytest.mark.parametrize('stalled', [False, True])
async def test_uncertain_scheduled_operations_pause_until_review(db_session, db_manager, test_settings, stalled):
    wf = workflow(db_session)
    sched = create_schedule(db_session, user_id='user-a', workflow_id=wf.id, name='Uncertain job',
                             schedule_type='interval', interval_minutes=1)
    sched.next_run_at = datetime.now(timezone.utc) - timedelta(hours=1)
    if stalled:
        sched.is_running = True
        sched.last_run_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db_session.add(ScheduleRunRecord(schedule_id=sched.id, user_id='user-a', occurrence_key='stalled', status='running'))
    db_session.commit()
    async def runner(db, schedule, run):
        assert not stalled
        task = TaskRecord(user_id='user-a', instruction='Uncertain scheduled action', status='unconfirmed')
        db.add(task)
        db.commit()
        return task
    runtime = SchedulerRuntime(session_factory=db_manager.SessionLocal, runner=runner, settings=test_settings)
    await runtime.tick()
    db_session.refresh(sched)
    assert sched.status == 'paused' and not sched.is_running
    assert db_session.query(ScheduleRunRecord).filter_by(schedule_id=sched.id, status='unconfirmed').count() == 1
    assert db_session.query(NotificationRecord).filter_by(category='scheduled_execution_failure', related_entity_id=sched.id).count() == 1
