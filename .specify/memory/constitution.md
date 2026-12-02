<!--
Sync Impact Report
- Version change: 1.1.0 -> 1.2.0
- Modified principles:
  - IV. Runner-Wide Guardrail Plugins, Tenant Isolation & HITL Gates -> IV. Runner-Wide Guardrail Plugins, Tenant Isolation, Hosted Checkout & HITL Gates
- Added sections:
  - Architecture & Security Constraints -> Web Checkout & Proactive Notification Hardening
- Removed sections: None
- Templates requiring updates: None
- Follow-up TODOs: None
-->
# Rental Support Agent Constitution

## Core Principles

### I. Spec-Driven Development First (NON-NEGOTIABLE)
Every capability or architectural change MUST flow sequentially through `.specify/memory/constitution.md` -> `specs/<NNN-feature>/spec.md` -> `plan.md` -> `tasks.md` (and synchronized `.agents-cli-spec.md` when agent behavior changes) before application source code is written or modified. Human review of `plan.md` and `tasks.md` is a mandatory gate prior to `/speckit-implement`.

### II. ADK Scaffold & Strategic Gemini 4 Model Routing
The Python agent service MUST be scaffolded and managed via `google-agents-cli` (`adk_python` targeting `agent_runtime`), preserving generated serving entrypoints (`app/app_utils/`, A2A routes, Reasoning Engine adapters, `root_agent` name `rental_support_agent` matching `agents-cli-manifest.yaml`, and `VertexAiSessionService` auto-upgrade). Model selection MUST follow explicit owner-approved Gemini 4 multi-tier routing (`gemini-4-hydrogen` for fast FAQ/availability and checkout-link creation, `gemini-4-neon` for multimodal coordination and stay operations, and `gemini-4-carbon` for complex billing/policy/escalation reasoning, pinned to `location="global"` when Vertex AI is active) and MUST NOT be altered without owner instruction. Python packages MUST be managed exclusively via `uv` (`pyproject.toml` and `uv.lock`).

### III. Ultra-Low-Memory WhatsApp Bridge
WhatsApp connectivity MUST run as a dedicated singleton companion worker (`whatsapp-bridge/`) using direct WebSocket Multi-Device transport (`@whiskeysockets/baileys`) rather than browser-automation frameworks (such as Puppeteer/Chromium). To maintain an idle/active footprint under 128 MB RSS, the bridge MUST disable full history sync (`syncFullHistory: false`), MUST NOT instantiate unbounded in-memory chat stores (`makeInMemoryStore`), MUST decrypt incoming voice notes via streaming (`downloadMediaMessage(..., 'stream')`) with a hard 5 MB byte limit and `finally` temporary-file cleanup, and MUST bound V8 old-space memory (`--max-old-space-size=128`).

### IV. Runner-Wide Guardrail Plugins, Tenant Isolation, Hosted Checkout & HITL Gates
Caller identity (`verified_caller_phone`) MUST be derived exclusively from the authenticated WhatsApp transport sender JID—never from phone numbers claimed inside user prompt text. Security and output-leak guardrails MUST be enforced via runner-wide ADK `BasePlugin` hooks (`App(plugins=[...])`) so every coordinator and specialist sub-agent inherits protection automatically. Agents MUST NEVER solicit raw payment card numbers inside chat; new reservation bookings MUST use hosted, expiring, cryptographically random payment checkout links, and reservations MUST transition to `confirmed` ONLY upon verified server-side payment completion. High-stakes exceptions (goodwill refunds/credits and emergency lock overrides) MUST enforce programmatic ADK Human-in-the-Loop confirmation (`ResumabilityConfig(is_resumable=True)` and `FunctionTool(..., require_confirmation=...)`) that halts execution until a human operator confirms.

