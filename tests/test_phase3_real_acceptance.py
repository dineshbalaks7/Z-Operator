"""Phase 3 browser acceptance: real local CRM, mocked external services and zero Groq calls."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
import socket
import threading
import time
import uvicorn
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from app.main import create_app
from app.db.models import ScheduleRecord
from app.demo_crm.data import demo_store
from tests.conftest import FakeGroqClient
from tests.test_phase3_acceptance_scenarios import _make_customers_xlsx


def test_real_reporting_bulk_and_scheduled_monitoring(test_settings):
    demo_store.reset()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    settings = test_settings.model_copy(update={'app_port': port, 'scheduler_enabled': False})
    llm = FakeGroqClient()
    app = create_app(settings=settings, llm_client=llm)
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, lifespan='off', log_level='warning'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(.05)
        assert server.started
        with TestClient(app, headers={'X-API-Key': 'key-a'}) as client:
            base = f'http://127.0.0.1:{port}/demo-crm'
            # Scenario 1: real paginated extraction -> Excel -> approved mock SMTP delivery.
            result = client.post('/api/v1/tasks', json={'instruction': 'Retrieve all pending enquiries and generate an Excel report.',
                                                       'target_url': base + '/enquiries'}).json()
            assert result['status'] == 'completed', result
            task_id = result['id']
            report = client.post('/api/v1/reports/from-task', json={'task_id': task_id,
                                'name': 'Pending enquiries', 'file_format': 'xlsx'})
            assert report.status_code == 201, report.text
            workbook = load_workbook(BytesIO(client.get(report.json()['download_url']).content))
            assert workbook['Records'].max_row == 8
            delivery = client.post('/api/v1/deliveries/preview', json={'channel': 'email', 'recipients': ['ops@example.com'],
                'message_template': 'Pending enquiries attached.', 'report_id': report.json()['id'], 'task_id': task_id}).json()
            path = '/api/v1/deliveries/' + delivery['id']
            assert client.post(path + '/send').status_code == 403
            assert client.post(path + '/approve').status_code == 200
            sent = client.post(path + '/send').json()
            assert sent['status'] == 'accepted' and sent['transport_mode'] == 'mock'
            assert sent['delivered_at'] is None and sent['accepted_at']
            # Scenario 2: real browser form submission under exact batch approval.
            actions = [dict(step_index=0, action_type='navigate', target=base + '/enquiries/new'),
                dict(step_index=1, action_type='fill_form', value={'#customer': '{{customer}}',
                     '#email': '{{email}}', '#subject': '{{subject}}'}),
                dict(step_index=2, action_type='submit', target='#submit-enquiry', has_side_effect=True),
                dict(step_index=3, action_type='navigate', target=base + '/enquiries?q={{customer}}'),
                dict(step_index=4, action_type='verify_text', value='{{customer}}'),
                dict(step_index=5, action_type='extract_table', target='#enquiries-table')]
            workflow = client.post('/api/v1/workflows', json={'name': 'Create CRM customer', 'allowed_domains': ['127.0.0.1'],
                'parameters_schema': [{'name': p} for p in ['customer', 'email', 'subject']], 'actions': actions,
                'postconditions': {'require_extraction': True}}).json()
            upload = client.post('/api/v1/uploads', files={'file': ('customers.xlsx', _make_customers_xlsx())},
                                 data={'workflow_id': workflow['id']}).json()
            batch = client.post('/api/v1/bulk/batches', json={'upload_id': upload['id'],
                'workflow_id': workflow['id'], 'concurrency': 2, 'batch_size': 2}).json()
            batch_url = '/api/v1/bulk/batches/' + batch['id']
            assert client.post(batch_url + '/execute').status_code == 403
            assert client.post(batch_url + '/approve', json={'expected_scope_hash': batch['scope_hash']}).status_code == 200
            executed = client.post(batch_url + '/execute')
            assert executed.status_code == 200, executed.text
            completed = executed.json()
            assert completed['succeeded_count'] == 2, (completed, client.get(batch_url + '/items').json())
            assert completed['status'] == 'completed' and completed['llm_calls_used'] == 0
            assert len(demo_store.list_enquiries()) == 14
            assert client.get(completed['report_download_url']).status_code == 200
            assert client.post(batch_url + '/execute').json()['succeeded_count'] == 2
            assert len(demo_store.list_enquiries()) == 14
            # Scenario 3: persisted scheduled extraction -> baseline -> CRM change -> notification.
            extraction = client.post('/api/v1/workflows', json={'name': 'Read pending CRM enquiries',
                'allowed_domains': ['127.0.0.1'], 'actions': [
                    dict(step_index=0, action_type='navigate', target=base + '/enquiries?status=Pending'),
                    dict(step_index=1, action_type='paginate_and_extract', target='#enquiries-table',
                         parameters={'expected_count_selector': '#record-count'})],
                'postconditions': {'require_extraction': True}}).json()
            watcher = client.post('/api/v1/watchers', json={'name': 'Pending enquiries monitor',
                'target_url': base + '/enquiries', 'workflow_id': extraction['id'], 'watch_fields': ['Status']}).json()
            schedule = client.post('/api/v1/schedules', json={'name': 'CRM hourly extraction', 'workflow_id': extraction['id'],
                'schedule_type': 'interval', 'interval_minutes': 60, 'timezone': 'Asia/Kolkata'}).json()
            def make_due():
                with app.state.db_manager.SessionLocal() as db:
                    rec = db.get(ScheduleRecord, schedule['id'])
                    rec.next_run_at = datetime.now(timezone.utc) - timedelta(seconds=1)
                    db.commit()
            make_due()
            client.portal.call(app.state.scheduler.tick)
            assert client.get('/api/v1/watchers/' + watcher['id']).json()['last_snapshot_hash']
            assert client.get('/api/v1/notifications?category=website_change').json() == []
            demo_store.add_enquiry('Watcher Test', 'watcher@example.com', 'Changed record', 'Pending', 'Low', '')
            make_due()
            client.portal.call(app.state.scheduler.tick)
            history = client.get('/api/v1/schedules/' + schedule['id'] + '/history').json()
            assert len(history) == 2 and all(r['status'] == 'completed' for r in history), history
            notifications = client.get('/api/v1/notifications?category=website_change').json()
            assert len(notifications) == 1
            assert notifications[0]['metadata_json']['count_delta'] == 1
            assert llm.calls == []
            assert client.get('/api/v1/usage/llm').json()['total_calls'] == 0
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        demo_store.reset()
