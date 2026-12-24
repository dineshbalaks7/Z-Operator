"""Regression for a top-five request falsely verified after navigation only."""

import socket
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient

from app.core.exceptions import ValidationFailedError
from app.db.models import ActionLogRecord, TaskRecord
from app.extraction.ranking import amount_value, rank_amount_rows
from app.executor.graph import TaskExecutorService
from app.llm.gateway import LLMGateway
from app.main import create_app
from tests.conftest import FakeGroqClient


def test_amounts_sort_numerically_and_limit_after_sorting():
    rows = [{'Name': 'A', 'Amount': '₹900'}, {'Name': 'B', 'Amount': '₹1,100'},
            {'Name': 'C', 'Amount': '₹1.25 lakh'}, {'Name': 'D', 'Amount': '₹10,000'}]
    ranked, metadata = rank_amount_rows(['Name', 'Amount'], rows, 3)
    assert [row['Name'] for row in ranked] == ['C', 'D', 'B']
    assert metadata['source_record_count'] == 4 and metadata['ranking_verified']
    assert amount_value('₹1.5Cr') == 15000000


def test_zcrm_value_header_with_checkbox_and_actions_columns():
    columns = ['', 'CUSTOMER', 'COMPANY', 'STATUS', 'PRIORITY', 'VALUE', 'ASSIGNED', 'CREATED', 'ACTIONS']
    rows = [{'CUSTOMER': name, 'VALUE': value} for name, value in [
        ('A', '₹900'), ('B', '₹1,100'), ('C', '₹2.5L'), ('D', '₹10,000'), ('E', '₹1Cr'), ('F', '₹50,000')]]
    ranked, metadata = rank_amount_rows(columns, rows, 5)
    assert [row['CUSTOMER'] for row in ranked] == ['E', 'C', 'F', 'D', 'B']
    assert metadata['sort_column'] == 'VALUE'
    assert metadata['source_record_count'] == 6


@pytest.mark.parametrize('columns,rows', [
    (['Name', 'Status'], [{'Name': 'A', 'Status': 'Open'}]),
    (['Amount'], [{'Amount': 'Not available'}]),
    (['Amount', 'Estimated Value'], []),
    (['Amount', 'VALUE'], []),
    (['VALUE', 'VALUE_2'], [{'VALUE': '10', 'VALUE_2': '20'}]),
])
def test_missing_or_ambiguous_amount_does_not_invent_ranking(columns, rows):
    with pytest.raises(ValidationFailedError):
        rank_amount_rows(columns, rows, 5)


@pytest.mark.asyncio
@pytest.mark.parametrize('intent', ['extract_data', 'navigate'])
async def test_navigation_only_cannot_verify_record_request(test_settings, db_manager, intent):
    executor = TaskExecutorService(settings=test_settings, session_factory=db_manager.SessionLocal,
        gateway=LLMGateway(test_settings, client=FakeGroqClient()), browser_manager=None)
    with db_manager.SessionLocal() as db:
        task = TaskRecord(user_id='user-a', instruction='Get the top 5 enquiries by amount')
        db.add(task)
        db.commit()
        db.add(ActionLogRecord(task_id=task.id, step_index=0, action_type='navigate', status='success'))
        db.commit()
        state = {'task_id': task.id, 'user_id': 'user-a', 'instruction': task.instruction,
                 'plan_dict': {'intent': {'intent': intent}, 'verification_rules': {}}}
    result = await executor._node_verify(state)
    assert result['status'] == 'failed'
    assert result['verification_dict']['verified'] is False
    assert result['verification_dict']['checks']['extraction_present'] is False
    assert 'no records were extracted' in result['last_error']


@pytest.mark.parametrize('amount_header', ['Estimated Value (INR)', 'VALUE'])
def test_top_five_returns_ranked_records_from_all_pages(test_settings, monkeypatch, amount_header):
    import app.demo_crm.router as crm_router
    monkeypatch.setattr(crm_router, 'COLUMNS', [
        (key, amount_header if key == 'estimated_value' else label) for key, label in crm_router.COLUMNS])
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    settings = test_settings.model_copy(update={'app_port': port, 'scheduler_enabled': False})
    fake = FakeGroqClient()
    app = create_app(settings=settings, llm_client=fake)
    from fastapi.responses import HTMLResponse
    @app.get('/missing-amount', response_class=HTMLResponse)
    def missing_amount():
        return '<table><thead><tr><th>Name</th><th>Status</th></tr></thead><tbody><tr><td>Example</td><td>Open</td></tr></tbody></table>'
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, lifespan='off', log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(.05)
        assert server.started
        with TestClient(app, headers={'X-API-Key': 'key-a'}) as client:
            conversation = client.post('/api/v1/conversations', json={}).json()
            response = client.post('/api/v1/conversations/' + conversation['id'] + '/messages', json={
                'content': 'Get the top 5 enquiries by amount',
                'target_url': f'http://127.0.0.1:{port}/demo-crm/enquiries'})
            assert response.status_code == 200, response.text
            turn = response.json()
            task = turn['task']
            assert task['status'] == 'completed', task
            assert task['plan_json']['planner_source'] == 'deterministic'
            assert task['llm_usage']['calls_used'] == 0
            result = client.get('/api/v1/results/' + task['id']).json()[0]
            values = [amount_value(row[amount_header]) for row in result['rows_json']]
            assert values == [144500, 144000, 143500, 143000, 142500]
            assert result['metadata_json']['pages_visited'] == 4
            assert result['metadata_json']['source_record_count'] == 40
            assert result['metadata_json']['sort_column'] == amount_header
            assert result['deduped_row_count'] == 5
            assert fake.calls == []
            assert 'Found 5 enquiries' in str(turn)
            # A real extraction with no amount column must explain the problem,
            # without retrying an LLM or returning a falsely ranked result.
            missing_url = f'http://127.0.0.1:{port}/missing-amount'
            fake.responses.append({'content': {'intent': {'intent': 'extract_data'}, 'steps': [
                {'step_index': 0, 'action_type': 'navigate', 'target': missing_url},
                {'step_index': 1, 'action_type': 'extract_table', 'target': 'table'}]}})
            failed = client.post('/api/v1/tasks', json={'instruction': 'Get the top 5 enquiries by amount',
                'target_url': missing_url}).json()
            assert failed['status'] == 'failed', failed
            assert 'Amount or Estimated Value column' in failed['error_message']
            assert len(fake.calls) == 1
            assert client.get('/api/v1/results/' + failed['id']).json() == []
    finally:
        server.should_exit = True
        thread.join(5)
