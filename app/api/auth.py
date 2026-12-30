"""Demo authentication endpoint that issues a scoped Z-CRM API key for one-click login."""

from __future__ import annotations

import os
import threading
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.core.security import _verify_zcrm_api_key

logger = get_logger("app.api.auth")

router = APIRouter(prefix="/api/v1/auth", tags=["Auth"])

_DEMO_KEY_LOCK = threading.Lock()
_DEMO_KEY_CACHE: dict[tuple[str, str], tuple[str, str]] = {}


class DemoKeyResponse(BaseModel):
    api_key: str
    user_id: str
    source: str = "zcrm_demo"


def _zcrm_base_url() -> str:
    return os.getenv("ZCRM_API_URL", "http://127.0.0.1:8001").strip().rstrip("/")


def _post_json_with_retry(
    url: str,
    *,
    json_body: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """POST with generous timeout + one retry for Render Free cold starts."""
    last_exc: Exception | None = None
    for attempt in range(2):
        try:
            with httpx.Client(timeout=25.0) as client:
                return client.post(url, json=json_body, headers=headers)
        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            last_exc = exc
            if attempt == 0:
                continue
            raise
    assert last_exc is not None
    raise last_exc


def _mint_zcrm_demo_key(base_url: str, email: str, password: str) -> tuple[str, str]:
    """Authenticate against Z-CRM demo account and create a single reusable zcrm_* API key."""
    try:
        login_resp = _post_json_with_retry(
            f"{base_url}/api/auth/login",
            json_body={"email": email, "password": password},
        )
    except (httpx.TimeoutException, httpx.ConnectError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Z-CRM backend is waking up or unreachable. Click the Z-CRM Backend wake-up link and try again.",
        )

    if login_resp.status_code != 200:
        logger.warning("Z-CRM demo login rejected (status=%s)", login_resp.status_code)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Z-CRM demo login failed. Configure DEMO_ZCRM_EMAIL / DEMO_ZCRM_PASSWORD or DEMO_ZCRM_API_KEY.",
        )

    access_token = str(login_resp.json().get("access_token") or "").strip()
    if not access_token:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Z-CRM demo login did not return an access token.",
        )

    try:
        key_resp = _post_json_with_retry(
            f"{base_url}/api/settings/api-keys",
            json_body={"name": "Z-Operator Demo"},
            headers={"Authorization": f"Bearer {access_token}"},
        )
    except (httpx.TimeoutException, httpx.ConnectError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Z-CRM backend timed out while creating the demo API key. Please try again.",
        )

    if key_resp.status_code not in (200, 201):
        logger.warning("Z-CRM demo API key creation failed (status=%s)", key_resp.status_code)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unable to generate a Z-CRM demo API key.",
        )

    raw_key = str(key_resp.json().get("api_key") or "").strip()
    if not raw_key.startswith("zcrm_"):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Z-CRM returned an unexpected API key format.",
        )

    user_id = _verify_zcrm_api_key(raw_key)
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Generated Z-CRM demo API key could not be verified.",
        )
    return raw_key, user_id


@router.post("/demo-key", response_model=DemoKeyResponse)
def get_demo_key(settings: Settings = Depends(get_settings)) -> DemoKeyResponse:
    """Return a validated Z-CRM demo API key for one-click login into Z-Operator."""
    if not settings.demo_login_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo login is disabled on this server.",
        )

    configured_key = (settings.demo_zcrm_api_key or "").strip()
    if configured_key:
        if not configured_key.startswith("zcrm_"):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="DEMO_ZCRM_API_KEY must be a valid zcrm_* API key.",
            )
        user_id = _verify_zcrm_api_key(configured_key)
        if not user_id:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Configured DEMO_ZCRM_API_KEY could not be verified against Z-CRM.",
            )
        return DemoKeyResponse(api_key=configured_key, user_id=user_id, source="zcrm_demo")

    base_url = _zcrm_base_url()
    email = (settings.demo_zcrm_email or "").strip().lower()
    password = settings.demo_zcrm_password or ""
    if not email or not password:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Z-CRM demo credentials are not configured.",
        )

    cache_key = (base_url, email)
    with _DEMO_KEY_LOCK:
        cached = _DEMO_KEY_CACHE.get(cache_key)
        if cached:
            cached_key, cached_user_id = cached
            verified_user_id = _verify_zcrm_api_key(cached_key)
            if verified_user_id:
                return DemoKeyResponse(
                    api_key=cached_key,
                    user_id=verified_user_id or cached_user_id,
                    source="zcrm_demo",
                )
            _DEMO_KEY_CACHE.pop(cache_key, None)

        raw_key, user_id = _mint_zcrm_demo_key(base_url, email, password)
        _DEMO_KEY_CACHE[cache_key] = (raw_key, user_id)
        return DemoKeyResponse(api_key=raw_key, user_id=user_id, source="zcrm_demo")