### V. Eval-Driven Quality & Deterministic Testing
Deterministic components (database queries, parameterized SQL, tenant authorization checks, checkout CSRF/idempotency/overlap validation, multipart upload limits, JID normalization, and bounded deduplication) MUST be verified via automated unit tests (`uv run pytest` and `node --test`). Non-deterministic LLM wording MUST NOT be asserted in unit tests; agent reasoning, tool usage, grounding, and safety compliance MUST be validated via `agents-cli eval run` against curated datasets and recorded metric thresholds.

## Architecture & Security Constraints

- **Deployment Topology**: `app/` runs as a stateless, horizontally scalable container on Google Agent Platform Runtime (`agent_runtime`). `whatsapp-bridge/` runs as a stateful 1-instance worker per WhatsApp phone number to prevent `440 connectionReplaced` session conflicts and scales independently.
- **Transport Authentication & Proactive Outbound Delivery**: Local `whatsapp-bridge` <-> `app/` calls MUST authenticate via a constant-time `X-Bridge-Secret` header check (`hmac.compare_digest`). Cloud `whatsapp-bridge` <-> Agent Runtime `/api/whatsapp/*` calls MUST authenticate with Google Cloud IAM OAuth2 Bearer tokens (`google-auth-library`). Proactive outbound WhatsApp notifications (such as asynchronous payment-completed booking confirmations) MUST be pulled/acknowledged over this authenticated channel without exposing public inbound ports on `whatsapp-bridge/`.
- **Web Checkout Hardening**: Hosted checkout web pages MUST enforce server-side HTML escaping, zero unsafe DOM sinks (`innerHTML` / `document.write`), per-request CSP script nonces (no `unsafe-inline` scripts), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`, `HttpOnly` + `SameSite=Strict` CSRF protection on payment submission, masked wallet identifiers (`***-***-4242`), and atomic date-overlap checks prior to booking confirmation.
- **Secrets & File Hygiene**: Signal session keys (`whatsapp-bridge/auth_info_baileys/`), `.env` files, and cloud credentials MUST be excluded from Git (`.gitignore`) and container build uploads (`.gcloudignore`), with `0700` directory permissions on local auth state. Production secrets MUST be stored in Google Cloud Secret Manager without hardcoded fallback literals.
- **Database & File Upload Safety**: All SQL queries MUST use parameterized statements (`?` placeholders). Uploaded voice notes MUST enforce an explicit MIME allow-list (`audio/ogg`, `audio/mpeg`, `audio/mp4`, `audio/wav`), magic-byte/header sanity checks, random UUID temporary filenames, and a 5 MB payload ceiling. Local test servers MUST bind strictly to `127.0.0.1`.

## Development Workflow & Quality Gates

1. **Specify & Plan**: Draft or update `spec.md`, `.agents-cli-spec.md`, `plan.md`, `research.md`, `data-model.md`, `contracts/`, and `tasks.md`. Pause for human review before writing production code.
2. **Implement**: Execute tasks in dependency order from `tasks.md`, keeping edits surgical and isolated.
3. **Verify Locally**: Pass `uv run pytest`, `npm --prefix whatsapp-bridge test`, `agents-cli lint`, and automated security scanning on all new files before proceeding.
4. **Evaluate Behavior**: Run `agents-cli eval run` and iterate until all configured metrics (`final_response_quality`, `safety`, `hallucination`) meet their pass thresholds.
5. **Deploy Gate**: Obtain explicit human approval (presenting test and eval results) before invoking `agents-cli deploy`.

## Governance

This Constitution supersedes ad-hoc conventions across both Python (`app/`) and Node.js (`whatsapp-bridge/`) components. Any amendment MUST update `.specify/memory/constitution.md` with semantic versioning (`MAJOR` for incompatible principle changes, `MINOR` for new principles or constraints, `PATCH` for clarifications), document rationale in a Sync Impact Report, and verify alignment with `GEMINI.md` and `.agents-cli-spec.md`. Every feature specification, implementation plan, and pull request MUST pass a Constitution Check gate.

**Version**: 1.2.0 | **Ratified**: 2026-12-01 | **Last Amended**: 2026-12-02
