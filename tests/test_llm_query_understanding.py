"""Hybrid query routing and optional force-LLM mode."""

from unittest.mock import AsyncMock, patch

import pytest

from app.core.config import Settings
from app.core.exceptions import LLMGatewayError, ManualInterventionRequiredError
from app.db.models import TaskRecord
from app.executor.graph import TaskExecutorService
from app.llm.gateway import LLMGateway
from app.planner.engine import IntentPlannerEngine
from app.schemas.dom import DOMSnapshot, InteractiveElement
from tests.conftest import FakeGroqClient


def test_hybrid_chat_defaults_and_reads_dotenv(tmp_path, monkeypatch):
    monkeypatch.delenv('USE_LLM_FOR_CHAT', raising=False)
    assert Settings(_env_file=None).use_llm_for_chat is False
    env = tmp_path / '.env'
    env.write_text('USE_LLM_FOR_CHAT=false\n', encoding='utf-8')
    assert Settings(_env_file=env).use_llm_for_chat is False
    env.write_text('USE_LLM_FOR_CHAT=true\n', encoding='utf-8')
    assert Settings(_env_file=env).use_llm_for_chat is True


@pytest.mark.asyncio
async def test_known_query_calls_llm_each_time_with_context(test_settings, db_session):
    settings = test_settings.model_copy(update={'use_llm_for_chat': True})
    url = settings.base_demo_url + '/enquiries'
    # The keyword route would incorrectly treat this as an ordinary pending export.
    instruction = ('Show pending enquiries except Chennai and export Excel.'
                   '\n\nConversation context:\nPreviously requested all enquiries.')
    response = {'intent': {'intent': 'clarification_needed',
                'parameters': {'status': 'Pending', 'excluded_city': 'Chennai'},
                'missing_fields': ['city_filter'],
                'clarification_question': 'Which control filters cities?'}, 'steps': []}
    client = FakeGroqClient(responses=[{'content': response}, {'content': response}])
    engine = IntentPlannerEngine(settings, LLMGateway(settings, client=client))
    snapshot = DOMSnapshot(url=url, elements=[InteractiveElement(
        ref_id='e1', tag='select', name='Status', selector='#status', options=['All', 'Pending'])])
    with patch('app.planner.engine.route_deterministically', side_effect=AssertionError('Keyword bypass')):
        for _ in range(2):
            plan = await engine.build_initial_plan(db_session, user_id='user-a', task_id=None,
                instruction=instruction, target_url=url, dom_snapshot=snapshot)
            assert plan.planner_source == 'llm'
            assert plan.steps == []
            assert plan.intent.parameters['excluded_city'] == 'Chennai'
    assert len(client.calls) == 2
    prompt = client.calls[0]['messages'][-1]['content']
    assert instruction in prompt
    assert 'Current local date:' in prompt
    assert 'BEGIN UNTRUSTED WEBPAGE DATA' in prompt
    assert 'Status' in prompt and 'Pending' in prompt


@pytest.mark.asyncio
async def test_hybrid_known_query_needs_no_llm(test_settings, db_session, db_manager):
    client = FakeGroqClient()
    gateway = LLMGateway(test_settings, client=client)
    instruction = 'Show pending enquiries and export Excel'
    url = 'http://localhost:5174/enquiries'
    plan = await IntentPlannerEngine(test_settings, gateway).build_initial_plan(
        db_session, user_id='user-a', task_id=None, instruction=instruction, target_url=url)
    assert plan.planner_source == 'deterministic'
    assert plan.export_excel
    executor = TaskExecutorService(settings=test_settings, session_factory=db_manager.SessionLocal,
        gateway=gateway, browser_manager=None)
    task = TaskRecord(user_id='user-a', instruction=instruction, target_url=url, status='pending')
    db_session.add(task)
    db_session.commit()
    result = await executor._node_understand_task({'task_id': task.id, 'user_id': task.user_id,
        'instruction': instruction, 'target_url': url})
    assert result['next_route'] == 'observe'
    assert result['plan_dict']['planner_source'] == 'deterministic'
    assert client.calls == []


@pytest.mark.asyncio
async def test_hybrid_unknown_date_filter_uses_llm(test_settings, db_session):
    response = {'intent': {'intent': 'clarification_needed', 'missing_fields': ['date_filter'],
                          'clarification_question': 'Which date field should I filter?'}, 'steps': []}
    client = FakeGroqClient(responses=[{'content': response}])
    engine = IntentPlannerEngine(test_settings, LLMGateway(test_settings, client=client))
    plan = await engine.build_initial_plan(db_session, user_id='user-a', task_id=None,
        instruction='Show pending enquiries from yesterday', target_url='http://localhost:5174/enquiries')
    assert plan.planner_source == 'llm'
    assert plan.intent.missing_fields == ['date_filter']
    assert len(client.calls) == 1


@pytest.mark.asyncio
async def test_executor_skips_both_shortcuts_and_preserves_resume(test_settings, db_manager):
    settings = test_settings.model_copy(update={'use_llm_for_chat': True})
    gateway = LLMGateway(settings, client=FakeGroqClient())
    executor = TaskExecutorService(settings=settings, session_factory=db_manager.SessionLocal,
                                   gateway=gateway, browser_manager=None)
    with db_manager.SessionLocal() as db:
        task = TaskRecord(user_id='user-a', instruction='Open CRM', status='pending')
        db.add(task)
        db.commit()
        state = {'task_id': task.id, 'user_id': task.user_id, 'instruction': task.instruction,
                 'target_url': settings.base_demo_url, 'fresh_plan': False}
    with patch('app.executor.graph.route_deterministically', side_effect=AssertionError('Keyword bypass')):
        updates = await executor._node_understand_task(state)
        assert updates['next_route'] == 'plan'  # Also skips the legacy check_cache node.
        resumed = await executor._node_understand_task({**state, 'plan_dict': {'steps': []}})
        assert resumed['next_route'] == 'observe'


@pytest.mark.asyncio
async def test_llm_failure_does_not_fall_back_to_keyword_actions(test_settings, db_session):
    settings = test_settings.model_copy(update={'use_llm_for_chat': True, 'max_llm_retries': 0})
    client = FakeGroqClient(responses=[RuntimeError('Provider unavailable')])
    engine = IntentPlannerEngine(settings, LLMGateway(settings, client=client))
    with pytest.raises(LLMGatewayError):
        await engine.build_initial_plan(db_session, user_id='user-a', task_id=None,
            instruction='Open ' + settings.base_demo_url, target_url=settings.base_demo_url)
    assert len(client.calls) == 1


@pytest.mark.asyncio
async def test_planning_observation_pauses_for_manual_login(test_settings, db_manager):
    settings = test_settings.model_copy(update={'use_llm_for_chat': True})
    client = FakeGroqClient()
    browser = AsyncMock()
    browser.create_or_get_session.side_effect = ManualInterventionRequiredError('Sign in to continue.')
    executor = TaskExecutorService(settings=settings, session_factory=db_manager.SessionLocal,
        gateway=LLMGateway(settings, client=client), browser_manager=browser)
    with db_manager.SessionLocal() as db:
        task = TaskRecord(user_id='user-a', instruction='Show enquiries', status='pending')
        db.add(task)
        db.commit()
        state = {'task_id': task.id, 'user_id': task.user_id, 'instruction': task.instruction,
                 'browser_session_id': 'planning-session', 'target_url': settings.base_demo_url}
    updates = await executor._node_plan(state)
    assert updates['status'] == 'awaiting_manual_intervention'
    assert updates['next_route'] == 'finalize'
    assert client.calls == []
