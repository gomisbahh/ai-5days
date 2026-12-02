---

description: "Actionable, dependency-ordered task list for Feature 004: Basic Property Rentals Web App with Floating Agent Chat & Omnichannel Parity"
---

# Tasks: Basic Property Rentals Web App with Floating Agent Chat & Omnichannel Parity

**Input**: Design documents from `/specs/004-rental-web-app-chat/`

**Prerequisites**: `plan.md` (required), `spec.md` (required for user stories), `research.md`, `data-model.md`, `contracts/web-chat-api.md`, `quickstart.md`

**Tests**: Deterministic unit/security tests (`pytest`) and behavioral evaluations (`agents-cli eval run`) are included per Project Constitution Principle V.

**Organization**: Tasks are grouped by user story (`US1`..`US3`) so each increment is independently testable.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies on incomplete tasks)
- **[Story]**: User story label (`[US1]`, `[US2]`, `[US3]`) — used in User Story phases only
- Exact repository-relative file paths and verbatim constraints from `data-model.md` are included in every task

---

## Phase 1: Setup (Environment & Audio MIME Alignment)

**Purpose**: Extend shared audio validation to support browser `MediaRecorder` `audio/webm` streams alongside WhatsApp `.ogg` voice notes and document `/web` configuration.

- [ ] T001 [P] Update `.env.example` to document the `/web` Customer Rental Web App URL and optional `WEB_SESSION_TTL_SECONDS=7200`
- [ ] T002 [P] Extend `ALLOWED_AUDIO_MIMES` and `has_valid_audio_magic_bytes` in `app/whatsapp_inbound.py` to support browser `audio/webm` (`\x1a\x45\xdf\xa3` EBML header) alongside `audio/ogg`, `audio/wav`, `audio/mpeg`, and `audio/mp4` (`<= 5 MB`)

---

## Phase 2: Foundational (SQLite Web Session/Message Tables & Pydantic Schemas)

**Purpose**: Add parameterized SQLite persistence (`web_chat_sessions`, `web_chat_messages`, returning-guest PNR verification) and Pydantic contracts (`WebBookingVerifyRequest`, `WebBookingVerifyResponse`).

**⚠️ CRITICAL**: Complete before User Story phases begin.

- [ ] T003 [P] Add `WebBookingVerifyRequest` (`reservation_id` `pattern=r"^RES-[A-Z0-9]{4,12}$"`, `registered_phone` `min_length=7, max_length=24`) and `WebBookingVerifyResponse` (`status: Literal["verified"]`, `reservation_id`, `property_id`, `property_name`, `guest_name`, `check_in_date`, `check_out_date`, `booking_status`) in `app/schemas.py`
- [ ] T004 Extend `RentalStore` in `app/store.py` with `web_chat_sessions` (`web_session_token_hash` SHA-256 `TEXT PRIMARY KEY`, `adk_session_id` `CHECK (length(adk_session_id) BETWEEN 6 AND 64)`, `adk_user_id` `CHECK (length(adk_user_id) BETWEEN 6 AND 64)`, `csrf_token_hash` SHA-256, `failed_verify_attempts` `DEFAULT 0 CHECK (failed_verify_attempts >= 0)`, `invalidated` `DEFAULT 0 CHECK (invalidated IN (0, 1))`, `expires_at` `+2 hours`) and `web_chat_messages` (`message_id INTEGER PRIMARY KEY AUTOINCREMENT`, `adk_session_id`, `sender_role` `CHECK (sender_role IN ('user', 'agent', 'system_notice'))`, `message_text` `CHECK (length(message_text) BETWEEN 1 AND 8000)`, `hitl_status` `CHECK (hitl_status IN ('none', 'pending_confirmation'))`), plus `create_web_chat_session`, `get_valid_web_chat_session`, `invalidate_web_chat_session`, `append_web_chat_message`, `list_web_chat_messages`, and `verify_reservation_pnr_and_phone` (locking at `>= 5` failed attempts)

**Checkpoint**: Web session/message persistence and PNR verification contracts ready.

---

## Phase 3: User Story 1 - Browse Basic Rental Storefront & Open Floating Chat Icon (Priority: P1) 🎯 MVP

**Goal**: Deliver the basic Property Rentals Web App (`GET /web` and `GET /portal` redirect) displaying public property cards and a floating bottom-right **Chat with Agent** launcher icon + slide-up chat drawer backed by `GET /web/chat/history` and `POST /web/chat/message`.

**Independent Test**: Load `GET /web` in `TestClient` / browser; verify all 3 public properties render with zero private credentials, strict CSP nonce + `HttpOnly; SameSite=Strict` cookie + CSRF header protection are enforced, and sending chat messages returns live ADK responses and persists across reloads.

### Tests for User Story 1

- [ ] T005 [P] [US1] Write unit and security tests in `tests/unit/test_web_app.py` verifying `GET /web` public storefront rendering (zero Wi-Fi/PIN exposure), floating chat launcher button (`id="chat-launcher-btn"`), strict CSP nonce & headers, `HttpOnly; SameSite=Strict` cookie provisioning, `403` on missing/mismatched `X-CSRF-Token`, multi-turn `POST /web/chat/message`, and `GET /web/chat/history` persistence

### Implementation for User Story 1

