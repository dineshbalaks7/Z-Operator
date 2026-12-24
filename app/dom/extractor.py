"""Deterministic DOM + Accessibility interactive element extractor."""

from __future__ import annotations

from typing import Any

from app.core.security import canonical_hash
from app.dom.sanitizer import is_sensitive_field, sanitize_webpage_text
from app.schemas.dom import DOMSnapshot, InteractiveElement, TableSummary

_EXTRACT_DOM_JS = """
() => {
  const isVisible = (el) => {
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') === 0) {
      return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };

  const getLabel = (el) => {
    if (el.getAttribute('aria-label')) return el.getAttribute('aria-label').trim();
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl && lbl.innerText) return lbl.innerText.trim();
    }
    if (el.getAttribute('placeholder')) return el.getAttribute('placeholder').trim();
    if (el.innerText) return el.innerText.replace(/\\s+/g, ' ').trim().slice(0, 80);
    if (el.name) return el.name.trim();
    return '';
  };

  const buildSelector = (el) => {
    if (el.getAttribute('data-testid')) return { selector: `[data-testid="${el.getAttribute('data-testid')}"]`, strategy: 'testid' };
    if (el.id) return { selector: `#${CSS.escape(el.id)}`, strategy: 'id' };
    if (el.getAttribute('aria-label')) return { selector: `${el.tagName.toLowerCase()}[aria-label="${el.getAttribute('aria-label')}"]`, strategy: 'role' };
    if (el.name) return { selector: `${el.tagName.toLowerCase()}[name="${el.name}"]`, strategy: 'css' };
    const idx = Array.from(document.querySelectorAll(el.tagName)).indexOf(el) + 1;
    return { selector: `${el.tagName.toLowerCase()}:nth-of-type(${idx})`, strategy: 'css' };
  };

  const interactiveSelector = 'a[href], button, input, select, textarea, [role="button"], [role="link"]';
  const rawEls = Array.from(document.querySelectorAll(interactiveSelector)).filter(isVisible).slice(0, 80);

  const elements = rawEls.map((el, i) => {
    const tag = el.tagName.toLowerCase();
    const sel = buildSelector(el);
    const options = tag === 'select'
      ? Array.from(el.options || []).map(o => (o.text || o.value || '').trim()).filter(Boolean).slice(0, 20)
      : [];
    const inputType = el.getAttribute('type') || (tag === 'input' ? 'text' : null);
    return {
      ref_id: `e${i + 1}`,
      tag,
      role: el.getAttribute('role') || (tag === 'a' ? 'link' : tag === 'button' ? 'button' : null),
      name: getLabel(el),
      input_type: inputType,
      element_id: el.id || null,
      selector: sel.selector,
      locator_strategy: sel.strategy,
      value: inputType === 'password' ? null : (el.value ? String(el.value).slice(0, 60) : null),
      disabled: !!el.disabled,
      href: el.getAttribute('href') || null,
      options,
    };
  });

  const tables = Array.from(document.querySelectorAll('table')).filter(isVisible).slice(0, 10).map((tbl, i) => {
    const headers = Array.from(tbl.querySelectorAll('thead th, tr:first-child th'))
      .map(th => (th.innerText || '').replace(/\\s+/g, ' ').trim())
      .filter(Boolean);
    const bodyRows = tbl.querySelectorAll('tbody tr').length || Math.max(0, tbl.querySelectorAll('tr').length - (headers.length ? 1 : 0));
    const sel = buildSelector(tbl);
    return {
      ref_id: `t${i + 1}`,
      selector: sel.selector,
      headers,
      row_count: bodyRows,
    };
  });

  // Remove script/style/noscript text from visible excerpt
  const bodyClone = document.body ? document.body.cloneNode(true) : null;
  if (bodyClone) {
    bodyClone.querySelectorAll('script, style, noscript, svg, template').forEach(n => n.remove());
  }
  const visibleText = bodyClone ? (bodyClone.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 1500) : '';
  const bodyLower = visibleText.toLowerCase();

  const hasCaptcha = !!document.querySelector('[class*="captcha" i], [id*="captcha" i], iframe[src*="recaptcha" i], iframe[src*="hcaptcha" i]')
    || bodyLower.includes('verify you are human') || bodyLower.includes('enter the captcha');
  const hasMfa = !!document.querySelector('input[autocomplete="one-time-code"], input[name*="otp" i], input[name*="mfa" i]')
    || bodyLower.includes('two-factor authentication') || bodyLower.includes('verification code');
  const hasLogin = !!document.querySelector('input[type="password"]');

  return {
    url: window.location.href,
    title: document.title || '',
    elements,
    tables,
    visible_text: visibleText,
    has_captcha: hasCaptcha,
    has_mfa: hasMfa,
    has_login: hasLogin,
  };
}
"""


