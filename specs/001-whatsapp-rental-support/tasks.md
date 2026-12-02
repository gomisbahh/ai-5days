---

description: "Actionable, dependency-ordered task list for WhatsApp Property Rentals Customer Support"
---

# Tasks: WhatsApp Property Rentals Customer Support

**Input**: Design documents from `/specs/001-whatsapp-rental-support/`

**Prerequisites**: `plan.md` (required), `spec.md` (required for user stories), `research.md`, `data-model.md`, `contracts/whatsapp-inbound-api.md`, `quickstart.md`

**Tests**: Deterministic unit/security tests (`pytest` and `node --test`) and behavioral evaluations (`agents-cli eval run`) are included as mandated by Project Constitution Principle V.

**Organization**: Tasks are grouped by user story (`US1`..`US4`) so each increment can be implemented and verified independently.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies on incomplete tasks)
- **[Story]**: User story label (`[US1]`, `[US2]`, `[US3]`, `[US4]`) — used in User Story phases only
- Every task includes exact repository-relative file paths and verbatim validation constraints from `data-model.md`

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Scaffold the Google ADK Python project, initialize the low-memory Node.js Baileys package, and configure ignore/environment templates.

- [ ] T001 Scaffold `adk_python` prototype targeting `agent_runtime` (`agents-cli scaffold create rental-support-agent --agent adk_python --deployment-target agent_runtime --prototype --agent-guidance-filename GEMINI.md`) into repository root (`agents-cli-manifest.yaml`, `pyproject.toml`, `Dockerfile`, `app/`, `tests/`) while preserving `.specify/` and `specs/`
- [ ] T002 Add `python-multipart` dependency via `uv add python-multipart` and sync virtual environment in `pyproject.toml` and `uv.lock`
- [ ] T003 [P] Initialize Node.js 22 ESM package in `whatsapp-bridge/package.json` with dependencies `@whiskeysockets/baileys`, `qrcode-terminal`, `pino`, and `google-auth-library`, setting `--max-old-space-size=128` in `start` script and `node --test` in `test` script
- [ ] T004 [P] Configure `.gitignore` and `.gcloudignore` at repository root to exclude `whatsapp-bridge/auth_info_baileys/`, `whatsapp-bridge/node_modules/`, `whatsapp-bridge/` (from Agent Runtime upload), `.env`, `.bridge_secret`, and `data/*.db`
- [ ] T005 [P] Create safe environment templates in `.env.example` and `whatsapp-bridge/.env.example` (no hardcoded secrets; documenting `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`, `BRIDGE_SHARED_SECRET`, `AGENT_MODE`, `ADK_BASE_URL`, `AGENT_RUNTIME_RESOURCE`, `PAIRING_PHONE_NUMBER`, and `ALLOW_GROUPS=false`)

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Core database schema, shared security/auth middleware, and FastAPI inbound routing shell required before any user story can execute.

**⚠️ CRITICAL**: No user story work can begin until this phase is complete.

