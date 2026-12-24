"""Cleanup is an authenticated, review-only Groq operation with all LLM calls mocked."""
import pytest
from fastapi.testclient import TestClient
from app.main import create_app
from app.db.models import TaskRecord, LLMUsageLogRecord
from tests.conftest import FakeGroqClient

TRANSCRIPT = ('Open CRM and add the name arun Kumar email ID arun@gmail.com subject like '
              'Enterprise is not working status Open no no Pending')
CLEANED = 'Open CRM and add customer named arun Kumar with email arun@gmail.com and subject "Enterprise is not working" and status Pending.'


def output(**updates):
    return dict(cleaned_instruction=CLEANED, needs_clarification=False, clarification_question=None, missing_fields=[], **updates)


def test_cleanup_preview_does_not_create_or_execute_tasks(test_settings):
    fake = FakeGroqClient(responses=[{'content': output()}])
    app = create_app(settings=test_settings.model_copy(update={'scheduler_enabled': False}), llm_client=fake)
    with TestClient(app, headers={'X-API-Key': 'key-a'}) as client:
        preview = client.post('/api/v1/instructions/clean', json={'transcript': TRANSCRIPT, 'language': 'en-IN'})
        assert preview.status_code == 200, preview.text
        assert preview.json()['cleaned_instruction'] == CLEANED
        assert preview.json()['needs_clarification'] is False
        with app.state.db_manager.SessionLocal() as db:
            assert db.query(TaskRecord).count() == 0
            assert db.query(LLMUsageLogRecord).filter_by(user_id='user-a', operation='instruction_cleanup').count() == 1
        assert app.state.browser_manager._sessions == {}
        assert fake.calls[0]['model'] == 'openai/gpt-oss-20b'
        assert fake.calls[0]['temperature'] == 0
        assert 'Do not add actions' in fake.calls[0]['messages'][0]['content']
        # Accepting the preview still requires an explicit task request.
        task = client.post('/api/v1/tasks', json={'instruction': CLEANED, 'execute_immediately': False})
        assert task.status_code == 201 and task.json()['status'] == 'pending'
        assert task.json()['instruction'] == CLEANED


def test_cleanup_cache_is_user_isolated(test_settings):
    fake = FakeGroqClient(responses=[{'content': output()}, {'content': output()}])
    app = create_app(settings=test_settings.model_copy(update={'scheduler_enabled': False}), llm_client=fake)
    with TestClient(app) as client:
        for key in ['key-a', 'key-a', 'key-b']:
            response = client.post('/api/v1/instructions/clean', headers={'X-API-Key': key}, json={'transcript': TRANSCRIPT})
            assert response.status_code == 200
        assert len(fake.calls) == 2


def test_cleanup_auth_and_input_validation(test_settings):
    fake = FakeGroqClient()
    app = create_app(settings=test_settings.model_copy(update={'scheduler_enabled': False}), llm_client=fake)
    with TestClient(app) as client:
        assert client.post('/api/v1/instructions/clean', json={'transcript': TRANSCRIPT}).status_code == 401
        for text in ['', '   ', 'a' * 6001]:
            assert client.post('/api/v1/instructions/clean', headers={'X-API-Key': 'key-a'}, json={'transcript': text}).status_code == 422
        assert fake.calls == []


def test_cleanup_surfaces_missing_details_for_review(test_settings):
    preview = dict(cleaned_instruction='Create an enquiry for arun Kumar.', needs_clarification=True,
                   missing_fields=['email', 'subject'], clarification_question='What are the exact email and subject?')
    fake = FakeGroqClient(responses=[{'content': preview}])
    app = create_app(settings=test_settings.model_copy(update={'scheduler_enabled': False}), llm_client=fake)
    with TestClient(app, headers={'X-API-Key': 'key-a'}) as client:
        response = client.post('/api/v1/instructions/clean', json={'transcript': 'um create an enquiry for arun Kumar'})
        assert response.status_code == 200
        assert {key: response.json()[key] for key in preview} == preview
        assert client.get('/api/v1/tasks').json() == []


@pytest.mark.parametrize('text', ['Send the report to invented@example.com', 'Open https://invented.example.com'])
def test_cleanup_rejects_invented_email_or_url(test_settings, text):
    fake = FakeGroqClient(responses=[{'content': dict(cleaned_instruction=text, needs_clarification=False)},
        {'content': dict(cleaned_instruction='Open CRM.', needs_clarification=False)}])
    app = create_app(settings=test_settings.model_copy(update={'scheduler_enabled': False}), llm_client=fake)
    with TestClient(app, headers={'X-API-Key': 'key-a'}) as client:
        response = client.post('/api/v1/instructions/clean', json={'transcript': 'um open CRM'})
        assert response.status_code == 422
        retry = client.post('/api/v1/instructions/clean', json={'transcript': 'um open CRM'})
        assert retry.status_code == 200 and retry.json()['cleaned_instruction'] == 'Open CRM.'
        assert len(fake.calls) == 2
        assert client.get('/api/v1/tasks').json() == []


def test_cleanup_failure_keeps_execution_separate(test_settings):
    fake = FakeGroqClient(responses=[RuntimeError('Unavailable') for _ in range(3)])
    app = create_app(settings=test_settings.model_copy(update={'scheduler_enabled': False}), llm_client=fake)
    with TestClient(app, headers={'X-API-Key': 'key-a'}) as client:
        response = client.post('/api/v1/instructions/clean', json={'transcript': TRANSCRIPT})
        assert response.status_code == 502 and len(fake.calls) == 3
        assert client.get('/api/v1/tasks').json() == []