async def extract_dom_snapshot(page: Any) -> DOMSnapshot:
    """Analyze the current Playwright page deterministically and return a compact DOMSnapshot."""
    raw = await page.evaluate(_EXTRACT_DOM_JS)
    return build_snapshot_from_raw(raw)


def build_snapshot_from_raw(raw: dict[str, Any]) -> DOMSnapshot:
    """Convert raw extracted DOM dictionary into a sanitized DOMSnapshot (easy to unit-test)."""
    elements: list[InteractiveElement] = []
    pagination_next_ref: str | None = None
    all_warnings: list[str] = []

    for item in raw.get("elements", []):
        sensitive = is_sensitive_field(
            item.get("tag", ""),
            item.get("input_type"),
            item.get("name"),
            item.get("element_id"),
        )
        safe_name, name_warnings = sanitize_webpage_text(item.get("name") or "", max_len=80)
        all_warnings.extend(name_warnings)

        val = None
        if not sensitive and item.get("value"):
            val, _ = sanitize_webpage_text(str(item["value"]), max_len=60)
        elif sensitive:
            val = "[REDACTED]"

        el = InteractiveElement(
            ref_id=item["ref_id"],
            tag=item["tag"],
            role=item.get("role"),
            name=safe_name or None,
            input_type=item.get("input_type"),
            selector=item["selector"],
            locator_strategy=item.get("locator_strategy", "css"),
            value_redacted=val,
            sensitive=sensitive,
            disabled=bool(item.get("disabled", False)),
            href=item.get("href"),
            options=item.get("options", []),
        )
        elements.append(el)

        if not el.disabled and el.name and el.name.strip().lower() in {"next", "next page", "next ›", "›", "»"}:
            pagination_next_ref = el.ref_id

    tables = [
        TableSummary(
            ref_id=t["ref_id"],
            selector=t["selector"],
            headers=t.get("headers", []),
            row_count=int(t.get("row_count", 0)),
        )
        for t in raw.get("tables", [])
    ]

    excerpt, text_warnings = sanitize_webpage_text(raw.get("visible_text") or "", max_len=800)
    all_warnings.extend(text_warnings)

    snapshot_hash = canonical_hash(
        {
            "url": raw.get("url", ""),
            "title": raw.get("title", ""),
            "elements": [(e.ref_id, e.selector, e.name, e.disabled) for e in elements],
            "tables": [(t.selector, t.row_count) for t in tables],
        }
    )

    return DOMSnapshot(
        url=raw.get("url", ""),
        title=raw.get("title", ""),
        elements=elements,
        tables=tables,
        visible_text_excerpt=excerpt,
        pagination_next_ref=pagination_next_ref,
        has_captcha=bool(raw.get("has_captcha", False)),
        has_mfa_prompt=bool(raw.get("has_mfa", False)),
        has_login_form=bool(raw.get("has_login", False)),
        injection_warnings=list(dict.fromkeys(all_warnings)),
        snapshot_hash=snapshot_hash,
    )
