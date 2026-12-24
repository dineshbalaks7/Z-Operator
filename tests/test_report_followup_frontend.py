"""Send follow-ups must bind the attachment to this conversation, never the global newest report."""

import json
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.async_api import async_playwright, expect


@pytest.mark.asyncio
@pytest.mark.parametrize('channel', ['email', 'whatsapp', 'telegram'])
@pytest.mark.parametrize('existing_report', [True, False])
async def test_followup_uses_current_task_report(channel, existing_report):
    dist = Path(__file__).resolve().parents[1] / 'frontend' / 'dist'
    if not (dist / 'index.html').exists():
        pytest.skip('Build frontend first.')
    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(SimpleHTTPRequestHandler, directory=str(dist)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    task = dict(id='current-task', user_id='user-a', status='completed', instruction='Get the top 5 enquiries by amount',
                created_at='2026-12-24T00:00:00Z', verification_json={'verified': True},
                llm_usage={'calls_used': 0, 'tokens_used': 0, 'max_calls': 10}, plan_json={'planner_source': 'deterministic'})
    conversation = dict(id='current-conversation', title='Current ranking', created_at='2026-12-24T00:00:00Z')
    report = dict(id='current-report', task_id=task['id'], name='Current top five')
    created, previews, telegram, generic_tasks = [], [], [], []
    async def handler(route):
        req = route.request
        parsed = urlsplit(req.url)
        if parsed.hostname != '127.0.0.1':
            await route.abort()
            return
        body = None
        if parsed.path == '/api/v1/conversations':
            body = [conversation]
        elif parsed.path == '/api/v1/conversations/current-conversation':
            body = {**conversation, 'messages': [dict(id='current-message', conversation_id=conversation['id'],
                role='assistant', content='Found 5 enquiries', task_id=task['id'], task=task, created_at=task['created_at'])]}
        elif parsed.path.endswith('/review'):
            body = dict(task=task, actions=[], approvals=[], screenshots=[], extractions=[], llm_logs=[])
        elif parsed.path == '/api/v1/reports':
            body = [dict(id='unrelated-newest', task_id='other-conversation-task', name='Wrong report')]
            if existing_report:
                body.append(report)
        elif parsed.path == '/api/v1/reports/from-task':
            created.append(req.post_data_json)
            body = report
        elif parsed.path == '/api/v1/deliveries/preview':
            previews.append(req.post_data_json)
            body = dict(id='preview', status='pending_approval')
        elif parsed.path == '/api/v1/telegram/send-report':
            telegram.append(req.post_data_json)
            body = dict(ok=True, report_name=report['name'], chat_id='mock-chat')
        elif parsed.path.endswith('/messages') or (parsed.path == '/api/v1/tasks' and req.method == 'POST'):
            generic_tasks.append(req.post_data_json)
            await route.fulfill(status=500, content_type='application/json', body='{"message":"Unexpected generic task"}')
            return
        elif parsed.path == '/health':
            body = {'status': 'ok'}
        elif parsed.path.startswith('/api/'):
            body = []
        if body is None:
            await route.continue_()
        else:
            await route.fulfill(status=200, content_type='application/json', body=json.dumps(body))
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page(viewport={'width': 1440, 'height': 1100})
            await page.route('**/*', handler)
            await page.add_init_script('''
                localStorage.setItem('zop_api_key','mock-key');
                localStorage.setItem('zop_team_contacts', JSON.stringify([
                    {name:'Unrelated contact', role:'', email:'wrong@example.com', whatsapp:'+919999999999'},
                    {name:'Founder Name', role:'Founder', email:'founder@example.com', whatsapp:'+918888888888'}
                ]));
            ''')
            await page.goto(f'http://127.0.0.1:{server.server_port}/')
            await expect(page.get_by_text('Found 5 enquiries', exact=True)).to_be_visible()
            command = 'Send this report to Telegram' if channel == 'telegram' else 'Send this report to founder' + (' on WhatsApp' if channel == 'whatsapp' else '')
            await page.locator('textarea').fill(command)
            await page.get_by_role('button', name='Run instruction', exact=True).click()
            await expect(page.get_by_text('Current top five', exact=False).first).to_be_visible()
            sent = telegram if channel == 'telegram' else previews
            assert len(sent) == 1 and sent[0]['report_id'] == 'current-report'
            if channel != 'telegram':
                assert sent[0]['task_id'] == 'current-task'
                assert sent[0]['channel'] == channel
                assert sent[0]['recipients'] == (['+918888888888'] if channel == 'whatsapp' else ['founder@example.com'])
            assert len(created) == (0 if existing_report else 1)
            if created:
                assert created[0]['task_id'] == 'current-task'
            assert generic_tasks == []
            # Starting a new conversation must clear the old attachment source.
            await page.get_by_role('button', name='New chat', exact=True).click()
            await page.locator('textarea').fill(command)
            await page.get_by_role('button', name='Run instruction', exact=True).click()
            await expect(page.get_by_text('There is no completed report in this conversation.', exact=False)).to_be_visible()
            assert len(sent) == 1
            await browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)
