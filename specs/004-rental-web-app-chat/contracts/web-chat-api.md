# Interface Contracts: Basic Property Rentals Web App & Chat API

## 1. Customer Web Storefront & Chat Widget Endpoints (`app/web_app.py`)

### 1.1 `GET /web` (and `GET /portal` -> `307 /web`)
- **Purpose**: Render the customer-facing Property Rentals Web App HTML storefront (displaying public property cards) plus the floating bottom-right **Chat with Agent** launcher button, unread badge, and slide-up chat drawer.
- **Security Headers**:
  - `Content-Security-Policy: default-src 'self'; script-src 'self' 'nonce-<b64>'; style-src 'self' 'nonce-<b64>'; connect-src 'self'; media-src 'self' blob:; img-src 'self' data:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'`
  - `X-Frame-Options: DENY`
  - `X-Content-Type-Options: nosniff`
  - `Cache-Control: no-store`
  - `Permissions-Policy: camera=(), geolocation=(), microphone=(self)`
- **Cookies Provisioned**:
  - `rental_web_sid` (`__Host-rental_web_sid` on HTTPS): `HttpOnly; SameSite=Strict; Max-Age=7200; Path=/web`
- **CSRF Delivery**:
  - Synchronizer CSRF token embedded in `<meta name="csrf-token" content="...">` (hashed with SHA-256 in `web_chat_sessions`; never stored in `localStorage`/`sessionStorage`).

### 1.2 `GET /web/chat/history`
- **Authentication**: Valid, non-expired, non-invalidated `rental_web_sid` `HttpOnly` cookie (`401` otherwise).
- **Response (`200 OK`)**:
  ```json
  {
    "status": "ok",
    "session_id": "web_4a9f01b2c3d4",
    "last_message_id": 2,
    "messages": [
      {
        "message_id": 1,
        "sender_role": "user",
        "message_text": "Is Seaside Palm Villa open Feb 10-13?",
        "hitl_status": "none",
        "created_at": "2026-12-02T12:35:00Z"
      },
      {
        "message_id": 2,
        "sender_role": "agent",
        "message_text": "Yes! Seaside Palm Villa (PROP-VILLA-02) is open...",
        "hitl_status": "none",
        "created_at": "2026-12-02T12:35:03Z"
      }
    ]
  }
  ```

### 1.3 `GET /web/chat/events?after_id=<int>`
- **Authentication**: Valid `rental_web_sid` `HttpOnly` cookie.
- **Purpose**: Lightweight 2.5-second poll returning any new messages (`message_id > after_id`), such as proactive post-payment confirmations appended by `POST /checkout/{checkout_token}/pay`.
- **Response (`200 OK`)**:
  ```json
  {
    "status": "ok",
    "last_message_id": 3,
    "messages": [
      {
        "message_id": 3,
        "sender_role": "agent",
        "message_text": "Payment received! Your booking RES-91AB23CD at Seaside Palm Villa is confirmed...",
        "hitl_status": "none",
        "created_at": "2026-12-02T12:36:10Z"
      }
    ]
  }
  ```

### 1.4 `POST /web/chat/message`
- **Content-Type**: `multipart/form-data`
- **Headers Required**: `X-CSRF-Token: <csrf_token>` matching `web_chat_sessions.csrf_token_hash` (`403` on mismatch/missing) + valid `rental_web_sid` cookie (`401` on missing/invalid).
- **Form Fields**:
  - `text`: `str = ""` (`<= 4096` chars)
  - `voice_note`: `UploadFile | None = None` (`<= 5 MB`, MIME in `audio/ogg`, `audio/webm`, `audio/wav`, `audio/mpeg`, `audio/mp4`, verified via magic bytes)
- **Response (`200 OK`)**:
  ```json
  {
    "status": "ok",
    "session_id": "web_4a9f01b2c3d4",
    "hitl_status": "none",
    "user_message_id": 4,
    "agent_message_id": 5,
    "reply_text": "Your booking checkout link is ready: http://127.0.0.1:8000/checkout/chk_..."
  }
  ```

### 1.5 `POST /web/chat/reset`
- **Headers Required**: `X-CSRF-Token` + `rental_web_sid` cookie.
- **Side Effects**: Marks the old `web_chat_sessions` row `invalidated = 1`, creates a fresh `web_chat_sessions` record + fresh `rental_web_sid` `HttpOnly` cookie + fresh `csrf_token`, and returns `{"status": "reset", "csrf_token": "..."}`.

---

## 2. Returning-Guest Verification Tool Contract (`app/tools.py`)

### `verify_booking_for_web_session`
- **Assigned Agents**: `guest_operations_agent`, `billing_and_escalation_agent`
- **Parameters**:
  - `reservation_id`: `RES-[A-Z0-9]{4,12}`
  - `registered_phone`: E.164 phone number (`+15550101`)
- **Behavior**:
  - Blocked if `channel == "whatsapp"` (where caller identity comes strictly from transport JID).
  - Enforces max 5 failed attempts per web session (`VERIFICATION_LOCKED`).
  - When `reservations.reservation_id` and `reservations.guest_phone` both match, binds `confirmed_session_reservation_ids` and `verified_caller_phone` on the current web session so all stay-management and HITL tools behave identically to WhatsApp.
