<!--
Sync Impact Report
- Version change: 0.0.0 (template) -> 1.0.0
- Modified principles:
  - [PRINCIPLE_1_NAME] -> I. Spec-Driven Development First (NON-NEGOTIABLE)
  - [PRINCIPLE_2_NAME] -> II. ADK Scaffold & Model Preservation
  - [PRINCIPLE_3_NAME] -> III. Ultra-Low-Memory WhatsApp Bridge
  - [PRINCIPLE_4_NAME] -> IV. Tenant Isolation, Security & Escalation Guardrails
  - [PRINCIPLE_5_NAME] -> V. Eval-Driven Quality & Deterministic Testing
- Added sections:
  - Architecture & Security Constraints
  - Development Workflow & Quality Gates
- Removed sections: None
- Templates requiring updates: None (core templates resolved dynamically via resolve-template.sh)
- Follow-up TODOs: None
-->
# Rental Support Agent Constitution

## Core Principles

### I. Spec-Driven Development First (NON-NEGOTIABLE)
Every capability or architectural change MUST flow sequentially through `.specify/memory/constitution.md` -> `specs/<NNN-feature>/spec.md` -> `plan.md` -> `tasks.md` (and synchronized `.agents-cli-spec.md` when agent behavior changes) before application source code is written or modified. Human review of `plan.md` and `tasks.md` is a mandatory gate prior to `/speckit-implement`.

### II. ADK Scaffold & Model Preservation
The Python agent service MUST be scaffolded and managed via `google-agents-cli` (`adk_python` targeting `agent_runtime`). Engineers and coding agents MUST preserve generated serving entrypoints (`app/app_utils/`, A2A routes, Reasoning Engine adapters, and `VertexAiSessionService` auto-upgrade) and MUST NOT alter scaffolded Gemini model identifiers unless explicitly instructed by the project owner. Python packages MUST be managed exclusively via `uv` (`pyproject.toml` and `uv.lock`).

### III. Ultra-Low-Memory WhatsApp Bridge
WhatsApp connectivity MUST run as a dedicated singleton companion worker (`whatsapp-bridge/`) using direct WebSocket Multi-Device transport (`@whiskeysockets/baileys`) rather than browser-automation frameworks (such as Puppeteer/Chromium). To maintain an idle/active footprint under 128 MB RSS, the bridge MUST disable full history sync (`syncFullHistory: false`), MUST NOT instantiate unbounded in-memory chat stores (`makeInMemoryStore`), MUST decrypt incoming voice notes via streaming (`downloadMediaMessage(..., 'stream')`) with a hard 5 MB byte limit and `finally` temporary-file cleanup, and MUST bound V8 old-space memory (`--max-old-space-size=128`).

### IV. Tenant Isolation, Security & Escalation Guardrails
Caller identity (`verified_caller_phone`) MUST be derived exclusively from the authenticated WhatsApp transport sender JID—never from phone numbers claimed inside user prompt text. Reservation details, check-in instructions, door codes, and Wi-Fi credentials MUST only be disclosed when `verified_caller_phone` matches an active confirmed booking. Financial commitments (refunds, discounts, lease changes), legal disputes, and physical safety emergencies MUST never be autonomously approved; the agent MUST create a human-escalation support ticket instead.

### V. Eval-Driven Quality & Deterministic Testing
Deterministic components (database queries, parameterized SQL, tenant authorization checks, multipart upload limits, JID normalization, and bounded deduplication) MUST be verified via automated unit tests (`uv run pytest` and `node --test`). Non-deterministic LLM wording MUST NOT be asserted in unit tests; agent reasoning, tool usage, grounding, and safety compliance MUST be validated via `agents-cli eval run` against curated datasets and recorded metric thresholds.

## Architecture & Security Constraints

- **Deployment Topology**: `app/` runs as a stateless, horizontally scalable container on Google Agent Platform Runtime (`agent_runtime`). `whatsapp-bridge/` runs as a stateful 1-instance worker per WhatsApp phone number to prevent `440 connectionReplaced` session conflicts and scales independently.
- **Transport Authentication**: Local `whatsapp-bridge` -> `app/` calls MUST authenticate via a constant-time `X-Bridge-Secret` header check (`hmac.compare_digest`). Cloud `whatsapp-bridge` -> Agent Runtime `/api/whatsapp/inbound` calls MUST authenticate with Google Cloud IAM OAuth2 Bearer tokens (`google-auth-library`).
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

**Version**: 1.0.0 | **Ratified**: 2026-12-01 | **Last Amended**: 2026-12-01
