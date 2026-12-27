"""Deterministic browser actions executed inside a ManagedBrowserSession."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.browser.manager import ManagedBrowserSession
from app.browser.policy import enforce_no_auth_bypass, validate_destination_url
from app.core.exceptions import BrowserError, PolicyViolationError
from app.dom.extractor import extract_dom_snapshot
from app.schemas.plan import ActionStep, ActionType

_EXTRACT_TABLE_JS = """
(selector) => {
  const table = document.querySelector(selector || 'table');
  if (!table) return { found: false, headers: [], rows: [] };
  const rawHeaders = Array.from(table.querySelectorAll('thead th'))
    .map(th => (th.innerText || '').replace(/\\s+/g, ' ').trim());
  const usedHeaders = new Set();
  const headers = rawHeaders.map((label, index) => {
    const base = label || `col_${index + 1}`;
    let unique = base, suffix = 2;
    while (usedHeaders.has(unique)) unique = `${base}_${suffix++}`;
    usedHeaders.add(unique);
    return unique;
  });
  const rowEls = Array.from(table.querySelectorAll('tbody tr'));
  const effectiveRows = rowEls.length ? rowEls : Array.from(table.querySelectorAll('tr')).slice(headers.length ? 1 : 0);
  const EMPTY_STATE_RE = /^(?:no\\s+(?:matching\\s+)?(?:leads?|enquir(?:y|ies)|inquir(?:y|ies)|customers?|records?|results?|data|items?|entries|rows?|follow[- ]?ups?|quotations?|opportunities?)\\s+(?:found|available|match|to display|yet)\\b|no\\s+data\\b|nothing\\s+found\\b|no\\s+results\\b)/i;
  const rows = effectiveRows.map(tr => {
    const cellEls = Array.from(tr.querySelectorAll('td, th'));
    const cells = cellEls.map(td => (td.innerText || '').replace(/\\s+/g, ' ').trim());
    const nonEmptyCount = cells.filter(c => c !== '').length;
    if (nonEmptyCount === 0) return null;
    if (headers.length >= 2 && cellEls.length === 1) {
      const span = Number(cellEls[0].getAttribute('colspan') || 1);
      const onlyText = cells[0] || '';
      if (span >= 2 || EMPTY_STATE_RE.test(onlyText) || cellEls[0].querySelector('[data-testid="empty-state"], [role="status"]')) {
        return null;
      }
    }
    if (headers.length && cells.length) {
      const obj = {};
      headers.forEach((h, i) => { obj[h || `col_${i+1}`] = cells[i] ?? ''; });
      return obj;
    }
    const obj = {};
    cells.forEach((c, i) => { obj[`col_${i+1}`] = c; });
    return obj;
  }).filter(r => r && Object.values(r).some(v => String(v).trim() !== ''));
  return { found: true, headers, rows };
}
"""


async def execute_browser_action(
    session: ManagedBrowserSession,
    step: ActionStep,
    *,
    allowed_hosts: list[str],
    artifacts_dir: Path,
    task_id: str,
    redact_screenshots: bool = False,
) -> dict[str, Any]:
    """Execute one validated ActionStep deterministically and return structured result data."""
    page = session.page
    action = step.action_type
    resolved_target = session.resolve_target(step.target)

    if action == ActionType.NAVIGATE:
        url = validate_destination_url(str(step.target or ""), allowed_hosts)
        response = await page.goto(url, wait_until="domcontentloaded")
        # Validate final URL after redirects!
        final_url = page.url
        validate_destination_url(final_url, allowed_hosts)
        # Auto-sign in to local Z-CRM if its login screen is displayed (uses Z-CRM's demo UI button).
        if "127.0.0.1:5174" in final_url or "localhost:5174" in final_url:
            try:
                await page.wait_for_selector(
                    '[data-testid="login-form"], [data-testid="nav-enquiries"]',
                    timeout=5000,
                )
                login_btn = page.locator('[data-testid="demo-admin"]').first
                if await login_btn.count() > 0 and await login_btn.is_visible():
                    await login_btn.click()
                    await page.locator('[data-testid="login-submit"]').first.click()
                    await page.wait_for_selector('[data-testid="nav-enquiries"]', timeout=8000)
                    if "/enquiries" in url and "/enquiries" not in page.url:
                        await page.locator('[data-testid="nav-enquiries"]').first.click()
                        await page.wait_for_selector('[data-testid="enquiries-table"]', timeout=8000)
                    elif "/customers" in url and "/customers" not in page.url:
                        await page.locator('[data-testid="nav-customers"]').first.click()
                        await page.wait_for_selector('[data-testid="customers-table"]', timeout=8000)
                    elif "/leads" in url and "/leads" not in page.url:
                        await page.locator('[data-testid="nav-leads"]').first.click()
                        await page.wait_for_selector('[data-testid="leads-table"]', timeout=8000)
                    elif "/reports" in url and "/reports" not in page.url:
                        await page.locator('[data-testid="nav-reports"]').first.click()
                        await page.wait_for_selector('[data-testid="report-monthly_sales-xlsx"]', timeout=8000)
                    elif "/follow-ups" in url and "/follow-ups" not in page.url:
                        await page.locator('[data-testid="nav-follow-ups"]').first.click()
                        await page.wait_for_timeout(500)
                    final_url = page.url
            except Exception:
                pass
        snapshot = await extract_dom_snapshot(page)
        session.refresh_element_map(snapshot)
        enforce_no_auth_bypass(snapshot)
        return {
            "url": final_url,
            "status_code": response.status if response else None,
            "title": snapshot.title,
        }

    if action == ActionType.CLICK:
        if not resolved_target:
            raise BrowserError("CLICK action requires a target selector or element ref.")
        locator = page.locator(resolved_target).first
        await locator.click()
        await page.wait_for_load_state("domcontentloaded")
        # Validate URL in case click caused redirect
        validate_destination_url(page.url, allowed_hosts)
        snapshot = await extract_dom_snapshot(page)
        session.refresh_element_map(snapshot)
        enforce_no_auth_bypass(snapshot)
        return {"clicked": resolved_target, "url": page.url}

    if action == ActionType.TYPE:
        if not resolved_target:
            raise BrowserError("TYPE action requires a target selector or element ref.")
        locator = page.locator(resolved_target).first
        await locator.fill(str(step.value or ""))
        return {"typed_into": resolved_target, "length": len(str(step.value or ""))}

    if action == ActionType.FILL_FORM:
        if not isinstance(step.value, dict):
            raise BrowserError("FILL_FORM requires step.value to be a mapping of selector -> value.")
        filled: list[str] = []
        for field_target, field_value in step.value.items():
            sel = session.resolve_target(field_target) or field_target
            await page.locator(sel).first.fill(str(field_value))
            filled.append(sel)
        return {"filled_fields": filled}

    if action == ActionType.SELECT_OPTION:
        if not resolved_target:
            raise BrowserError("SELECT_OPTION requires a target select element.")
        val = str(step.value or "")
        locator = page.locator(resolved_target).first
        tag_name = await locator.evaluate("el => el.tagName.toLowerCase()")
        if tag_name == "select":
            # Resolve the observed option first; a value/label mismatch should not
            # consume the full Playwright timeout before attempting the other form.
            options = await locator.evaluate("el => Array.from(el.options, o => ({label: o.label, value: o.value}))")
            normalized = ' '.join(val.split())
            match = next((o for o in options if ' '.join(o['label'].split()) == normalized), None)
            match = match or next((o for o in options if o['value'] == val), None)
            if match:
                await locator.select_option(value=match['value'])
            else:
                # Wait for either form when options arrive asynchronously.
                handle = await locator.element_handle()
                await page.wait_for_function(
                    "({el, wanted}) => Array.from(el.options).some(o => o.label.trim().replace(/\\s+/g, ' ') === wanted.trim().replace(/\\s+/g, ' ') || o.value === wanted)",
                    arg={"el": handle, "wanted": val},
                )
                selected_value = await locator.evaluate(
                    "(el, wanted) => { const options = Array.from(el.options); return (options.find(o => o.label.trim().replace(/\\s+/g, ' ') === wanted.trim().replace(/\\s+/g, ' ')) || options.find(o => o.value === wanted)).value; }", val,
                )
                await locator.select_option(value=selected_value)

        else:
            # Support custom accessible listbox dropdowns (e.g. Z-CRM Liquid Glass <Select>)
            expanded = await locator.get_attribute("aria-expanded")
            if expanded != "true":
                await locator.click()
            # Match complete labels or values across all accessible option tags.
            # Pass values as data so quotes cannot become invalid CSS selectors.
            await page.wait_for_function("""wanted => {
                const norm = value => String(value || '').trim().replace(/\\s+/g, ' ').toLowerCase();
                return Array.from(document.querySelectorAll('[role="option"]')).some(el =>
                    el.getClientRects().length && (norm(el.innerText) === norm(wanted) ||
                    norm(el.getAttribute('data-value')) === norm(wanted)));
            }""", arg=val, timeout=3000)
            options = page.get_by_role('option')
            observed = await options.evaluate_all("els => els.map(el => ({label: el.innerText, value: el.getAttribute('data-value')}))")
            normalize = lambda text: ' '.join(str(text or '').split()).casefold()
            matches = [index for index, option in enumerate(observed)
                       if normalize(val) in {normalize(option['label']), normalize(option['value'])}]
            if len(matches) != 1:
                raise BrowserError(f"Dropdown option '{val}' is missing or ambiguous.")
            await options.nth(matches[0]).click()
            await page.wait_for_timeout(180)
        return {"selected": val, "target": resolved_target}

    if action == ActionType.SCROLL:
        direction = str(step.value or "down").lower()
        delta = 600 if direction == "down" else -600
        await page.evaluate(f"window.scrollBy(0, {delta})")
        return {"scrolled": direction}

    if action == ActionType.NEW_TAB:
        url = validate_destination_url(str(step.target or ""), allowed_hosts)
        new_page = await session.context.new_page()
        await new_page.goto(url, wait_until="domcontentloaded")
        validate_destination_url(new_page.url, allowed_hosts)
        session.page = new_page
        snapshot = await extract_dom_snapshot(new_page)
        session.refresh_element_map(snapshot)
        return {"url": new_page.url, "tab_count": len(session.context.pages)}

    if action == ActionType.SWITCH_TAB:
        pages = session.context.pages
        tab_index = int(step.value or 0)
        if tab_index < 0 or tab_index >= len(pages):
            raise BrowserError(f"Tab index {tab_index} out of range (0..{len(pages)-1}).")
        session.page = pages[tab_index]
        await session.page.bring_to_front()
        validate_destination_url(session.page.url, allowed_hosts)
        snapshot = await extract_dom_snapshot(session.page)
        session.refresh_element_map(snapshot)
        return {"active_tab": tab_index, "url": session.page.url}

    if action == ActionType.CLOSE_TAB:
        pages = session.context.pages
        if len(pages) <= 1:
            raise BrowserError("Cannot close the last open browser tab.")
        await page.close()
        session.page = session.context.pages[-1]
        snapshot = await extract_dom_snapshot(session.page)
        session.refresh_element_map(snapshot)
        return {"tab_count": len(session.context.pages), "url": session.page.url}

    if action == ActionType.WAIT:
        ms = min(max(int(step.value or 500), 100), 10000)
        await page.wait_for_timeout(ms)
        return {"waited_ms": ms}

    if action == ActionType.VERIFY_TEXT:
        expected = str(step.value or "")
        body_text = await page.inner_text("body")
        found = expected.lower() in body_text.lower()
        if not found:
            raise BrowserError(f"Expected text '{expected}' not found on page {page.url}.")
        return {"verified_text": expected, "url": page.url}

    if action == ActionType.SCREENSHOT:
        label = re.sub(r"[^a-zA-Z0-9_\-]", "_", str(step.parameters.get("label") or f"step_{step.step_index}"))
        task_dir = artifacts_dir / task_id
        task_dir.mkdir(parents=True, exist_ok=True)
        file_path = task_dir / f"{label}.png"
        mask_locators = []
        if redact_screenshots:
            mask_locators = [
                page.locator('input[type="password"]'),
                page.locator('[data-sensitive="true"]'),
            ]
        await page.screenshot(path=str(file_path), full_page=False, mask=mask_locators)
        return {
            "screenshot_path": str(file_path),
            "label": label,
            "source_url": page.url,
            "redacted": redact_screenshots,
        }

    if action == ActionType.EXTRACT_TABLE:
        table_sel = resolved_target or "table"
        data = await page.evaluate(_EXTRACT_TABLE_JS, table_sel)
        if data.get('found') is False:
            raise BrowserError('Configured extraction table was not found.')
        return {
            "source_url": page.url,
            "headers": data.get("headers", []),
            "rows": data.get("rows", []),
            "pages_visited": 1,
            "expected_row_count": None,
        }

    if action == ActionType.PAGINATE_AND_EXTRACT:
        table_sel = resolved_target or "table"
        next_sel = step.parameters.get("next_selector") or 'a[rel="next"], button:has-text("Next"), a:has-text("Next")'
        expected_sel = step.parameters.get("expected_count_selector")
        max_pages = min(int(step.parameters.get("max_pages", 20)), 50)

        all_rows: list[dict[str, Any]] = []
        headers: list[str] = []
        pages_visited = 0
        expected_count: int | None = None
        seen_signatures: set[str] = set()
        pagination_complete = False

        for _ in range(max_pages):
            current_url = page.url
            validate_destination_url(current_url, allowed_hosts)
            pages_visited += 1

            if expected_count is None and expected_sel:
                try:
                    el = page.locator(expected_sel).first
                    if await el.count() > 0:
                        txt = await el.inner_text()
                        match = re.search(r"(\d+)", txt)
                        if match:
                            expected_count = int(match.group(1))
                except Exception:
                    pass

            data = await page.evaluate(_EXTRACT_TABLE_JS, table_sel)
            if data.get('found') is False:
                raise BrowserError('Configured extraction table was not found during pagination.')
            page_rows = data.get("rows", [])
            sig = repr(page_rows[:2]) if page_rows else f"empty:{current_url}:{pages_visited}"
            if sig in seen_signatures:
                break
            seen_signatures.add(sig)
            if not headers and data.get("headers"):
                headers = data["headers"]
            all_rows.extend(page_rows)

            next_btn = page.locator(next_sel).first
            if await next_btn.count() == 0:
                pagination_complete = True
                break
            disabled_attr = await next_btn.get_attribute("disabled")
            aria_disabled = await next_btn.get_attribute("aria-disabled")
            if disabled_attr is not None or aria_disabled == "true":
                pagination_complete = True
                break
            previous_text = await page.locator(table_sel).first.inner_text()
            await next_btn.click()
            await page.wait_for_function(
                "({selector, before}) => { const table = document.querySelector(selector); return !!table && Array.from(table.querySelectorAll('tbody tr')).some(row => row.innerText.trim()) && table.innerText !== before; }",
                arg={"selector": table_sel, "before": previous_text},
            )
            validate_destination_url(page.url, allowed_hosts)

        snapshot = await extract_dom_snapshot(page)
        session.refresh_element_map(snapshot)
        return {
            "source_url": page.url,
            "headers": headers,
            "rows": all_rows,
            "pages_visited": pages_visited,
            "pagination_complete": pagination_complete,
            "expected_row_count": expected_count,
        }

    if action in {ActionType.SUBMIT, ActionType.DELETE, ActionType.SEND_COMMUNICATION}:
        if not resolved_target:
            raise PolicyViolationError(f"Action '{action.value}' requires an explicit target selector.")
        await page.locator(resolved_target).first.click()
        await page.wait_for_load_state("domcontentloaded")
        validate_destination_url(page.url, allowed_hosts)
        snapshot = await extract_dom_snapshot(page)
        session.refresh_element_map(snapshot)
        return {"executed": action.value, "target": resolved_target, "url": page.url}

    raise BrowserError(f"Unsupported browser action type: '{action}'.")
