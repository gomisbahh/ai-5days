---

description: "Actionable, dependency-ordered task list for Feature 003: Mock Digital Wallet Payment Link & Automated Booking Confirmation"
---

# Tasks: Mock Digital Wallet Payment Link & Automated Booking Confirmation

**Input**: Design documents from `/specs/003-mock-wallet-booking-checkout/`

**Prerequisites**: `plan.md` (required), `spec.md` (required for user stories), `research.md`, `data-model.md`, `contracts/booking-checkout-api.md`, `quickstart.md`

**Tests**: Deterministic unit/security tests (`pytest` and `node --test`) and behavioral evaluations (`agents-cli eval run`) are included per Project Constitution Principle V.

**Organization**: Tasks are grouped by user story (`US1`..`US3`) so each increment can be built and verified cleanly.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies on incomplete tasks)
- **[Story]**: User story label (`[US1]`, `[US2]`, `[US3]`) — used in User Story phases only
- Exact repository-relative file paths and verbatim constraints from `data-model.md` are included in every task

---

## Phase 1: Setup (Environment & Checkout URL Configuration)

**Purpose**: Document optional checkout URL and polling environment settings without modifying existing `.env` credentials.

- [X] T001 [P] Update `.env.example` and `whatsapp-bridge/.env.example` to document optional `CHECKOUT_BASE_URL=http://127.0.0.1:8000`, `CHECKOUT_FALLBACK_PORT=8088`, and `OUTBOUND_POLL_INTERVAL_MS=2500`

---

## Phase 2: Foundational (SQLite Checkout/Queue Tables & Pydantic Contracts)

**Purpose**: Add parameterized SQLite persistence (`booking_checkouts`, `outbound_whatsapp_notifications`) and strict Pydantic schemas (`BookingCheckoutRequest`, `BookingCheckoutResponse`, `WalletMethodLiteral`) that all user stories build upon.

**⚠️ CRITICAL**: Complete before User Story phases begin.

- [X] T002 [P] Add `WalletMethodLiteral = Literal["mockpay_balance", "apple_pay_mock", "google_pay_mock", "card_4242_mock"]`, `BookingCheckoutRequest` (`property_id: PropertyIdLiteral`, `check_in_date`/`check_out_date` `pattern=r"^\d{4}-\d{2}-\d{2}$"`, `guest_name` `min_length=2, max_length=100`, `guests_count` `ge=1, le=20`, `contact_phone` `max_length=24`), and `BookingCheckoutResponse` (`status: Literal["payment_link_created"]`, `checkout_token`, `payment_url`, itemized pricing, `expires_at`) in `app/schemas.py`
- [X] T003 Extend `RentalStore` in `app/store.py` with `booking_checkouts` (`checkout_token` `CHECK (length(checkout_token) BETWEEN 20 AND 64)` `chk_<24-byte-urlsafe>`, `guest_name` `CHECK (length(guest_name) BETWEEN 2 AND 100)`, `guest_phone` `CHECK (length(guest_phone) BETWEEN 8 AND 16)`, `guests_count` `CHECK (guests_count BETWEEN 1 AND 20)` `<= max_guests`, `nights` `CHECK (nights BETWEEN 1 AND 60)`, `amount_usd` `CHECK (amount_usd > 0)`, `status` `CHECK (status IN ('pending', 'paid', 'expired', 'conflict'))`, `wallet_method` `CHECK (wallet_method IS NULL OR wallet_method IN ('mockpay_balance', 'apple_pay_mock', 'google_pay_mock', 'card_4242_mock'))`, `payment_reference` `PAY-<10-hex-upper>`, `reservation_id` `RES-<8-hex-upper>`, `app_name`, `user_id`, `session_id`, `channel` `CHECK (channel IN ('whatsapp', 'web'))`, `sender_jid` `CHECK (length(sender_jid) <= 128)`, `expires_at` `+30 minutes`) and `outbound_whatsapp_notifications` (`notification_id` `NTF-<10-hex-upper>`, `recipient_jid` `CHECK (length(recipient_jid) BETWEEN 5 AND 128)`, `recipient_phone` `CHECK (length(recipient_phone) BETWEEN 8 AND 16)`, `message_text` `CHECK (length(message_text) BETWEEN 1 AND 4096)`, `status` `CHECK (status IN ('pending', 'sent'))`), plus `create_booking_checkout`, `get_booking_checkout`, atomic `BEGIN IMMEDIATE` `complete_booking_checkout`, `enqueue_outbound_whatsapp`, `list_pending_outbound_whatsapp`, and `ack_outbound_whatsapp`