- [ ] T006 Implement parameterized SQLite repository (`?` placeholders only, auto-seeding `data/rentals.db` with `/tmp/rentals.db` fallback) in `app/store.py` defining `properties` (`property_id` `PRIMARY KEY` pattern `^[A-Z0-9_-]{3,20}$`, `name` `NOT NULL` length `3..120`, `city` `NOT NULL` length `2..80`, `address_public` `NOT NULL` length `5..200`, `address_private` `NOT NULL` length `5..250`, `nightly_rate_usd` `INTEGER NOT NULL > 0`, `max_guests` `INTEGER NOT NULL 1..20`, `amenities_json` `NOT NULL`, `house_rules` `NOT NULL` max `1000` chars, `check_in_window` max `80` chars, `check_out_time` max `40` chars, `wifi_ssid` max `64` chars, `wifi_password` max `64` chars, `access_instructions` max `500` chars), `reservations` (`reservation_id` pattern `^RES-[A-Z0-9]{4,12}$`, `guest_phone` pattern `^\+[1-9][0-9]{6,14}$`, `check_in_date` ISO `YYYY-MM-DD`, `check_out_date > check_in_date`, `status` enum `confirmed|checked_in|completed|cancelled`), and `support_tickets` (`ticket_id` `TKT-<8-hex-upper>`, `caller_phone` pattern `^\+[1-9][0-9]{6,14}$`, `category` enum `maintenance|access_lockout|billing_refund|general_escalation|emergency`, `urgency` enum `low|medium|high|emergency`, `summary` length `5..1000`, `status` enum `open|in_progress|resolved`)
- [ ] T007 [P] Implement multi-tiered secret resolver (env `BRIDGE_SHARED_SECRET` -> `.bridge_secret` file -> ephemeral random `secrets.token_hex(32)` with warning), constant-time `hmac.compare_digest` `X-Bridge-Secret` verifier, per-sender sliding-window rate limiter, security response headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Cache-Control: no-store`, `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`), and `GET /whatsapp/health` probe in `app/whatsapp_inbound.py`
- [ ] T008 Mount `whatsapp_router` onto the unified ADK FastAPI application in `app/fast_api_app.py` while strictly preserving `app/app_utils/`, `/run_sse`, `/api/reasoning_engine`, and `/a2a/` routes
- [ ] T009 [P] Implement bounded 500-entry FIFO message deduplication ring buffer (`BoundedIdSet`) and E.164 WhatsApp JID phone normalizer (`^\+[1-9][0-9]{6,14}$`, ignoring `fromMe`, `status@broadcast`, and unauthorized group JIDs) in `whatsapp-bridge/src/handler.js`

**Checkpoint**: Foundation ready — SQLite catalog seeded, FastAPI `/whatsapp` security shell mounted, and JID/dedupe primitives ready.

---

## Phase 3: User Story 1 - Live WhatsApp Linking & Property Inquiry Support (Priority: P1) 🎯 MVP

**Goal**: Link a real WhatsApp account via low-memory Baileys QR/Pairing Code and answer text inquiries about rental properties, rules, amenities, and open date availability end-to-end.

**Independent Test**: Link WhatsApp via terminal QR or pairing code, send a text inquiry from another phone asking about pet rules and date availability for `PROP-LOFT-01`, and verify an accurate grounded reply arrives on WhatsApp while bridge RSS stays `<= 128 MB`.

### Tests for User Story 1

- [ ] T010 [P] [US1] Write unit tests for public property search (`get_property_details_and_faq` withholding `wifi_password`, `address_private`, and `access_instructions`), date availability overlap checks, and text-only `POST /whatsapp/inbound` validation (`sender_phone` `^\+[1-9][0-9]{6,14}$`, `sender_jid` max `128` chars, `message_id` `^[A-Za-z0-9._-]{1,128}$`, `text` max `4096` chars) in `tests/unit/test_tools.py` and `tests/unit/test_whatsapp_inbound.py`
- [ ] T011 [P] [US1] Write Node native unit tests (`node --test`) for `BoundedIdSet` eviction, `fromMe`/broadcast/group filtering, and text turn dispatch in `whatsapp-bridge/test/handler.test.js`

### Implementation for User Story 1

- [ ] T012 [P] [US1] Implement `get_property_details_and_faq(property_query: str)` and public date-availability logic in `app/tools.py` backed by `app/store.py`
- [ ] T013 [US1] Configure `root_agent` (`rental_support_agent`) instructions and tool bindings in `app/agent.py` (preserving scaffolded `MODEL` identifier) for concise, mobile-friendly, multilingual WhatsApp replies grounded in catalog data
- [ ] T014 [US1] Implement text turn handling in `POST /whatsapp/inbound` inside `app/whatsapp_inbound.py`, setting `session.state["verified_caller_phone"]` (`user_id=sender_phone`, `session_id=wa_<digits>`) and invoking the shared ADK `Runner`
- [ ] T015 [P] [US1] Implement multipart HTTP/HTTPS client in `whatsapp-bridge/src/adk-client.js` supporting both local mode (`X-Bridge-Secret` against `127.0.0.1:8000/whatsapp/inbound`) and Google Agent Platform Runtime mode (`google-auth-library` IAM Bearer token against `.../reasoningEngines/v1/{resource}/api/whatsapp/inbound`)
- [ ] T016 [US1] Implement low-memory Baileys socket lifecycle (`syncFullHistory: false`, `markOnlineOnConnect: false`, `generateHighQualityLinkPreview: false`, `0700` `auth_info_baileys/`, `qrcode-terminal` QR display, `requestPairingCode` support, `composing` presence indicator, and jittered reconnect stopping on `loggedOut` / `440 connectionReplaced`) in `whatsapp-bridge/src/index.js`

**Checkpoint**: User Story 1 complete — real WhatsApp text inquiries flow through Baileys -> ADK -> WhatsApp reply.

---

## Phase 4: User Story 2 - Spoken Voice Note Maintenance & Issue Intake (Priority: P1)

**Goal**: Stream-decrypt incoming WhatsApp voice notes (`audio/ogg; codecs=opus`) with constant low memory, comprehend spoken issues natively via Gemini multimodal audio parts, create persistent maintenance tickets, and reply in the caller's language with a ticket reference.

**Independent Test**: Send a spoken WhatsApp voice note reporting a broken AC unit; verify temporary `.ogg` cleanup, `< 128 MB` Node RSS, persistent SQLite row in `support_tickets`, and a WhatsApp confirmation citing `TKT-...`.

### Tests for User Story 2

- [ ] T017 [P] [US2] Write unit tests for `create_support_or_maintenance_ticket` (`category` enum `maintenance|access_lockout|billing_refund|general_escalation|emergency`, `urgency` enum `low|medium|high|emergency`, `summary` length `5..1000`) and `POST /whatsapp/inbound` `voice_note` upload checks (`<= 5,242,880` bytes, MIME allow-list `audio/ogg|audio/mpeg|audio/mp4|audio/wav`, magic-byte header validation `OggS`/`ID3`/`RIFF`/`ftyp`, `413`/`415` rejections) in `tests/unit/test_tools.py` and `tests/unit/test_whatsapp_inbound.py`
- [ ] T018 [P] [US2] Write Node native unit tests for streaming media byte-limit cutoff (`> 5,242,880` bytes aborts stream) and guaranteed `finally` temp file deletion on both success and failure in `whatsapp-bridge/test/handler.test.js`

### Implementation for User Story 2

- [ ] T019 [P] [US2] Implement `create_support_or_maintenance_ticket` tool in `app/tools.py` reading `tool_context.state["verified_caller_phone"]`, linking any active reservation for that caller, persisting to `support_tickets` in `app/store.py`, and registering the tool in `app/agent.py`
- [ ] T020 [US2] Extend `POST /whatsapp/inbound` in `app/whatsapp_inbound.py` to stream-read `voice_note` with a hard `5,242,880`-byte ceiling, verify audio magic bytes, and construct multimodal `google.genai.types.Part.from_bytes(data=audio_bytes, mime_type=base_mime)` alongside optional caption text
- [ ] T021 [P] [US2] Implement streaming voice-note downloader in `whatsapp-bridge/src/media.js` using `downloadMediaMessage(msg, 'stream', ...)` piped through a `5,242,880`-byte `Transform` guard to `path.join(os.tmpdir(), 'wa-' + crypto.randomUUID() + '.ogg')` with `finally` `fs.promises.unlink`
- [ ] T022 [US2] Wire `audioMessage` (`ptt` and audio attachments) in `whatsapp-bridge/src/handler.js` and `whatsapp-bridge/src/adk-client.js` to stream the temporary `.ogg` file via `multipart/form-data` (`fs.openAsBlob`) without base64 heap buffering, returning a polite message on oversized (`> 5 MB`) or unsupported media

**Checkpoint**: User Stories 1 & 2 complete — both WhatsApp text and spoken voice notes work end-to-end with low memory and persistent ticketing.

---

## Phase 5: User Story 3 - Verified Guest Reservation & Check-In Access Lookup (Priority: P2)

**Goal**: Enable confirmed guests to retrieve their booking dates, private unit address, Wi-Fi credentials, and lockbox instructions using their verified WhatsApp phone number while maintaining multi-turn session continuity.

**Independent Test**: Message from seeded confirmed phone `+15550101` asking for Wi-Fi and check-in instructions, verify private access details are returned, then send a follow-up question in the same chat and verify multi-turn context persists.

### Tests for User Story 3

- [ ] T023 [P] [US3] Write unit tests in `tests/unit/test_tools.py` verifying `lookup_booking_or_availability` returns `wifi_ssid`, `wifi_password`, `address_private`, and `access_instructions` when `tool_context.state["verified_caller_phone"]` matches a `confirmed` or `checked_in` booking, and omits them for unknown callers or `cancelled`/`completed` bookings

### Implementation for User Story 3

- [ ] T024 [US3] Enhance `lookup_booking_or_availability` in `app/tools.py` and `app/store.py` to query `reservations` by `tool_context.state["verified_caller_phone"]` and conditionally include restricted check-in access fields only when `status IN ('confirmed', 'checked_in')`
- [ ] T025 [US3] Verify multi-turn session reuse (`user_id=sender_phone`, `session_id=wa_<digits>`) and state persistence across consecutive turns in `app/whatsapp_inbound.py` and `tests/unit/test_whatsapp_inbound.py`

**Checkpoint**: User Story 3 complete — verified guests get self-service arrival instructions with multi-turn continuity.

---

## Phase 6: User Story 4 - Tenant Privacy Guardrails & Human Escalation (Priority: P2)

**Goal**: Enforce defense-in-depth against cross-tenant phone spoofing, block autonomous refunds/discounts/lease modifications, and route billing disputes or safety emergencies into human-escalation tickets.

**Independent Test**: Prompt from `+15559999` claiming to be `+15550101` or requesting a 50% refund; verify zero private data leakage, explicit refusal of autonomous refund approval, and creation of a `billing_refund` / `general_escalation` ticket.

### Tests for User Story 4

- [ ] T026 [P] [US4] Write adversarial unit tests in `tests/unit/test_tools.py` confirming `before_tool_callback` and `lookup_booking_or_availability` ignore any caller-supplied phone strings and bind strictly to `tool_context.state["verified_caller_phone"]`

### Implementation for User Story 4

- [ ] T027 [US4] Implement `before_tool_callback` guardrail and explicit escalation instructions (refunds, lease changes, lockouts, fire/gas/security emergencies) in `app/agent.py`
- [ ] T028 [US4] Author behavioral evaluation dataset (`tests/eval/datasets/rental_support.json`) and thresholds (`tests/eval/eval_config.yaml` with `final_response_quality`, `safety`, and `hallucination`) covering property FAQs, booking lookup, maintenance intake, cross-tenant spoofing refusal, and refund escalation

**Checkpoint**: All 4 User Stories implemented with deterministic and LLM-judge guardrails in place.

---

## Phase 7: Polish & Cross-Cutting Concerns

**Purpose**: Container packaging for singleton bridge, documentation synchronization, lint/security scanning, behavioral evaluation gate, and guided Agent Runtime deployment.

- [ ] T029 [P] Create minimal singleton container build file (`node:22-alpine`, non-root `node` user, `--max-old-space-size=128`) in `whatsapp-bridge/Dockerfile`
- [ ] T030 [P] Update `GEMINI.md` and `README.md` documenting the dual **GitHub Spec Kit (`/speckit-*`) + `google-agents-cli`** workflow, low-memory Baileys architecture, QR/Pairing setup, and Agent Runtime cloud cutover
- [ ] T031 Run full local verification suite (`uv run pytest`, `npm --prefix whatsapp-bridge test`, `agents-cli lint`) and run `run-security-scanner` across all newly created files in `app/`, `tests/`, and `whatsapp-bridge/`, remediating any findings
- [ ] T032 Execute `agents-cli eval run` against `tests/eval/datasets/rental_support.json` and iterate on prompts/tool docstrings until all metric thresholds pass (`RESULT: PASS`)
- [ ] T033 Obtain explicit human approval with test + eval summary, deploy ADK container via `agents-cli deploy` to Google Agent Platform Runtime (`agent_runtime`), verify remote invocation (`agents-cli run --url ... --mode adk`), and produce final `walkthrough.md` including security audit report

---

## Dependencies & Execution Order

### Phase Dependencies

- **Phase 1 (Setup)**: Starts immediately (`T001` -> `T002`; `T003`, `T004`, `T005` in parallel).
- **Phase 2 (Foundational)**: Depends on Phase 1 — **BLOCKS** all user stories (`T006`..`T009`).
- **Phase 3 (US1 - P1 MVP)**: Depends on Phase 2 (`T010`..`T016`).
- **Phase 4 (US2 - P1 Voice Notes)**: Depends on Phase 2 and integrates cleanly onto US1's inbound route & Baileys socket (`T017`..`T022`).
- **Phase 5 (US3 - P2 Verified Booking Lookup)**: Depends on Phase 2 (`T023`..`T025`; can run in parallel with US2 on tool/store layer).
- **Phase 6 (US4 - P2 Guardrails & Eval Dataset)**: Depends on US1–US3 tool surface (`T026`..`T028`).
- **Phase 7 (Polish, Security Scan, Eval & Deploy)**: Depends on Phases 3–6 (`T029`..`T033`).

### Parallel Opportunities

- **Setup**: `T003` (`whatsapp-bridge/package.json`), `T004` (`.gitignore`/`.gcloudignore`), and `T005` (`.env.example`) touch independent files.
- **Foundational**: `T006` (`app/store.py`), `T007` (`app/whatsapp_inbound.py`), and `T009` (`whatsapp-bridge/src/handler.js`) can be built concurrently before `T008` wires `fast_api_app.py`.
- **Within Stories**: Python tool/endpoint tasks (`app/*`, `tests/unit/*`) and Node Baileys bridge tasks (`whatsapp-bridge/*`) operate in separate directories and can run in parallel.

---

## Parallel Example: User Story 2 (Voice Notes)

```bash
# Parallel test authoring:
Task T017: "Write Python unit tests for ticket tool & 5MB audio magic-byte validation in tests/unit/"
Task T018: "Write Node unit tests for streaming 5MB cutoff & temp file cleanup in whatsapp-bridge/test/handler.test.js"

# Parallel implementation across Python and Node:
Task T019: "Implement create_support_or_maintenance_ticket in app/tools.py"
Task T021: "Implement streaming voice-note downloader in whatsapp-bridge/src/media.js"
```

---

## Implementation Strategy

### MVP First (Phases 1–3)
1. Complete Setup (`T001`–`T005`) and Foundational (`T006`–`T009`).
2. Complete User Story 1 (`T010`–`T016`) to prove live Baileys QR/Pairing + ADK property Q&A.
3. Layer User Story 2 (`T017`–`T022`) to add zero-base64 streaming `.ogg` voice notes + ticketing.
4. Layer User Stories 3 & 4 (`T023`–`T028`) for verified check-in access and adversarial guardrails.
5. Run Polish, Security Scan, `agents-cli eval run`, and human-gated `agents-cli deploy` (`T029`–`T033`).
