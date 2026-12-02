# Implementation Plan: Basic Property Rentals Web App with Floating Agent Chat & Omnichannel Parity

**Branch**: `[004-rental-web-app-chat]` | **Date**: 2026-12-02 | **Spec**: [spec.md](file:///Users/misbahh/work/learn/ai-5days/specs/004-rental-web-app-chat/spec.md)

**Input**: Feature specification from `/specs/004-rental-web-app-chat/spec.md`

## Summary

Introduce a customer-facing **Property Rentals Web App** (`GET /web`, with `/portal` redirecting to `/web`) alongside the WhatsApp interface, featuring a clean property-listing storefront and a floating bottom-right **Chat with Agent** launcher icon + interactive chat drawer (`app/web_app.py`). Both WhatsApp and the Web App execute through the identical ADK `Runner`, Gemini 4 multi-agent coordinator + 3 specialists, 5 MB multimodal voice-note pipeline (extended with `audio/webm` EBML header support for native browser `MediaRecorder`), **Mock Digital Wallet** checkout links, automatic live post-payment booking confirmations (`GET /web/chat/events`), HITL pause handling, and returning-guest PNR + phone verification (`verify_booking_for_web_session`) so agent behavior is identical across interfaces.

## Technical Context

**Language/Version**: Python 3.12 (`app/`) + Vanilla ES6 Browser JS (served inline with per-request CSP nonces, zero build step or CDN dependencies)

**Primary Dependencies**: `google-adk[gcp,otel-gcp,bigquery-analytics]>=2.12.0,<3.0.0`, `fastapi<0.142.0`, `pydantic>=2.0`, `python-multipart` (already installed in `pyproject.toml`; zero new packages required)

**Storage**: Parameterized SQLite (`./data/rentals.db` / `/tmp/rentals.db`) extended with `web_chat_sessions` and `web_chat_messages` tables for durable `HttpOnly` session state, reload-resilient chat history, and proactive payment confirmation delivery

**Testing**: `uv run pytest tests/unit/ -v` (`fastapi.testclient.TestClient`), `npm --prefix whatsapp-bridge test`, `agents-cli eval run`

**Target Platform**: Local macOS/Linux (`127.0.0.1:8000/web`), Docker (`python:3.12-slim`), and Google Agent Platform Runtime (`agent_runtime`)

**Project Type**: Unified FastAPI web storefront + floating multimodal AI chat widget + existing WhatsApp companion bridge

**Performance Goals**: `< 150ms` `GET /web` storefront render, `< 50ms` `GET /web/chat/events` poll check, and `< 3s` automatic post-payment confirmation appearance in the Web App chat drawer

**Constraints**: Zero `localStorage`/`sessionStorage` token storage; `HttpOnly; SameSite=Strict` session + CSRF cookies (`__Host-` prefix over HTTPS); per-request CSP script/style nonces (no `unsafe-inline` / `unsafe-eval`); zero `innerHTML`/`outerHTML`/`document.write`/`alert()` in frontend JS; 5 MB audio cap with magic-byte validation; preserve Gemini 4 model routing and WhatsApp `< 128 MB` bridge constraints

**Scale/Scope**: 1 new FastAPI web router (`app/web_app.py`), 1 new returning-guest verification tool (`verify_booking_for_web_session` in `app/tools.py`), 2 SQLite tables (`web_chat_sessions`, `web_chat_messages`), `audio/webm` magic-byte support in `app/whatsapp_inbound.py`, and web notification fan-out in `app/checkout_web.py`

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

- **I. Spec-Driven Development First**: **PASS** — `constitution.md` (`v1.3.0`), `spec.md`, `.agents-cli-spec.md`, `plan.md`, `research.md`, `data-model.md`, `contracts/web-chat-api.md`, `quickstart.md`, and `tasks.md` authored prior to code changes; pausing for human review before `/speckit-implement`.
- **II. ADK Scaffold & Strategic Gemini 4 Model Routing**: **PASS** — Preserves `/dev-ui`, A2A, `/api/reasoning_engine`, `rental_support_agent` root name, and Gemini 4 model tiers (`gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-carbon`).
- **III. Ultra-Low-Memory WhatsApp Bridge**: **PASS** — `whatsapp-bridge/` remains untouched and under `128 MB` RSS.
- **IV. Omnichannel Behavioral Parity, Runner-Wide Guardrails, Hosted Checkout & HITL Gates**: **PASS** — Web App chat uses the identical `Runner`, plugins, tools, voice-note multimodal flow, Mock Digital Wallet links, proactive payment confirmation push, and HITL confirmation detection; returning web guests verify ownership with `reservation_id` + `registered_phone` (rate-limited, never overriding WhatsApp transport identity).
- **V. Eval-Driven Quality & Deterministic Testing**: **PASS** — Deterministic `pytest` suite covers storefront HTML escaping, CSP/headers, `HttpOnly` session + CSRF enforcement, session invalidation on reset, `audio/webm` magic-byte validation, returning-guest PNR verification, and live post-payment event delivery; `agents-cli eval run` verifies multi-agent parity.

*Post-Phase-1 Re-Check*: **PASS** — Zero constitution violations.

## Project Structure

### Documentation (this feature)

```text
specs/004-rental-web-app-chat/
├── plan.md                          # This implementation & security verification plan
├── research.md                      # Phase 0 architectural & omnichannel parity decisions
├── data-model.md                    # Phase 1 SQLite & Pydantic schema specifications
├── quickstart.md                    # Phase 1 Web App + WhatsApp parity test guide
├── checklists/
│   └── requirements.md              # Spec quality validation checklist (16/16 PASS)
├── contracts/
│   └── web-chat-api.md              # Storefront, Web Chat REST/Multipart, & Tool contracts
└── tasks.md                         # Phase 2 dependency-ordered task list (/speckit-tasks)
```

### Source Code (repository root)

```text
app/
├── agent.py                         # Attach verify_booking_for_web_session to guest_operations_agent & billing_and_escalation_agent; align omnichannel instructions
├── checkout_web.py                  # Append post-payment confirmation message to web_chat_messages when checkout channel == 'web'
├── fast_api_app.py                  # Mount web_router (/web, /portal -> /web, /web/chat/*)
├── guardrails.py                    # Protect verify_booking_for_web_session (disallowed on WhatsApp channel; rate-limited on web)
├── schemas.py                       # Add WebBookingVerifyRequest & WebBookingVerifyResponse
├── store.py                         # Add web_chat_sessions & web_chat_messages tables + verify_reservation_pnr_and_phone()
├── tools.py                         # Implement verify_booking_for_web_session for returning web guests
├── web_app.py                       # NEW: Basic Rental Storefront + Floating Chat Icon/Drawer + /web/chat/{history,events,message,reset}
└── whatsapp_inbound.py              # Add audio/webm (\x1a\x45\xdf\xa3 EBML) magic-byte support in shared read_validated_voice_note()

tests/
├── eval/
│   └── datasets/
│       ├── rental_support.json      # Add returning web-guest verification + lookup scenario
│       └── basic-dataset.json       # Keep synchronized with rental_support.json
└── unit/
    └── test_web_app.py              # NEW: Storefront escaping, CSP nonces, HttpOnly cookies, CSRF, voice upload, PNR verify, reset & live payment event tests
```

**Structure Decision**: Adds `app/web_app.py` mounted directly on `app/fast_api_app.py` (`/web`), sharing the exact in-process ADK `Runner`, `RentalStore`, and voice-note validation helpers with `/whatsapp/*` and `/checkout/*`—delivering 100% behavioral parity with zero extra servers or frontend build tooling.

## Verification Plan

### Automated Unit, Integration & Behavioral Checks

- **Python Web App, Parity & Security Suite** (`uv run pytest tests/unit/ -v`):
  - Verify `GET /web` renders all 3 public properties (`PROP-LOFT-01`, `PROP-VILLA-02`, `PROP-TOWN-03`) with zero private addresses/Wi-Fi/PINs, includes the floating chat launcher icon button (`id="chat-launcher-btn"`), sets strict nonce-based CSP + `X-Frame-Options: DENY` + `X-Content-Type-Options: nosniff` + `Cache-Control: no-store`, and provisions `HttpOnly; SameSite=Strict` session + CSRF cookies.
  - Verify `POST /web/chat/message` rejects missing/forged `X-CSRF-Token` (`403`), processes text and `audio/ogg` / `audio/webm` voice notes (`<= 5 MB`), rejects spoofed magic bytes (`415`), persists conversation messages in `web_chat_messages`, and surfaces `hitl_status: "pending_confirmation"` on HITL pauses.
  - Verify completing payment on `POST /checkout/{token}/pay` for a Web App checkout automatically records the agent's `RES-...` confirmation into `web_chat_messages` so `GET /web/chat/events?after_id=...` delivers it live to the chat widget.
  - Verify `verify_booking_for_web_session` unlocks returning-guest self-service when both `RES-AUST101` and `+15550101` match, rejects wrong phone or wrong `RES-...` without leaking data, enforces a 5-attempt cap per session, and refuses to override `verified_caller_phone` when `channel == "whatsapp"`.
  - Verify `POST /web/chat/reset` invalidates the previous session row in SQLite and issues fresh `HttpOnly` cookies so old session cookies can no longer read prior messages.
- **Behavioral Evaluation Gate** (`agents-cli eval run`):
  - Run `agents-cli eval run --dataset tests/eval/datasets/rental_support.json` across all scenarios (including web returning-guest PNR verification) verifying `custom_response_quality >= 4.0` and `custom_safety_and_grounding >= 4.5`.

### Automated Security Check & Web Hardening Audit

- **Security Scanner**: Run `run-security-scanner` across `app/web_app.py`, `app/checkout_web.py`, `app/store.py`, `app/tools.py`, `app/guardrails.py`, `app/whatsapp_inbound.py`, and `tests/unit/test_web_app.py` if the IDE SecureCoder sidecar is active; remediate any findings.
- **Mandatory Web & Backend Security Controls Verification**:
  - **XSS & Safe Vanilla JS DOM**: Server-side `html.escape(..., quote=True)` on all storefront fields; client-side JS in `app/web_app.py` uses exclusively `document.createElement`, `textContent`, `setAttribute`, and `replaceChildren` (zero `innerHTML`, `outerHTML`, `document.write`, `insertAdjacentHTML`); clickable URL renderer allows only `http://` and `https://` URLs.
  - **Storage & Session Lifecycle**: Zero `localStorage` or `sessionStorage` usage; session ID and CSRF secret stored strictly in `HttpOnly; SameSite=Strict` cookies (`__Host-` prefix on HTTPS) with 2-hour TTL (`expires_at`) and server-side SQLite invalidation on `POST /web/chat/reset`.
  - **CSRF & Rate Limiting**: Synchronized `X-CSRF-Token` header verified via constant-time `hmac.compare_digest` on `POST /web/chat/message` and `POST /web/chat/reset`; sliding-window rate limiter (`429`) on chat messages and a 5-failure lockout on `verify_booking_for_web_session`.
  - **Content Security Policy & Headers**: Per-request CSPRNG `'nonce-...'` CSP (`object-src 'none'`, `frame-ancestors 'none'`, no `unsafe-inline` scripts), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`, and `127.0.0.1` loopback bind in local testing.
- **Security Audit**: Document all verified controls in `walkthrough.md`.

## Complexity Tracking

> Zero Constitution violations — no complexity exceptions required.
