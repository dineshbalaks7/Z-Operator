import pytest
from fastapi.testclient import TestClient
from app.core.destinations import resolve_crm_target, ensure_no_demo_fallback
from app.core.exceptions import PolicyViolationError
from app.planner.router import route_deterministically
from app.schemas.plan import TaskPlan, IntentUnderstanding, ActionStep
from app.main import create_app
from tests.conftest import FakeGroqClient

def test_key_bound_destination_and_explicit_request(test_settings):
    cfg=test_settings.model_copy(update={'crm_targets':{'demo-user':test_settings.base_demo_url}})
    assert resolve_crm_target('View overdue customers',None,user_id='zcrm-admin-example.com',settings=cfg)==cfg.zcrm_frontend_url
    assert resolve_crm_target('View open enquiries',None,user_id='user-a',settings=cfg) is None
    assert resolve_crm_target('View open enquiries',None,user_id='demo-user',settings=cfg)==cfg.base_demo_url
    assert resolve_crm_target('Open CRM http://localhost:5174/leads',None,user_id='user-a',settings=cfg)=='http://localhost:5174/leads'
    assert resolve_crm_target('View enquiries','http://localhost:5174/enquiries',user_id='demo-user',settings=cfg)=='http://localhost:5174/enquiries'

def test_crm_word_never_selects_demo(test_settings):
    for text in ['Open CRM and view Open enquiries','View overdue customers','Retrieve pending enquiries from Chennai']:
        plan=route_deterministically(text,target_url=None,settings=test_settings)
        assert plan.intent.intent=='clarification_needed'
        assert plan.intent.missing_fields==['crm_url']
        assert plan.steps==[]
    demo=route_deterministically('View open enquiries',target_url=test_settings.base_demo_url+'/enquiries',settings=test_settings)
    assert demo.steps[0].target.startswith(test_settings.base_demo_url)

def test_llm_cannot_invent_demo_destination(test_settings):
    plan=TaskPlan(intent=IntentUnderstanding(intent='navigate'),steps=[ActionStep(step_index=0,action_type='navigate',target=test_settings.base_demo_url)])
    with pytest.raises(PolicyViolationError): ensure_no_demo_fallback(plan,'http://localhost:5174')
    ensure_no_demo_fallback(plan,test_settings.base_demo_url)

def test_api_resolves_authenticated_key_and_asks_when_unbound(test_settings,monkeypatch):
    import app.core.security as security
    monkeypatch.setattr(security,'_verify_zcrm_api_key',lambda key:'zcrm-admin-example.com')
    cfg=test_settings.model_copy(update={'scheduler_enabled':False,'database_url_unpooled':'','crm_targets':{'user-b':test_settings.base_demo_url+'/enquiries'}})
    fake=FakeGroqClient()
    with TestClient(create_app(settings=cfg,llm_client=fake)) as c:
        payload={'instruction':'View overdue customers','fresh_plan':True,'execute_immediately':False}
        z=c.post('/api/v1/tasks',json=payload,headers={'X-API-Key':'zcrm_test'})
        assert z.status_code==201,z.text
        assert z.json()['target_url']==cfg.zcrm_frontend_url
        demo=c.post('/api/v1/tasks',json=payload,headers={'X-API-Key':'key-b'})
        assert demo.json()['target_url']==cfg.base_demo_url+'/enquiries'
        unbound=c.post('/api/v1/tasks',json={**payload,'execute_immediately':True},headers={'X-API-Key':'key-a'})
        assert unbound.status_code==201,unbound.text
        assert unbound.json()['status']=='needs_clarification'
        assert unbound.json()['target_url'] is None
        assert fake.calls==[]
        conv=c.post('/api/v1/conversations',json={},headers={'X-API-Key':'key-a'}).json()
        from app.db.models import ConversationMessageRecord
        with c.app.state.db_manager.SessionLocal() as db:
            db.add(ConversationMessageRecord(conversation_id=conv['id'],user_id='user-a',role='user',content='Previously opened '+cfg.base_demo_url))
            db.commit()
        turn=c.post('/api/v1/conversations/'+conv['id']+'/messages',json={'content':'View overdue customers'},headers={'X-API-Key':'key-a'})
        assert turn.status_code==200,turn.text
        assert '/demo-crm' not in turn.json()['task']['instruction']
        assert turn.json()['task']['status']=='needs_clarification'
        assert fake.calls==[]


def test_zcrm_user_defaults_with_and_without_crm_keyword(test_settings):
    cfg = test_settings.model_copy(update={'zcrm_frontend_url': 'https://z-crm-snowy.vercel.app'})
    prompts = [
        'Open the CRM and show all accepted quotations',
        'Show all accepted quotations',
        'List quotes',
        'Show open opportunities',
        'View active opportunity',
        'Open sales pipeline',
        'Show top deals',
        'Download monthly sales report Excel',
        'Generate executive performance report Excel',
        'Export lead conversion report',
        'Download customer directory report',
    ]
    for prompt in prompts:
        assert resolve_crm_target(prompt, None, user_id='zcrm-admin-example.com', settings=cfg) == cfg.zcrm_frontend_url
        assert resolve_crm_target(prompt, None, user_id='user-a', settings=cfg) is None

    # Explicit non-CRM URL still overrides the Z-CRM default.
    assert (
        resolve_crm_target('Show quotations from https://example.com/quotes', None, user_id='zcrm-admin-example.com', settings=cfg)
        == 'https://example.com/quotes'
    )

    # Deployed Z-CRM frontend URL is recognized by deterministic router (not only localhost:5174).
    plan = route_deterministically(
        'Download monthly sales report Excel',
        target_url=cfg.zcrm_frontend_url,
        settings=cfg,
    )
    assert plan is not None
    assert plan.intent.intent == 'extract_data'
    assert plan.intent.target_url == 'https://z-crm-snowy.vercel.app/reports'
