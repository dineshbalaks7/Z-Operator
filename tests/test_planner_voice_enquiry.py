"""Regression for spoken CRM corrections and malformed Groq planner responses."""
import json
import socket
import threading
import time
import pytest
import uvicorn
from fastapi.testclient import TestClient
from pydantic import ValidationError
from app.main import create_app
from app.planner.router import route_deterministically
from app.planner.engine import IntentPlannerEngine
from app.llm.gateway import LLMGateway
from app.llm.budget import TaskBudget
from app.schemas.plan import ActionStep, TaskPlan
from app.schemas.llm import LLMTaskRequest
from app.db.models import LLMUsageLogRecord
from app.demo_crm.data import demo_store
from tests.conftest import FakeGroqClient

VOICE_REQUEST = ('Open CRM And Add the name arun Kumar with the email ID Arun Kumar gmail.com '
    'And add a subject like Enterprise is not working And make the status is Oh no no '
    'make the statuses Um Pending Follow-up detail: Add the CRM add the details In the inquiry '
    'Follow-up detail: Add it into New and goody Add it into the new inquiry Follow-up detail: arun@gmail.com')

SCREENSHOT_REQUEST = ('Open the CRM And create a customer inquiry for Dinesh. Note that the query is about '
                      'extraction not working. dinesh @gmail.com')


def test_voice_enquiry_preserves_explicit_values_and_requires_approval(test_settings):
    plan = route_deterministically(VOICE_REQUEST, target_url=None, settings=test_settings)
    assert plan.intent.intent == 'submit_action'
    assert plan.intent.parameters == dict(customer='arun Kumar', email='arun@gmail.com',
                                         subject='Enterprise is not working', status='Pending')
    assert [step.step_index for step in plan.steps] == list(range(len(plan.steps)))
    assert plan.steps[1].value['#subject'] == 'Enterprise is not working'
    assert plan.steps[2].target == '#status' and plan.steps[2].value == 'Pending'
    submit = plan.steps[3]
    assert submit.requires_approval and submit.risk_level == 'high'
    assert submit.target == '#submit-enquiry' and submit.parameters == plan.intent.parameters


@pytest.mark.parametrize('text,missing', [
    ('Open CRM and add the name Arun Kumar with subject Enterprise is not working', 'email'),
    ('Open CRM and add customer named Arun Kumar with email arun@gmail.com', 'subject'),
    ('Open CRM and add the name Arun Kumar with email arun@gmail.com and subject Outage and status Closed', 'status'),
    ('Open CRM and add the name Arun Kumar with email a@gmail.com and b@gmail.com and subject Outage', 'email'),
])
def test_known_form_asks_for_missing_or_ambiguous_values(test_settings, text, missing):
    plan = route_deterministically(text, target_url=None, settings=test_settings)
    assert plan.intent.intent == 'clarification_needed' and missing in plan.intent.missing_fields
    assert plan.steps == []


def test_external_crm_does_not_receive_local_demo_selectors(test_settings):
    plan = route_deterministically(VOICE_REQUEST, target_url='https://crm.example.com/customers', settings=test_settings)
    assert plan is None


@pytest.mark.parametrize('step', [
    dict(step_index=0, action_type='fill_form', field_name='email', value='arun@gmail.com'),
    dict(step_index=0, action_type='submit', target='http://127.0.0.1:8000/demo-crm/enquiries/new'),
])
def test_semantically_invalid_step_shapes_are_rejected(step):
    with pytest.raises(ValidationError):
        TaskPlan.model_validate({'intent': {'intent': 'multi_step'}, 'steps': [step]})


@pytest.mark.asyncio
async def test_gateway_sends_schema_and_corrects_invalid_response_on_retry(test_settings, db_session):
    invalid = {'intent': {'intent': 'add_new_enquiry'},
               'steps': [{'action_type': 'navigate', 'target_url': 'http://127.0.0.1:8000/demo-crm/enquiries/new'}]}
    valid = {'intent': {'intent': 'navigate', 'summary': 'Inspect the form first'},
             'steps': [{'step_index': 0, 'action_type': 'navigate', 'target': 'http://127.0.0.1:8000/demo-crm/enquiries/new'}]}
    client = FakeGroqClient(responses=[{'content': invalid}, {'content': valid}])
    gateway = LLMGateway(test_settings, client=client)
    budget = TaskBudget(max_calls=2)
    result = await gateway.complete_json(db_session, user_id='user-a', budget=budget, request=LLMTaskRequest(
        operation='intent_and_plan', system_prompt='Plan a task.', user_prompt='Open the form.', response_schema=TaskPlan, use_cache=False))
    assert result.attempts == 2 and budget.calls_used == 2
    schema = client.calls[0]['messages'][0]['content']
    assert 'step_index' in schema and 'submit_action' in schema and 'Required output JSON Schema' in schema
    repaired = client.calls[1]['messages'][0]['content']
    assert 'previous JSON failed validation' in repaired and 'step_index' in repaired and 'literal_error' in repaired
    assert client.calls[0]['model'] == client.calls[1]['model'] == 'openai/gpt-oss-20b'
    assert sum(row.total_tokens for row in db_session.query(LLMUsageLogRecord).all()) == budget.tokens_used


