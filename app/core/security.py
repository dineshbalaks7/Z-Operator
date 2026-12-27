"""Sensitive data redaction and API authentication utilities."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
from typing import Any

import httpx

from fastapi import Depends, Header, Security
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import Settings, get_settings
from app.core.exceptions import AuthenticationError

_SECRET_FIELD_NAMES = {
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "set-cookie",
    "session_id",
    "ssn",
    "credit_card",
    "card_number",
    "cvv",
    "pin",
    "groq_api_key",
    "smtp_password",
    "whatsapp_access_token",
}

_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE)
_GROQ_KEY_RE = re.compile(r"\bgsk_[A-Za-z0-9]{16,}\b")
_CARD_RE = re.compile(r"\b(?:\d[ -]*?){13,16}\b")
_PHONE_RE = re.compile(r"(?<!\w)(\+?\d[\d\-\s]{7,}\d)(?!\w)")

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
bearer_scheme = HTTPBearer(auto_error=False)


def redact_text(value: str, mask_contact: bool = False) -> str:
    """Redact API keys, bearer tokens, card-like numbers, and optionally PII."""
    if not value:
        return value
    text = _GROQ_KEY_RE.sub("gsk_[REDACTED]", value)
    text = _BEARER_RE.sub(r"\1[REDACTED]", text)
    text = _CARD_RE.sub("[CARD_REDACTED]", text)
    if mask_contact:
        text = _EMAIL_RE.sub(r"\1***@\2", text)
        text = _PHONE_RE.sub("[PHONE_REDACTED]", text)
    return text


def redact_obj(obj: Any, mask_contact: bool = False) -> Any:
    """Recursively redact sensitive keys and string patterns in dicts/lists."""
    if isinstance(obj, dict):
        sanitized = {}
        for k, v in obj.items():
            if str(k).strip().lower() in _SECRET_FIELD_NAMES:
                sanitized[k] = "[REDACTED]"
            else:
                sanitized[k] = redact_obj(v, mask_contact=mask_contact)
        return sanitized
    if isinstance(obj, list):
        return [redact_obj(item, mask_contact=mask_contact) for item in obj]
    if isinstance(obj, tuple):
        return [redact_obj(item, mask_contact=mask_contact) for item in obj]
    if isinstance(obj, str):
        return redact_text(obj, mask_contact=mask_contact)
    return obj


def canonical_hash(payload: Any) -> str:
    """Return a deterministic SHA-256 hex digest of a JSON-serializable object."""
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


_ZCRM_KEY_CACHE: dict[str, tuple[str, float]] = {}
_ZCRM_CACHE_TTL_SECONDS = 30.0


def _verify_zcrm_api_key(provided_key: str) -> str | None:
    """Validate a zcrm_* API key against the configured Z-CRM backend."""
    key_hash = hashlib.sha256(provided_key.encode("utf-8")).hexdigest()
    now = time.monotonic()
    cached = _ZCRM_KEY_CACHE.get(key_hash)
    if cached and cached[1] > now:
        return cached[0]

    base_url = os.getenv("ZCRM_API_URL", "http://127.0.0.1:8001").rstrip("/")
    # Use generous timeout + one retry so Render Free cold starts do not cause spurious 401s.
    for attempt in range(2):
        try:
            with httpx.Client(timeout=25.0) as client:
                resp = client.get(f"{base_url}/api/auth/me", headers={"X-API-Key": provided_key})
            if resp.status_code == 200:
                data = resp.json()
                email = str(data.get("email") or "user").strip().lower()
                safe_email = re.sub(r"[^a-z0-9._-]+", "-", email).strip("-") or "user"
                user_id = f"zcrm-{safe_email}"
                _ZCRM_KEY_CACHE[key_hash] = (user_id, now + _ZCRM_CACHE_TTL_SECONDS)
                return user_id
            return None
        except (httpx.TimeoutException, httpx.ConnectError):
            if attempt == 0:
                continue
            return None
        except Exception:
            return None
    return None


def verify_api_key(provided_key: str, settings: Settings) -> str:
    """Constant-time lookup of an API key, returning the associated user_id."""
    if not provided_key:
        raise AuthenticationError("Missing API key. Supply X-API-Key or Bearer token.")
    for configured_key, user_id in settings.parsed_api_keys.items():
        if hmac.compare_digest(provided_key.encode("utf-8"), configured_key.encode("utf-8")):
            return user_id
    if provided_key.startswith("zcrm_"):
        zcrm_user = _verify_zcrm_api_key(provided_key)
        if zcrm_user:
            return zcrm_user
    raise AuthenticationError("Invalid API key.")


def get_current_user(
    x_api_key: str | None = Security(api_key_header),
    credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
    settings: Settings = Depends(get_settings),
) -> str:
    """FastAPI dependency returning the authenticated user_id."""
    if not settings.require_auth:
        return "default-user"
    token = x_api_key or (credentials.credentials if credentials else None)
    if not token:
        raise AuthenticationError(
            "Authentication required. Provide X-API-Key header or Authorization: Bearer <key>."
        )
    return verify_api_key(token, settings)


def get_raw_api_key(
    x_api_key: str | None = Security(api_key_header),
    credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
) -> str:
    """Return the caller's raw API key for pass-through to Z-CRM read APIs (never logged/stored)."""
    return (x_api_key or (credentials.credentials if credentials else "") or "").strip()


def extract_user_optional_header(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    settings: Settings = Depends(get_settings),
) -> str:
    if not settings.require_auth:
        return "default-user"
    if not x_api_key:
        raise AuthenticationError("Authentication required.")
    return verify_api_key(x_api_key, settings)
