"""Built frontend interaction test with mocked microphone and HTTP APIs."""
import asyncio
import json
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
import pytest
from playwright.async_api import async_playwright, expect


@pytest.mark.asyncio
async def test_dictation_cleanup_preview_requires_review_before_execution():
    dist = Path(__file__).resolve().parents[1] / 'frontend' / 'dist'
    if not (dist / 'index.html').exists():
        pytest.skip('Build the frontend before running the voice cleanup browser integration test.')
    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(SimpleHTTPRequestHandler, directory=str(dist)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    clean_requests, task_requests, task_records = [], [], []
    raw = 'um Open CRM and add name Arun email arun@gmail.com subject Outage status Open no Pending'
    cleaned = 'Open CRM and add customer named Arun with email arun@gmail.com and subject Outage and status Pending.'
    delayed = asyncio.Event()
    async def handler(route):
        request = route.request
        parsed = urlsplit(request.url)
        if parsed.hostname != '127.0.0.1':
            await route.abort()
            return
        body = None
        if parsed.path == '/api/v1/instructions/clean':
            clean_requests.append(request.post_data_json)
            if len(clean_requests) in {2, 3}:
                await delayed.wait()
            body = dict(cleaned_instruction=cleaned, needs_clarification=False, missing_fields=[], clarification_question=None)
        elif parsed.path == '/api/v1/tasks' and request.method == 'POST':
            task_requests.append(request.post_data_json)
            body = dict(id='reviewed-task', status='completed', instruction=request.post_data_json['instruction'],
                user_id='user-a', created_at='2026-12-23T00:00:00Z', verification_json={'verified': True}, llm_usage={'calls_used': 0, 'tokens_used': 0})
            task_records.append(body)
        elif parsed.path == '/api/v1/tasks':
            body = task_records
        elif parsed.path.endswith('/review'):
            body = dict(task=dict(id='reviewed-task', status='completed', instruction=cleaned,
                created_at='2026-12-23T00:00:00Z', llm_usage={'calls_used': 0, 'tokens_used': 0}),
                actions=[], approvals=[], screenshots=[], extractions=[], llm_logs=[])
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
                localStorage.setItem('zop_api_key', 'mock-key');
                window.SpeechRecognition = class {
                    constructor() { window.mockSpeech = this; }
                    start() {}
                    stop() { this.onend?.(); }
                    abort() {}
                };
                window.sayFinal = text => {
                    const result = [{ transcript: text, confidence: 0.9 }];
                    result.isFinal = true;
                    window.mockSpeech.onresult({ results: [result] });
                };
            ''')
            await page.goto(f'http://127.0.0.1:{server.server_port}/')
            await page.get_by_role('button', name='Start voice input', exact=True).click()
            await page.evaluate('(text) => window.sayFinal(text)', raw)
            await page.get_by_role('button', name='Stop voice input', exact=True).click()
            preview = page.get_by_label('Cleaned instruction preview')
            await expect(preview).to_be_visible()
            await expect(preview).to_contain_text(cleaned)
            await expect(page.get_by_role('button', name='Run instruction', exact=True)).to_be_disabled()
            assert not task_requests and clean_requests[0]['transcript'] == raw
            await page.get_by_role('button', name='Use cleaned text', exact=True).click()
            await expect(page.locator('textarea')).to_have_value(cleaned)
            await page.get_by_role('button', name='Run instruction', exact=True).click()
            await expect(page.get_by_text('Task completed', exact=True).first).to_be_visible()
            assert task_requests[0]['instruction'] == cleaned and len(task_requests) == 1
            # Cancelled cleanup must not replace an editable draft when a delayed response arrives.
            await page.get_by_role('button', name='Start voice input', exact=True).click()
            await page.evaluate('(text) => window.sayFinal(text)', raw)
            await page.get_by_role('button', name='Stop voice input', exact=True).click()
            await expect(page.get_by_text('Cleaning your instruction...', exact=False)).to_be_visible()
            await page.get_by_role('button', name='Keep original', exact=True).click()
            await page.locator('textarea').fill('My manually edited instruction')
            delayed.set()
            await expect(preview).not_to_be_visible()
            await expect(page.locator('textarea')).to_have_value('My manually edited instruction')
            assert len(task_requests) == 1
            # New conversation clears drafts/context even when history returns the old task.
            await page.get_by_role('button', name='New conversation', exact=True).click()
            await expect(page.get_by_text('What would you like automated?', exact=True)).to_be_visible()
            await expect(page.locator('textarea')).to_have_value('')
            assert len(task_records) == 1
            # A late cleanup result belongs to the old conversation, never the new draft.
            delayed.clear()
            await page.get_by_role('button', name='Start voice input', exact=True).click()
            await page.evaluate('(text) => window.sayFinal(text)', raw)
            await page.get_by_role('button', name='Stop voice input', exact=True).click()
            await expect(page.get_by_text('Cleaning your instruction...', exact=False)).to_be_visible()
            await page.get_by_role('button', name='New conversation', exact=True).click()
            await expect(page.locator('textarea')).to_have_value('')
            await page.locator('textarea').fill('Fresh conversation instruction')
            delayed.set()
            await expect(preview).not_to_be_visible()
            await expect(page.locator('textarea')).to_have_value('Fresh conversation instruction')
            assert len(task_requests) == 1
            await browser.close()
    finally:
        delayed.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['typed', 'voice'])
async def test_enquiry_fields_are_editable_validated_and_sent_as_reviewed_values(mode):
    dist = Path(__file__).resolve().parents[1] / 'frontend' / 'dist'
    if not (dist / 'index.html').exists():
        pytest.skip('Build the frontend before the structured review test.')
    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(SimpleHTTPRequestHandler, directory=str(dist)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    submitted, extracted = [], []
    original = 'Open CRM and create enquiry for Dinesh with dinesh@gmail.com about extraction not working.'
    async def handler(route):
        request = route.request
        parsed = urlsplit(request.url)
        if parsed.hostname != '127.0.0.1':
            await route.abort()
            return
        body = None
        if parsed.path == '/api/v1/instructions/clean':
            extracted.append(request.post_data_json)
            # Wrongly mapped values deliberately remain visible and editable for review.
            body = dict(cleaned_instruction=original, needs_clarification=False, missing_fields=[],
                clarification_question=None, defaulted_fields=['status'], enquiry_fields={
                    'customer': 'Dinesh', 'email': 'extraction not working', 'subject': 'dinesh@gmail.com', 'status': 'Pending'})
        elif parsed.path == '/api/v1/tasks' and request.method == 'POST':
            submitted.append(request.post_data_json)
            body = dict(id='structured-task', status='awaiting_approval', instruction=request.post_data_json['instruction'],
                created_at='2026-12-23T00:00:00Z', llm_usage={'calls_used': 0, 'tokens_used': 0})
        elif parsed.path.endswith('/review'):
            body = dict(task=dict(id='structured-task', status='awaiting_approval', instruction=submitted[0]['instruction'],
                created_at='2026-12-23T00:00:00Z', llm_usage={'calls_used': 0, 'tokens_used': 0}),
                actions=[], approvals=[], screenshots=[], extractions=[], llm_logs=[])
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
                localStorage.setItem('zop_api_key', 'mock-key');
                window.SpeechRecognition = class {
                    constructor() { window.mockSpeech = this; }
                    start() {}
                    stop() { this.onend?.(); }
                    abort() {}
                };
                window.sayFinal = text => {
                    const result = [{ transcript: text }]; result.isFinal = true;
                    window.mockSpeech.onresult({ results: [result] });
                };
            ''')
            await page.goto(f'http://127.0.0.1:{server.server_port}/')
            if mode == 'typed':
                await page.locator('textarea').fill(original)
                await page.get_by_role('button', name='Run instruction', exact=True).click()
                await expect(page.get_by_text('Approval required', exact=True).first).to_be_visible()
                assert len(submitted) == 1 and extracted == []
                assert submitted[0]['instruction'] == original
                assert 'enquiry_fields' not in submitted[0]
                await expect(page.get_by_role('form', name='Review enquiry details', exact=True)).not_to_be_visible()
                await expect(page.get_by_role('button', name='Review details', exact=True)).not_to_be_visible()
                await browser.close()
                return
            else:
                await page.get_by_role('button', name='Start voice input', exact=True).click()
                await page.evaluate('(text) => window.sayFinal(text)', original)
                await page.get_by_role('button', name='Stop voice input', exact=True).click()
            form = page.get_by_role('form', name='Review enquiry details', exact=True)
            await expect(form).to_be_visible()
            await expect(page.get_by_label('Voice review response').get_by_role('form', name='Review enquiry details')).to_be_visible()
            assert await page.get_by_label('Message input', exact=True).get_by_role('form').count() == 0
            assert submitted == [] and len(extracted) == 1
            await expect(form.get_by_label('Name', exact=True)).to_have_value('Dinesh')
            await expect(form.get_by_label('Email', exact=True)).to_have_value('extraction not working')
            await expect(form.get_by_role('button', name='Confirm details', exact=True)).to_be_disabled()
            await expect(page.get_by_role('button', name='Run instruction', exact=True)).to_be_disabled()
            await form.get_by_label('Name', exact=True).fill('Dinesh and Sons')
            await form.get_by_label('Email', exact=True).fill('corrected@gmail.com')
            await form.get_by_label('Subject', exact=True).fill('Name and status are not working; check email.')
            await form.get_by_label('Status', exact=True).select_option('Resolved')
            await form.get_by_role('button', name='Confirm details', exact=True).click()
            assert submitted == []
            await expect(page.get_by_text('Details confirmed. Press Send to open the CRM.', exact=True)).to_be_visible()
            # Editing a confirmed form retains each reviewed value without another LLM request.
            await page.get_by_role('button', name='Edit details', exact=True).click()
            await expect(form.get_by_label('Email', exact=True)).to_have_value('corrected@gmail.com')
            await form.get_by_role('button', name='Confirm details', exact=True).click()
            await page.get_by_role('button', name='Run instruction', exact=True).click()
            await expect(page.get_by_text('Approval required', exact=True).first).to_be_visible()
            assert submitted[0]['enquiry_fields'] == dict(customer='Dinesh and Sons', email='corrected@gmail.com',
                subject='Name and status are not working; check email.', status='Resolved')
            assert len(extracted) == 1 and len(submitted) == 1
            await browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.asyncio
