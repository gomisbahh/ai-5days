"""Thin Cloud Run BFF HTTPS reverse-proxy forwarding customer /web and /checkout/* to Agent Runtime."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from typing import Any

import google.auth
import google.auth.transport.requests
import httpx
from fastapi import FastAPI, Request, Response

logger = logging.getLogger(__name__)

_RUNTIME_RESOURCE_RE = re.compile(
    r"^projects/([^/]+)/locations/([^/]+)/reasoningEngines/([^/]+)$"
)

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
_ephemeral_bff_secret: str | None = None


def _get_bff_secret() -> str:
    """Resolve BFF HMAC signing key without hardcoded literals."""
    global _ephemeral_bff_secret
    env_secret = os.getenv("BFF_SESSION_SECRET", "").strip()
    if env_secret:
        return env_secret
    if _ephemeral_bff_secret is None:
        _ephemeral_bff_secret = secrets.token_hex(32)
        logger.warning(
            "BFF_SESSION_SECRET not set; using ephemeral per-instance signing key."
        )
    return _ephemeral_bff_secret


def _sign_session_payload(adk_session_id: str, csrf_token: str, exp: int) -> str:
    payload = json.dumps(
        {"sid": adk_session_id, "csrf": csrf_token, "exp": exp},
        separators=(",", ":"),
    ).encode("utf-8")
    b64 = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    sig = hmac.new(
        _get_bff_secret().encode("utf-8"),
        b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{b64}.{sig}"


def _verify_session_cookie(cookie_val: str) -> dict[str, Any] | None:
    if not cookie_val or "." not in cookie_val:
        return None
    b64, sig = cookie_val.rsplit(".", 1)
    expected_sig = hmac.new(
        _get_bff_secret().encode("utf-8"),
        b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None
    try:
        padded = b64 + "=" * (-len(b64) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        if int(data.get("exp", 0)) <= int(time.time()):
            return None
        if not str(data.get("sid", "")).startswith("web_"):
            return None
        return data
    except Exception:
        return None


def _is_secure_browser_origin(request: Request) -> bool:
    host = (request.headers.get("host") or "").split(":", 1)[0].strip().lower()
    if host in ("127.0.0.1", "localhost"):
        return False
    proto = (request.headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip().lower()
    return request.url.scheme == "https" or proto == "https"


def _set_bff_cookies(
    response: Response,
    request: Request,
    *,
    signed_cookie: str,
) -> None:
    is_secure = _is_secure_browser_origin(request)
    cookie_name = "__Host-rental_web_sid" if is_secure else "rental_web_sid"
    response.set_cookie(
        key=cookie_name,
        value=signed_cookie,
        max_age=7200,
        httponly=True,
        secure=is_secure,
        samesite="strict",
        path="/",
    )


def _apply_bff_security_headers(response: Response, nonce: str = "") -> None:
    if nonce:
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            f"script-src 'self' 'nonce-{nonce}'; "
            f"style-src 'self' 'nonce-{nonce}'; "
            "connect-src 'self'; "
            "media-src 'self' blob:; "
            "img-src 'self' data:; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "form-action 'self'; "
            "frame-ancestors 'none'"
        )
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"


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
    """Forward allowlisted customer `/web` and `/checkout/*` requests with BFF session + IAM auth."""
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

    # 1. Manage HttpOnly Web Chat Session & CSRF at the Cloud Run BFF edge
    raw_sid_cookie = (
        request.cookies.get("__Host-rental_web_sid")
        or request.cookies.get("rental_web_sid")
        or ""
    )
    sess_data = _verify_session_cookie(raw_sid_cookie)

    if req_path == "/web/chat/reset" and request.method == "POST":
        presented_csrf = (request.headers.get("x-csrf-token") or "").strip()
        if not sess_data or not hmac.compare_digest(
            presented_csrf, str(sess_data.get("csrf", ""))
        ):
            return Response(
                content=json.dumps({"detail": "Invalid CSRF token."}),
                status_code=403,
                media_type="application/json",
            )
        new_sid = f"web_{secrets.token_hex(6)}"
        new_csrf = secrets.token_urlsafe(32)
        signed = _sign_session_payload(new_sid, new_csrf, int(time.time()) + 7200)
        reset_resp = Response(
            content=json.dumps(
                {"status": "reset", "session_id": new_sid, "csrf_token": new_csrf}
            ),
            status_code=200,
            media_type="application/json",
        )
        _apply_bff_security_headers(reset_resp)
        _set_bff_cookies(reset_resp, request, signed_cookie=signed)
        return reset_resp

    if req_path.startswith("/web/chat/"):
        if not sess_data:
            return Response(
                content=json.dumps({"detail": "Web chat session expired or invalid."}),
                status_code=401,
                media_type="application/json",
            )
        if request.method == "POST":
            presented_csrf = (request.headers.get("x-csrf-token") or "").strip()
            if not hmac.compare_digest(
                presented_csrf, str(sess_data.get("csrf", ""))
            ):
                return Response(
                    content=json.dumps({"detail": "Invalid security verification token."}),
                    status_code=403,
                    media_type="application/json",
                )

    target_url = f"{api_base}{req_path}"
    if request.url.query:
        target_url = f"{target_url}?{request.url.query}"

    token = _get_iam_bearer_token()
    forward_headers: dict[str, str] = {
        "Authorization": f"Bearer {token}",
        "X-Forwarded-Proto": "https",
        "Accept-Encoding": "identity",
    }
    if sess_data:
        forward_headers["X-Web-Session-Id"] = str(sess_data["sid"])

    for header_name in ("content-type", "accept"):
        val = request.headers.get(header_name)
        if val:
            forward_headers[header_name] = val

    if req_path.endswith("/pay") and request.method == "POST":
        checkout_cookie = (
            request.cookies.get("__Host-checkout_csrf")
            or request.cookies.get("checkout_csrf")
            or ""
        )
        if checkout_cookie:
            forward_headers["X-Proxy-Checkout-Csrf"] = checkout_cookie

    body = await request.body() if request.method == "POST" else None
    client = _get_http_client()

    upstream = await client.request(
        method=request.method,
        url=target_url,
        headers=forward_headers,
        content=body,
        follow_redirects=False,
    )

    content_bytes = upstream.content
    set_cookie_args: dict[str, Any] = {}
    csp_nonce = ""

    # On GET /web: provision/reuse BFF HttpOnly cookie and inject matching CSRF token
    if req_path == "/web" and upstream.status_code == 200:
        if not sess_data:
            new_sid = f"web_{secrets.token_hex(6)}"
            new_csrf = secrets.token_urlsafe(32)
            sess_data = {
                "sid": new_sid,
                "csrf": new_csrf,
                "exp": int(time.time()) + 7200,
            }
        signed = _sign_session_payload(
            str(sess_data["sid"]),
            str(sess_data["csrf"]),
            int(time.time()) + 7200,
        )
        html_text = content_bytes.decode("utf-8", errors="replace")
        html_text = re.sub(
            r'(<meta\s+name="csrf-token"\s+content=")[^"]*(")',
            rf'\g<1>{sess_data["csrf"]}\g<2>',
            html_text,
            count=1,
        )
        nonce_match = re.search(r'<script\s+nonce="([^"]+)"', html_text)
        if nonce_match:
            csp_nonce = nonce_match.group(1)
        content_bytes = html_text.encode("utf-8")
        set_cookie_args["web_signed"] = signed

    # On GET /checkout/chk_...: set HttpOnly checkout_csrf cookie matching hidden form input
    if _ALLOWED_CHECKOUT_RE.match(req_path) and not req_path.endswith("/pay") and upstream.status_code == 200:
        html_text = content_bytes.decode("utf-8", errors="replace")
        csrf_match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html_text)
        if csrf_match:
            set_cookie_args["checkout_csrf"] = csrf_match.group(1)
        nonce_match = re.search(r'<style\s+nonce="([^"]+)"', html_text)
        if nonce_match:
            csp_nonce = nonce_match.group(1)

    resp = Response(
        content=content_bytes,
        status_code=upstream.status_code,
    )
    for k, v in upstream.headers.multi_items():
        if k.lower() in _HOP_BY_HOP_HEADERS:
            continue
        resp.headers.append(k, v)

    _apply_bff_security_headers(resp, nonce=csp_nonce)
    if "web_signed" in set_cookie_args:
        _set_bff_cookies(resp, request, signed_cookie=set_cookie_args["web_signed"])
    if "checkout_csrf" in set_cookie_args:
        is_secure = _is_secure_browser_origin(request)
        c_name = "__Host-checkout_csrf" if is_secure else "checkout_csrf"
        resp.set_cookie(
            key=c_name,
            value=set_cookie_args["checkout_csrf"],
            max_age=1800,
            httponly=True,
            secure=is_secure,
            samesite="strict",
            path="/",
        )
    return resp
