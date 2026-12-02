# Phase 0 Research: Mock Digital Wallet Payment Link & Automated Booking Confirmation

## 1. Hosted Checkout Serving Across `fast_api_app`, `adk web`, and Agent Runtime

- **Decision**: Mount `checkout_router` (`/checkout/{checkout_token}` and `/checkout/{checkout_token}/pay`) directly on `app/fast_api_app.py`, AND provide an automatic loopback fallback listener (`127.0.0.1:8088` via daemon `uvicorn.Server`) if `create_booking_checkout_link` detects that `app/fast_api_app.py` was not loaded (for example, when a developer runs bare `adk web` CLI directly).
- **Rationale**:
  - In production/Docker (`Dockerfile`) and full-stack local runs (`uv run uvicorn app.fast_api_app:app --host 127.0.0.1 --port 8000`), `fast_api_app.py` serves ADK Web UI (`web=True`), `/whatsapp/*`, and `/checkout/*` inside a single process sharing `services.get_session_service()`.
  - However, developers frequently run bare `adk web` during interactive testing, which boots ADK's internal CLI `FastAPI` app without importing `app/fast_api_app.py`. Automatically starting a loopback-only (`127.0.0.1`) checkout listener bound to `tool_context._invocation_context.session_service` guarantees the generated payment URL opens cleanly and notifies the live `adk web` session without `404` errors.
  - For deployed Google Agent Platform Runtime (`agent_runtime`) or external ingress proxies, `CHECKOUT_BASE_URL` overrides the base URL cleanly.
- **Alternatives Considered**:
  - *Separate frontend container (React/Vite)*: Rejected because a single lightweight checkout screen needs zero build-chain bloat, zero external CDN dependencies, and works out-of-the-box with Python's built-in `html.escape` and FastAPI `HTMLResponse`.
  - *Mounting only on `fast_api_app.py` without `adk web` fallback*: Rejected because the user previously tested via `adk web` and would hit `404 Not Found` on `http://127.0.0.1:8000/checkout/...` if running `adk web` instead of `uvicorn app.fast_api_app:app`.

## 2. Notifying the ADK Agent When Payment Completes

- **Decision**: Store `(app_name, user_id, session_id, channel, sender_jid)` on each `booking_checkouts` record when `create_booking_checkout_link` executes. When `POST /checkout/{checkout_token}/pay` commits the payment and creates the `confirmed` `RES-...` reservation, invoke `runner.run_async(user_id=user_id, session_id=session_id, new_message=...)` with a structured payment-gateway event (`[PAYMENT_GATEWAY_NOTIFICATION]`) after appending `state_delta={"has_verified_active_stay": True, "confirmed_session_reservation_ids": [...]}`.
- **Rationale**:
  - Satisfies the core user requirement that **the agent receives notification that payment completed to confirm the booking**: the ADK `Runner` executes a real agent turn on the user's conversation session, records the confirmation message in the ADK session transcript, updates session state so follow-up questions ("What's my Wi-Fi password?") immediately know the booking is confirmed, and produces a natural, language-matched confirmation reply.
  - Includes a deterministic fallback message (`Reservation {reservation_id} confirmed for {property_name}...`) if the upstream Gemini API call times out during checkout, ensuring payment completion never fails after the SQLite commit.
- **Alternatives Considered**:
  - *Static database update without notifying ADK `Runner`*: Rejected because the conversation transcript would have no awareness that payment succeeded, violating the requirement that the agent receives the payment notification and confirms the booking.

## 3. Proactive Outbound WhatsApp Delivery (`app/` -> `whatsapp-bridge/`)

- **Decision**: Add an `outbound_whatsapp_notifications` table in SQLite plus two bridge-authenticated endpoints on `whatsapp_router` (`GET /whatsapp/outbound` and `POST /whatsapp/outbound/{notification_id}/ack`), polled every `2500ms` by `whatsapp-bridge/src/notifier.js` whenever the Baileys WebSocket is `'open'`.
- **Rationale**:
  - `whatsapp-bridge` runs as a stateful outbound-only WebSocket worker (often on a developer laptop behind NAT or a private worker container with no inbound HTTP port), while `app/` may run locally or on stateless Google Agent Platform Runtime (`agent_runtime`).
  - Pulling pending notifications over the existing authenticated channel (`X-Bridge-Secret` locally / Cloud IAM Bearer token on `agent_runtime`) requires zero inbound firewall ports on `whatsapp-bridge`, adds `< 1 KB` RAM overhead, retries safely until ACKed, and delivers the agent's confirmation message to the guest's WhatsApp chat within ~2.5 seconds of clicking **Pay Now**.
- **Alternatives Considered**:
  - *HTTP webhook push from `app/` to `whatsapp-bridge/`*: Rejected because `agent_runtime` cannot dial inbound to a private/NAT'd `whatsapp-bridge` worker, and opening an HTTP listener on `whatsapp-bridge` increases attack surface and port configuration friction.

## 4. Zero-Trust Tenant Isolation Across WhatsApp vs. Web Playground Checkouts

- **Decision**:
  - When `channel == "whatsapp"`, ignore any user-provided phone argument and always bind `booking_checkouts.guest_phone` to `tool_context.state["verified_caller_phone"]`.
  - When `channel != "whatsapp"` (e.g., ADK Web Playground), require a valid E.164 `contact_phone` on `create_booking_checkout_link`, do **not** elevate `verified_caller_phone` globally, and upon payment completion authorize `lookup_booking_or_availability` only for `session.state["confirmed_session_reservation_ids"]`.
- **Rationale**: Prevents an unauthenticated Web Playground user from typing an existing guest's phone number (`+15550101`) during checkout and gaining read access to `+15550101`'s pre-existing reservations, while still allowing Web Playground testers to look up the reservation they just paid for in that session.
- **Alternatives Considered**:
  - *Setting `verified_caller_phone = contact_phone` in Web Playground*: Rejected because it would allow cross-tenant spoofing of seeded reservations (`RES-AUST101`, `RES-JED202`) from unauthenticated web sessions.

## 5. Web Checkout Security Hardening (`mandatory-secure-web-skills`)

- **Decision**: Render `GET /checkout/{checkout_token}` server-side in Python using `html.escape(..., quote=True)`, enforce per-request CSPRNG CSP nonces (`script-src 'self' 'nonce-...'`), enforce Double-Submit CSRF tokens via `HttpOnly; SameSite=Strict` cookie + hidden form field (`hmac.compare_digest`), mask PII (`***-***-1234`), and use atomic `BEGIN IMMEDIATE` SQLite date-overlap checks on `POST /checkout/{checkout_token}/pay`.
- **Rationale**: Satisfies all frontend and backend secure coding mandates (XSS, CSRF, Clickjacking, SQLi, PII masking, and TOCTOU race-condition prevention) with zero external JS dependencies.
- **Alternatives Considered**:
  - *Client-side SPA fetching JSON APIs with `innerHTML`*: Rejected due to unnecessary XSS surface and extra round-trips.
