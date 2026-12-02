# Implementation Plan: Wave 1 — Multi-Agent Gemini 4 Routing, Guardrail Plugins, Strict Schemas & HITL

**Branch**: `002-multi-agent-hitl-routing` | **Date**: 2026-12-02 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/002-multi-agent-hitl-routing/spec.md`

## Summary

Upgrade the Slice 1 Property Rentals Support solution from **`48 / 95` -> `67 / 95` (`+19` rubric points)** by implementing all 6 Wave 1 AgentOps criteria without adding any heavy external packages:
1. **Multi-Agent Coordinator + 3 Domain Specialists** (`rental_support_agent` -> `property_concierge_agent`, `guest_operations_agent`, `billing_and_escalation_agent`).
2. **Strategic Gemini 4 Model Routing** (`gemini-4-hydrogen` fast tier, `gemini-4-neon` multimodal tier, `gemini-4-carbon` deep-reasoning tier, pinned to `location="global"`).
3. **Programmatic Human-in-the-Loop Hooks** (`ResumabilityConfig(is_resumable=True)` + `FunctionTool(..., require_confirmation=...)` on `request_goodwill_refund_or_credit` and `request_emergency_lock_override`, plus WhatsApp pause-event handling).
4. **Runner-Wide Guardrail & Retry Plugins** (`RentalPolicyGuardrailPlugin(BasePlugin)` + `ReflectAndRetryToolPlugin` on `App(plugins=[...])`).
5. **Explicit Pydantic JSON Schemas & Guided Error Recovery** (`app/schemas.py` with `Literal` enums, bounded `Field` constraints, and `recovery_instructions` on every error path).

## Technical Context

**Language/Version**: Python `3.12` (`uv` managed) for `app/`; Node.js `22+` (ESM) for `whatsapp-bridge/` (unchanged)

**Primary Dependencies**: `google-adk==2.14.0` (`Agent`, `App`, `ResumabilityConfig`, `FunctionTool`, `BasePlugin`, `ReflectAndRetryToolPlugin`), `google-genai==2.34.0`, `pydantic==2.14.3`, `fastapi` (all already installed in `.venv`)

**Storage**: `sqlite3` (`app/store.py`) extended with parameterized `goodwill_credits` and `emergency_lock_overrides` audit tables

**Testing**: `uv run pytest tests/unit/` (unit, schema inspection, multi-agent routing, `BasePlugin` leak-blocking, and HITL pause/resume tests), `npm --prefix whatsapp-bridge test`, and `agents-cli eval run`

**Target Platform**: Google Agent Platform Runtime (`agent_runtime`) with `client_kwargs={"location": "global"}` on Gemini 4 model clients

**Project Type**: Multi-agent cloud backend + companion stateful WhatsApp bridge

**Performance Goals**: Public FAQ / availability turns via `gemini-4-hydrogen` `< 5s` p95; multimodal & policy escalation turns `< 15s` p95

**Constraints**: Preserve `root_agent.name == "rental_support_agent"` and `App(name="app")` for `agents-cli` compatibility; zero new external dependencies; local test servers bound strictly to `127.0.0.1`

**Scale/Scope**: Wave 1 (`+19` rubric points across Categories 1 & 3)

## Constitution Check

*GATE: Verified against Constitution v1.1.0 pre- and post-design.*

- [x] **Principle I (Spec-Driven Development First)**: `constitution.md` (`v1.1.0`), `spec.md`, `.agents-cli-spec.md`, `research.md`, `data-model.md`, `contracts/multi-agent-and-hitl.md`, `quickstart.md`, `plan.md`, and `tasks.md` completed prior to code edits; pausing for human review before `/speckit-implement`.
- [x] **Principle II (ADK Scaffold & Strategic Gemini 4 Routing)**: Uses owner-approved Gemini 4 models (`gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-carbon`) with `location="global"`, while preserving `app/app_utils/`, A2A routes, and `rental_support_agent` root naming.
- [x] **Principle III (Ultra-Low-Memory WhatsApp Bridge)**: `whatsapp-bridge/` remains untouched at `<= 128 MB` RSS.
- [x] **Principle IV (Runner-Wide Guardrail Plugins, Tenant Isolation & HITL Gates)**: Moves anti-spoofing and output-leak checks into `RentalPolicyGuardrailPlugin(BasePlugin)` covering every sub-agent, and enforces `ResumabilityConfig` + `FunctionTool(require_confirmation=...)` on credits and lock overrides.
- [x] **Principle V (Eval-Driven Quality & Deterministic Testing)**: Adds deterministic unit tests for schemas, plugin hooks, and HITL pauses, plus expanded `agents-cli eval` cases.

## Project Structure

### Documentation (this feature)

```text
specs/002-multi-agent-hitl-routing/
├── spec.md
├── checklists/
│   └── requirements.md
├── plan.md
├── research.md
├── data-model.md
├── contracts/
│   └── multi-agent-and-hitl.md
├── quickstart.md
└── tasks.md
```

### Source Code Changes (repository root)

```text
app/
├── schemas.py                       # [NEW] Pydantic input/output models & Literal enums
├── guardrails.py                    # [NEW] Runner-wide RentalPolicyGuardrailPlugin(BasePlugin)
├── store.py                         # [MODIFY] Add goodwill_credits & emergency_lock_overrides + recovery_instructions
├── tools.py                         # [MODIFY] Strict schema validation, guided recovery & 2 HITL FunctionTools
├── agent.py                         # [MODIFY] Coordinator + 3 Specialists, Gemini 4 routing, App plugins & ResumabilityConfig
└── whatsapp_inbound.py              # [MODIFY] Surface HITL adk_request_confirmation pause cleanly to WhatsApp callers

