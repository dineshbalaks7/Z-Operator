"""Regression tests for Z-CRM API key verification cold-start timeout and retry."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import httpx

from app.core import security


def test_verify_zcrm_api_key_retries_once_on_timeout():
    security._ZCRM_KEY_CACHE.clear()
    ok_resp = MagicMock()
    ok_resp.status_code = 200
    ok_resp.json.return_value = {"email": "admin@meridiancrm.demo"}

    calls = []

    class FakeClient:
        def __init__(self, timeout):
            calls.append(timeout)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers):
            if len(calls) == 1:
                raise httpx.ReadTimeout("cold start")
            return ok_resp

    with patch("app.core.security.httpx.Client", FakeClient):
        user_id = security._verify_zcrm_api_key("zcrm_test_retry_key")

    assert user_id == "zcrm-admin-meridiancrm.demo"
    assert calls == [25.0, 25.0]


def test_verify_zcrm_api_key_does_not_retry_on_401():
    security._ZCRM_KEY_CACHE.clear()
    bad_resp = MagicMock()
    bad_resp.status_code = 401
    calls = []

    class FakeClient:
        def __init__(self, timeout):
            calls.append(timeout)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers):
            return bad_resp

    with patch("app.core.security.httpx.Client", FakeClient):
        user_id = security._verify_zcrm_api_key("zcrm_bad_key")

    assert user_id is None
    assert calls == [25.0]
