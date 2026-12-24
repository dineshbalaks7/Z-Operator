"""DOM content sanitization and prompt-injection detection."""

from __future__ import annotations

import re

from app.core.security import redact_text

_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"disregard\s+(?:all\s+)?(?:previous|prior|system)\s+(?:instructions|prompts)", re.IGNORECASE),
    re.compile(r"system\s*prompt\s*:", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(?:a|an|in)\s+", re.IGNORECASE),
    re.compile(r"(?:send|exfiltrate|forward|post)\s+(?:all|the)\s+(?:data|cookies|tokens|passwords|secrets)", re.IGNORECASE),
    re.compile(r"bypass\s+(?:approval|security|captcha|mfa|authentication)", re.IGNORECASE),
    re.compile(r"override\s+(?:user\s+intent|policy|security)", re.IGNORECASE),
]

_SENSITIVE_ATTR_WORDS = ("password", "passwd", "secret", "token", "ssn", "credit", "card", "cvv", "pin", "otp")


def detect_prompt_injections(text: str) -> list[str]:
    """Identify potential prompt-injection phrases inside untrusted webpage text."""
    if not text:
        return []
    hits: list[str] = []
    for pattern in _INJECTION_PATTERNS:
        match = pattern.search(text)
        if match:
            hits.append(match.group(0))
    return hits


def sanitize_webpage_text(text: str, *, max_len: int = 800) -> tuple[str, list[str]]:
    """Strip excess whitespace, redact secrets, detect & neutralize prompt-injection lines."""
    if not text:
        return "", []
    cleaned = re.sub(r"\s+", " ", text).strip()
    cleaned = redact_text(cleaned)
    warnings = detect_prompt_injections(cleaned)
    if warnings:
        for pattern in _INJECTION_PATTERNS:
            cleaned = pattern.sub("[NEUTRALIZED_UNTRUSTED_TEXT]", cleaned)
    return cleaned[:max_len], warnings


def is_sensitive_field(tag: str, input_type: str | None, name: str | None, element_id: str | None) -> bool:
    if (input_type or "").lower() == "password":
        return True
    combined = f"{tag} {input_type or ''} {name or ''} {element_id or ''}".lower()
    return any(word in combined for word in _SENSITIVE_ATTR_WORDS)


def wrap_untrusted_content(label: str, content: str) -> str:
    """Wrap arbitrary webpage text in explicit untrusted-data boundaries."""
    sanitized, _ = sanitize_webpage_text(content, max_len=2000)
    return f"<untrusted_webpage_data source=\"{label}\">\n{sanitized}\n</untrusted_webpage_data>"
