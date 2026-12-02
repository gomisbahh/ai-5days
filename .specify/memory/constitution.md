<!--
Sync Impact Report
- Version change: 1.2.0 -> 1.3.0
- Modified principles:
  - IV. Runner-Wide Guardrail Plugins, Tenant Isolation, Hosted Checkout & HITL Gates -> IV. Omnichannel Behavioral Parity, Runner-Wide Guardrails, Hosted Checkout & HITL Gates
- Added sections:
  - Architecture & Security Constraints -> Customer Web App & Chat Widget Hardening
- Removed sections: None
- Templates requiring updates: None
- Follow-up TODOs: None
-->
# Rental Support Agent Constitution

## Core Principles

### I. Spec-Driven Development First (NON-NEGOTIABLE)
Every capability or architectural change MUST flow sequentially through `.specify/memory/constitution.md` -> `specs/<NNN-feature>/spec.md` -> `plan.md` -> `tasks.md` (and synchronized `.agents-cli-spec.md` when agent behavior changes) before application source code is written or modified. Human review of `plan.md` and `tasks.md` is a mandatory gate prior to `/speckit-implement`.

### II. ADK Scaffold & Strategic Gemini 4 Model Routing
The Python agent service MUST be scaffolded and managed via `google-agents-cli` (`adk_python` targeting `agent_runtime`), preserving generated serving entrypoints (`app/app_utils/`, A2A routes, Reasoning Engine adapters, `root_agent` name `rental_support_agent` matching `agents-cli-manifest.yaml`, and `VertexAiSessionService` auto-upgrade). Model selection MUST follow explicit owner-approved Gemini 4 multi-tier routing (`gemini-4-hydrogen` for fast room discovery, FAQs, availability, and checkout-link creation, `gemini-4-neon` for multimodal coordination and stay operations, and `gemini-4-carbon` for complex billing/policy/escalation reasoning, pinned to `location="global"` when Vertex AI is active) and MUST NOT be altered without owner instruction. Python packages MUST be managed exclusively via `uv` (`pyproject.toml` and `uv.lock`).

### III. Ultra-Low-Memory WhatsApp Bridge
WhatsApp connectivity MUST run as a dedicated singleton companion worker (`whatsapp-bridge/`) using direct WebSocket Multi-Device transport (`@whiskeysockets/baileys`) rather than browser-automation frameworks (such as Puppeteer/Chromium). To maintain an idle/active footprint under 128 MB RSS, the bridge MUST disable full history sync (`syncFullHistory: false`), MUST NOT instantiate unbounded in-memory chat stores (`makeInMemoryStore`), MUST decrypt incoming voice notes via streaming (`downloadMediaMessage(..., 'stream')`) with a hard 5 MB byte limit and `finally` temporary-file cleanup, and MUST bound V8 old-space memory (`--max-old-space-size=128`).

### IV. Omnichannel Behavioral Parity, Runner-Wide Guardrails, Hosted Checkout & HITL Gates
Customer-facing channels (WhatsApp and the Customer Web App chat widget) MUST invoke the identical ADK `Runner`, multi-agent hierarchy, tool suite, multimodal voice-note pipeline, HITL pause mechanics, and proactive post-payment confirmation flow so agent behavior is consistent across interfaces. On WhatsApp, caller identity (`verified_caller_phone`) MUST derive exclusively from the authenticated transport sender JID; on the Customer Web App, sessions MUST use `HttpOnly` server-side cookies and authorize existing bookings only via session-confirmed payment or explicit `reservation_id` + `guest_phone` PNR verification—never via unverified phone claims alone. Security and output-leak guardrails MUST run via global ADK `BasePlugin` hooks (`App(plugins=[...])`). Agents MUST NEVER solicit raw payment card numbers in chat; bookings MUST use hosted, expiring payment links, and high-stakes credits/overrides MUST enforce programmatic ADK HITL confirmation (`require_confirmation`).