**Checkpoint**: Database tables and strict Pydantic schemas ready.

---

## Phase 3: User Story 1 - Generate Hosted Payment Link During Booking Chat (Priority: P1) 🎯 MVP

**Goal**: Allow prospective guests to request a booking in chat (WhatsApp or Web Playground) and receive an itemized stay quote with a clickable, expiring Mock Digital Wallet payment link instead of a booking refusal.

**Independent Test**: Invoke `create_booking_checkout_link` (and prompt `rental_support_agent`) for open vs. overlapping dates and oversized guest counts; verify valid requests return `http://127.0.0.1:8000/checkout/chk_...` (or fallback `:8088` in standalone `adk web`) and invalid requests return guided `recovery_instructions`.

### Tests for User Story 1

- [X] T004 [P] [US1] Write unit tests in `tests/unit/test_checkout_flow.py` covering `create_booking_checkout_link` happy path, `GUEST_CAPACITY_EXCEEDED`, `DATES_UNAVAILABLE`, `MISSING_CONTACT_PHONE` in web sessions, and WhatsApp `verified_caller_phone` enforcement (`contact_phone` spoofing stripped when `channel == "whatsapp"`)

### Implementation for User Story 1

- [X] T005 [US1] Implement `create_booking_checkout_link` in `app/tools.py` validating `BookingCheckoutRequest`, resolving caller phone (`verified_caller_phone` on WhatsApp vs validated E.164 `contact_phone` on web), capturing `(app_name, user_id, session_id, channel, sender_jid)` from `tool_context`, and building `payment_url`
- [X] T006 [US1] Update `RentalPolicyGuardrailPlugin.before_tool_callback` in `app/guardrails.py` to strip `contact_phone` whenever `tool_context.state.get("channel") == "whatsapp"` so WhatsApp bookings always bind to the authenticated transport sender
- [X] T007 [US1] Attach `create_booking_checkout_link` to `property_concierge_agent` and update `COORDINATOR_INSTRUCTION`, `CONCIERGE_INSTRUCTION`, and `GUEST_OPS_INSTRUCTION` in `app/agent.py` to route booking requests to `property_concierge_agent`, generate hosted Digital Wallet payment links, and never ask for raw card numbers in chat

**Checkpoint**: User Story 1 complete — guests asking to book receive a live checkout URL and itemized quote.

---

## Phase 4: User Story 2 - Complete Payment on Mock Digital Wallet Web Page (Priority: P1)

**Goal**: Serve a mobile-responsive, CSP-nonce and CSRF-protected Mock Digital Wallet web page at `GET /checkout/{checkout_token}` and process atomic, idempotent mock wallet payments at `POST /checkout/{checkout_token}/pay` (plus automatic `127.0.0.1:8088` loopback fallback when launched via bare `adk web`).

**Independent Test**: Open `GET /checkout/{checkout_token}` in `TestClient` / browser, inspect CSP nonce + `HttpOnly; SameSite=Strict` CSRF cookie + masked phone `***-***-XXXX`, submit `POST /checkout/{checkout_token}/pay`, and verify atomic `RES-...` creation, idempotency on reload, `403` on missing CSRF, `409` on concurrent double-booking, and `410` on expired links.

### Tests for User Story 2

- [X] T008 [P] [US2] Write security and concurrency unit tests in `tests/unit/test_checkout_flow.py` verifying `GET /checkout/{checkout_token}` CSP nonce/headers, XSS escaping (`<script>` in `guest_name`), phone masking, `POST /checkout/{checkout_token}/pay` CSRF validation (`403`), expired link handling (`410`), concurrent overlap race protection (`409`), and idempotent re-submission (`200` returning same `RES-...`)

### Implementation for User Story 2

