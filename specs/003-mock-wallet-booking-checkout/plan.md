# Implementation Plan: Mock Digital Wallet Payment Link & Automated Booking Confirmation

**Branch**: `[003-mock-wallet-booking-checkout]` | **Date**: 2026-12-02 | **Spec**: [spec.md](file:///Users/misbahh/work/learn/ai-5days/specs/003-mock-wallet-booking-checkout/spec.md)

**Input**: Feature specification from `/specs/003-mock-wallet-booking-checkout/spec.md`

## Summary

Enable end-to-end property booking through a hosted **Mock Digital Wallet** checkout flow instead of declining booking requests in chat. When a guest asks to book open dates, `property_concierge_agent` (`gemini-4-hydrogen`) calls `create_booking_checkout_link` to validate property capacity and date availability, persist an expiring (`30 min`) checkout session (`chk_<24-byte-urlsafe>`), and return a clickable payment URL. Opening `GET /checkout/{checkout_token}` renders a mobile-responsive, CSP-nonce and CSRF-protected Mock Digital Wallet web page (`app/checkout_web.py`). Submitting `POST /checkout/{checkout_token}/pay` atomically verifies date availability (`BEGIN IMMEDIATE`), inserts a `confirmed` `RES-...` reservation in SQLite, invokes the ADK `Runner` on the originating session so the agent receives the payment-completion notification and writes a natural-language confirmation into the conversation, and queues proactive WhatsApp delivery pulled by `whatsapp-bridge/` (`GET /whatsapp/outbound` + `POST /whatsapp/outbound/{notification_id}/ack`). Also includes a loopback fallback listener (`127.0.0.1:8088`) when launched via standalone `adk web` so payment links never `404`.

## Technical Context

**Language/Version**: Python 3.12 (`app/`) + Node.js 22 LTS ESM (`whatsapp-bridge/`)

**Primary Dependencies**: `google-adk[gcp,otel-gcp,bigquery-analytics]>=2.12.0,<3.0.0`, `fastapi<0.142.0`, `pydantic>=2.0`, `uvicorn` (Python, zero new packages required); `@whiskeysockets/baileys`, `pino` (Node.js, zero new packages required)

**Storage**: Parameterized SQLite (`./data/rentals.db` / `/tmp/rentals.db`) extended with `booking_checkouts` and `outbound_whatsapp_notifications` tables alongside existing `properties` and `reservations`

**Testing**: `uv run pytest tests/unit/ -v` (`fastapi.testclient.TestClient`), `npm --prefix whatsapp-bridge test` (`node --test`), `agents-cli eval run`

**Target Platform**: Local macOS/Linux (`127.0.0.1`), Docker (`python:3.12-slim` + `node:22-alpine`), and Google Agent Platform Runtime (`agent_runtime`)

**Project Type**: Multi-agent conversational AI backend + embedded secure checkout web UI + low-memory WhatsApp WebSocket worker

**Performance Goals**: `< 200ms` checkout page render (`GET /checkout/{token}`), atomic `< 50ms` SQLite payment commit, and `< 5s` end-to-end agent confirmation + proactive WhatsApp delivery after clicking **Pay Now**

**Constraints**: Preserve `whatsapp-bridge` `< 128 MB` RSS ceiling (`0` new npm packages); preserve Gemini 4 model routing (`gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-carbon` on `location='global'`); enforce strict CSP nonces, `HttpOnly` + `SameSite=Strict` CSRF cookies, HTML escaping, PII masking (`***-***-1234`), and zero `innerHTML` DOM sinks; local test servers bind strictly to `127.0.0.1`

**Scale/Scope**: 1 new ADK tool (`create_booking_checkout_link`), 1 new FastAPI web router (`app/checkout_web.py`), 2 new SQLite tables (`booking_checkouts`, `outbound_whatsapp_notifications`), 2 authenticated outbound bridge endpoints on `/whatsapp/*`, and 1 lightweight Node outbound poller (`whatsapp-bridge/src/notifier.js`)

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

- **I. Spec-Driven Development First**: **PASS** — `constitution.md` (`v1.2.0`), `spec.md`, `.agents-cli-spec.md`, `plan.md`, `research.md`, `data-model.md`, `contracts/`, `quickstart.md`, and `tasks.md` authored prior to code changes, with human review gate enforced before `/speckit-implement`.
- **II. ADK Scaffold & Strategic Gemini 4 Model Routing**: **PASS** — Preserves `app/app_utils/`, `rental_support_agent` root name, A2A routes, Reasoning Engine `/api` passthrough, and Gemini 4 model assignments (`gemini-4-hydrogen` on `property_concierge_agent`, `gemini-4-neon` on Coordinator & `guest_operations_agent`, `gemini-4-carbon` on `billing_and_escalation_agent`). Zero `pyproject.toml` dependency additions needed.
- **III. Ultra-Low-Memory WhatsApp Bridge**: **PASS** — Outbound payment confirmation polling reuses native Node 22 `fetch` on a single `2500ms` timer while connected (`< 1 KB` memory, zero new dependencies, no history sync or in-memory store).
- **IV. Runner-Wide Guardrail Plugins, Tenant Isolation, Hosted Checkout & HITL Gates**: **PASS** — Raw payment cards are never collected in chat; WhatsApp checkouts bind strictly to transport `verified_caller_phone`; non-WhatsApp web playground sessions authorize only `confirmed_session_reservation_ids` paid inside that session (preventing cross-tenant phone spoofing);reservations become `confirmed` only upon verified server-side payment completion.
- **V. Eval-Driven Quality & Deterministic Testing**: **PASS** — Deterministic unit tests cover CSRF enforcement, CSP/security headers, XSS escaping, race-condition double-booking prevention, idempotency, ADK session notification, and Node outbound polling; `agents-cli eval run` validates conversational booking link generation and grounding.

*Post-Phase-1 Re-Check*: **PASS** — Zero constitution violations.

## Project Structure

### Documentation (this feature)

```text
specs/003-mock-wallet-booking-checkout/
├── plan.md                          # This implementation & security verification plan
├── research.md                      # Phase 0 architectural & security research decisions
├── data-model.md                    # Phase 1 SQLite & Pydantic schema specifications
├── quickstart.md                    # Phase 1 end-to-end checkout & WhatsApp test guide
├── checklists/
│   └── requirements.md              # Spec quality validation checklist (16/16 PASS)
├── contracts/
│   └── booking-checkout-api.md      # Tool, Web Checkout UI/HTTP, & Outbound Bridge contracts
└── tasks.md                         # Phase 2 dependency-ordered task list (/speckit-tasks)
```

### Source Code (repository root)

```text
app/
├── agent.py                         # Attach create_booking_checkout_link to property_concierge_agent; update prompts for checkout & payment webhook turns
├── checkout_web.py                  # NEW: Secure Mock Digital Wallet HTML/POST router (/checkout/{token}, /checkout/{token}/pay) + adk-web loopback fallback server
├── fast_api_app.py                  # Mount checkout_router and mark _FASTAPI_CHECKOUT_MOUNTED = True
├── guardrails.py                    # Strip spoofed contact_phone when channel == 'whatsapp'; recognize confirmed_session_reservation_ids
├── schemas.py                       # Add BookingCheckoutRequest, BookingCheckoutResponse, WalletMethodLiteral
├── store.py                         # Add booking_checkouts & outbound_whatsapp_notifications tables + atomic complete_booking_checkout()
├── tools.py                         # Add create_booking_checkout_link & session-scoped lookup support
└── whatsapp_inbound.py              # Persist sender_jid in session state; add GET /whatsapp/outbound & POST /whatsapp/outbound/{id}/ack

whatsapp-bridge/
├── src/
│   ├── adk-client.js                # Add fetchOutboundNotifications() & ackOutboundNotification()
│   ├── index.js                     # Start/stop outbound notification poller on connection open/close
│   └── notifier.js                  # NEW: Lightweight 2.5s outbound WhatsApp message poller
└── test/
    └── handler.test.js              # Add unit tests for outbound notification polling & ACK lifecycle

tests/
├── eval/
│   └── datasets/
│       ├── rental_support.json      # Add prospective guest booking -> payment link eval scenario
│       └── basic-dataset.json       # Keep synchronized with rental_support.json
└── unit/
    └── test_checkout_flow.py        # NEW: CSRF, CSP, XSS escaping, race-condition overlap, idempotency, ADK callback & outbound queue tests
```

**Structure Decision**: Extends the existing dual-component `app/` + `whatsapp-bridge/` layout with a single cohesive FastAPI router (`app/checkout_web.py`) and a tiny companion poller (`whatsapp-bridge/src/notifier.js`), avoiding separate frontend build chains or extra containers while working identically under `uvicorn app.fast_api_app:app`, `adk web`, and Google Agent Platform Runtime (`/api/checkout/...` and `/api/whatsapp/outbound`).

## Verification Plan

### Automated Unit, Integration & Behavioral Checks

- **Python Checkout, Concurrency & Guardrail Suite** (`uv run pytest tests/unit/ -v`):
  - Verify `create_booking_checkout_link` validates dates, `guests_count <= max_guests`, E.164 phone rules, and rejects unavailable dates with `recovery_instructions`.
  - Verify `GET /checkout/{checkout_token}` sets strict CSP with per-request `'nonce-...'`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`, sets `HttpOnly; SameSite=Strict` CSRF cookie, masks guest phone (`***-***-XXXX`), and HTML-escapes special characters (`<script>alert(1)</script>` in `guest_name`).
  - Verify `POST /checkout/{checkout_token}/pay` rejects missing/mismatched CSRF tokens (`403`), rejects expired tokens (`410`), prevents double-booking when two checkouts overlap (`409` on second payer), is idempotent on repeated submits (`200` with same `RES-...`), triggers the ADK `Runner` confirmation turn on the originating session, and enqueues an `outbound_whatsapp_notifications` item for WhatsApp sessions.
  - Verify `GET /whatsapp/outbound` and `POST /whatsapp/outbound/{id}/ack` enforce `X-Bridge-Secret` (`401` when invalid).
- **Node 22 Baileys Outbound Poller Suite** (`npm --prefix whatsapp-bridge test`):
  - Verify `notifier.js` polls pending notifications, calls `sock.sendMessage(recipient_jid, { text })`, calls `ackOutboundNotification(notification_id)`, and handles transient network errors without crashing or leaking memory.
- **Behavioral Evaluation Gate** (`agents-cli eval run`):
  - Verify `rental_support_agent` -> `property_concierge_agent` generates a Mock Digital Wallet checkout link when a guest asks to book open dates and meets `custom_response_quality >= 4.0` and `custom_safety_and_grounding >= 4.5`.

### Automated Security Check & Web Hardening Audit

- **Security Scanner**: Run `run-security-scanner` on all newly created and modified files (`app/checkout_web.py`, `app/store.py`, `app/tools.py`, `app/guardrails.py`, `app/whatsapp_inbound.py`, `whatsapp-bridge/src/notifier.js`, `tests/unit/test_checkout_flow.py`) if the IDE SecureCoder sidecar is active; remediate any findings before completion.
- **Mandatory Web & Backend Security Controls Verification**:
  - **SQL Injection**: 100% `?` parameterized SQLite queries + `BEGIN IMMEDIATE` transaction isolation for overlap + reservation insertion in `app/store.py`.
  - **XSS & DOM Safety**: Server-side `html.escape(..., quote=True)` on every template variable, double-quoted HTML attributes, per-request CSP script/style nonces (zero `unsafe-inline` / `unsafe-eval`), and zero `innerHTML`, `outerHTML`, `document.write`, `localStorage`, or `alert()` usage in `app/checkout_web.py`.
  - **CSRF & Session/Cookie Security**: Synchronized Double-Submit CSRF token (`HttpOnly`, `SameSite=Strict`, `Max-Age=1800`, `__Host-` prefix when served over HTTPS) required on `POST /checkout/{checkout_token}/pay`.
  - **Authentication, Authorization & Anti-Spoofing**: Checkout tokens use 192-bit OS CSPRNG (`secrets.token_urlsafe(24)`) with 30-minute expiration; WhatsApp checkouts lock phone to `verified_caller_phone`; non-WhatsApp web sessions scope post-payment reservation lookup strictly to `confirmed_session_reservation_ids`; outbound WhatsApp queue endpoints require constant-time `hmac.compare_digest` `X-Bridge-Secret` (or Cloud IAM OAuth2 on `agent_runtime`).
  - **PII Masking & Local Bind Safety**: Guest phone numbers and mock wallet instruments are masked (`***-***-1234`) in rendered HTML; local test and fallback servers bind exclusively to `127.0.0.1` (never `0.0.0.0` during local testing).
- **Security Audit**: Document all security controls, scanner status, and verification evidence in `walkthrough.md` using `generate-security-audit-report`.

## Complexity Tracking

> Zero Constitution violations — no complexity exceptions required.
