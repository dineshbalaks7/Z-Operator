import pytest
from app.core.exceptions import PolicyViolationError, AuthorizationError
from app.db.models import TaskRecord
from app.workflows.service import promote_verified_task_to_workflow, validate_and_substitute_params
from app.planner.engine import IntentPlannerEngine
from app.llm.gateway import LLMGateway
from tests.conftest import FakeGroqClient

@pytest.mark.asyncio
async def test_fresh_plan_uses_llm_even_for_known_instruction(test_settings, db_session):
    plan=dict(intent=dict(intent='navigate', summary='Open CRM',target_url=test_settings.base_demo_url),steps=[dict(step_index=0,action_type='navigate',target=test_settings.base_demo_url)])
    fake=FakeGroqClient(responses=[{'content':plan},{'content':plan}])
    engine=IntentPlannerEngine(test_settings, LLMGateway(test_settings,client=fake))
    for _ in range(2):
        result=await engine.build_initial_plan(db_session,user_id='user-a',task_id=None,instruction='Open the CRM, retrieve all pending enquiries and generate an Excel report.',target_url=test_settings.base_demo_url,fresh_plan=True)
        assert result.planner_source=='llm'
    assert len(fake.calls)==2

def test_save_verified_llm_plan_parameterizes_values_not_secrets(db_session):
    task=TaskRecord(user_id='user-a',instruction='Filter status',target_url='http://localhost:5174/leads',status='completed',verification_json={'verified':True},plan_json={'planner_source':'llm','steps':[
        {'action_type':'navigate','target':'http://localhost:5174/leads'},
        {'action_type':'select_option','target':'#status','value':'New'},
        {'action_type':'verify_text','value':'New'},
        {'action_type':'type','target':'#password','value':'not-saved'},
        {'action_type':'submit','target':'#save','requires_approval':True,'risk_level':'high'},
    ]})
    db_session.add(task);db_session.commit()
    wf=promote_verified_task_to_workflow(db_session,task_id=task.id,user_id='user-a',name='View Leads',parameterize_inputs=True)
    assert wf.source_task_id==task.id
    assert len(wf.parameters_schema_json)==1
    assert wf.actions_json[3]['value'] is None
    assert wf.actions_json[4]['requires_approval']
    _,actions=validate_and_substitute_params(wf,{'status':'Qualified'})
    assert actions[1]['value']==actions[2]['value']=='Qualified'
    assert wf.actions_json[1]['value']=='{{status}}'
    with pytest.raises(AuthorizationError): promote_verified_task_to_workflow(db_session,task_id=task.id,user_id='user-b',name='Invalid')
    task.status='failed';db_session.commit()
    with pytest.raises(PolicyViolationError): promote_verified_task_to_workflow(db_session,task_id=task.id,user_id='user-a',name='Invalid')

@pytest.mark.parametrize('llm_chat,fresh_plan', [(False, True), (True, False), (False, False)])
def test_llm_plan_save_and_repeat_in_real_browser(test_settings, llm_chat, fresh_plan):
    import socket, threading, time
    import uvicorn
    from fastapi.responses import HTMLResponse
    from fastapi.testclient import TestClient
    from app.main import create_app
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
    url=f'http://127.0.0.1:{port}/workflow-fixture'
    plan={'intent':{'intent':'multi_step','summary':'Filter leads','target_url':url},'steps':[
        {'step_index':0,'action_type':'navigate','target':url},
        {'step_index':1,'action_type':'select_option','target':'[e1] select name="Status"','value':'New'},
        {'step_index':2,'action_type':'verify_text','target':'#result','value':'New'},
        {'step_index':3,'action_type':'extract_table','target':'#records'},
    ],'verification_rules':{'require_url_contains':'workflow-fixture'}}
    fake=FakeGroqClient(responses=[{'content':plan}])
    settings=test_settings.model_copy(update={'scheduler_enabled':False,'app_port':port,'use_llm_for_chat':llm_chat})
    app=create_app(settings=settings,llm_client=fake)
    @app.get('/workflow-fixture',response_class=HTMLResponse)
    def fixture():
        return '<label for="status">Status</label><select id="status" onchange="document.querySelector(\"#result\").textContent=this.value"><option>All</option><option>New</option><option>Qualified</option></select><table id="records"><thead><tr><th>Lead</th><th>Status</th></tr></thead><tbody><tr><td>Fixture lead</td><td id="result">All</td></tr></tbody></table>'
    server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=port,lifespan='off',log_level='error'))
    thread=threading.Thread(target=server.run,daemon=True);thread.start()
    try:
        for _ in range(100):
            if server.started: break
            time.sleep(.05)
        with TestClient(app,headers={'X-API-Key':'key-a'}) as client:
            if llm_chat:
                conversation=client.post('/api/v1/conversations',json={}).json()
                result=client.post('/api/v1/conversations/'+conversation['id']+'/messages',
                    json={'content':'Show New leads','target_url':url})
                assert result.status_code==200,result.text
                task=result.json()['task']
            else:
                result=client.post('/api/v1/tasks',json={'instruction':'Show New leads','target_url':url,'fresh_plan':fresh_plan})
                assert result.status_code==201,result.text
                task=result.json()
            assert task['status']=='completed',task
            assert task['plan_json']['planner_source']=='llm'
            assert task['plan_json']['steps'][1]['target']=='#status'
            assert len(fake.calls)==1
            prompt=fake.calls[0]['messages'][-1]['content']
            assert 'BEGIN UNTRUSTED WEBPAGE DATA' in prompt and 'Status' in prompt
            saved=client.post('/api/v1/workflows/from-task/'+task['id'],params={'name':'Filter Leads','parameterize_inputs':True})
            assert saved.status_code==201,saved.text
            wf=saved.json();assert wf['source_task_id']==task['id']
            assert wf['parameters_schema_json'][0]['name']=='status'
            for value in ['Qualified','New']:
                prepared=client.post('/api/v1/workflows/'+wf['id']+'/execute',json={'params':{'status':value},'allow_self_healing':False,'prepare_only':True}).json()
                assert prepared['status']=='pending'
                result=client.post('/api/v1/tasks/'+prepared['id']+'/execute')
                replay=result.json();assert replay['status']=='completed',replay
                assert replay['llm_usage']['calls_used']==0
                assert replay['browser_session_id']==task['browser_session_id']
                assert len(app.state.browser_manager._sessions)==1
            assert len(fake.calls)==1
            assert client.get('/api/v1/workflows/'+wf['id']).json()['zero_llm_runs']==2
    finally:
        server.should_exit=True;thread.join(5)
