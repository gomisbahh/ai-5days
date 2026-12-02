# Implementation Plan: WhatsApp Property Rentals Customer Support

**Branch**: `001-whatsapp-rental-support` | **Date**: 2026-12-01 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/001-whatsapp-rental-support/spec.md`

## Summary

Deliver an end-to-end WhatsApp customer support solution for property rentals combining:
1. **Python ADK Multimodal Agent Service (`app/`)**: Scaffolded via `google-agents-cli` (`adk_python`, `--prototype`, targeting `agent_runtime`), exposing property FAQ search, phone-isolated reservation/availability lookup, persistent support/maintenance ticket creation (`sqlite3`), and a hardened `POST /whatsapp/inbound` multipart route accepting both text and spoken `.ogg` voice notes via `google.genai.types.Part.from_bytes`.
2. **Ultra-Low-Memory Baileys Companion Worker (`whatsapp-bridge/`)**: Node.js 22 ESM singleton process using `@whiskeysockets/baileys` (~45–75 MB RSS, zero browser, `syncFullHistory: false`, no `makeInMemoryStore`, streaming 5 MB-capped voice-note decryption, `--max-old-space-size=128`) connecting to local ADK (`X-Bridge-Secret`) or deployed Google Agent Platform Runtime (`google-auth-library` IAM OAuth2 Bearer token).

## Technical Context

**Language/Version**: Python `3.11+` (`uv` managed) for `app/`; Node.js `22+` (ESM) for `whatsapp-bridge/`

**Primary Dependencies**:
- Python (`app/`): `google-adk`, `google-genai`, `fastapi`, `uvicorn`, `python-multipart`, `pydantic` (scaffolded by `agents-cli ~= 1.16.0`)
- Node.js (`whatsapp-bridge/`): `@whiskeysockets/baileys`, `qrcode-terminal`, `pino`, `google-auth-library`

**Storage**: Built-in `sqlite3` (`data/rentals.db` locally / `/tmp/rentals.db` container fallback) with parameterized SQL queries for Slice 1 catalog, reservations, and support tickets; ADK `VertexAiSessionService` (Agent Runtime) / `InMemorySessionService` (local) for multi-turn conversation state; local `0700` file-backed Signal key store (`whatsapp-bridge/auth_info_baileys/`)

**Testing**: `uv run pytest` (Python unit, security & server integration), `node --test` (`npm --prefix whatsapp-bridge test` for Node stream/dedupe/JID unit tests), and `agents-cli eval run` (LLM behavioral evaluation)

**Target Platform**: Google Agent Platform Runtime (`agent_runtime` managed Linux container) for `app/`; local macOS/Linux host or single-instance `node:22-alpine` (`256Mi`) worker for `whatsapp-bridge/`

**Project Type**: Agentic cloud backend + companion stateful messaging bridge

**Performance Goals**: End-to-end WhatsApp text or 15-second voice-note reply in `< 15s` p95; companion bridge cold start `< 2s`

**Constraints**: `whatsapp-bridge/` RSS `<= 128 MB` (`--max-old-space-size=128`); voice-note upload ceiling `5 MB` (`5,242,880` bytes); strict 1-instance singleton per WhatsApp number; local test servers bound strictly to `127.0.0.1`

**Scale/Scope**: Boilerplate Slice 1 covering 3 seeded rental properties, phone-scoped reservation/access lookup, persistent maintenance/escalation ticketing, and real live WhatsApp text + voice-note intake

## Constitution Check

*GATE: Evaluated before Phase 0 research and re-verified after Phase 1 design.*

- [x] **Principle I (Spec-Driven Development First)**: `constitution.md`, `spec.md`, `.agents-cli-spec.md`, `research.md`, `data-model.md`, `contracts/whatsapp-inbound-api.md`, `quickstart.md`, `plan.md`, and `tasks.md` authored prior to any application code; pausing for human review before implementation.
- [x] **Principle II (ADK Scaffold & Model Preservation)**: `agents-cli scaffold create` (`adk_python`, `agent_runtime`, `--prototype`) is preserved intact (`app/app_utils/`, A2A surface, `MODEL` constant untouched, `uv` dependency management).
- [x] **Principle III (Ultra-Low-Memory WhatsApp Bridge)**: Uses `@whiskeysockets/baileys` WebSockets (no Chromium/OpenWA), `syncFullHistory: false`, no `makeInMemoryStore`, streaming `downloadMediaMessage(..., 'stream')` with 5 MB `Transform` cutoff + `finally` unlink, and `--max-old-space-size=128`.
- [x] **Principle IV (Tenant Isolation, Security & Escalation Guardrails)**: `verified_caller_phone` injected server-side from Baileys sender JID into `session.state`, enforced inside tools via `ToolContext`; parameterized SQL; constant-time `hmac.compare_digest` on `X-Bridge-Secret` + GCP IAM in cloud; refunds/emergencies always escalate to tickets.
- [x] **Principle V (Eval-Driven Quality & Deterministic Testing)**: Deterministic logic tested in `pytest` and `node --test`; LLM behavior gated via `agents-cli eval run`.

## Project Structure

### Documentation (this feature)

```text
specs/001-whatsapp-rental-support/
├── spec.md                          # Prioritized user stories & functional requirements
├── checklists/
│   └── requirements.md              # Validated Spec Quality Checklist
├── plan.md                          # Technical architecture & security verification plan
├── research.md                      # Phase 0 architectural & low-memory decisions
├── data-model.md                    # Phase 1 SQLite & ADK session schemas
├── contracts/
│   └── whatsapp-inbound-api.md      # Phase 1 multipart HTTP & IAM auth contract
├── quickstart.md                    # Phase 1 local, WhatsApp QR, & cloud validation guide
└── tasks.md                         # Phase 2 dependency-ordered implementation checklist
```

### Source Code (repository root)

```text
ai-5days/
├── .agents/skills/                  # Spec Kit Antigravity skills
├── .specify/                        # Spec Kit constitution, templates, scripts
├── .agents-cli-spec.md              # Synchronized ADK specification
├── agents-cli-manifest.yaml         # Generated by agents-cli scaffold
├── GEMINI.md                        # Agent developer instructions (ADK + Spec Kit)
├── Dockerfile                       # Agent Runtime container definition for app/
├── .gcloudignore                    # Excludes whatsapp-bridge/, auth_info_baileys/, .env
├── pyproject.toml                   # uv Python dependencies
├── .env.example                     # Safe ADK environment variable template
├── app/
│   ├── __init__.py
│   ├── agent.py                     # Multimodal rental_support_agent + safety callbacks
│   ├── tools.py                     # Property FAQ, phone-scoped booking, & ticket tools
│   ├── store.py                     # Parameterized SQLite repository & seed data
│   ├── whatsapp_inbound.py          # Hardened /whatsapp/inbound multipart FastAPI router
│   ├── fast_api_app.py              # Unified FastAPI app (ADK + A2A + /whatsapp/inbound)
│   └── app_utils/                   # Preserved scaffolded session/artifact/A2A wiring
├── whatsapp-bridge/
│   ├── package.json                 # Node 22 ESM, --max-old-space-size=128
│   ├── Dockerfile                   # Optional node:22-alpine 256Mi singleton container
│   ├── .env.example                 # Bridge target & pairing configuration template
│   ├── src/
│   │   ├── index.js                 # Baileys socket, QR/Pairing Code auth, backoff reconnect
│   │   ├── handler.js               # Message filtering, 500-ID ring dedupe, turn dispatch
│   │   ├── media.js                 # Streaming .ogg decryption with 5MB cap & temp cleanup
│   │   └── adk-client.js            # Multipart HTTP client (X-Bridge-Secret / GCP IAM)
│   └── test/
│       └── handler.test.js          # Node native unit tests (dedupe, JID, stream cap)
└── tests/
    ├── unit/
    │   ├── test_tools.py            # SQLite parameterization, booking scope & ticket tests
    │   └── test_whatsapp_inbound.py # Auth secret, rate limit, 5MB cap, magic-byte & multimodal tests
    ├── integration/                 # Preserved scaffolded ADK & server e2e tests
    └── eval/
        ├── eval_config.yaml         # Metric thresholds (final_response_quality, safety, hallucination)
        └── datasets/
            └── rental_support.json  # Rental support behavioral evaluation cases
