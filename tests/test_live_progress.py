import asyncio
import pytest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from fastapi.testclient import TestClient
from app.main import create_app
from app.api.deps import get_executor
from app.core.events import TaskEventBus
from tests.conftest import FakeGroqClient

def test_chat_prepares_before_execution_and_persists_final_reply(test_settings):
    app=create_app(settings=test_settings.model_copy(update={'scheduler_enabled':False}),llm_client=FakeGroqClient())
    run=AsyncMock()
    app.dependency_overrides[get_executor]=lambda:SimpleNamespace(run_task=run)
    with TestClient(app,headers={'X-API-Key':'key-a'}) as c:
        conv=c.post('/api/v1/conversations',json={}).json()
        prepared=c.post('/api/v1/conversations/'+conv['id']+'/messages',json={'content':'Open CRM','execute_immediately':False})
        assert prepared.status_code==200,prepared.text
        task=prepared.json()['task']; assert task['status']=='pending'
        assert run.await_count==0
        assert c.post('/api/v1/tasks/'+task['id']+'/execute',headers={'X-API-Key':'key-b'}).status_code==403
        async def finish(task_id):
            await app.state.executor._node_finalize({'task_id':task_id,'status':'completed','verification_dict':{'verified':True}})
        run.side_effect=finish
        finished=c.post('/api/v1/tasks/'+task['id']+'/execute')
        assert finished.json()['status']=='completed'
        assert run.await_count==1
        detail=c.get('/api/v1/conversations/'+conv['id']).json()
        assert detail['messages'][-1]['content']=='Task completed and verified.'
        # Cancellation during preparation must never launch browser execution.
        pending=c.post('/api/v1/conversations/'+conv['id']+'/messages',json={'content':'Open CRM','execute_immediately':False}).json()['task']
        c.post('/api/v1/tasks/'+pending['id']+'/cancel')
        assert c.post('/api/v1/tasks/'+pending['id']+'/execute').status_code==403
        assert run.await_count==1
        assert c.get('/api/v1/conversations/'+conv['id']).json()['messages'][-1]['content']=='Task stopped.'

@pytest.mark.asyncio
async def test_completed_event_replay_finishes_and_cleans_up():
    bus=TaskEventBus();bus.publish('task','task_progress',{'step_index':0});bus.publish('task','task_completed',{'status':'completed'})
    async def collect(): return [e['event'] async for e in bus.subscribe('task')]
    assert await asyncio.wait_for(collect(),1)==['task_progress','task_completed']
    assert 'task' not in bus._subscribers

def test_chat_displays_progress_before_execution_response():
    import json
    import threading
    from functools import partial
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
    from pathlib import Path
    from urllib.parse import urlsplit
    from playwright.async_api import async_playwright, expect
    dist=Path(__file__).resolve().parents[1]/'frontend'/'dist'
    assert (dist/'index.html').exists(), 'Build the frontend before this browser test.'
    server=ThreadingHTTPServer(('127.0.0.1',0),partial(SimpleHTTPRequestHandler,directory=str(dist)))
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    async def scenario():
        started=asyncio.Event();release=asyncio.Event();finished=False
        stamp='2026-12-24T00:00:00Z'
        task=dict(id='live-task',user_id='user-a',instruction='Show overdue follow-ups',status='pending',created_at=stamp,updated_at=stamp,plan_json=None,verification_json=None,llm_usage={'calls_used':0,'tokens_used':0,'max_calls':10,'max_tokens':12000,'cache_hits':0})
        conv=dict(id='live-conversation',title='Show overdue follow-ups',message_count=2,created_at=stamp,updated_at=stamp)
        user=dict(id='user-message',conversation_id=conv['id'],role='user',content='Show overdue follow-ups',task_id=task['id'],task=None,created_at=stamp)
        def assistant(): return dict(id='assistant-message',conversation_id=conv['id'],role='assistant',content='Task completed and verified.' if finished else 'Request received. Preparing to run…',task_id=task['id'],task=task,created_at=stamp)
        async def route_handler(route):
            nonlocal finished
            req=route.request;path=urlsplit(req.url).path;body=None
            if path=='/health': body={'status':'ok'}
            elif path=='/api/v1/conversations' and req.method=='POST': body=conv
            elif path=='/api/v1/conversations/live-conversation/messages':
                assert req.post_data_json['execute_immediately'] is False
                body=dict(conversation=conv,user_message=user,assistant_message=assistant(),task=task)
            elif path=='/api/v1/tasks/live-task/execute':
                started.set();await release.wait();finished=True
                task.update(status='completed',verification_json={'verified':True});body=task
            elif path=='/api/v1/tasks/live-task/events':
                assert req.headers.get('x-api-key')=='key-a'
                event={'event':'task_progress','task_id':task['id'],'timestamp':stamp,'data':{'step_index':0,'total_steps':2,'node':'execute','status':'running','description':'Open customer follow-ups','action_type':'navigate'}}
                await route.fulfill(status=200,content_type='text/event-stream',body='event: task_progress\ndata: '+json.dumps(event)+'\n\n');return
            elif path=='/api/v1/tasks/live-task/review': body=dict(task=task,actions=[],approvals=[],extractions=[],screenshots=[],llm_logs=[])
            elif path=='/api/v1/conversations/live-conversation': body={**conv,'messages':[user,assistant()]}
            elif path.startswith('/api/'): body=[]
            if body is not None: await route.fulfill(status=200,content_type='application/json',body=json.dumps(body))
            else: await route.continue_()
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(headless=True)
            try:
                page=await browser.new_page(viewport={'width':1440,'height':1100})
                await page.add_init_script("localStorage.setItem('zop_api_key','key-a')")
                await page.route('**/*',route_handler)
                await page.goto(f'http://127.0.0.1:{server.server_port}')
                await page.locator('textarea').fill('Show overdue follow-ups')
                await page.get_by_role('button',name='Run instruction',exact=True).click()
                await asyncio.wait_for(started.wait(),5)
                await expect(page.get_by_role('status').filter(has_text='Working on step 1 of 2')).to_be_visible()
                assert not finished
                await page.locator('textarea').fill('My next request')
                await expect(page.locator('textarea')).to_have_value('My next request')
                release.set()
                await expect(page.get_by_text('Task completed and verified.',exact=True)).to_be_visible()
                await expect(page.get_by_role('button',name='Stop running task')).not_to_be_visible()
            finally:
                release.set();await browser.close()
    try: asyncio.run(scenario())
    finally: server.shutdown();server.server_close();thread.join(2)
