"""Tests for one-click Z-CRM demo login endpoint."""

from __future__ import annotations

import httpx
from fastapi.testclient import TestClient

from app.api import auth as auth_api
from app.main import create_app


def _make_cfg(test_settings, **overrides):
    return test_settings.model_copy(
        update={
            "scheduler_enabled": False,
            "database_url_unpooled": "",
            **overrides,
        }
    )


def test_demo_key_disabled_returns_403(test_settings):
    cfg = _make_cfg(test_settings, demo_login_enabled=False)
    with TestClient(create_app(settings=cfg)) as client:
        resp = client.post("/api/v1/auth/demo-key")
    assert resp.status_code == 403


def test_demo_key_mints_once_and_reuses_cache(test_settings, monkeypatch):
    auth_api._DEMO_KEY_CACHE.clear()
    calls: list[str] = []

    def fake_post(url: str, *, json_body, headers=None):
        calls.append(url)
        if url.endswith("/api/auth/login"):
            return httpx.Response(200, json={"access_token": "tok-demo"})
        if url.endswith("/api/settings/api-keys"):
            assert headers == {"Authorization": "Bearer tok-demo"}
            return httpx.Response(201, json={"api_key": "zcrm_demo_minted_123"})
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(auth_api, "_post_json_with_retry", fake_post)
    monkeypatch.setattr(auth_api, "_verify_zcrm_api_key", lambda k: "zcrm-admin-meridiancrm.demo" if k == "zcrm_demo_minted_123" else None)
    monkeypatch.setenv("ZCRM_API_URL", "http://zcrm.test")

    cfg = _make_cfg(test_settings, demo_login_enabled=True, demo_zcrm_api_key="")
    with TestClient(create_app(settings=cfg)) as client:
        first = client.post("/api/v1/auth/demo-key")
        second = client.post("/api/v1/auth/demo-key")

    assert first.status_code == 200, first.text
    assert first.json() == {
        "api_key": "zcrm_demo_minted_123",
        "user_id": "zcrm-admin-meridiancrm.demo",
        "source": "zcrm_demo",
    }
    assert second.status_code == 200, second.text
    assert second.json()["api_key"] == "zcrm_demo_minted_123"
    # Second request reused cached key instead of minting another key in Z-CRM.
    assert calls == ["http://zcrm.test/api/auth/login", "http://zcrm.test/api/settings/api-keys"]
    auth_api._DEMO_KEY_CACHE.clear()


def test_demo_key_uses_configured_override(test_settings, monkeypatch):
    monkeypatch.setattr(auth_api, "_verify_zcrm_api_key", lambda k: "zcrm-admin-meridiancrm.demo" if k == "zcrm_override_999" else None)
    cfg = _make_cfg(test_settings, demo_login_enabled=True, demo_zcrm_api_key="zcrm_override_999")
    with TestClient(create_app(settings=cfg)) as client:
        resp = client.post("/api/v1/auth/demo-key")
    assert resp.status_code == 200, resp.text
    assert resp.json()["api_key"] == "zcrm_override_999"


def test_demo_key_unreachable_zcrm_returns_503(test_settings, monkeypatch):
    auth_api._DEMO_KEY_CACHE.clear()

    def fake_post(url: str, *, json_body, headers=None):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(auth_api, "_post_json_with_retry", fake_post)
    monkeypatch.setenv("ZCRM_API_URL", "http://zcrm.test")

    cfg = _make_cfg(test_settings, demo_login_enabled=True, demo_zcrm_api_key="")
    with TestClient(create_app(settings=cfg)) as client:
        resp = client.post("/api/v1/auth/demo-key")
    assert resp.status_code == 503
    assert "wake-up" in resp.json()["detail"].lower() or "unreachable" in resp.json()["detail"].lower()
