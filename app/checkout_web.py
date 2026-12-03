"""CSP-nonce and CSRF-hardened Mock Digital Wallet web checkout & ADK payment callback."""

from __future__ import annotations

import collections
import hmac
import html
import logging
import os
import secrets
import socket
import threading
import time
from typing import Annotated, Any

from fastapi import APIRouter, FastAPI, Form, Request, Response
from fastapi.responses import HTMLResponse
from google.adk.events import Event, EventActions
from google.adk.runners import Runner
from google.genai import types

from app.app_utils import services
from app.store import VALID_WALLET_METHODS, get_rental_store

logger = logging.getLogger(__name__)

checkout_router = APIRouter(prefix="/checkout", tags=["checkout"])

_FASTAPI_CHECKOUT_MOUNTED = False
_fallback_lock = threading.Lock()
_fallback_base_url: str | None = None
_fallback_session_service: Any = None
_fallback_artifact_service: Any = None

CHECKOUT_RATE_WINDOW_SECONDS = 60.0
CHECKOUT_RATE_MAX_REQUESTS = 40
_checkout_ip_buckets: dict[str, collections.deque[float]] = {}

WALLET_DISPLAY_LABELS: dict[str, tuple[str, str]] = {
    "mockpay_balance": (
        "MockPay Digital Wallet Balance",
        "$2,500.00 available • Account •••• 8821",
    ),
    "apple_pay_mock": (
        "Apple Pay (Mock)",
        "Device Pass •••• 4242 • Instant Touch/Face ID",
    ),
    "google_pay_mock": (
        "Google Pay (Mock)",
        "Virtual Token •••• 1094 • Express Checkout",
    ),
    "card_4242_mock": (
        "Saved Virtual Visa",
        "Card •••• 4242 • Exp 08/29",
    ),
}


def mark_fastapi_checkout_mounted() -> None:
    """Record that `app.fast_api_app:app` mounted `checkout_router` in-process."""
    global _FASTAPI_CHECKOUT_MOUNTED
    _FASTAPI_CHECKOUT_MOUNTED = True


def mask_phone_for_display(phone: str) -> str:
    """Mask PII phone numbers to `***-***-XXXX` before HTML rendering."""
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    tail = digits[-4:] if len(digits) >= 4 else "0000"
    return f"***-***-{tail}"


def _esc(value: Any) -> str:
    """Context-safe HTML text & double-quoted attribute escaping."""
    return html.escape(str(value if value is not None else ""), quote=True)


def _apply_checkout_security_headers(response: Response, nonce: str) -> None:
    """Attach strict CSP (nonce-based, zero unsafe-inline) and anti-clickjacking headers."""
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        f"script-src 'self' 'nonce-{nonce}'; "
        f"style-src 'self' 'nonce-{nonce}'; "
        "img-src 'self' data:; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "form-action 'self'; "
        "frame-ancestors 'none'"
    )
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"


def _enforce_checkout_ip_rate_limit(request: Request) -> bool:
    """Return `True` if within rate limit, `False` when `429` should be returned."""
    client_ip = (request.client.host if request.client else "127.0.0.1") or "127.0.0.1"
    now = time.monotonic()
    bucket = _checkout_ip_buckets.get(client_ip)
    if bucket is None:
        if len(_checkout_ip_buckets) >= 2000:
            oldest = next(iter(_checkout_ip_buckets))
            _checkout_ip_buckets.pop(oldest, None)
        bucket = collections.deque()
        _checkout_ip_buckets[client_ip] = bucket

    cutoff = now - CHECKOUT_RATE_WINDOW_SECONDS
    while bucket and bucket[0] < cutoff:
        bucket.popleft()

    if len(bucket) >= CHECKOUT_RATE_MAX_REQUESTS:
        return False
    bucket.append(now)
    return True