def test_cleanup_accepts_explicit_email_spacing_without_inventing_address(test_settings):
    from app.planner.router import route_deterministically
    transcript = ('Open the CRM and create a customer inquiry for Dinesh. Note that the query is about '
                  'extraction not working. dinesh @gmail.com')
    preview = dict(cleaned_instruction=transcript, needs_clarification=False)
    fake = FakeGroqClient(responses=[{'content': preview}])
    app = create_app(settings=test_settings.model_copy(update={'scheduler_enabled': False}), llm_client=fake)
    with TestClient(app, headers={'X-API-Key': 'key-a'}) as client:
        response = client.post('/api/v1/instructions/clean', json={'transcript': transcript})
        assert response.status_code == 200, response.text
        clean = response.json()['cleaned_instruction']
        assert 'dinesh@gmail.com' in clean and 'dinesh @gmail.com' not in clean
        plan = route_deterministically(clean, target_url=None, settings=test_settings)
        assert plan.intent.intent == 'submit_action' and not plan.intent.missing_fields
        assert plan.intent.parameters['customer'] == 'Dinesh'
        assert plan.intent.parameters['subject'] == 'extraction not working'
        assert client.get('/api/v1/tasks').json() == []


def test_cleanup_returns_editable_extracted_fields_without_creating_task(test_settings):
    fields = dict(customer='Dinesh', email='dinesh@gmail.com', subject='Extraction not working', status=None)
    fake = FakeGroqClient(responses=[{'content': dict(cleaned_instruction='Create a CRM enquiry for Dinesh.',
        enquiry_fields=fields, needs_clarification=False)}])
    app = create_app(settings=test_settings.model_copy(update={'scheduler_enabled': False}), llm_client=fake)
    with TestClient(app, headers={'X-API-Key': 'key-a'}) as client:
        response = client.post('/api/v1/instructions/clean', json={'transcript': 'Create CRM enquiry for Dinesh, dinesh@gmail.com, extraction not working'})
        assert response.status_code == 200, response.text
        assert response.json()['enquiry_fields'] == {**fields, 'status': 'Pending'}
        assert response.json()['defaulted_fields'] == ['status']
        assert client.get('/api/v1/tasks').json() == []


def test_reviewed_fields_are_used_directly_without_reparsing(test_settings):
    fake = FakeGroqClient()
    fields = dict(customer='Dinesh and Sons', email='corrected@gmail.com', subject='Name and status are not working; check email.', status='Resolved')
    app = create_app(settings=test_settings.model_copy(update={'scheduler_enabled': False}), llm_client=fake)
    with TestClient(app, headers={'X-API-Key': 'key-a'}) as client:
        response = client.post('/api/v1/tasks', json={'instruction': 'Reviewed enquiry details', 'enquiry_fields': fields,
                                                   'execute_immediately': False})
        assert response.status_code == 201, response.text
        plan = response.json()['plan_json']
        assert plan['intent']['parameters'] == fields
        assert plan['steps'][1]['value'] == {'#customer': fields['customer'], '#email': fields['email'], '#subject': fields['subject']}
        assert plan['steps'][2]['value'] == 'Resolved'
        assert plan['steps'][3]['parameters'] == fields and plan['steps'][3]['requires_approval']
        assert fake.calls == []


@pytest.mark.parametrize('changes', [{'email': 'subject accidentally put here'}, {'customer': ''}, {'subject': '  '}, {'status': 'Unknown'}])
def test_reviewed_fields_require_valid_values(test_settings, changes):
    fake = FakeGroqClient()
    fields = dict(customer='Dinesh', email='dinesh@gmail.com', subject='Extraction failure', status='Pending')
    app = create_app(settings=test_settings.model_copy(update={'scheduler_enabled': False}), llm_client=fake)
    with TestClient(app, headers={'X-API-Key': 'key-a'}) as client:
        response = client.post('/api/v1/tasks', json={'instruction': 'Create reviewed enquiry', 'enquiry_fields': {**fields, **changes},
                                                    'execute_immediately': False})
        assert response.status_code == 422 and client.get('/api/v1/tasks').json() == []
        assert fake.calls == []


def test_structured_entry_never_redirects_an_external_crm_to_demo(test_settings):
    fields = dict(customer='Dinesh', email='dinesh@gmail.com', subject='Extraction failure', status='Pending')
    fake = FakeGroqClient(responses=[{'content': dict(cleaned_instruction='Create CRM enquiry at https://crm.example.com',
                                                   enquiry_fields=fields, needs_clarification=False)}])
    app = create_app(settings=test_settings.model_copy(update={'scheduler_enabled': False}), llm_client=fake)
    with TestClient(app, headers={'X-API-Key': 'key-a'}) as client:
        preview = client.post('/api/v1/instructions/clean', json={'transcript': 'Create CRM enquiry for Dinesh dinesh@gmail.com at https://crm.example.com'})
        assert preview.status_code == 200 and preview.json()['enquiry_fields'] is None
        response = client.post('/api/v1/tasks', json={'instruction': 'Create reviewed enquiry', 'target_url': 'https://crm.example.com',
                                                    'enquiry_fields': fields, 'execute_immediately': False})
        assert response.status_code == 422 and client.get('/api/v1/tasks').json() == []
