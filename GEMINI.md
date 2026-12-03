# Coding Agent Guide

## Prerequisites

Install the CLI (one-time):
```bash
uv tool install google-agents-cli
```

---

## Development Phases

### Phase 1: Understand Requirements
Before writing any code, understand the project's requirements, constraints, and success criteria.

### Phase 2: Build and Implement
Implement agent logic in `app/`. Use `agents-cli playground` for interactive testing. Iterate based on user feedback.

### Phase 3: The Evaluation Loop (Main Iteration Phase)
Start with 1-2 eval cases, run `agents-cli eval run`, iterate by making changes and rerunning it until satisfied. Expect 5-10+ iterations. Once you have a baseline, reach for `agents-cli eval compare` (regression diffs), `agents-cli eval analyze` (cluster failure modes), and `agents-cli eval optimize` (auto-tune prompts). See the **Evaluation Guide** for metrics, dataset schema, LLM-as-judge config, and common gotchas.

### Phase 4: Pre-Deployment Tests
Run `uv run pytest tests/unit tests/integration`. Fix issues until all tests pass.

### Phase 5: Deploy to Dev
**Requires explicit human approval.** Run `agents-cli deploy` only after user confirms. See the **Deployment Guide** for details.

### Phase 6: Production Deployment
Ask the user: Option A (simple single-project) or Option B (full CI/CD pipeline with `agents-cli infra cicd`).

## Development Commands

| Command | Purpose |
|---------|---------|
| `agents-cli playground` | Interactive local testing |
| `uv run pytest tests/unit tests/integration` | Run unit and integration tests |
| `agents-cli eval dataset synthesize` | Synthesize multi-turn eval scenarios for your agent |
| `agents-cli eval run` | Run the agent over the eval dataset and grade the traces |
| `agents-cli eval generate` / `agents-cli eval grade` | Decoupled form: produce traces, then grade them |
| `agents-cli eval compare` | Compare two grade-results files (regression check) |
| `agents-cli eval analyze` | Cluster failure modes from grade results |
| `agents-cli eval metric list` | List built-in metrics available in the SDK |
| `agents-cli eval optimize` | Auto-tune agent prompts using eval data |
| `agents-cli lint` | Check code quality |
| `agents-cli infra single-project` | Set up project infrastructure (Terraform) |
| `agents-cli deploy` | Deploy to dev |
| `agents-cli scaffold enhance` | Add deployment target or CI/CD to project |
| `agents-cli scaffold upgrade` | Upgrade project to latest version |

---

## Operational Guidelines for Coding Agents

- **Code preservation**: Only modify code directly targeted by the user's request. Preserve all surrounding code, config values (e.g., `model`), comments, and formatting.
- **NEVER change the model** unless explicitly asked.
- **Model 404 errors**: Fix `GOOGLE_CLOUD_LOCATION` (e.g., `global` instead of `us-east1`), not the model name.
- **ADK tool imports**: Import the tool instance, not the module: `from google.adk.tools.load_web_page import load_web_page`
- **Run Python with `uv`**: `uv run python script.py`. Run `agents-cli install` first.
- **Stop on repeated errors**: If the same error appears 3+ times, fix the root cause instead of retrying.
- **Terraform conflicts** (Error 409): Use `terraform import` instead of retrying creation.

---

## GitHub Spec Kit & WhatsApp Baileys Governance

- **Constitution**: Always read `.specify/memory/constitution.md` before proposing architectural or feature changes.
- **Spec-Driven Workflow**: New features follow `/speckit-specify` -> `/speckit-plan` -> `/speckit-tasks` -> `/speckit-implement` under `specs/<NNN-feature>/` (keeping `.agents-cli-spec.md` synchronized).
- **Multi-Agent Gemini 4 Routing & HITL (`app/`)**:
  - `rental_support_agent` (Root Coordinator, `gemini-4-neon`) delegates to `property_concierge_agent` (`gemini-4-hydrogen`), `guest_operations_agent` (`gemini-4-neon`), and `billing_and_escalation_agent` (`gemini-4-carbon`), pinned to `location='global'` on Vertex AI.
  - Runner-wide guardrails live in `app/guardrails.py` (`RentalPolicyGuardrailPlugin(BasePlugin)`); high-stakes credit and lock-override tools in `app/tools.py` use `FunctionTool(..., require_confirmation=...)` + `ResumabilityConfig(is_resumable=True)`.
  - Hosted Mock Digital Wallet booking links (`create_booking_checkout_link` -> `app/checkout_web.py`) render `/checkout/{checkout_token}` with CSP nonces and `HttpOnly; SameSite=Strict` CSRF cookies; completing payment atomically confirms `RES-...`, notifies the originating ADK session, and delivers proactive confirmations to both WhatsApp (`GET /whatsapp/outbound`) and the Customer Web App (`GET /web/chat/events`).
  - Customer Rental Web App (`app/web_app.py` at `/web`) provides a basic property storefront with a floating bottom-right Agent Chat icon/drawer maintaining full behavioral parity with WhatsApp (text, 5 MB `ogg`/`webm` voice notes, Mock Digital Wallet links, HITL notices, and `verify_booking_for_web_session`).
- **Low-Memory WhatsApp Bridge (`whatsapp-bridge/`)**:
  - Uses `@whiskeysockets/baileys` (`syncFullHistory: false`, no `makeInMemoryStore`, `--max-old-space-size=128`, streaming `.ogg` decryption capped at 5 MB).
  - Run `npm --prefix whatsapp-bridge test` whenever modifying `whatsapp-bridge/`.
  - Never commit `whatsapp-bridge/auth_info_baileys/`, `.bridge_secret`, or `.env`.