@pytest.mark.asyncio
async def test_exact_voice_request_does_not_call_groq(test_settings, db_session):
    client = FakeGroqClient()
    plan = await IntentPlannerEngine(test_settings, LLMGateway(test_settings, client=client)).build_initial_plan(
        db_session, user_id='user-a', task_id=None, instruction=VOICE_REQUEST)
    assert plan.planner_source == 'deterministic' and client.calls == []


@pytest.mark.parametrize('instruction,customer,email,subject,reviewed', [
    ('Open the CRM and create an enquiry for Dinesh Kumar. His email is dinesh@example.com. The subject is GST invoice export is not working. Set the status to Pending and priority to High.', 'Dinesh Kumar', 'dinesh@example.com', 'GST invoice export is not working.', False),
    (VOICE_REQUEST, 'arun Kumar', 'arun@gmail.com', 'Enterprise is not working', False),
    (SCREENSHOT_REQUEST, 'Dinesh', 'dinesh@gmail.com', 'extraction not working', False),
    ('Reviewed enquiry details', 'Dinesh and Sons', 'corrected@gmail.com', 'Name and status are not working; check email.', True),
])
def test_spoken_enquiry_approval_and_actual_browser_creation(test_settings, instruction, customer, email, subject, reviewed):
    from app.demo_crm.service import CRMStore
    crm = CRMStore(test_settings.database_url)
    crm.reset()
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
            status = 'Resolved' if reviewed else 'Pending'
            fields = dict(customer=customer, email=email, subject=subject, status=status)
            response = client.post('/api/v1/tasks', json={'instruction': instruction, 'enquiry_fields': fields if reviewed else None})
            assert response.status_code == 201, response.text
            task = response.json()
            assert task['status'] == 'awaiting_approval', task
            assert len(crm.list()) == 40
            approvals = client.get('/api/v1/approvals').json()
            approval = next(item for item in approvals if item['task_id'] == task['id'])
            approved = client.post('/api/v1/approvals/' + approval['id'] + '/approve?resume=true',
                                   json={'expected_action_hash': approval['action_hash']})
            assert approved.status_code == 200, approved.text
            finished = client.get('/api/v1/tasks/' + task['id']).json()
            assert finished['status'] == 'completed', finished
            records = [r for r in crm.list() if r['customer'] == customer and r['email'] == email]
            assert len(records) == 1 and records[0]['email'] == email
            assert records[0]['subject'] == subject and records[0]['status'] == status
            if 'priority to High' in instruction: assert records[0]['priority'] == 'High'
            assert llm.calls == [] and finished['llm_usage']['calls_used'] == 0
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        demo_store.reset()


def test_missing_crm_values_remain_clarification_in_api(test_settings):
    llm = FakeGroqClient()
    app = create_app(settings=test_settings.model_copy(update={'scheduler_enabled': False}), llm_client=llm)
    with TestClient(app, headers={'X-API-Key': 'key-a'}) as client:
        response = client.post('/api/v1/tasks', json={'instruction': 'Open CRM and add the name Arun Kumar with email arun@gmail.com'})
        assert response.status_code == 201, response.text
        task = response.json()
        assert task['status'] == 'needs_clarification' and 'subject' in task['clarification_question']
        assert task['plan_json']['steps'] == [] and llm.calls == []


@pytest.mark.parametrize('text', [
    SCREENSHOT_REQUEST,
    'Open CRM and create a new enquiry for Dinesh regarding extraction not working with email dinesh@gmail.com',
    'Open CRM and create an inquiry for Dinesh. The issue is about extraction not working. dinesh @ gmail.com',
])
def test_natural_enquiry_phrasing_and_spaced_email(test_settings, text):
    plan = route_deterministically(text, target_url=None, settings=test_settings)
    assert plan.intent.intent == 'submit_action'
    assert plan.intent.parameters == dict(customer='Dinesh', email='dinesh@gmail.com',
                                         subject='extraction not working', status='Pending')
    assert plan.steps[1].value == {'#customer': 'Dinesh', '#email': 'dinesh@gmail.com', '#subject': 'extraction not working'}
    assert plan.steps[3].requires_approval


def test_natural_phrasing_does_not_guess_missing_email(test_settings):
    text = 'Open CRM and create an inquiry for Dinesh. The query is about extraction not working. International gmail.com'
    plan = route_deterministically(text, target_url=None, settings=test_settings)
    assert plan.intent.intent == 'clarification_needed'
    assert plan.intent.missing_fields == ['email']
    assert plan.intent.parameters['customer'] == 'Dinesh'
    assert plan.intent.parameters['subject'] == 'extraction not working'
