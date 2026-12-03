"""Thin Cloud Run HTTPS reverse-proxy forwarding customer /web and /checkout/* to Agent Runtime."""

from __future__ import annotations

import logging
import os
import re
from typing import Any

import google.auth
import google.auth.transport.requests
import httpx
from fastapi import FastAPI, Request, Response

logger = logging.getLogger(__name__)

_RUNTIME_RESOURCE_RE = re.compile(
    r"^projects/([^/]+)/locations/([^/]+)/reasoningEngines/([^/]+)$"
)

# Least-privilege allowlist: expose ONLY customer-facing storefront, chat, and checkout routes
_ALLOWED_EXACT_PATHS = frozenset(
    {
        "/web",
        "/portal",
        "/web/chat/history",
        "/web/chat/events",
        "/web/chat/message",
        "/web/chat/reset",
    }
)
_ALLOWED_CHECKOUT_RE = re.compile(
    r"^/checkout/chk_[A-Za-z0-9_-]{16,60}(?:/pay)?$"
)
_ALLOWED_METHODS = frozenset({"GET", "POST", "HEAD"})

_HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "host",
        "content-length",
        "content-encoding",
    }
)

app = FastAPI(
    title="rental-support-web-proxy",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

_http_client: httpx.AsyncClient | None = None
_credentials: Any = None


def build_agent_runtime_api_base(resource_name: str) -> str:
    """Validate `AGENT_RUNTIME_RESOURCE` and return its `/api` passthrough base URL."""
    clean = (resource_name or "").strip()
    match = _RUNTIME_RESOURCE_RE.match(clean)
    if not match:
        raise ValueError(
            "AGENT_RUNTIME_RESOURCE must match projects/<PROJECT>/locations/<LOCATION>/reasoningEngines/<ID>."
        )
    location = match.group(2)
    return f"https://{location}-aiplatform.googleapis.com/reasoningEngines/v1/{clean}/api"


def is_allowed_customer_path(path: str, method: str) -> bool:
    """Enforce strict route and HTTP method allowlisting (blocks /dev-ui, /apps, /whatsapp, etc.)."""
    if method.upper() not in _ALLOWED_METHODS:
        return False
    if path in _ALLOWED_EXACT_PATHS:
        return True
    return bool(_ALLOWED_CHECKOUT_RE.match(path))


def _get_http_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None:
        _http_client = httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=10.0))
    return _http_client


def _get_iam_bearer_token() -> str:
    """Fetch/refresh a Google Cloud IAM OAuth2 Bearer token via ADC / Cloud Run SA."""
    global _credentials
    if _credentials is None:
        _credentials, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
    if not _credentials.valid or not _credentials.token:
        _credentials.refresh(google.auth.transport.requests.Request())
    return str(_credentials.token)


@app.get("/health")
async def proxy_health() -> dict[str, str]:
    """Readiness probe for Cloud Run."""
    return {"status": "healthy", "service": "rental-support-web-proxy"}


@app.get("/")
async def root_redirect() -> Response:
    """Redirect root `/` to `/web` storefront."""
    return Response(status_code=307, headers={"Location": "/web"})


@app.api_route("/{full_path:path}", methods=["GET", "POST", "HEAD", "PUT", "DELETE", "PATCH", "OPTIONS"])
async def forward_customer_request(full_path: str, request: Request) -> Response:
    """Forward allowlisted customer `/web` and `/checkout/*` requests with IAM auth."""
    req_path = "/" + full_path.lstrip("/")
    if not is_allowed_customer_path(req_path, request.method):
        return Response(
            content="Not Found",
            status_code=404,
            media_type="text/plain",
            headers={
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Cache-Control": "no-store",
            },
        )

    resource_name = os.getenv("AGENT_RUNTIME_RESOURCE", "").strip()
    try:
        api_base = build_agent_runtime_api_base(resource_name)
    except ValueError:
        logger.error("AGENT_RUNTIME_RESOURCE is not configured or invalid.")
        return Response(content="Proxy misconfigured", status_code=500)

    target_url = f"{api_base}{req_path}"
    if request.url.query:
        target_url = f"{target_url}?{request.url.query}"

    token = _get_iam_bearer_token()
    forward_headers: dict[str, str] = {
        "Authorization": f"Bearer {token}",
        "X-Forwarded-Proto": "https",
        "Accept-Encoding": "identity",
    }
    for header_name in ("cookie", "x-csrf-token", "content-type", "accept"):
        val = request.headers.get(header_name)
        if val:
            forward_headers[header_name] = val

    body = await request.body() if request.method == "POST" else None
    client = _get_http_client()

    upstream = await client.request(
        method=request.method,
        url=target_url,
        headers=forward_headers,
        content=body,
        follow_redirects=False,
    )

    resp = Response(
        content=upstream.content,
        status_code=upstream.status_code,
    )
    for k, v in upstream.headers.multi_items():
        if k.lower() in _HOP_BY_HOP_HEADERS:
            continue
        resp.headers.append(k, v)
    return resp