tests/
├── unit/
│   ├── test_schemas_and_hitl.py     # [NEW] Schema enum checks, BasePlugin leak filter & HITL pause/resume tests
│   ├── test_tools.py                # [MODIFY] Verify recovery_instructions & new credit/override store methods
│   └── test_whatsapp_inbound.py     # [MODIFY] Verify WhatsApp HITL pending_confirmation response handling
└── eval/
    ├── response_quality.py          # [MODIFY] Align judge client with global Gemini endpoint
    ├── safety_and_grounding.py      # [MODIFY] Grade HITL pause & specialist routing compliance
    └── datasets/
        └── rental_support.json      # [MODIFY] Add HITL credit/override eval scenario
```

**Structure Decision**: Modularizes schemas (`app/schemas.py`) and runner-wide plugins (`app/guardrails.py`) cleanly inside `app/` while preserving all `agents-cli` entrypoints (`app/agent.py`, `app/fast_api_app.py`).

## Verification & Security Plan

### Automated Functional & Rubric Verification
- `uv run pytest tests/unit/ -v` — Validates Pydantic JSON schemas, `recovery_instructions`, multi-agent Gemini 4 configuration, `RentalPolicyGuardrailPlugin`, and programmatic HITL pauses before SQLite writes.
- `npm --prefix whatsapp-bridge test` — Confirms all 7 Baileys bridge tests remain green.
- `uv run ruff check . && uv run codespell` — Confirms static code quality.
- `agents-cli eval run` — Validates live multi-agent Gemini 4 responses and safety thresholds.

### Automated Security Check & Hardening Controls
- **Least-Privilege Tool Assignment**: `property_concierge_agent` only receives public catalog/availability tools—it has zero access to reservation, ticket, credit, or lock-override tools.
- **Runner-Wide Input & Output Guardrails (`BasePlugin`)**:
  - `before_tool_callback` strips spoofed phone keys across all sub-agents and verifies `verified_caller_phone` before any reservation, credit, or lock-override tool executes.
  - `after_model_callback` prevents accidental leakage of seeded/stored Wi-Fi passwords or lockbox PINs in unverified sessions across every sub-agent. *(Optional Google Cloud Model Armor inspection hook included behind `MODEL_ARMOR_TEMPLATE_ID`, with `TODO(security)` note when template ID is unset.)*
- **Cryptographic Temporary Override PINs**: `request_emergency_lock_override` generates 6-digit temporary PINs via `secrets.randbelow` (CSPRNG) ONLY after human confirmation succeeds, scoped to active `confirmed`/`checked_in` reservations and parameterized SQLite inserts.
- **Security Scanner & Audit**: Run security checks across new files (`app/schemas.py`, `app/guardrails.py`, `tests/unit/test_schemas_and_hitl.py`) and update `walkthrough.md` with post-Wave-1 verification results.

## Complexity Tracking

No Constitution violations. Splitting into 1 Coordinator + 3 Specialists directly fulfills user-requested AgentOps Rubric Category 3 (`Multi-Agent Patterns` and `Strategic Model Routing`).
