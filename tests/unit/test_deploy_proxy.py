"""Unit tests for the Cloud Run BFF HTTPS customer web proxy (`deploy_proxy/main.py`)."""

from __future__ import annotations

import re

from fastapi.testclient import TestClient

from deploy_proxy import main as proxy_main


def test_proxy_route_allowlist_blocks_internal_paths() -> None:
    assert proxy_main.is_allowed_customer_path("/web", "GET") is True
    assert proxy_main.is_allowed_customer_path("/portal", "GET") is True
    assert proxy_main.is_allowed_customer_path("/web/chat/history", "GET") is True
    assert proxy_main.is_allowed_customer_path("/web/chat/events", "GET") is True
    assert proxy_main.is_allowed_customer_path("/web/chat/message", "POST") is True
    assert proxy_main.is_allowed_customer_path("/web/chat/reset", "POST") is True
    assert (
        proxy_main.is_allowed_customer_path(
            "/checkout/chk_AbCdEfGhIjKlMnOpQrStUvWx", "GET"
        )
        is True
    )
    assert (
        proxy_main.is_allowed_customer_path(
            "/checkout/chk_AbCdEfGhIjKlMnOpQrStUvWx/pay", "POST"
        )
        is True
    )

    assert proxy_main.is_allowed_customer_path("/dev-ui/", "GET") is False
    assert proxy_main.is_allowed_customer_path("/whatsapp/inbound", "POST") is False
    assert proxy_main.is_allowed_customer_path("/whatsapp/outbound", "GET") is False
    assert proxy_main.is_allowed_customer_path("/apps/app", "GET") is False
    assert proxy_main.is_allowed_customer_path("/web", "DELETE") is False


def test_build_agent_runtime_api_base() -> None:
    url = proxy_main.build_agent_runtime_api_base(
        "projects/coba-sdlc/locations/us-east1/reasoningEngines/123456"
    )
    assert (
        url
        == "https://us-east1-aiplatform.googleapis.com/reasoningEngines/v1/projects/coba-sdlc/locations/us-east1/reasoningEngines/123456/api"
    )


def test_bff_sets_httponly_cookie_validates_csrf_and_forwards_session_id(
    monkeypatch,
) -> None:
    monkeypatch.setenv(
        "AGENT_RUNTIME_RESOURCE",
        "projects/coba-sdlc/locations/us-east1/reasoningEngines/999",
    )
    monkeypatch.setenv("BFF_SESSION_SECRET", "unit-test-bff-secret-0123456789abcdef")
    monkeypatch.setattr(proxy_main, "_get_iam_bearer_token", lambda: "iam-tok-123")

    captured: list[dict] = []

    class _MockUpstreamResponse:
        def __init__(self, body: bytes) -> None:
            self.status_code = 200
            self.content = body

        class _Headers:
            @staticmethod
            def multi_items():
                return [
                    ("content-type", "text/html; charset=utf-8"),
                    ("content-encoding", "gzip"),
                ]

        headers = _Headers()

    class _MockClient:
        async def request(self, **kwargs):
            captured.append(kwargs)
            if kwargs["url"].endswith("/api/web"):
                return _MockUpstreamResponse(
                    b'<html><head><meta name="csrf-token" content="old" /></head><body><script nonce="n123"></script></body></html>'
                )
            return _MockUpstreamResponse(b'{"status":"ok","reply_text":"hi"}')

    monkeypatch.setattr(proxy_main, "_get_http_client", lambda: _MockClient())

    with TestClient(proxy_main.app) as client:
        # 1. Unauthenticated /web/chat/message returns 401
        unauth = client.post("/web/chat/message", data={"text": "hi"})
        assert unauth.status_code == 401

        # 2. GET /web sets HttpOnly rental_web_sid cookie and injects BFF csrf token
        r_web = client.get("/web")
        assert r_web.status_code == 200
        assert "content-encoding" not in r_web.headers
        assert "'nonce-n123'" in r_web.headers.get("content-security-policy", "")
        assert "rental_web_sid" in client.cookies

        csrf_match = re.search(
            r'<meta\s+name="csrf-token"\s+content="([^"]+)"', r_web.text
        )
        assert csrf_match is not None
        csrf = csrf_match.group(1)
        assert csrf != "old"

        # 3. Wrong CSRF returns 403
        bad = client.post(
            "/web/chat/message",
            data={"text": "hi"},
            headers={"X-CSRF-Token": "wrong"},
        )
        assert bad.status_code == 403

        # 4. Valid POST forwards X-Web-Session-Id to Agent Runtime
        ok = client.post(
            "/web/chat/message",
            data={"text": "hi"},
            headers={"X-CSRF-Token": csrf},
        )
        assert ok.status_code == 200
        assert captured[-1]["headers"]["Authorization"] == "Bearer iam-tok-123"
        assert captured[-1]["headers"]["X-Web-Session-Id"].startswith("web_")
        assert captured[-1]["headers"]["Accept-Encoding"] == "identity"

        # 5. Reset rotates cookie & session ID
        rst = client.post("/web/chat/reset", headers={"X-CSRF-Token": csrf})
        assert rst.status_code == 200
        assert rst.json()["session_id"].startswith("web_")
