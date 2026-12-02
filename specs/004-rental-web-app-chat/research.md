# Phase 0 Research: Basic Property Rentals Web App with Floating Agent Chat & Omnichannel Parity

## 1. Achieving 100% Behavioral Parity Between WhatsApp and the Web App

- **Decision**: Route `POST /web/chat/message` through the exact same shared ADK `Runner` (`app.state.runner`), `RentalPolicyGuardrailPlugin`, `ReflectAndRetryToolPlugin`, `ResumabilityConfig(is_resumable=True)`, and `read_validated_voice_note` pipeline used by `POST /whatsapp/inbound`, plus wire `notify_agent_and_caller_of_payment` (`app/checkout_web.py`) to push asynchronous payment confirmations into `web_chat_messages` polled by `GET /web/chat/events`.
- **Rationale**:
  - Guarantees identical specialist routing (`rental_support_agent` -> `property_concierge_agent`, `guest_operations_agent`, `billing_and_escalation_agent`), identical multimodal voice-note comprehension, identical HITL pause detection (`adk_request_confirmation`), and identical automatic post-payment booking confirmations in the chat UI without duplicating any business logic.
- **Alternatives Considered**:
  - *Pointing customers at ADK's developer UI (`/dev-ui`)*: Rejected because `/dev-ui` is an unauthenticated developer debugging console with trace inspectors rather than a customer rental storefront with a floating chat launcher icon.
  - *Separate React/Vite SPA repository*: Rejected because the user requested a **basic** web interface/app with a chat icon; a single self-contained FastAPI HTML/JS module (`app/web_app.py`) requires zero Node build step, zero CORS complexity, and deploys inside the existing `Dockerfile` automatically.

## 2. Returning-Guest Identity Parity Without Spoofing Vulnerabilities

- **Decision**: Add `verify_booking_for_web_session(reservation_id, registered_phone, tool_context)` for `channel == "web"` sessions, requiring **both** an exact `RES-...` reservation ID and its matching E.164 `guest_phone` (capped at 5 failed attempts per web session), while keeping `channel == "whatsapp"` strictly locked to the transport JID.
- **Rationale**:
  - On WhatsApp, the guest's phone is cryptographically authenticated by WhatsApp Multi-Device Signal sessions. On a public web app, trusting a bare phone number (`"I'm +15550101"`) would expose other guests' Wi-Fi passwords and door PINs.
  - Requiring both the unguessable `RES-...` booking reference and matching registered phone (standard hotel/airline PNR verification) allows returning guests on the Web App to check Wi-Fi/door PINs, self check-in, reschedule, cancel, or request HITL goodwill credits identically to WhatsApp while keeping cross-tenant spoofing impossible.
- **Alternatives Considered**:
  - *Full user account signup / password database*: Overkill for a basic rental web app where guests book via Digital Wallet links and receive `RES-...` confirmation IDs.

## 3. Browser Voice Notes (`MediaRecorder` `audio/webm` & `audio/ogg`)

- **Decision**: Extend `ALLOWED_AUDIO_MIMES` and `has_valid_audio_magic_bytes` in `app/whatsapp_inbound.py` to accept `audio/webm` (`\x1a\x45\xdf\xa3` Matroska/EBML magic bytes) alongside `audio/ogg` (`OggS`), `audio/wav`, `audio/mpeg`, and `audio/mp4`, and add a hold/click microphone button + audio file picker in the Web App chat drawer.
- **Rationale**: Chrome, Edge, and Safari/Firefox `MediaRecorder` emit `audio/webm;codecs=opus` or `audio/ogg;codecs=opus` or `audio/mp4`. Supporting `audio/webm` magic bytes allows one-click voice messages in Chrome/Edge/Firefox on `/web` with the same 5 MB streaming limit as WhatsApp `.ogg` voice notes.
- **Alternatives Considered**:
  - *Text-only web chat*: Rejected because voice notes are a signature capability of our WhatsApp interface and multimodal `gemini-4-neon` handles `audio/webm` and `audio/ogg` natively.

## 4. Reload-Resilient Secure Web Sessions (`HttpOnly` Cookie + SQLite)

- **Decision**: Persist web sessions (`web_chat_sessions`) and rendered chat transcript rows (`web_chat_messages`) in SQLite (`app/store.py`), keyed by a 256-bit `HttpOnly; SameSite=Strict` cookie (`rental_web_sid` / `__Host-rental_web_sid`) paired with a Synchronizer CSRF token (`X-CSRF-Token` header) and explicit server-side invalidation on `POST /web/chat/reset`.
- **Rationale**: Complies 100% with `mandatory-secure-web-skills` (no `localStorage`/`sessionStorage`, cookie flags, session expiration, CSRF validation, logout/reset invalidation) and preserves active web chats even across `uvicorn --reload` restarts.
