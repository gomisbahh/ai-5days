"""Customer-facing Property Rentals Web App (/web) with floating Agent Chat & WhatsApp parity."""

from __future__ import annotations

import collections
import html
import logging
import os
import secrets
import time
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    File,
    Form,
    Header,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import HTMLResponse, RedirectResponse
from google.adk.events import Event, EventActions
from google.adk.runners import Runner
from google.genai import types

from app.store import get_rental_store
from app.whatsapp_inbound import (
    MAX_TEXT_CHARS,
    _get_or_init_runner,
    read_validated_voice_note,
)

logger = logging.getLogger(__name__)

web_router = APIRouter(tags=["web_app"])

WEB_RATE_WINDOW_SECONDS = 60.0
WEB_RATE_MAX_MESSAGES = 25
_web_rate_buckets: dict[str, collections.deque[float]] = {}


def _esc(value: Any) -> str:
    """Context-safe HTML text and double-quoted attribute escaping."""
    return html.escape(str(value if value is not None else ""), quote=True)


def _web_session_ttl_seconds() -> int:
    raw = os.getenv("WEB_SESSION_TTL_SECONDS", "7200").strip()
    try:
        return max(300, int(raw))
    except ValueError:
        return 7200


def _apply_web_app_security_headers(
    response: Response, nonce: str | None = None
) -> None:
    """Apply strict CSP, anti-clickjacking, nosniff, and no-store headers."""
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
    else:
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; frame-ancestors 'none'"
        )
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Permissions-Policy"] = (
        "camera=(), geolocation=(), microphone=(self)"
    )


def _read_session_cookie(request: Request) -> str:
    return (
        request.cookies.get("__Host-rental_web_sid")
        or request.cookies.get("rental_web_sid")
        or ""
    ).strip()


def _read_csrf_cookie(request: Request) -> str:
    return (
        request.cookies.get("__Host-rental_web_csrf")
        or request.cookies.get("rental_web_csrf")
        or ""
    ).strip()


def _is_https_request(request: Request) -> bool:
    proto = (request.headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip().lower()
    return request.url.scheme == "https" or proto == "https"


def _set_web_session_cookies(
    response: Response,
    request: Request,
    *,
    session_token: str,
    csrf_token: str,
) -> None:
    is_https = _is_https_request(request)
    sid_name = "__Host-rental_web_sid" if is_https else "rental_web_sid"
    csrf_name = "__Host-rental_web_csrf" if is_https else "rental_web_csrf"
    cookie_path = "/" if is_https else "/web"
    ttl = _web_session_ttl_seconds()

    response.set_cookie(
        key=sid_name,
        value=session_token,
        max_age=ttl,
        httponly=True,
        secure=is_https,
        samesite="strict",
        path=cookie_path,
    )
    response.set_cookie(
        key=csrf_name,
        value=csrf_token,
        max_age=ttl,
        httponly=True,
        secure=is_https,
        samesite="strict",
        path=cookie_path,
    )


def _enforce_web_chat_rate_limit(key: str) -> None:
    now = time.monotonic()
    bucket = _web_rate_buckets.get(key)
    if bucket is None:
        if len(_web_rate_buckets) >= 2000:
            oldest = next(iter(_web_rate_buckets))
            _web_rate_buckets.pop(oldest, None)
        bucket = collections.deque()
        _web_rate_buckets[key] = bucket

    cutoff = now - WEB_RATE_WINDOW_SECONDS
    while bucket and bucket[0] < cutoff:
        bucket.popleft()

    if len(bucket) >= WEB_RATE_MAX_MESSAGES:
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded. Please wait a moment before sending more messages.",
        )
    bucket.append(now)


async def _ensure_web_adk_session(
    runner: Runner,
    app_name: str,
    adk_user_id: str,
    external_session_id: str,
) -> str:
    """Create or retrieve the ADK session pinned to `channel='web'` (Vertex-compatible)."""
    store = get_rental_store()
    is_vertex_engine = bool(os.getenv("GOOGLE_CLOUD_AGENT_ENGINE_ID", "").strip())

    if is_vertex_engine:
        mapped_id = store.get_mapped_adk_session_id(external_session_id)
        if mapped_id:
            session = await runner.session_service.get_session(
                app_name=app_name,
                user_id=adk_user_id,
                session_id=mapped_id,
            )
            if session is not None:
                return session.id
        created = await runner.session_service.create_session(
            app_name=app_name,
            user_id=adk_user_id,
            state={"channel": "web"},
        )
        store.save_mapped_adk_session_id(external_session_id, created.id)
        return created.id

    session = await runner.session_service.get_session(
        app_name=app_name,
        user_id=adk_user_id,
        session_id=external_session_id,
    )
    if session is None:
        created = await runner.session_service.create_session(
            app_name=app_name,
            user_id=adk_user_id,
            session_id=external_session_id,
            state={"channel": "web"},
        )
        return created.id

    if session.state.get("channel") != "web":
        state_event = Event(
            author="system",
            actions=EventActions(state_delta={"channel": "web"}),
        )
        await runner.session_service.append_event(session=session, event=state_event)
    return session.id


