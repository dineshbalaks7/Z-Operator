"""Observed CRM headers and dropdown labels must survive browser automation."""

import pytest

from app.planner.router import route_deterministically


@pytest.mark.parametrize('instruction', [
    'Show pending or resolved enquiries',
    'Show open or pending enquiries',
    'Show pending and open enquiries',
])
def test_status_unions_do_not_silently_apply_one_filter(test_settings, instruction):
    assert route_deterministically(instruction, target_url='http://localhost:5174/enquiries', settings=test_settings) is None


def test_spending_does_not_become_pending_filter(test_settings):
    plan = route_deterministically('Show all spending records', target_url='http://localhost:5174/enquiries', settings=test_settings)
    assert plan.intent.parameters['status_filter'] is None


@pytest.mark.asyncio
async def test_duplicate_headers_and_exact_custom_dropdown_options(tmp_path):
    from playwright.async_api import async_playwright
    from app.browser.actions import execute_browser_action
    from app.browser.manager import ManagedBrowserSession
    from app.schemas.plan import ActionStep

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            context = await browser.new_context()
            page = await context.new_page()
            await page.route('http://localhost/compatibility', lambda route: route.fulfill(content_type='text/html', body='''
                <button id="filter" aria-expanded="false" onclick="this.setAttribute('aria-expanded','true')">Status</button>
                <div role="option" data-value="open-archived" onclick="document.querySelector('#result').textContent=this.dataset.value">Open archived</div>
                <div role="option" data-value="open" onclick="document.querySelector('#result').textContent=this.dataset.value">Open</div>
                <div role="option" data-value="quoted" onclick="document.querySelector('#result').textContent=this.dataset.value">Owner's "priority"</div>
                <p id="result"></p>
                <table id="records"><thead><tr><th></th><th>VALUE</th><th>VALUE</th><th></th></tr></thead>
                <tbody><tr><td>Selected</td><td>10</td><td>20</td><td>View</td></tr></tbody></table>
            '''))
            await page.goto('http://localhost/compatibility')
            session = ManagedBrowserSession(session_id='compatibility', user_id='user-a', headless=True,
                persistent=False, context=context, page=page)
            async def action(kind, target, value=None):
                return await execute_browser_action(session, ActionStep(step_index=0, action_type=kind,
                    target=target, value=value), allowed_hosts=['localhost'], artifacts_dir=tmp_path, task_id='compatibility')
            await action('select_option', '#filter', 'Open')
            assert await page.locator('#result').inner_text() == 'open'
            await action('select_option', '#filter', 'Owner\'s "priority"')
            assert await page.locator('#result').inner_text() == 'quoted'
            await action('select_option', '#filter', 'open-archived')
            assert await page.locator('#result').inner_text() == 'open-archived'
            result = await action('extract_table', '#records')
            assert result['headers'] == ['col_1', 'VALUE', 'VALUE_2', 'col_4']
            assert result['rows'] == [{'col_1': 'Selected', 'VALUE': '10', 'VALUE_2': '20', 'col_4': 'View'}]
        finally:
            await browser.close()