```

**Structure Decision**: Single unified repository hosting the `agents-cli` Python root layout (`app/`, `tests/`, `Dockerfile`) required by `agents-cli deploy` alongside a self-contained `whatsapp-bridge/` directory excluded from the Agent Runtime build via `.gcloudignore`.

## Verification & Security Plan

### Automated Functional & Behavioral Verification
- `uv run pytest tests/unit/` — Validates `store.py`, `tools.py`, and `whatsapp_inbound.py`.
- `npm --prefix whatsapp-bridge test` — Validates `BoundedIdSet`, JID phone extraction, and streaming 5 MB byte cutoff + file cleanup.
- `agents-cli lint` — Validates Python formatting and static rules.
- `agents-cli eval run` — Validates end-to-end LLM response quality, tool selection, grounding, and safety thresholds.

### Automated Security Check & Hardening Controls
- **Authentication & Secret Handling**:
  - `POST /whatsapp/inbound` enforces constant-time `hmac.compare_digest` against `X-Bridge-Secret` (resolved from env -> `.bridge_secret` file -> ephemeral random secret with loud warning; zero hardcoded fallback literals) and Per-Sender sliding-window rate limiting (`429 Too Many Requests`).
  - Cloud Agent Runtime ingress enforces Google Cloud IAM authentication (`roles/aiplatform.user`).
- **Authorization & Tenant Isolation**:
  - `verified_caller_phone` is bound server-side into `session.state`; `lookup_booking_or_availability` and `create_support_or_maintenance_ticket` read `tool_context.state["verified_caller_phone"]` directly near the SQLite query boundary so prompt-injected phone numbers cannot leak other tenants' bookings, addresses, Wi-Fi passwords, or lockbox codes.
- **File Upload & Path Security**:
  - `whatsapp-bridge/src/media.js` writes streamed voice notes exclusively using `crypto.randomUUID()` filenames inside `os.tmpdir()` (never trusting WhatsApp metadata filenames) with a strict `5,242,880`-byte stream limit and guaranteed `finally` unlink.
  - `app/whatsapp_inbound.py` enforces an explicit audio MIME allow-list, inspects audio magic-byte headers (`OggS`, `ID3`/`\xff\xfb`, `RIFF`, `ftyp`), enforces a 5 MB read cap, and passes bytes in-memory to Gemini without storing untrusted uploads inside any web root. *(Note: Antivirus/CDR scanning is documented with `TODO(security)` comments for Phase 4 cloud storage archival, as Slice 1 processes ephemeral audio bytes in-memory without persistent file serving.)*
- **Database & HTTP Header Hardening**:
  - All SQLite statements in `app/store.py` use `?` parameterized bindings; SQL exceptions are logged server-side while returning generic error messages to callers.
  - `/whatsapp/*` responses attach `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Cache-Control: no-store`, and `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`.
  - All local test servers bind strictly to `127.0.0.1` (never `0.0.0.0`).
- **Security Scanner & Audit**:
  - Run `run-security-scanner` across all newly created Python and JavaScript files during verification, remediate any detected findings, and produce a security audit summary in `walkthrough.md` using `generate-security-audit-report`.

## Complexity Tracking

No Constitution violations require justification. The companion `whatsapp-bridge/` folder is explicitly mandated by Constitution Principle III and Architecture Constraints to preserve single-socket WhatsApp stability alongside horizontally scaled Agent Runtime containers.