def _is_https_request(request: Request) -> bool:
    proto = (request.headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip().lower()
    return request.url.scheme == "https" or proto == "https"


def _csrf_cookie_name(request: Request) -> str:
    """Use `__Host-` cookie prefix over HTTPS and loopback-compatible name over HTTP."""
    if _is_https_request(request):
        return "__Host-checkout_csrf"
    return "checkout_csrf"


def _set_csrf_cookie(response: Response, request: Request, token: str) -> None:
    is_https = _is_https_request(request)
    cookie_name = _csrf_cookie_name(request)
    # `__Host-` requires `Path=/` and `Secure=True`; HTTP loopback uses `Path=/checkout`
    cookie_path = "/" if is_https else "/checkout"
    response.set_cookie(
        key=cookie_name,
        value=token,
        max_age=1800,
        httponly=True,
        secure=is_https,
        samesite="strict",
        path=cookie_path,
    )


def _verify_csrf_token(request: Request, submitted_token: str) -> bool:
    cookie_val = (
        request.cookies.get("__Host-checkout_csrf")
        or request.cookies.get("checkout_csrf")
        or ""
    )
    if not cookie_val and os.getenv("GOOGLE_CLOUD_AGENT_ENGINE_ID", "").strip():
        cookie_val = (request.headers.get("x-proxy-checkout-csrf") or "").strip()
    if not cookie_val or not submitted_token:
        return False
    return hmac.compare_digest(
        cookie_val.encode("utf-8"),
        submitted_token.encode("utf-8"),
    )


def _ensure_standalone_loopback_checkout_server(
    session_service: Any = None,
    artifact_service: Any = None,
) -> str:
    """Start a `127.0.0.1` checkout listener when running under standalone `adk web`."""
    global _fallback_base_url, _fallback_session_service, _fallback_artifact_service

    if session_service is not None:
        _fallback_session_service = session_service
    if artifact_service is not None:
        _fallback_artifact_service = artifact_service

    with _fallback_lock:
        if _fallback_base_url is not None:
            return _fallback_base_url

        preferred_port = int(os.getenv("CHECKOUT_FALLBACK_PORT", "8088"))
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", preferred_port))
        except OSError:
            sock.bind(("127.0.0.1", 0))
        bound_port = sock.getsockname()[1]
        sock.close()

        import uvicorn

        mini_app = FastAPI(title="rental-mock-wallet-checkout")
        mini_app.include_router(checkout_router)

        config = uvicorn.Config(
            mini_app,
            host="127.0.0.1",
            port=bound_port,
            log_level="warning",
        )
        server = uvicorn.Server(config)
        thread = threading.Thread(
            target=server.run,
            name="mock-wallet-loopback-server",
            daemon=True,
        )
        thread.start()
        _fallback_base_url = f"http://127.0.0.1:{bound_port}"
        logger.info(
            "Started loopback Mock Digital Wallet checkout listener at %s",
            _fallback_base_url,
        )
        return _fallback_base_url


def resolve_checkout_base_url(
    session_service: Any = None,
    artifact_service: Any = None,
) -> str:
    """Resolve base URL for Mock Digital Wallet checkout links."""
    configured = os.getenv("CHECKOUT_BASE_URL", "").strip().rstrip("/")
    if configured:
        return configured

    if _FASTAPI_CHECKOUT_MOUNTED or os.getenv("PYTEST_CURRENT_TEST"):
        port = os.getenv("PORT", "8000").strip() or "8000"
        return f"http://127.0.0.1:{port}"

    return _ensure_standalone_loopback_checkout_server(
        session_service=session_service,
        artifact_service=artifact_service,
    )


def _get_checkout_runner(request: Request) -> Runner:
    """Obtain shared ADK `Runner` for payment-completed session notifications."""
    existing: Runner | None = getattr(request.app.state, "runner", None)
    if existing is not None:
        return existing

    from app.agent import app as adk_app

    sess_svc = _fallback_session_service or services.get_session_service()
    art_svc = _fallback_artifact_service or services.get_artifact_service()
    runner = Runner(
        app=adk_app,
        session_service=sess_svc,
        artifact_service=art_svc,
        auto_create_session=True,
    )
    request.app.state.runner = runner
    request.app.state.agent_app_name = adk_app.name
    return runner


async def _run_agent_confirmation_turn(
    *,
    runner: Runner,
    user_id: str,
    session_id: str,
    prompt_text: str,
    fallback_text: str,
) -> str:
    """Invoke ADK `Runner` so the agent receives payment completion & confirms booking."""
    chunks: list[str] = []
    try:
        message = types.Content(
            role="user",
            parts=[types.Part.from_text(text=prompt_text)],
        )
        async for event in runner.run_async(
            user_id=user_id,
            session_id=session_id,
            new_message=message,
        ):
            if event.is_final_response() and event.content and event.content.parts:
                for part in event.content.parts:
                    if part.text:
                        chunks.append(part.text)
    except Exception:
        logger.warning(
            "Falling back to deterministic booking confirmation message after LLM error",
            exc_info=True,
        )
        return fallback_text

    combined = "\n".join(c.strip() for c in chunks if c.strip())
    return combined or fallback_text


async def notify_agent_and_caller_of_payment(
    *, request: Request, checkout: dict[str, Any]
) -> str:
    """Notify the originating ADK session of payment completion & queue WhatsApp push."""
    runner = _get_checkout_runner(request)
    app_name = checkout.get("app_name") or "app"
    user_id = checkout["user_id"]
    external_session_id = checkout["session_id"]
    store = get_rental_store()
    is_vertex_engine = bool(os.getenv("GOOGLE_CLOUD_AGENT_ENGINE_ID", "").strip())
    session_id = (
        store.get_mapped_adk_session_id(external_session_id) or external_session_id
        if is_vertex_engine
        else external_session_id
    )
    reservation_id = checkout["reservation_id"]
    wallet_label = WALLET_DISPLAY_LABELS.get(
        checkout.get("wallet_method") or "mockpay_balance",
        ("Mock Digital Wallet", ""),
    )[0]

    fallback_text = (
        f"Payment confirmed ({checkout['payment_reference']})! Your booking "
        f"{reservation_id} at {checkout['property_name']} ({checkout['city']}) from "
        f"{checkout['check_in_date']} to {checkout['check_out_date']} "
        f"(${checkout['amount_usd']} USD via {wallet_label}) is now CONFIRMED. "
        f"Standard check-in window: {checkout['check_in_window']}. "
        "Reply anytime when you are ready for your unit address, Wi-Fi password, and door PIN!"
    )

    try:
        session = await runner.session_service.get_session(
            app_name=app_name,
            user_id=user_id,
            session_id=session_id,
        )
        if session is None:
            initial_state: dict[str, Any] = {
                "has_verified_active_stay": True,
                "confirmed_session_reservation_ids": [reservation_id],
            }
            if checkout.get("channel") == "whatsapp":
                initial_state["channel"] = "whatsapp"
                initial_state["verified_caller_phone"] = checkout["guest_phone"]
                initial_state["sender_jid"] = checkout.get("sender_jid", "")
            session = await runner.session_service.create_session(
                app_name=app_name,
                user_id=user_id,
                session_id=session_id,
                state=initial_state,
            )
        else:
            existing_ids = list(
                session.state.get("confirmed_session_reservation_ids") or []
            )
            if reservation_id not in existing_ids:
                existing_ids.append(reservation_id)
            delta: dict[str, Any] = {
                "has_verified_active_stay": True,
                "confirmed_session_reservation_ids": existing_ids,
            }
            state_event = Event(
                author="system",
                actions=EventActions(state_delta=delta),
            )
            await runner.session_service.append_event(
                session=session,
                event=state_event,
            )

        webhook_prompt = (
            "[PAYMENT_GATEWAY_NOTIFICATION] Verified Mock Digital Wallet payment completed! "
            f"Reservation ID: {reservation_id} | Payment Ref: {checkout['payment_reference']} | "
            f"Property: {checkout['property_name']} ({checkout['property_id']}, {checkout['city']}) | "
            f"Guest: {checkout['guest_name']} ({checkout['guests_count']} guests) | "
            f"Dates: {checkout['check_in_date']} to {checkout['check_out_date']} ({checkout['nights']} nights) | "
            f"Total Paid: ${checkout['amount_usd']} USD via {wallet_label} | "
            f"Check-in Window: {checkout['check_in_window']}. "
            "Send a warm, concise booking confirmation message to the guest including their "
            "reservation ID, dates, total paid, and check-in window, and let them know they "
            "can ask anytime for Wi-Fi and check-in access instructions."
        )
        confirmation_text = await _run_agent_confirmation_turn(
            runner=runner,
            user_id=user_id,
            session_id=session_id,
            prompt_text=webhook_prompt,
            fallback_text=fallback_text,
        )
    except Exception:
        logger.exception("Error updating ADK session after payment completion")
        confirmation_text = fallback_text

    if checkout.get("channel") == "whatsapp" and checkout.get("sender_jid"):
        try:
            get_rental_store().enqueue_outbound_whatsapp(
                recipient_jid=checkout["sender_jid"],
                recipient_phone=checkout["guest_phone"],
                reservation_id=reservation_id,
                message_text=confirmation_text,
            )
        except Exception:
            logger.exception("Failed to enqueue proactive WhatsApp booking confirmation")
    elif checkout.get("channel") == "web" and external_session_id:
        try:
            web_msg_key = (
                store.get_external_session_key_for_adk_id(external_session_id)
                or external_session_id
            )
            store.append_web_chat_message(
                adk_session_id=web_msg_key,
                sender_role="agent",
                message_text=confirmation_text,
                hitl_status="none",
            )
        except Exception:
            logger.exception("Failed to append proactive Web App chat confirmation")

    return confirmation_text


def _render_wallet_layout(
    *,
    nonce: str,
    title: str,
    badge_text: str,
    badge_tone: str,
    body_html: str,
    include_progressive_js: bool = False,
) -> str:
    """Wrap escaped inner HTML in the responsive MockPay Digital Wallet shell."""
    tone_colors = {
        "brand": ("#0f766e", "#ccfbf1"),
        "success": ("#15803d", "#dcfce7"),
        "warn": ("#b45309", "#fef3c7"),
        "danger": ("#b91c1c", "#fee2e2"),
    }
    fg, bg = tone_colors.get(badge_tone, tone_colors["brand"])
    script_block = ""
    if include_progressive_js:
        script_block = f"""
        <script nonce="{_esc(nonce)}">
          (function () {{
            var form = document.getElementById('wallet-form');
            var btn = document.getElementById('pay-submit-btn');
            var cards = document.querySelectorAll('.wallet-option');
            for (var i = 0; i < cards.length; i++) {{
              cards[i].addEventListener('click', function () {{
                for (var j = 0; j < cards.length; j++) {{
                  cards[j].classList.remove('selected');
                }}
                this.classList.add('selected');
                var radio = this.querySelector('input[type="radio"]');
                if (radio) {{
                  radio.checked = true;
                }}
              }});
            }}
            if (form && btn) {{
              form.addEventListener('submit', function () {{
                btn.setAttribute('disabled', 'disabled');
                btn.textContent = 'Processing Digital Wallet Payment & Notifying Agent...';
              }});
            }}
          }})();
        </script>
        """

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{_esc(title)}</title>
  <style nonce="{_esc(nonce)}">
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #f1f5f9;
      color: #0f172a;
      padding: 24px 16px;
    }}
    .card {{
      max-width: 520px;
      margin: 0 auto;
      background: #ffffff;
      border-radius: 18px;
      box-shadow: 0 12px 32px rgba(15, 23, 42, 0.08);
      overflow: hidden;
      border: 1px solid #e2e8f0;
    }}
    .header {{
      background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%);
      color: #ffffff;
      padding: 22px 24px;
    }}
    .brand-row {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
    }}
    .brand-title {{
      font-size: 1.05rem;
      font-weight: 700;
      letter-spacing: 0.01em;
    }}
    .pill {{
      display: inline-block;
      padding: 4px 10px;
      border-radius: 999px;
      font-size: 0.75rem;
      font-weight: 600;
      color: {fg};
      background: {bg};
    }}
    .content {{ padding: 24px; }}
    .summary-box {{
      background: #f8fafc;
      border: 1px solid #e2e8f0;
      border-radius: 12px;
      padding: 16px;
      margin-bottom: 20px;
    }}
    .summary-row {{
      display: flex;
      justify-content: space-between;
      margin: 7px 0;
      font-size: 0.92rem;
    }}
    .summary-label {{ color: #64748b; }}
    .summary-val {{ font-weight: 600; text-align: right; }}
    .total-row {{
      border-top: 1px solid #cbd5e1;
      margin-top: 12px;
      padding-top: 12px;
      display: flex;
      justify-content: space-between;
      font-size: 1.12rem;
      font-weight: 700;
    }}
    .section-title {{
      font-size: 0.88rem;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: #475569;
      margin: 0 0 10px 0;
    }}
    .wallet-option {{
      display: flex;
      align-items: center;
      gap: 12px;
      border: 2px solid #e2e8f0;
      border-radius: 12px;
      padding: 12px 14px;
      margin-bottom: 10px;
      cursor: pointer;
      transition: border-color 0.15s ease, background 0.15s ease;
    }}
    .wallet-option.selected {{
      border-color: #0f766e;
      background: #f0fdfa;
    }}
    .wallet-meta-title {{ font-weight: 600; font-size: 0.95rem; }}
    .wallet-meta-sub {{ color: #64748b; font-size: 0.8rem; margin-top: 2px; }}
    .pay-btn {{
      width: 100%;
      margin-top: 14px;
      padding: 15px 18px;
      border: none;
      border-radius: 12px;
      background: #0f766e;
      color: #ffffff;
      font-size: 1rem;
      font-weight: 700;
      cursor: pointer;
    }}
    .pay-btn:disabled {{
      background: #64748b;
      cursor: wait;
    }}
    .receipt-banner {{
      background: #f0fdf4;
      border: 1px solid #bbf7d0;
      border-radius: 12px;
      padding: 16px;
      margin-bottom: 18px;
    }}
    .notice-banner {{
      background: #fffbeb;
      border: 1px solid #fde68a;
      border-radius: 12px;
      padding: 16px;
    }}
    .foot {{
      margin-top: 16px;
      font-size: 0.78rem;
      color: #64748b;
      text-align: center;
    }}
  </style>
</head>
<body>
  <div class="card">
    <div class="header">
      <div class="brand-row">
        <div class="brand-title">MockPay Digital Wallet</div>
        <span class="pill">{_esc(badge_text)}</span>
      </div>
    </div>
    <div class="content">
      {body_html}
      <div class="foot">Sandbox Mock Digital Wallet • Zero real card charges</div>
    </div>
  </div>
  {script_block}
</body>
</html>"""


def _render_receipt_body(checkout: dict[str, Any], agent_note: str = "") -> str:
    wallet_title = WALLET_DISPLAY_LABELS.get(
        checkout.get("wallet_method") or "mockpay_balance",
        ("Mock Digital Wallet", ""),
    )[0]
    masked_phone = mask_phone_for_display(checkout["guest_phone"])
    note_html = ""
    if agent_note:
        note_html = (
            f'<p style="margin:8px 0 0 0;font-size:0.88rem;color:#166534;">'
            f"{_esc(agent_note)}</p>"
        )

    return f"""
      <div class="receipt-banner">
        <div style="font-weight:700;font-size:1.05rem;color:#15803d;">
          Payment Completed &amp; Booking Confirmed
        </div>
        <div style="font-size:0.9rem;color:#166534;margin-top:4px;">
          Our Rental Support AI Agent has been notified of your payment and confirmed your stay.
        </div>
        {note_html}
      </div>
      <div class="summary-box">
        <div class="summary-row">
          <span class="summary-label">Reservation ID</span>
          <span class="summary-val">{_esc(checkout.get("reservation_id"))}</span>
        </div>
        <div class="summary-row">
          <span class="summary-label">Payment Reference</span>
          <span class="summary-val">{_esc(checkout.get("payment_reference"))}</span>
        </div>
        <div class="summary-row">
          <span class="summary-label">Property</span>
          <span class="summary-val">{_esc(checkout["property_name"])} ({_esc(checkout["city"])})</span>
        </div>
        <div class="summary-row">
          <span class="summary-label">Guest</span>
          <span class="summary-val">{_esc(checkout["guest_name"])} ({_esc(masked_phone)})</span>
        </div>
        <div class="summary-row">
          <span class="summary-label">Stay Dates</span>
          <span class="summary-val">{_esc(checkout["check_in_date"])} &rarr; {_esc(checkout["check_out_date"])} ({_esc(checkout["nights"])} nights)</span>
        </div>
        <div class="summary-row">
          <span class="summary-label">Check-In Window</span>
          <span class="summary-val">{_esc(checkout["check_in_window"])}</span>
        </div>
        <div class="summary-row">
          <span class="summary-label">Paid With</span>
          <span class="summary-val">{_esc(wallet_title)}</span>
        </div>
        <div class="total-row">
          <span>Total Paid</span>
          <span>${_esc(checkout["amount_usd"])} USD</span>
        </div>
      </div>
    """


@checkout_router.get("/{checkout_token}", response_class=HTMLResponse)
async def view_mock_wallet_checkout(
    checkout_token: str,
    request: Request,
) -> HTMLResponse:
    """Render the Mock Digital Wallet web checkout page."""
    nonce = secrets.token_urlsafe(18)

    if not _enforce_checkout_ip_rate_limit(request):
        resp = HTMLResponse(
            content=_render_wallet_layout(
                nonce=nonce,
                title="Too Many Requests • MockPay",
                badge_text="Rate Limited",
                badge_tone="warn",
                body_html='<div class="notice-banner">Too many checkout requests. Please wait a moment and refresh.</div>',
            ),
            status_code=429,
        )
        _apply_checkout_security_headers(resp, nonce)
        return resp

    checkout = get_rental_store().get_booking_checkout(checkout_token)
    if checkout is None:
        resp = HTMLResponse(
            content=_render_wallet_layout(
                nonce=nonce,
                title="Checkout Not Found • MockPay",
                badge_text="Invalid Link",
                badge_tone="danger",
                body_html=(
                    '<div class="notice-banner">'
                    "<strong>Payment link not found.</strong><br/>"
                    "Please return to Property Rentals chat and ask the assistant to generate a fresh booking payment link."
                    "</div>"
                ),
            ),
            status_code=404,
        )
        _apply_checkout_security_headers(resp, nonce)
        return resp

    if checkout["status"] == "paid":
        resp = HTMLResponse(
            content=_render_wallet_layout(
                nonce=nonce,
                title=f"Receipt {checkout.get('reservation_id')} • MockPay",
                badge_text="Paid",
                badge_tone="success",
                body_html=_render_receipt_body(checkout),
            ),
            status_code=200,
        )
        _apply_checkout_security_headers(resp, nonce)
        return resp

    if checkout["status"] in ("expired", "conflict"):
        reason_msg = (
            "This payment link expired after 30 minutes."
            if checkout["status"] == "expired"
            else "Those dates were just reserved by another guest before payment completed."
        )
        resp = HTMLResponse(
            content=_render_wallet_layout(
                nonce=nonce,
                title="Link Unavailable • MockPay",
                badge_text=checkout["status"].capitalize(),
                badge_tone="warn",
                body_html=(
                    f'<div class="notice-banner"><strong>{_esc(reason_msg)}</strong><br/>'
                    "Return to your chat and ask Property Support for updated availability or a fresh payment link.</div>"
                ),
            ),
            status_code=410,
        )
        _apply_checkout_security_headers(resp, nonce)
        return resp

    csrf_token = secrets.token_urlsafe(32)
    masked_phone = mask_phone_for_display(checkout["guest_phone"])

    wallet_cards_html: list[str] = []
    for idx, (method_key, (label, subtitle)) in enumerate(
        WALLET_DISPLAY_LABELS.items()
    ):
        checked_attr = 'checked="checked"' if idx == 0 else ""
        selected_cls = "wallet-option selected" if idx == 0 else "wallet-option"
        wallet_cards_html.append(
            f"""
            <label class="{selected_cls}">
              <input type="radio" name="wallet_method" value="{_esc(method_key)}" {checked_attr} />
              <div>
                <div class="wallet-meta-title">{_esc(label)}</div>
                <div class="wallet-meta-sub">{_esc(subtitle)}</div>
              </div>
            </label>
            """
        )

    pending_body = f"""
      <div class="summary-box">
        <div class="summary-row">
          <span class="summary-label">Property</span>
          <span class="summary-val">{_esc(checkout["property_name"])} ({_esc(checkout["city"])})</span>
        </div>
        <div class="summary-row">
          <span class="summary-label">Guest</span>
          <span class="summary-val">{_esc(checkout["guest_name"])} ({_esc(checkout["guests_count"])} guests)</span>
        </div>
        <div class="summary-row">
          <span class="summary-label">Contact Phone</span>
          <span class="summary-val">{_esc(masked_phone)}</span>
        </div>
        <div class="summary-row">
          <span class="summary-label">Check-In &rarr; Check-Out</span>
          <span class="summary-val">{_esc(checkout["check_in_date"])} &rarr; {_esc(checkout["check_out_date"])}</span>
        </div>
        <div class="summary-row">
          <span class="summary-label">Rate Breakdown</span>
          <span class="summary-val">{_esc(checkout["nights"])} nights &times; ${_esc(checkout["nightly_rate_usd"])}/night</span>
        </div>
        <div class="total-row">
          <span>Amount Due</span>
          <span>${_esc(checkout["amount_usd"])} USD</span>
        </div>
      </div>

      <form id="wallet-form" method="post" action="/checkout/{_esc(checkout["checkout_token"])}/pay">
        <input type="hidden" name="csrf_token" value="{_esc(csrf_token)}" />
        <div class="section-title">Select Digital Wallet Method</div>
        {"".join(wallet_cards_html)}
        <button id="pay-submit-btn" class="pay-btn" type="submit">
          Pay ${_esc(checkout["amount_usd"])} USD Now
        </button>
      </form>
    """

    resp = HTMLResponse(
        content=_render_wallet_layout(
            nonce=nonce,
            title=f"Checkout • {checkout['property_name']}",
            badge_text="Secure Wallet",
            badge_tone="brand",
            body_html=pending_body,
            include_progressive_js=True,
        ),
        status_code=200,
    )
    _apply_checkout_security_headers(resp, nonce)
    _set_csrf_cookie(resp, request, csrf_token)
    return resp


@checkout_router.post("/{checkout_token}/pay", response_class=HTMLResponse)
async def submit_mock_wallet_payment(
    checkout_token: str,
    request: Request,
    csrf_token: Annotated[str, Form()] = "",
    wallet_method: Annotated[str, Form()] = "mockpay_balance",
) -> HTMLResponse:
    """Process Mock Digital Wallet payment, notify ADK agent, and confirm booking."""
    nonce = secrets.token_urlsafe(18)

    if not _enforce_checkout_ip_rate_limit(request):
        resp = HTMLResponse(
            content=_render_wallet_layout(
                nonce=nonce,
                title="Too Many Requests • MockPay",
                badge_text="Rate Limited",
                badge_tone="warn",
                body_html='<div class="notice-banner">Too many payment attempts. Please wait a moment.</div>',
            ),
            status_code=429,
        )
        _apply_checkout_security_headers(resp, nonce)
        return resp

    if not _verify_csrf_token(request, csrf_token):
        resp = HTMLResponse(
            content=_render_wallet_layout(
                nonce=nonce,
                title="Session Expired • MockPay",
                badge_text="Verification Needed",
                badge_tone="danger",
                body_html=(
                    '<div class="notice-banner">'
                    "<strong>Security verification token expired or invalid.</strong><br/>"
                    f'Please <a href="/checkout/{_esc(checkout_token)}">reload the checkout page</a> and try again.'
                    "</div>"
                ),
            ),
            status_code=403,
        )
        _apply_checkout_security_headers(resp, nonce)
        return resp

    clean_method = wallet_method.strip().lower()
    if clean_method not in VALID_WALLET_METHODS:
        resp = HTMLResponse(
            content=_render_wallet_layout(
                nonce=nonce,
                title="Invalid Method • MockPay",
                badge_text="Invalid Input",
                badge_tone="danger",
                body_html='<div class="notice-banner">Selected wallet instrument is not recognized.</div>',
            ),
            status_code=400,
        )
        _apply_checkout_security_headers(resp, nonce)
        return resp

    outcome = get_rental_store().complete_booking_checkout(
        checkout_token=checkout_token,
        wallet_method=clean_method,
    )
    status = outcome.get("status")

    if status == "not_found":
        resp = HTMLResponse(
            content=_render_wallet_layout(
                nonce=nonce,
                title="Checkout Not Found • MockPay",
                badge_text="Not Found",
                badge_tone="danger",
                body_html='<div class="notice-banner">Payment checkout link was not found.</div>',
            ),
            status_code=404,
        )
        _apply_checkout_security_headers(resp, nonce)
        return resp

    if status == "expired":
        resp = HTMLResponse(
            content=_render_wallet_layout(
                nonce=nonce,
                title="Checkout Expired • MockPay",
                badge_text="Expired",
                badge_tone="warn",
                body_html=(
                    '<div class="notice-banner">'
                    "<strong>This payment link has expired.</strong> No charge was made. "
                    "Please ask the rental assistant in chat for a fresh payment link."
                    "</div>"
                ),
            ),
            status_code=410,
        )
        _apply_checkout_security_headers(resp, nonce)
        return resp

    if status == "conflict":
        resp = HTMLResponse(
            content=_render_wallet_layout(
                nonce=nonce,
                title="Dates Unavailable • MockPay",
                badge_text="Dates Taken",
                badge_tone="warn",
                body_html=(
                    '<div class="notice-banner">'
                    "<strong>Selected dates were just booked by another guest.</strong> "
                    "Your wallet was not charged. Return to chat to pick alternative dates."
                    "</div>"
                ),
            ),
            status_code=409,
        )
        _apply_checkout_security_headers(resp, nonce)
        return resp

    if status != "paid":
        resp = HTMLResponse(
            content=_render_wallet_layout(
                nonce=nonce,
                title="Payment Error • MockPay",
                badge_text="Error",
                badge_tone="danger",
                body_html='<div class="notice-banner">Unable to complete payment right now. Please try again.</div>',
            ),
            status_code=500,
        )
        _apply_checkout_security_headers(resp, nonce)
        return resp

    paid_checkout = outcome["checkout"]
    agent_note = ""
    if not outcome.get("already_paid"):
        agent_reply = await notify_agent_and_caller_of_payment(
            request=request,
            checkout=paid_checkout,
        )
        agent_note = f"Agent confirmation sent: {agent_reply}"

    resp = HTMLResponse(
        content=_render_wallet_layout(
            nonce=nonce,
            title=f"Confirmed {paid_checkout['reservation_id']} • MockPay",
            badge_text="Confirmed",
            badge_tone="success",
            body_html=_render_receipt_body(paid_checkout, agent_note=agent_note),
        ),
        status_code=200,
    )
    _apply_checkout_security_headers(resp, nonce)
    return resp