async def test_report_source_options_are_compact_and_only_request_extraction_tasks():
    dist=Path(__file__).resolve().parents[1]/'frontend'/'dist'
    if not (dist/'index.html').exists():
        pytest.skip('Build frontend first.')
    server=ThreadingHTTPServer(('127.0.0.1',0),partial(SimpleHTTPRequestHandler,directory=str(dist)))
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    instruction='Retrieve customer enquiries from the CRM. ' + 'Long instruction detail ' * 35
    tasks=[dict(id='aaaa1111-source',instruction=instruction,status='completed',created_at='2026-12-23T00:00:00Z'),
           dict(id='bbbb2222-source',instruction=instruction+' Second extraction.',status='completed',created_at='2026-12-23T01:00:00Z')]
    source_queries=[]; generated=[]
    async def handler(route):
        req=route.request;parsed=urlsplit(req.url)
        if parsed.hostname!='127.0.0.1':
            await route.abort();return
        body=None
        if parsed.path=='/api/v1/tasks':
            if 'has_extraction=true' in parsed.query:
                source_queries.append(parsed.query);body=tasks
            else: body=[]
        elif parsed.path=='/api/v1/reports/from-task':
            generated.append(req.post_data_json);body={}
        elif parsed.path=='/health':body={'status':'ok'}
        elif parsed.path.startswith('/api/'):body=[]
        if body is None:await route.continue_()
        else:await route.fulfill(status=200,content_type='application/json',body=json.dumps(body))
    try:
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(headless=True)
            page=await browser.new_page(viewport={'width':1400,'height':1000})
            await page.add_init_script("localStorage.setItem('zop_api_key','mock-key')")
            await page.route('**/*',handler)
            await page.goto(f'http://127.0.0.1:{server.server_port}/')
            await page.get_by_role('button',name='Report Studio',exact=True).click()
            await page.get_by_role('button',name='Generate Report',exact=True).click()
            source=page.get_by_label('Source Task',exact=True)
            await expect(source).to_have_value(tasks[0]['id'])
            labels=await source.locator('option').all_text_contents()
            assert len(labels)==3 and all(len(label)<55 for label in labels)
            assert 'aaaa1111' in labels[1] and 'bbbb2222' in labels[2]
            await source.select_option(tasks[1]['id'])
            summary=page.get_by_label('Selected source task')
            await expect(summary).to_contain_text(tasks[1]['instruction'])
            assert await summary.evaluate('(el)=>el.scrollWidth <= el.clientWidth')
            await page.get_by_role('dialog',name='Generate Report',exact=True).get_by_role('button',name='Generate',exact=True).click()
            await expect(page.get_by_text('Report generated',exact=True)).to_be_visible()
            assert generated[0]['task_id']==tasks[1]['id'] and source_queries
            await browser.close()
    finally:
        server.shutdown();server.server_close();thread.join(timeout=5)
