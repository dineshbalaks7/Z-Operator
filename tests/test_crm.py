import io
from pathlib import Path
from types import SimpleNamespace
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from app.demo_crm.router import router
from app.demo_crm.service import CRMStore

def test_crm_flow(tmp_path):
    url='sqlite:///'+str(tmp_path/'crm.db')
    app=FastAPI(); app.state.settings=SimpleNamespace(database_url=url); app.include_router(router)
    with TestClient(app) as c:
        assert c.get('/demo-crm').status_code==200
        bad=c.post('/demo-crm/enquiries',data={'customer':'','email':'bad','subject':'x','mobile':'123'})
        assert bad.status_code==422 and 'ten-digit' in bad.text
        data=dict(customer='Dinesh Kumar',email='dinesh@example.com',subject='GST invoice export is not working',status='Pending',priority='High',city='Chennai',_token='unique')
        response=c.post('/demo-crm/enquiries',data=data)
        assert 'saved successfully' in response.text
        c.post('/demo-crm/enquiries',data=data)
        s=app.state.crm_store
        assert len(s.list())==41
        r=next(r for r in s.list() if r.get('_token')=='unique')
        assert CRMStore(url).get(r['id'])['email']=='dinesh@example.com'
        c.post('/demo-crm/enquiries/'+r['id']+'/edit',data={**data,'status':'Open'})
        assert s.get(r['id'])['status']=='Open'
        c.post('/demo-crm/enquiries/'+r['id']+'/notes',data={'note':'Called the customer'})
        assert s.get(r['id'])['history'][0]['text']=='Called the customer'
        params={'status':'Pending','city':'Chennai'}
        listing=c.get('/demo-crm/enquiries',params=params)
        exported=c.get('/demo-crm/reports',params={**params,'format':'xlsx'})
        count=int(exported.headers['X-Row-Count'])
        assert f'Showing {count} total record(s)' in listing.text
        assert load_workbook(io.BytesIO(exported.content)).active.max_row==count+1
        csv=c.get('/demo-crm/reports',params={**params,'format':'csv'})
        assert int(csv.headers['X-Row-Count'])==count
        assert c.post('/demo-crm/customers/new',data={'customer':'Test','email':'test@example.in','customer_type':'Business','gstin':'bad'}).status_code==422
        assert c.post('/demo-crm/customers/new',data={'customer':'Test','email':'test@example.in','customer_type':'Business'}).status_code==200

def test_browser_crm(tmp_path):
    import socket, threading, time
    import uvicorn
    from playwright.sync_api import sync_playwright
    app=FastAPI(); app.state.settings=SimpleNamespace(database_url='sqlite:///'+str(tmp_path/'browser.db')); app.include_router(router)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
    server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=port,log_level='error'))
    thread=threading.Thread(target=server.run,daemon=True); thread.start()
    try:
        for _ in range(100):
            if server.started: break
            time.sleep(.05)
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            page=browser.new_page()
            page.goto(f'http://127.0.0.1:{port}/demo-crm/enquiries/new')
            for key,value in dict(customer='Dinesh Kumar',email='dinesh@example.com',subject='GST invoice export is not working',city='Chennai').items(): page.locator('#'+key).fill(value)
            page.locator('#priority').select_option('High')
            page.get_by_role('button',name='Save Enquiry').click()
            page.get_by_role('status').wait_for()
            assert 'saved successfully' in page.get_by_role('status').inner_text()
            page.goto(f'http://127.0.0.1:{port}/demo-crm/enquiries')
            page.locator('#status-filter').select_option('Pending')
            page.locator('#city').fill('Chennai')
            page.get_by_role('button',name='Apply Filters').click()
            assert 'Dinesh Kumar' in page.locator('#enquiries-table').inner_text()
            with page.expect_download() as download:
                page.get_by_role('link',name='Export XLSX').click()
            assert load_workbook(io.BytesIO(Path(download.value.path()).read_bytes())).active.max_row>1
            page.set_viewport_size({'width':390,'height':844})
            page.goto(f'http://127.0.0.1:{port}/demo-crm')
            assert page.get_by_role('heading',name='Dashboard',exact=True).is_visible()
            browser.close()
    finally:
        server.should_exit=True; thread.join(5)

def test_demo_report_plan_city(test_settings):
    from app.planner.router import route_deterministically
    plan=route_deterministically('Retrieve all pending enquiries from Chennai and generate an Excel report.',target_url=None,settings=test_settings)
    assert 'city=Chennai' in plan.steps[0].target
    assert any(s.target=='select#status-filter' and s.value=='Pending' for s in plan.steps)
    assert any(s.action_type.value=='export_excel' for s in plan.steps)