- [ ] T006 [US1] Create `app/web_app.py` implementing `GET /web`, `GET /portal`, `GET /web/chat/history`, and `POST /web/chat/message` with server-side `html.escape(..., quote=True)`, per-request CSP nonces, `HttpOnly; SameSite=Strict` session cookies, SHA-256 Synchronizer `X-CSRF-Token` validation (`hmac.compare_digest`), per-IP/session sliding-window rate limiting, and safe vanilla JS DOM rendering (`createElement`, `textContent`, `replaceChildren` — zero `innerHTML`, `localStorage`, or `alert()`)
- [ ] T007 [US1] Mount `web_router` (and `/portal` redirect) in `app/fast_api_app.py`

**Checkpoint**: User Story 1 complete — customers can browse `/web`, click the floating chat icon, and chat with the multi-agent rental assistant.

---

## Phase 4: User Story 2 - Identical End-to-End Agent Behavior Across Web App & WhatsApp (Priority: P1)

**Goal**: Achieve full omnichannel parity on `/web`: browser voice-note recording/upload (`<= 5 MB`), safe clickable `/checkout/chk_...` links, automatic live post-payment `RES-...` confirmations in the Web App chat drawer (`GET /web/chat/events` + unread badge on minimized icon), HITL pause surfacing, and returning-guest `verify_booking_for_web_session` (`RES-...` + phone).

**Independent Test**: On `/web`, test (a) uploading a `webm`/`ogg` voice note, (b) completing a Mock Digital Wallet payment and verifying `GET /web/chat/events` delivers the confirmation automatically, and (c) calling `verify_booking_for_web_session` with `RES-AUST101` + `+15550101` to unlock stay self-service while rejecting mismatched pairs or WhatsApp channel overrides.

### Tests for User Story 2

- [ ] T008 [P] [US2] Add unit tests in `tests/unit/test_web_app.py` verifying `audio/webm` & `audio/ogg` voice-note turns on `POST /web/chat/message`, automatic post-payment confirmation fan-out into `web_chat_messages` (`GET /web/chat/events?after_id=...`), HITL `pending_confirmation` surfacing, and `verify_booking_for_web_session` (valid match, wrong phone rejection, 5-attempt lockout, and WhatsApp channel immutability)

### Implementation for User Story 2

- [ ] T009 [US2] Implement `verify_booking_for_web_session` in `app/tools.py`, enforce WhatsApp channel immutability in `app/guardrails.py`, and attach `verify_booking_for_web_session` + omnichannel instructions to `guest_operations_agent` and `billing_and_escalation_agent` in `app/agent.py`
- [ ] T010 [US2] Add `GET /web/chat/events` and browser voice-note controls (`MediaRecorder` + file attachment) + safe `http(s)://` link rendering + minimized unread badge in `app/web_app.py`, and update `notify_agent_and_caller_of_payment` in `app/checkout_web.py` to append post-payment confirmation messages to `web_chat_messages` when `channel == "web"`

**Checkpoint**: User Story 2 complete — Web App and WhatsApp exhibit identical end-to-end agent behavior across text, voice notes, Mock Digital Wallet checkout, live confirmations, returning-guest self-service, and HITL gates.

---

## Phase 5: User Story 3 - Safe Session Reset / End Chat on Shared Browsers (Priority: P2)

**Goal**: Provide a one-click **New Chat** button in the chat drawer header (`POST /web/chat/reset`) that invalidates the server-side session, rotates `HttpOnly` cookies & CSRF tokens, and clears client chat state.

**Independent Test**: Send messages in `/web`, call `POST /web/chat/reset`, and verify the old `rental_web_sid` cookie is rejected (`401`) while the rotated cookie starts with an empty transcript and clean unverified state.

### Tests for User Story 3

- [ ] T011 [P] [US3] Add session-invalidation unit test in `tests/unit/test_web_app.py` verifying `POST /web/chat/reset` marks the prior `web_chat_sessions` record `invalidated = 1`, rejects replay of the old cookie, and issues a fresh session + CSRF token

### Implementation for User Story 3

- [ ] T012 [US3] Implement `POST /web/chat/reset` and wire the chat-header **New Chat** button in `app/web_app.py`

**Checkpoint**: All 3 User Stories complete and independently verified.

---

## Phase 6: Polish, Behavioral Eval & Security Audit

**Purpose**: Add returning web-guest verification coverage to the behavioral eval dataset, update project docs, and run all automated quality/security gates.

- [ ] T013 [P] Add a returning web-guest PNR + phone verification scenario to `tests/eval/datasets/rental_support.json` (and sync `tests/eval/datasets/basic-dataset.json`), update `tests/unit/test_schemas_and_hitl.py` tool-count assertion, and document `/web` in `README.md` + `GEMINI.md`
- [ ] T014 Execute full verification suite (`uv run pytest tests/unit/ -v`, `npm --prefix whatsapp-bridge test`, `uv run ruff check .`, `uv run codespell`, security scan/audit, and `agents-cli eval run`) and update `walkthrough.md` with omnichannel verification and security audit results

---

## Dependencies & Execution Order

- **Phase 1 (`T001`–`T002`)** & **Phase 2 (`T003`–`T004`)**: Complete foundational audio, schema, and SQLite session/message tables first (`T001`, `T002`, `T003` in parallel, then `T004`).
- **Phase 3 (`US1`, `T005`–`T007`)**: Builds `/web` storefront + floating chat launcher + core chat loop.
- **Phase 4 (`US2`, `T008`–`T010`)**: Layers voice notes, live payment-confirmation events, and returning-guest PNR verification for full WhatsApp parity.
- **Phase 5 (`US3`, `T011`–`T012`)**: Adds server-side session reset/invalidation.
- **Phase 6 (`T013`–`T014`)**: Documentation, lint, unit tests, security audit, and live `agents-cli eval run`.