### V. Eval-Driven Quality & Deterministic Testing
Deterministic components (database queries, parameterized SQL, tenant authorization checks, web session/CSRF/CSP/DOM security, checkout idempotency/overlap validation, multipart upload limits, JID normalization, and bounded deduplication) MUST be verified via automated unit tests (`uv run pytest` and `node --test`). Non-deterministic LLM wording MUST NOT be asserted in unit tests; agent reasoning, tool usage, grounding, and safety compliance MUST be validated via `agents-cli eval run` against curated datasets and recorded metric thresholds.

## Architecture & Security Constraints

- **Deployment Topology**: `app/` runs as a stateless, horizontally scalable container on Google Agent Platform Runtime (`agent_runtime`), serving ADK routes, A2A, `/whatsapp/*`, `/checkout/*`, and the Customer Web App (`/web`). `whatsapp-bridge/` runs as a stateful 1-instance worker per WhatsApp phone number and scales independently.
- **Transport Authentication & Proactive Outbound Delivery**: Local `whatsapp-bridge` <-> `app/` calls MUST authenticate via a constant-time `X-Bridge-Secret` header check (`hmac.compare_digest`). Cloud `whatsapp-bridge` <-> Agent Runtime `/api/whatsapp/*` calls MUST authenticate with Google Cloud IAM OAuth2 Bearer tokens (`google-auth-library`). Proactive outbound confirmations MUST be delivered both to WhatsApp (`GET /whatsapp/outbound`) and to active Customer Web App chat drawers (`GET /web/chat/events`).
- **Customer Web App & Checkout Hardening**: Hosted web pages (`/web` and `/checkout/*`) MUST enforce server-side HTML escaping, zero unsafe DOM sinks (`innerHTML`, `outerHTML`, `document.write`, `insertAdjacentHTML`), zero `localStorage`/`sessionStorage` token storage, per-request CSP nonces (no `unsafe-inline` scripts), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`, `HttpOnly` + `SameSite=Strict` cookies with synchronizer/double-submit CSRF validation on state-changing requests, and masked PII (`***-***-4242`).
- **Secrets & File Hygiene**: Signal session keys (`whatsapp-bridge/auth_info_baileys/`), `.env` files, and cloud credentials MUST be excluded from Git (`.gitignore`) and container build uploads (`.gcloudignore`), with `0700` directory permissions on local auth state. Production secrets MUST be stored in Google Cloud Secret Manager without hardcoded fallback literals.
- **Database & File Upload Safety**: All SQL queries MUST use parameterized statements (`?` placeholders). Uploaded voice notes MUST enforce an explicit MIME allow-list (`audio/ogg`, `audio/webm`, `audio/mpeg`, `audio/mp4`, `audio/wav`), magic-byte/header sanity checks, random UUID temporary filenames, and a 5 MB payload ceiling. Local test servers MUST bind strictly to `127.0.0.1`.

## Development Workflow & Quality Gates

1. **Specify & Plan**: Draft or update `spec.md`, `.agents-cli-spec.md`, `plan.md`, `research.md`, `data-model.md`, `contracts/`, and `tasks.md`. Pause for human review before writing production code.
2. **Implement**: Execute tasks in dependency order from `tasks.md`, keeping edits surgical and isolated.
3. **Verify Locally**: Pass `uv run pytest`, `npm --prefix whatsapp-bridge test`, `agents-cli lint`, and automated security scanning on all new files before proceeding.
4. **Evaluate Behavior**: Run `agents-cli eval run` and iterate until all configured metrics (`final_response_quality`, `safety`, `hallucination`) meet their pass thresholds.
5. **Deploy Gate**: Obtain explicit human approval (presenting test and eval results) before invoking `agents-cli deploy`.

## Governance

This Constitution supersedes ad-hoc conventions across both Python (`app/`) and Node.js (`whatsapp-bridge/`) components. Any amendment MUST update `.specify/memory/constitution.md` with semantic versioning (`MAJOR` for incompatible principle changes, `MINOR` for new principles or constraints, `PATCH` for clarifications), document rationale in a Sync Impact Report, and verify alignment with `GEMINI.md` and `.agents-cli-spec.md`. Every feature specification, implementation plan, and pull request MUST pass a Constitution Check gate.

**Version**: 1.3.0 | **Ratified**: 2026-12-01 | **Last Amended**: 2026-12-02
