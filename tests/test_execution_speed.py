import asyncio
from types import SimpleNamespace
from app.browser.manager import BrowserSessionManager, ManagedBrowserSession
from app.db.models import TaskRecord

def test_idle_session_reuse_excludes_other_users_and_unfinished_tasks(db_session,test_settings):
    mgr=BrowserSessionManager(test_settings)
    # Foreign key session records are required even for the synthetic manager.
    from app.db.models import BrowserSessionRecord
    for sid,user in [('idle','user-a'),('busy','user-a'),('foreign','user-b'),('closed','user-a')]:
        db_session.add(BrowserSessionRecord(id=sid,user_id=user,name=sid))
        mgr._sessions[sid]=SimpleNamespace(user_id=user,page=SimpleNamespace(is_closed=lambda sid=sid:sid=='closed'))
    db_session.commit()
    db_session.add(TaskRecord(user_id='user-a',instruction='Waiting for approval',browser_session_id='busy',status='awaiting_approval'))
    db_session.commit()
    assert mgr.find_idle_session(db_session,'user-a')=='idle'
    db_session.add(TaskRecord(user_id='user-a',instruction='Keep manual control',browser_session_id='idle',status='paused'))
    db_session.commit()
    assert mgr.find_idle_session(db_session,'user-a') is None

def test_browser_dropdown_values_and_slow_pagination(tmp_path):
    from playwright.async_api import async_playwright
    from app.browser.actions import execute_browser_action
    from app.schemas.plan import ActionStep
    async def run():
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(headless=True)
            context=await browser.new_context()
            page=await context.new_page()
            await page.route('http://127.0.0.1/readiness',lambda route:route.fulfill(content_type='text/html',body='''<label for="status">Status</label><select id="status"><option value="all">All statuses</option><option value="pending">Pending</option></select><p id="count">2 records</p><table id="records"><thead><tr><th>Name</th></tr></thead><tbody><tr><td>First customer</td></tr></tbody></table><button id="next" onclick="this.disabled=true;document.querySelector('tbody').innerHTML='<tr><td></td></tr>';setTimeout(()=>document.querySelector('tbody').innerHTML='<tr><td>Second customer</td></tr>',350)">Next</button>'''))
            await page.goto('http://127.0.0.1/readiness')
            session=ManagedBrowserSession(session_id='test',user_id='user-a',headless=True,persistent=False,context=context,page=page)
            async def action(step): return await execute_browser_action(session,step,allowed_hosts=['127.0.0.1'],artifacts_dir=tmp_path,task_id='test')
            await action(ActionStep(step_index=0,action_type='select_option',target='#status',value='pending'))
            assert await page.locator('#status').input_value()=='pending'
            await action(ActionStep(step_index=1,action_type='select_option',target='#status',value='All statuses'))
            assert await page.locator('#status').input_value()=='all'
            await page.evaluate("setTimeout(() => { const option = new Option('Later label', 'later'); document.querySelector('#status').add(option); }, 100)")
            await action(ActionStep(step_index=2,action_type='select_option',target='#status',value='later'))
            assert await page.locator('#status').input_value()=='later'
            result=await action(ActionStep(step_index=3,action_type='paginate_and_extract',target='#records',parameters={'next_selector':'#next','expected_count_selector':'#count'}))
            assert [r['Name'] for r in result['rows']]==['First customer','Second customer']
            assert result['expected_row_count']==2
            await browser.close()
    asyncio.run(run())