def _render_storefront_html(
    *,
    nonce: str,
    csrf_token: str,
) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="csrf-token" content="{_esc(csrf_token)}" />
  <title>StayVibe Property Rentals • AI Concierge</title>
  <style nonce="{_esc(nonce)}">
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #f8fafc;
      color: #0f172a;
      min-height: 100vh;
    }}
    .topbar {{
      background: #0f172a;
      color: #ffffff;
      padding: 18px 28px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
    }}
    .brand {{ font-size: 1.2rem; font-weight: 700; letter-spacing: -0.01em; }}
    .brand-sub {{ font-size: 0.85rem; color: #94a3b8; }}
    .hero {{
      max-width: 1080px;
      margin: 28px auto 12px auto;
      padding: 0 20px;
    }}
    .hero h1 {{ margin: 0 0 8px 0; font-size: 1.75rem; }}
    .hero p {{ margin: 0; color: #475569; font-size: 0.98rem; max-width: 720px; }}
    .grid {{
      max-width: 1080px;
      margin: 22px auto 96px auto;
      padding: 0 20px;
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
      gap: 20px;
    }}
    .prop-card {{
      background: #ffffff;
      border: 1px solid #e2e8f0;
      border-radius: 16px;
      padding: 20px;
      display: flex;
      flex-direction: column;
      box-shadow: 0 6px 20px rgba(15, 23, 42, 0.04);
    }}
    .prop-top {{ display: flex; justify-content: space-between; align-items: center; }}
    .city-badge {{
      background: #ccfbf1;
      color: #0f766e;
      padding: 4px 10px;
      border-radius: 999px;
      font-size: 0.76rem;
      font-weight: 700;
    }}
    .code-badge {{ font-size: 0.75rem; color: #64748b; font-family: monospace; }}
    .prop-title {{ margin: 12px 0 4px 0; font-size: 1.18rem; }}
    .prop-addr {{ margin: 0 0 12px 0; color: #64748b; font-size: 0.88rem; }}
    .prop-meta {{
      display: flex;
      justify-content: space-between;
      padding: 10px 0;
      border-top: 1px solid #f1f5f9;
      border-bottom: 1px solid #f1f5f9;
      font-size: 0.92rem;
    }}
    .prop-hours {{ margin: 10px 0; font-size: 0.8rem; color: #475569; }}
    .chips {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 16px; flex: 1; align-content: flex-start; }}
    .chip {{
      background: #f1f5f9;
      color: #334155;
      font-size: 0.75rem;
      padding: 4px 8px;
      border-radius: 6px;
    }}
    .card-chat-btn {{
      width: 100%;
      padding: 11px 14px;
      border: 1px solid #0f766e;
      background: #f0fdfa;
      color: #0f766e;
      font-weight: 700;
      border-radius: 10px;
      cursor: pointer;
      font-size: 0.9rem;
    }}
    .card-chat-btn:hover {{ background: #ccfbf1; }}

    /* Floating Chat Launcher Icon */
    .chat-launcher {{
      position: fixed;
      right: 24px;
      bottom: 24px;
      width: 62px;
      height: 62px;
      border-radius: 50%;
      border: none;
      background: #0f766e;
      color: #ffffff;
      box-shadow: 0 10px 28px rgba(15, 118, 110, 0.38);
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      z-index: 1000;
    }}
    .chat-launcher:hover {{ background: #115e59; }}
    .unread-badge {{
      position: absolute;
      top: -4px;
      right: -4px;
      min-width: 22px;
      height: 22px;
      padding: 0 6px;
      border-radius: 999px;
      background: #ef4444;
      color: #ffffff;
      font-size: 0.75rem;
      font-weight: 700;
      display: flex;
      align-items: center;
      justify-content: center;
    }}
    .unread-badge[hidden] {{ display: none; }}

    /* Slide-Up Chat Drawer */
    .chat-drawer {{
      position: fixed;
      right: 24px;
      bottom: 98px;
      width: 390px;
      max-width: calc(100vw - 32px);
      height: 560px;
      max-height: calc(100vh - 126px);
      background: #ffffff;
      border: 1px solid #cbd5e1;
      border-radius: 18px;
      box-shadow: 0 18px 48px rgba(15, 23, 42, 0.18);
      display: flex;
      flex-direction: column;
      overflow: hidden;
      z-index: 1001;
    }}
    .chat-drawer[hidden] {{ display: none; }}
    .drawer-header {{
      background: #0f172a;
      color: #ffffff;
      padding: 14px 16px;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }}
    .drawer-title {{ font-weight: 700; font-size: 0.98rem; }}
    .drawer-sub {{ font-size: 0.74rem; color: #94a3b8; margin-top: 2px; }}
    .drawer-actions {{ display: flex; gap: 8px; align-items: center; }}
    .hdr-btn {{
      background: rgba(255, 255, 255, 0.12);
      color: #ffffff;
      border: none;
      border-radius: 8px;
      padding: 6px 10px;
      font-size: 0.76rem;
      cursor: pointer;
    }}
    .hdr-btn:hover {{ background: rgba(255, 255, 255, 0.22); }}
    .status-bar {{
      background: #fef3c7;
      color: #92400e;
      font-size: 0.78rem;
      padding: 7px 14px;
      border-bottom: 1px solid #fde68a;
    }}
    .status-bar[hidden] {{ display: none; }}
    .messages {{
      flex: 1;
      overflow-y: auto;
      padding: 14px;
      background: #f8fafc;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }}
    .bubble {{
      max-width: 85%;
      padding: 10px 13px;
      border-radius: 14px;
      font-size: 0.89rem;
      line-height: 1.45;
      white-space: pre-wrap;
      word-break: break-word;
    }}
    .bubble-user {{
      align-self: flex-end;
      background: #0f766e;
      color: #ffffff;
      border-bottom-right-radius: 4px;
    }}
    .bubble-agent {{
      align-self: flex-start;
      background: #ffffff;
      color: #0f172a;
      border: 1px solid #e2e8f0;
      border-bottom-left-radius: 4px;
    }}
    .bubble-agent a {{
      color: #0f766e;
      font-weight: 700;
      text-decoration: underline;
    }}
    .bubble-typing {{
      display: inline-flex;
      align-items: center;
      gap: 5px;
      padding: 12px 14px;
    }}
    .typing-dot {{
      width: 7px;
      height: 7px;
      border-radius: 50%;
      background: #0f766e;
      opacity: 0.35;
      animation: typingBounce 1.2s infinite ease-in-out;
    }}
    .typing-dot:nth-child(2) {{
      animation-delay: 0.2s;
    }}
    .typing-dot:nth-child(3) {{
      animation-delay: 0.4s;
    }}
    @keyframes typingBounce {{
      0%, 80%, 100% {{
        transform: translateY(0);
        opacity: 0.35;
      }}
      40% {{
        transform: translateY(-4px);
        opacity: 1;
      }}
    }}
    .hitl-pill {{
      display: inline-block;
      margin-top: 6px;
      padding: 3px 8px;
      border-radius: 999px;
      background: #fef3c7;
      color: #92400e;
      font-size: 0.72rem;
      font-weight: 700;
    }}
    .composer {{
      padding: 10px 12px;
      border-top: 1px solid #e2e8f0;
      background: #ffffff;
      display: flex;
      gap: 6px;
      align-items: center;
    }}
    .chat-input {{
      flex: 1;
      border: 1px solid #cbd5e1;
      border-radius: 10px;
      padding: 9px 11px;
      font-size: 0.88rem;
    }}
    .icon-btn {{
      border: 1px solid #cbd5e1;
      background: #f8fafc;
      color: #334155;
      border-radius: 10px;
      padding: 8px 10px;
      cursor: pointer;
      font-size: 0.82rem;
      font-weight: 600;
    }}
    .icon-btn.recording {{
      background: #fee2e2;
      border-color: #ef4444;
      color: #b91c1c;
    }}
    .send-btn {{
      border: none;
      background: #0f766e;
      color: #ffffff;
      border-radius: 10px;
      padding: 9px 13px;
      font-weight: 700;
      font-size: 0.86rem;
      cursor: pointer;
    }}
    .send-btn:disabled {{ background: #94a3b8; cursor: wait; }}
  </style>
</head>
<body>
  <header class="topbar">
    <div>
      <div class="brand">StayVibe Property Rentals</div>
      <div class="brand-sub">Book &amp; Manage Stays Directly with our 24/7 AI Concierge</div>
    </div>
  </header>

  <section class="hero">
    <h1>Find &amp; Book Your Next Stay</h1>
    <p>
      Click the chat icon in the bottom-right corner to talk with our AI assistant directly —
      search available properties, book via Digital Wallet, check Wi-Fi &amp; door PINs, reschedule, or request support.
    </p>
  </section>

  <button
    id="chat-launcher-btn"
    class="chat-launcher"
    type="button"
    aria-label="Open chat with Rental Support Agent"
    title="Chat with Rental Support Agent"
  >
    <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
      <path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"></path>
    </svg>
    <span id="chat-unread-badge" class="unread-badge" hidden="hidden">0</span>
  </button>

  <section id="chat-drawer" class="chat-drawer" hidden="hidden" aria-label="Rental Support Agent Chat">
    <div class="drawer-header">
      <div>
        <div class="drawer-title">Rental Support AI</div>
        <div class="drawer-sub">Text &amp; Voice Notes &bull; Instant Wallet Booking</div>
      </div>
      <div class="drawer-actions">
        <button id="chat-reset-btn" class="hdr-btn" type="button">New Chat</button>
        <button id="chat-close-btn" class="hdr-btn" type="button" aria-label="Minimize chat">&times;</button>
      </div>
    </div>
    <div id="chat-status-bar" class="status-bar" hidden="hidden"></div>
    <div id="chat-messages" class="messages"></div>
    <form id="chat-form" class="composer">
      <input
        id="chat-file-input"
        type="file"
        accept="audio/ogg,audio/webm,audio/wav,audio/mpeg,audio/mp4"
        hidden="hidden"
      />
      <button id="chat-mic-btn" class="icon-btn" type="button" title="Record voice note">Mic</button>
      <button id="chat-attach-btn" class="icon-btn" type="button" title="Attach audio file">Audio</button>
      <input
        id="chat-input"
        class="chat-input"
        type="text"
        maxlength="4096"
        placeholder="Ask availability, book, Wi-Fi, reschedule..."
        autocomplete="off"
      />
      <button id="chat-send-btn" class="send-btn" type="submit">Send</button>
    </form>
  </section>

  <script nonce="{_esc(nonce)}">
    (function () {{
      var csrfMeta = document.querySelector('meta[name="csrf-token"]');
      var csrfToken = csrfMeta ? csrfMeta.getAttribute('content') || '' : '';
      var launcherBtn = document.getElementById('chat-launcher-btn');
      var unreadBadge = document.getElementById('chat-unread-badge');
      var drawer = document.getElementById('chat-drawer');
      var closeBtn = document.getElementById('chat-close-btn');
      var resetBtn = document.getElementById('chat-reset-btn');
      var statusBar = document.getElementById('chat-status-bar');
      var messagesEl = document.getElementById('chat-messages');
      var chatForm = document.getElementById('chat-form');
      var chatInput = document.getElementById('chat-input');
      var sendBtn = document.getElementById('chat-send-btn');
      var micBtn = document.getElementById('chat-mic-btn');
      var attachBtn = document.getElementById('chat-attach-btn');
      var fileInput = document.getElementById('chat-file-input');

      var lastMessageId = 0;
      var unreadCount = 0;
      var inFlightTurns = 0;
      var mediaRecorder = null;
      var recordedChunks = [];

      function showStatus(text) {{
        if (!statusBar) return;
        if (!text) {{
          statusBar.setAttribute('hidden', 'hidden');
          statusBar.textContent = '';
          return;
        }}
        statusBar.textContent = text;
        statusBar.removeAttribute('hidden');
      }}

      function updateUnreadBadge() {{
        if (!unreadBadge) return;
        if (unreadCount > 0) {{
          unreadBadge.textContent = String(unreadCount);
          unreadBadge.removeAttribute('hidden');
        }} else {{
          unreadBadge.textContent = '0';
          unreadBadge.setAttribute('hidden', 'hidden');
        }}
      }}

      function appendSafeFormattedText(container, rawText) {{
        var urlRegex = /(https?:\\/\\/[^\\s<>"]+)/g;
        var parts = String(rawText || '').split(urlRegex);
        for (var i = 0; i < parts.length; i++) {{
          var part = parts[i];
          if (!part) continue;
          if (/^https?:\\/\\//i.test(part)) {{
            var cleanUrl = part.replace(/[.,;!?)]+$/, '');
            var trailing = part.slice(cleanUrl.length);
            var link = document.createElement('a');
            link.setAttribute('href', cleanUrl);
            link.setAttribute('target', '_blank');
            link.setAttribute('rel', 'noopener noreferrer');
            link.textContent = cleanUrl;
            container.appendChild(link);
            if (trailing) {{
              container.appendChild(document.createTextNode(trailing));
            }}
          }} else {{
            container.appendChild(document.createTextNode(part));
          }}
        }}
      }}

      function renderMessageBubble(role, text, hitlStatus) {{
        if (!messagesEl) return;
        var bubble = document.createElement('div');
        bubble.className = role === 'user' ? 'bubble bubble-user' : 'bubble bubble-agent';
        appendSafeFormattedText(bubble, text);

        if (hitlStatus === 'pending_confirmation') {{
          var br = document.createElement('br');
          var pill = document.createElement('span');
          pill.className = 'hitl-pill';
          pill.textContent = 'Awaiting Human Manager Confirmation';
          bubble.appendChild(br);
          bubble.appendChild(pill);
        }}

        messagesEl.appendChild(bubble);
        messagesEl.scrollTop = messagesEl.scrollHeight;
      }}

      function renderWelcomeIfEmpty() {{
        if (!messagesEl || messagesEl.childNodes.length > 0) return;
        renderMessageBubble(
          'agent',
          'Welcome! Ask me to search available properties',
          'none'
        );
      }}

      function openDrawer() {{
        if (!drawer) return;
        drawer.removeAttribute('hidden');
        unreadCount = 0;
        updateUnreadBadge();
        renderWelcomeIfEmpty();
        if (chatInput) chatInput.focus();
      }}

      function closeDrawer() {{
        if (!drawer) return;
        drawer.setAttribute('hidden', 'hidden');
      }}

      async function loadHistory() {{
        try {{
          var resp = await fetch('/web/chat/history', {{ credentials: 'same-origin' }});
          if (!resp.ok) return;
          var data = await resp.json();
          messagesEl.replaceChildren();
          var items = Array.isArray(data.messages) ? data.messages : [];
          for (var i = 0; i < items.length; i++) {{
            var m = items[i];
            renderMessageBubble(m.sender_role, m.message_text, m.hitl_status);
            if (m.message_id > lastMessageId) lastMessageId = m.message_id;
          }}
          if (items.length === 0) {{
            renderWelcomeIfEmpty();
          }}
        }} catch (_e) {{
          showStatus('Unable to load prior chat history.');
        }}
      }}

      async function pollEvents() {{
        if (inFlightTurns > 0) return;
        try {{
          var resp = await fetch(
            '/web/chat/events?after_id=' + encodeURIComponent(String(lastMessageId)),
            {{ credentials: 'same-origin' }}
          );
          if (!resp.ok || inFlightTurns > 0) return;
          var data = await resp.json();
          if (inFlightTurns > 0) return;
          var items = Array.isArray(data.messages) ? data.messages : [];
          for (var i = 0; i < items.length; i++) {{
            var m = items[i];
            if (m.message_id <= lastMessageId) continue;
            lastMessageId = m.message_id;
            renderMessageBubble(m.sender_role, m.message_text, m.hitl_status);
            if (drawer && drawer.hasAttribute('hidden') && m.sender_role !== 'user') {{
              unreadCount += 1;
              updateUnreadBadge();
            }}
          }}
        }} catch (_e) {{
          // Ignore transient poll errors
        }}
      }}

      function showTypingIndicator() {{
        if (!messagesEl) return null;
        var existing = document.getElementById('chat-typing-indicator');
        if (existing) return existing;
        var bubble = document.createElement('div');
        bubble.id = 'chat-typing-indicator';
        bubble.className = 'bubble bubble-agent bubble-typing';
        bubble.setAttribute('aria-label', 'Rental Support AI is thinking');
        bubble.setAttribute('role', 'status');
        for (var i = 0; i < 3; i++) {{
          var dot = document.createElement('span');
          dot.className = 'typing-dot';
          bubble.appendChild(dot);
        }}
        messagesEl.appendChild(bubble);
        messagesEl.scrollTop = messagesEl.scrollHeight;
        return bubble;
      }}

      function hideTypingIndicator() {{
        var existing = document.getElementById('chat-typing-indicator');
        if (existing && existing.parentNode) {{
          existing.parentNode.removeChild(existing);
        }}
      }}

      async function sendTurn(textValue, audioBlob, filename) {{
        showStatus('');
        inFlightTurns += 1;
        if (sendBtn) {{
          sendBtn.setAttribute('disabled', 'disabled');
          sendBtn.textContent = '...';
        }}
        var form = new FormData();
        if (textValue) form.set('text', textValue);
        if (audioBlob) form.set('voice_note', audioBlob, filename || 'voice-note.webm');

        var displayUser = textValue || '[Voice note sent]';
        renderMessageBubble('user', displayUser, 'none');
        showTypingIndicator();

        try {{
          var resp = await fetch('/web/chat/message', {{
            method: 'POST',
            credentials: 'same-origin',
            headers: {{ 'X-CSRF-Token': csrfToken }},
            body: form
          }});
          if (!resp.ok) {{
            var errJson = await resp.json().catch(function () {{ return {{}}; }});
            showStatus(errJson.detail || 'Message could not be processed. Please try again.');
            return;
          }}
          var result = await resp.json();
          hideTypingIndicator();
          if (result.user_message_id && result.user_message_id > lastMessageId) {{
            lastMessageId = result.user_message_id;
          }}
          if (result.agent_message_id) {{
            if (result.agent_message_id > lastMessageId) {{
              lastMessageId = result.agent_message_id;
              renderMessageBubble('agent', result.reply_text, result.hitl_status);
            }}
          }} else {{
            renderMessageBubble('agent', result.reply_text, result.hitl_status);
          }}
        }} catch (_e) {{
          showStatus('Network error while contacting Rental Support AI.');
        }} finally {{
          hideTypingIndicator();
          inFlightTurns = Math.max(0, inFlightTurns - 1);
          if (sendBtn) {{
            sendBtn.removeAttribute('disabled');
            sendBtn.textContent = 'Send';
          }}
        }}
      }}

      if (launcherBtn) {{
        launcherBtn.addEventListener('click', function () {{
          if (drawer && drawer.hasAttribute('hidden')) {{
            openDrawer();
          }} else {{
            closeDrawer();
          }}
        }});
      }}

      if (closeBtn) {{
        closeBtn.addEventListener('click', closeDrawer);
      }}

      var cardBtns = document.querySelectorAll('.card-chat-btn');
      for (var k = 0; k < cardBtns.length; k++) {{
        cardBtns[k].addEventListener('click', function () {{
          var promptText = this.getAttribute('data-ask-prompt') || '';
          openDrawer();
          if (chatInput && promptText) {{
            chatInput.value = promptText;
            chatInput.focus();
          }}
        }});
      }}

      if (chatForm) {{
        chatForm.addEventListener('submit', function (ev) {{
          ev.preventDefault();
          var val = chatInput ? chatInput.value.trim() : '';
          if (!val) return;
          chatInput.value = '';
          sendTurn(val, null, '');
        }});
      }}

      if (attachBtn && fileInput) {{
        attachBtn.addEventListener('click', function () {{
          fileInput.click();
        }});
        fileInput.addEventListener('change', function () {{
          var file = fileInput.files && fileInput.files[0];
          fileInput.value = '';
          if (!file) return;
          if (file.size > 5 * 1024 * 1024) {{
            showStatus('Voice note exceeds the 5 MB limit. Please choose a shorter clip.');
            return;
          }}
          sendTurn('', file, file.name || 'voice-note.ogg');
        }});
      }}

      if (micBtn) {{
        micBtn.addEventListener('click', async function () {{
          if (mediaRecorder && mediaRecorder.state === 'recording') {{
            mediaRecorder.stop();
            return;
          }}
          if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === 'undefined') {{
            showStatus('Microphone recording is unavailable in this browser; use the Audio button to attach a voice file.');
            return;
          }}
          try {{
            var stream = await navigator.mediaDevices.getUserMedia({{ audio: true }});
            var preferredMime = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
              ? 'audio/webm;codecs=opus'
              : (MediaRecorder.isTypeSupported('audio/ogg;codecs=opus') ? 'audio/ogg;codecs=opus' : '');
            mediaRecorder = preferredMime
              ? new MediaRecorder(stream, {{ mimeType: preferredMime }})
              : new MediaRecorder(stream);
            recordedChunks = [];
            micBtn.classList.add('recording');
            micBtn.textContent = 'Stop';
            showStatus('Recording voice note... Click Stop to send.');

            mediaRecorder.addEventListener('dataavailable', function (ev) {{
              if (ev.data && ev.data.size > 0) recordedChunks.push(ev.data);
            }});
            mediaRecorder.addEventListener('stop', function () {{
              micBtn.classList.remove('recording');
              micBtn.textContent = 'Mic';
              var tracks = stream.getTracks();
              for (var t = 0; t < tracks.length; t++) tracks[t].stop();
              var baseMime = (mediaRecorder.mimeType || 'audio/webm').split(';')[0];
              var blob = new Blob(recordedChunks, {{ type: baseMime }});
              recordedChunks = [];
              if (blob.size > 5 * 1024 * 1024) {{
                showStatus('Recorded voice note exceeds 5 MB. Please record a shorter message.');
                return;
              }}
              var ext = baseMime.indexOf('ogg') !== -1 ? '.ogg' : '.webm';
              sendTurn('', blob, 'recorded-voice' + ext);
            }});
            mediaRecorder.start();
          }} catch (_err) {{
            showStatus('Microphone permission was declined. You can type or attach an audio file instead.');
          }}
        }});
      }}

      if (resetBtn) {{
        resetBtn.addEventListener('click', async function () {{
          try {{
            var resp = await fetch('/web/chat/reset', {{
              method: 'POST',
              credentials: 'same-origin',
              headers: {{ 'X-CSRF-Token': csrfToken }}
            }});
            if (resp.ok) {{
              window.location.href = '/web';
            }}
          }} catch (_e) {{
            showStatus('Could not reset chat session right now.');
          }}
        }});
      }}

      loadHistory();
      setInterval(pollEvents, 2500);
    }})();
  </script>
</body>
</html>"""


@web_router.get("/portal")
async def redirect_portal_to_web() -> RedirectResponse:
    """Convenience redirect to `/web`."""
    return RedirectResponse(url="/web", status_code=307)


@web_router.get("/web", response_class=HTMLResponse)
async def rental_web_storefront(request: Request) -> HTMLResponse:
    """Serve the basic Property Rentals storefront + floating AI chat widget."""
    nonce = secrets.token_urlsafe(18)
    store = get_rental_store()

    existing_sid = _read_session_cookie(request)
    existing_csrf = _read_csrf_cookie(request)
    verified_csrf = (
        store.rotate_or_verify_web_csrf_for_page(existing_sid, existing_csrf)
        if existing_sid
        else None
    )

    if verified_csrf is not None:
        sid_token = existing_sid
        csrf_token = verified_csrf
    else:
        provisioned = store.create_web_chat_session(
            ttl_seconds=_web_session_ttl_seconds()
        )
        sid_token = provisioned["session_token"]
        csrf_token = provisioned["csrf_token"]

    html_content = _render_storefront_html(
        nonce=nonce,
        csrf_token=csrf_token,
    )
    resp = HTMLResponse(content=html_content, status_code=200)
    _apply_web_app_security_headers(resp, nonce=nonce)
    _set_web_session_cookies(
        resp,
        request,
        session_token=sid_token,
        csrf_token=csrf_token,
    )
    return resp


def _resolve_cloud_proxy_session(
    request: Request, x_web_session_id: str | None
) -> dict[str, Any] | None:
    """Resolve BFF-authenticated session ID when running inside Agent Runtime IAM ingress."""
    if not os.getenv("GOOGLE_CLOUD_AGENT_ENGINE_ID", "").strip():
        return None
    clean_id = (x_web_session_id or "").strip()
    if not clean_id or len(clean_id) < 6 or len(clean_id) > 64:
        return None
    if not clean_id.startswith("web_"):
        return None
    return {
        "adk_session_id": clean_id,
        "adk_user_id": f"web_user_{clean_id[4:16]}",
    }


@web_router.get("/web/chat/history")
async def web_chat_history(
    request: Request,
    response: Response,
    x_web_session_id: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """Return persisted chat transcript for the active `HttpOnly` web session."""
    _apply_web_app_security_headers(response)
    web_sess = _resolve_cloud_proxy_session(request, x_web_session_id)
    if web_sess is None:
        sid_token = _read_session_cookie(request)
        web_sess = get_rental_store().get_valid_web_chat_session(sid_token)
    if web_sess is None:
        raise HTTPException(status_code=401, detail="Web chat session expired or invalid.")

    messages = get_rental_store().list_web_chat_messages(
        adk_session_id=web_sess["adk_session_id"],
        after_id=0,
    )
    last_id = messages[-1]["message_id"] if messages else 0
    return {
        "status": "ok",
        "session_id": web_sess["adk_session_id"],
        "last_message_id": last_id,
        "messages": messages,
    }


@web_router.get("/web/chat/events")
async def web_chat_events(
    request: Request,
    response: Response,
    after_id: int = 0,
    x_web_session_id: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """Return new web chat messages (`message_id > after_id`), such as payment confirmations."""
    _apply_web_app_security_headers(response)
    web_sess = _resolve_cloud_proxy_session(request, x_web_session_id)
    if web_sess is None:
        sid_token = _read_session_cookie(request)
        web_sess = get_rental_store().get_valid_web_chat_session(sid_token)
    if web_sess is None:
        raise HTTPException(status_code=401, detail="Web chat session expired or invalid.")

    messages = get_rental_store().list_web_chat_messages(
        adk_session_id=web_sess["adk_session_id"],
        after_id=max(0, int(after_id)),
    )
    last_id = messages[-1]["message_id"] if messages else max(0, int(after_id))
    return {
        "status": "ok",
        "last_message_id": last_id,
        "messages": messages,
    }


@web_router.post("/web/chat/message")
async def web_chat_message(
    request: Request,
    response: Response,
    text: Annotated[str, Form()] = "",
    voice_note: Annotated[UploadFile | None, File()] = None,
    x_csrf_token: Annotated[str | None, Header()] = None,
    x_web_session_id: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """Process a text and/or spoken voice-note turn from the Web App chat drawer."""
    _apply_web_app_security_headers(response)
    store = get_rental_store()
    web_sess = _resolve_cloud_proxy_session(request, x_web_session_id)
    if web_sess is None:
        sid_token = _read_session_cookie(request)
        web_sess, auth_state = store.verify_web_session_and_csrf(
            sid_token, x_csrf_token or ""
        )
        if auth_state == "unauthenticated":
            raise HTTPException(
                status_code=401,
                detail="Web chat session expired. Please reload the page.",
            )
        if auth_state != "ok" or web_sess is None:
            raise HTTPException(
                status_code=403,
                detail="Invalid security verification token. Please reload the page.",
            )

    _enforce_web_chat_rate_limit(web_sess["adk_session_id"])

    clean_text = text.strip()
    if len(clean_text) > MAX_TEXT_CHARS:
        raise HTTPException(
            status_code=422,
            detail=f"Message text exceeds {MAX_TEXT_CHARS} characters.",
        )

    parts: list[types.Part] = []
    if voice_note is not None and voice_note.filename is not None:
        audio_bytes, audio_mime = await read_validated_voice_note(voice_note)
        parts.append(types.Part.from_bytes(data=audio_bytes, mime_type=audio_mime))
        if clean_text:
            parts.append(types.Part.from_text(text=clean_text))
        else:
            parts.append(
                types.Part.from_text(
                    text=(
                        "The customer sent a spoken voice note from the Property Rentals "
                        "Web App above. Listen to the audio, perform any required rental "
                        "support or booking tool actions, and reply concisely in the same "
                        "language spoken."
                    )
                )
            )
    elif clean_text:
        parts.append(types.Part.from_text(text=clean_text))
    else:
        raise HTTPException(
            status_code=422,
            detail="Please enter a message or record a voice note.",
        )

    runner, app_name = _get_or_init_runner(request)
    adk_user_id = web_sess["adk_user_id"]
    external_session_id = web_sess["adk_session_id"]
    real_adk_session_id = await _ensure_web_adk_session(
        runner=runner,
        app_name=app_name,
        adk_user_id=adk_user_id,
        external_session_id=external_session_id,
    )

    user_row = store.append_web_chat_message(
        adk_session_id=external_session_id,
        sender_role="user",
        message_text=clean_text if clean_text else "[Voice note]",
    )

    user_message = types.Content(role="user", parts=parts)
    reply_chunks: list[str] = []
    hitl_requested = False
    try:
        async for event in runner.run_async(
            user_id=adk_user_id,
            session_id=real_adk_session_id,
            new_message=user_message,
        ):
            if event.content and event.content.parts:
                for part in event.content.parts:
                    if (
                        getattr(part, "function_call", None) is not None
                        and part.function_call.name == "adk_request_confirmation"
                    ):
                        hitl_requested = True
            if event.is_final_response() and event.content and event.content.parts:
                for part in event.content.parts:
                    if part.text:
                        reply_chunks.append(part.text)
    except Exception as exc:
        logger.exception("Error executing ADK runner for Web App chat message")
        raise HTTPException(
            status_code=500,
            detail="Unable to generate a support response right now.",
        ) from exc

    final_reply = "\n".join(chunk.strip() for chunk in reply_chunks if chunk.strip())
    hitl_status = "pending_confirmation" if hitl_requested else "none"
    if not final_reply and hitl_requested:
        final_reply = (
            "Your request requires property-manager confirmation and has been queued "
            "for human approval. A manager will review and confirm shortly."
        )
    elif not final_reply:
        final_reply = (
            "Thank you for reaching out to StayVibe Rentals! How can I help with "
            "finding a property, booking, or managing your stay?"
        )

    agent_row = store.append_web_chat_message(
        adk_session_id=external_session_id,
        sender_role="agent",
        message_text=final_reply,
        hitl_status=hitl_status,
    )

    return {
        "status": "ok",
        "session_id": external_session_id,
        "hitl_status": hitl_status,
        "user_message_id": user_row["message_id"],
        "agent_message_id": agent_row["message_id"],
        "reply_text": final_reply,
    }


@web_router.post("/web/chat/reset")
async def web_chat_reset(
    request: Request,
    response: Response,
    x_csrf_token: Annotated[str | None, Header()] = None,
) -> dict[str, str]:
    """Invalidate the current web chat session and provision a clean session + cookies."""
    _apply_web_app_security_headers(response)
    sid_token = _read_session_cookie(request)
    store = get_rental_store()
    web_sess, auth_state = store.verify_web_session_and_csrf(
        sid_token, x_csrf_token or ""
    )
    if auth_state == "unauthenticated":
        raise HTTPException(status_code=401, detail="Web chat session already expired.")
    if auth_state != "ok" or web_sess is None:
        raise HTTPException(status_code=403, detail="Invalid CSRF token.")

    store.invalidate_web_chat_session(sid_token)
    fresh = store.create_web_chat_session(ttl_seconds=_web_session_ttl_seconds())
    _set_web_session_cookies(
        response,
        request,
        session_token=fresh["session_token"],
        csrf_token=fresh["csrf_token"],
    )
    return {
        "status": "reset",
        "session_id": fresh["adk_session_id"],
        "csrf_token": fresh["csrf_token"],
    }