- [X] T009 [US2] Create `app/checkout_web.py` implementing `checkout_router` (`GET /checkout/{checkout_token}` and `POST /checkout/{checkout_token}/pay`) with `html.escape(..., quote=True)`, per-request CSP script/style nonces, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`, Double-Submit `HttpOnly; SameSite=Strict` CSRF cookie (`hmac.compare_digest`), masked wallet options, per-IP sliding-window rate limiting, and lazy `127.0.0.1:8088` loopback listener helper for standalone `adk web` runs
- [X] T010 [US2] Mount `checkout_router` in `app/fast_api_app.py` and set checkout router mounted state so unified `uvicorn app.fast_api_app:app` serves `/checkout/*` directly on port `8000`

**Checkpoint**: User Story 2 complete — guests can open the Digital Wallet web page and pay securely with atomic `RES-...` confirmation.

---

## Phase 5: User Story 3 - Automated Agent Payment Notification & Proactive WhatsApp Confirmation (Priority: P1)

**Goal**: Notify the ADK Agent on the originating session immediately upon payment completion so the agent confirms the booking in the conversation, unlocks verified self-service (`confirmed_session_reservation_ids`), and proactively delivers the confirmation message to WhatsApp callers via `whatsapp-bridge`.

**Independent Test**: Complete payment on a checkout created from a WhatsApp session; verify ADK session transcript contains the agent's confirmation turn, `GET /whatsapp/outbound` returns the queued notification, `whatsapp-bridge/src/notifier.js` sends the message via `sock.sendMessage` and ACKs `/whatsapp/outbound/{id}/ack`, and subsequent `lookup_booking_or_availability` calls return the confirmed stay details.

### Tests for User Story 3

- [X] T011 [P] [US3] Write Python unit tests in `tests/unit/test_checkout_flow.py` verifying ADK session notification turn execution on payment completion, `confirmed_session_reservation_ids` authorization in `lookup_booking_or_availability` (without leaking pre-existing bookings for other phones in web sessions), and `X-Bridge-Secret` protection on `GET /whatsapp/outbound` + `POST /whatsapp/outbound/{id}/ack`
- [X] T012 [P] [US3] Write Node 22 unit tests in `whatsapp-bridge/test/handler.test.js` verifying `fetchOutboundNotifications`, `ackOutboundNotification`, and the `notifier.js` poll-send-ack loop (including graceful recovery on transient network errors)

### Implementation for User Story 3

- [X] T013 [US3] Persist `sender_jid` in locked WhatsApp session state and add `GET /whatsapp/outbound` + `POST /whatsapp/outbound/{notification_id}/ack` (protected by `verify_bridge_auth` and security headers) in `app/whatsapp_inbound.py`
- [X] T014 [US3] Wire post-payment ADK `Runner` session notification (`[PAYMENT_GATEWAY_NOTIFICATION]`), deterministic fallback confirmation text, `confirmed_session_reservation_ids` state update, and `enqueue_outbound_whatsapp` in `app/checkout_web.py`, `app/tools.py`, and `app/guardrails.py`
- [X] T015 [P] [US3] Extend `whatsapp-bridge/src/adk-client.js` with `fetchOutboundNotifications` and `ackOutboundNotification` (supporting both local `X-Bridge-Secret` and Agent Runtime `/api/whatsapp/outbound` IAM Bearer auth), create `whatsapp-bridge/src/notifier.js`, and start/stop the poller on socket `'open'`/`'close'` in `whatsapp-bridge/src/index.js`

**Checkpoint**: User Story 3 complete — payment completion automatically notifies the ADK agent and pushes the confirmation message to WhatsApp.

---

## Phase 6: Polish, Behavioral Eval & Security Audit

**Purpose**: Add booking-checkout coverage to the behavioral eval suite, update documentation, and execute all quality/security gates.

- [X] T016 [P] Add a prospective guest booking -> payment link scenario to `tests/eval/datasets/rental_support.json` (and sync `tests/eval/datasets/basic-dataset.json`) and update `README.md` + `GEMINI.md` with the Mock Digital Wallet checkout & proactive notification flow
- [X] T017 Execute full verification suite (`uv run pytest tests/unit/ -v`, `npm --prefix whatsapp-bridge test`, `uv run ruff check .`, `uv run codespell`, security scan/audit, and `agents-cli eval run`) and update `walkthrough.md` with verification and security audit results

---

## Phase 7: End-to-End Customer Finding, Booking & Stay Lifecycle Expansion

**Purpose**: Eliminate any booking-refusal phrasing, enable hot-reloading in local dev, and complete all end-to-end self-service tools (`search_available_properties`, `check_booking_payment_status`, `modify_or_reschedule_reservation`, `manage_stay_checkin_checkout`, `cancel_reservation`).

- [X] T018 Extend `app/schemas.py` and `app/store.py` with `guests_count`, `special_requests`, `late_checkout_time`, `total_paid_usd`, and `refund_reference` columns/migrations on `reservations`, `modification` checkout support on `booking_checkouts`, plus `search_available_properties`, `get_latest_checkout_status`, `modify_reservation`, `manage_stay_status`, and `cancel_reservation` store methods
- [X] T019 Implement `search_available_properties`, `check_booking_payment_status`, `modify_or_reschedule_reservation`, `manage_stay_checkin_checkout`, and `cancel_reservation` (plus `bringing_pet` and `special_requests` on `create_booking_checkout_link` and `can_book_directly_in_chat` hint on `check_property_availability`) in `app/tools.py`
- [X] T020 Wire the new end-to-end tools into `property_concierge_agent`, `guest_operations_agent`, and `billing_and_escalation_agent` in `app/agent.py`, add anti-booking-refusal protection in `app/guardrails.py`, and enable `reload_agents` in local dev in `app/fast_api_app.py`
- [X] T021 Add unit tests for multi-property discovery, payment status lookup, rescheduling (both instant and paid extension via Mock Digital Wallet), self check-in/late check-out/check-out, cancellation, and anti-refusal guardrail in `tests/unit/test_checkout_flow.py` and update `tests/unit/test_schemas_and_hitl.py`
- [X] T022 Restart the stale local `uvicorn` server on `127.0.0.1:8000` with the updated code and re-run `pytest`, `npm test`, `ruff`, `codespell`, and `agents-cli eval run`

---

## Dependencies & Execution Order

### Phase Dependencies

- **Phase 1 (`T001`)**: Starts immediately.
- **Phase 2 (`T002`–`T003`)**: Depends on Phase 1 — **BLOCKS** User Stories `US1`–`US3`.
- **Phase 3 (`US1`, `T004`–`T007`)**: Depends on Phase 2 — delivers payment link generation in chat.
- **Phase 4 (`US2`, `T008`–`T010`)**: Depends on Phase 2 — delivers Mock Digital Wallet web page & atomic payment commit.
- **Phase 5 (`US3`, `T011`–`T015`)**: Depends on `US1` + `US2` — closes the loop with ADK session notification & proactive WhatsApp push.
- **Phase 6 (`T016`–`T017`)**: Final documentation, lint, security audit, unit tests, and live `agents-cli eval run`.

### Parallel Opportunities

- `T001` and `T002` touch disjoint files (`.env.example` vs `app/schemas.py`).
- Within `US3`, Python outbound endpoints/session notification (`T011`, `T013`, `T014`) and Node Baileys outbound poller (`T012`, `T015`) live in separate directories (`app/` vs `whatsapp-bridge/`) and can be developed in parallel.

---

## Implementation Strategy

1. **Foundation (`T001`–`T003`)**: Add schemas and atomic SQLite checkout + outbound notification tables.
2. **Chat Checkout Link (`T004`–`T007`)**: Wire `create_booking_checkout_link` onto `property_concierge_agent` (`gemini-4-hydrogen`).
3. **Mock Digital Wallet UI (`T008`–`T010`)**: Build CSP/CSRF-hardened `/checkout/{checkout_token}` + `adk web` fallback listener.
4. **Agent Callback & Proactive WhatsApp Push (`T011`–`T015`)**: Trigger ADK `Runner` confirmation turn on payment and poll/deliver outbound WhatsApp notifications in `whatsapp-bridge`.
5. **Verify & Eval (`T016`–`T017`)**: Run `pytest`, `node --test`, `ruff`, `codespell`, security audit, and `agents-cli eval run`.
