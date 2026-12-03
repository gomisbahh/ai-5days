"""Unit tests for the Cloud Run HTTPS customer web proxy (`deploy_proxy/main.py`)."""

from __future__ import annotations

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

    # Disallowed internal / admin / WhatsApp / HTTP methods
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


def test_proxy_forwards_with_iam_bearer_and_preserves_cookies(
    monkeypatch,
) -> None:
    monkeypatch.setenv(
        "AGENT_RUNTIME_RESOURCE",
        "projects/coba-sdlc/locations/us-east1/reasoningEngines/999",
    )
    monkeypatch.setattr(proxy_main, "_get_iam_bearer_token", lambda: "iam-tok-123")

    captured: list[dict] = []

    class _MockUpstreamResponse:
        status_code = 200
        content = b"<html>ok</html>"

        class _Headers:
            @staticmethod
            def multi_items():
                return [
                    ("content-type", "text/html; charset=utf-8"),
                    ("content-encoding", "gzip"),
                    ("set-cookie", "__Host-rental_web_sid=abc; HttpOnly; Path=/"),
                ]

        headers = _Headers()

    class _MockClient:
        async def request(self, **kwargs):
            captured.append(kwargs)
            return _MockUpstreamResponse()

    monkeypatch.setattr(proxy_main, "_get_http_client", lambda: _MockClient())

    with TestClient(proxy_main.app) as client:
        # Root redirects to /web
        r0 = client.get("/", follow_redirects=False)
        assert r0.status_code == 307
        assert r0.headers["location"] == "/web"

        # Blocked internal route returns 404
        r_blocked = client.get("/dev-ui")
        assert r_blocked.status_code == 404

        # Allowed /web forwards with IAM Bearer token and X-Forwarded-Proto: https
        r_web = client.get("/web")
        assert r_web.status_code == 200
        assert len(captured) == 1
        assert (
            captured[0]["url"]
            == "https://us-east1-aiplatform.googleapis.com/reasoningEngines/v1/projects/coba-sdlc/locations/us-east1/reasoningEngines/999/api/web"
        )
        assert captured[0]["headers"]["Authorization"] == "Bearer iam-tok-123"
        assert captured[0]["headers"]["X-Forwarded-Proto"] == "https"
        assert captured[0]["headers"]["Accept-Encoding"] == "identity"
        assert "content-encoding" not in r_web.headers
        assert "__Host-rental_web_sid=abc" in r_web.headers.get("set-cookie", "")
