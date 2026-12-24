"""Resolve model-facing element references without treating them as CSS."""

import re

from app.core.exceptions import BrowserError


def resolve_element_target(target: str | None, element_map: dict[str, str]) -> str | None:
    if not target:
        return None
    target = target.strip()
    # Models sometimes copy a whole compact DOM line after its bracketed ref.
    bracketed = re.fullmatch(r'\[([et](?:\d+|\?))\](?:\s+.*)?', target, re.DOTALL)
    ref = bracketed.group(1) if bracketed else target
    if bracketed or re.fullmatch(r'[et](?:\d+|\?)', ref):
        if ref not in element_map:
            raise BrowserError(f"Unknown element reference '{ref}'. Observe the current page and use an existing element reference.")
        return element_map[ref]
    return element_map.get(target, target)
