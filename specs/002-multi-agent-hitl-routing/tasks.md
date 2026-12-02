---

description: "Actionable, dependency-ordered task list for Wave 1: Multi-Agent Gemini 4 Routing, Guardrail Plugins, Strict Schemas & HITL"
---

# Tasks: Multi-Agent Gemini 4 Routing, Guardrail Plugins, Strict Schemas & HITL

**Input**: Design documents from `/specs/002-multi-agent-hitl-routing/`

**Prerequisites**: `plan.md` (required), `spec.md` (required for user stories), `research.md`, `data-model.md`, `contracts/multi-agent-and-hitl.md`, `quickstart.md`

**Tests**: Deterministic unit/security tests (`pytest`) and behavioral evaluations (`agents-cli eval run`) are included per Project Constitution Principle V.

**Organization**: Tasks are grouped by user story (`US1`..`US4`) to enable independent implementation and verification of each Wave 1 rubric improvement (`+19` points -> `67 / 95`).

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies on incomplete tasks)
- **[Story]**: User story label (`[US1]`, `[US2]`, `[US3]`, `[US4]`) — used in User Story phases only
- Every task includes exact repository-relative file paths and verbatim validation constraints from `data-model.md`

---

## Phase 1: Setup (Configuration & Model Routing Constants)

**Purpose**: Document Gemini 4 multi-tier routing overrides and Model Armor optional config in environment templates without altering existing `.env` credentials.

- [X] T001 [P] Update `.env.example` to document optional Gemini 4 tier overrides (`MODEL_FAST=gemini-4-hydrogen`, `MODEL_MULTIMODAL=gemini-4-neon`, `MODEL_REASONING=gemini-4-carbon`) and optional `MODEL_ARMOR_TEMPLATE_ID`

---

## Phase 2: Foundational (SQLite Audit Tables & Explicit Pydantic Schemas)

**Purpose**: Extend SQLite persistence for HITL actions and define shared Pydantic/Literal schemas that all user stories build upon.

**⚠️ CRITICAL**: Complete before User Story phases begin.

- [X] T002 [P] Create explicit Pydantic input/output models and `Literal` enums in `app/schemas.py` (`TicketCategory = Literal["maintenance", "access_lockout", "billing_refund", "general_escalation", "emergency"]`, `TicketUrgency = Literal["low", "medium", "high", "emergency"]`, `PropertyIdCode = Literal["PROP-LOFT-01", "PROP-VILLA-02", "PROP-TOWN-03", "UNKNOWN"]`, `PropertySearchRequest` with `property_query` `min_length=1, max_length=120`, `AvailabilityCheckRequest` with `check_in_date`/`check_out_date` `pattern=r"^\d{4}-\d{2}-\d{2}$"`, `GoodwillCreditRequest` with `reservation_id` `pattern=r"^RES-[A-Z0-9]{4,12}$"`, `amount_usd` `ge=1, le=2000`, `reason` `min_length=10, max_length=1000`, `EmergencyLockOverrideRequest` with `reason` `min_length=10, max_length=500`, and `ToolErrorResponse` requiring `recovery_instructions`)
- [X] T003 Extend parameterized SQLite repository in `app/store.py` with `goodwill_credits` (`credit_id` `CRD-<8-hex-upper>`, `reservation_id` `FOREIGN KEY`, `caller_phone` `^\+[1-9][0-9]{6,14}$`, `amount_usd` `CHECK (amount_usd BETWEEN 1 AND 2000)`, `reason` `CHECK (length(reason) BETWEEN 10 AND 1000)`, `status` enum `approved|rejected`) and `emergency_lock_overrides` (`override_id` `OVR-<8-hex-upper>`, `temporary_pin` 6-digit CSPRNG PIN + `#`, `expires_at` `+2 hours`, `reason` `CHECK (length(reason) BETWEEN 10 AND 500)`), adding `create_goodwill_credit`, `create_emergency_lock_override`, `get_restricted_secret_values`, and `recovery_instructions` on all error dicts

**Checkpoint**: Schemas (`app/schemas.py`) and HITL SQLite tables (`app/store.py`) ready.

---

## Phase 3: User Story 4 - Schema-Constrained Tools & Guided Self-Recovery (Priority: P2 — Tool Layer Prerequisite)

**Goal**: Upgrade all domain tools to export strict JSON Schema enums/bounds and return actionable `recovery_instructions`, paired with ADK `ReflectAndRetryToolPlugin` (`+3` rubric points: Explicit JSON Schemas `5/5`, Guided Error Handling `5/5`).

**Independent Test**: Inspect `FunctionTool` declarations for `enum` schemas and invoke tools with reversed dates or invalid arguments to verify `recovery_instructions` are returned cleanly.

### Tests for User Story 4

- [X] T004 [P] [US4] Write unit tests in `tests/unit/test_schemas_and_hitl.py` and `tests/unit/test_tools.py` verifying strict `Literal`/Pydantic JSON Schema generation on tool declarations and asserting every error path returns non-empty `error_code` and `recovery_instructions`

### Implementation for User Story 4

- [X] T005 [US4] Upgrade `get_property_details_and_faq`, `check_property_availability`, `lookup_booking_or_availability`, and `create_support_or_maintenance_ticket` in `app/tools.py` to use `Literal` type annotations, Pydantic validation (`app/schemas.py`), `state["has_verified_active_stay"] = True` tracking when an active booking is confirmed, and structured `recovery_instructions` on all validation/store errors

**Checkpoint**: All 4 core domain tools are strictly schema-typed and return guided recovery instructions.

---

## Phase 4: User Story 3 - Runner-Wide Policy Guardrails & Anti-Leak Protection (Priority: P2)

**Goal**: Replace single-agent callbacks with a global `RentalPolicyGuardrailPlugin(BasePlugin)` protecting the Coordinator and every specialist sub-agent against phone spoofing and accidental Wi-Fi/lockbox PIN leakage (`+2` rubric points: Guardrails & Policy Plugins `5/5`).

**Independent Test**: Simulate both spoofed `tool_args` and unverified outbound `LlmResponse` containing `LoftGuest#2026!` or `904412#` across sub-agents; verify the plugin strips spoofed args and redacts leaked secrets.

### Tests for User Story 3

- [X] T006 [P] [US3] Write unit tests in `tests/unit/test_schemas_and_hitl.py` verifying `RentalPolicyGuardrailPlugin.before_agent_callback`, `before_tool_callback` (`tool_args` spoofing strip + unverified caller block), and `after_model_callback` (blocking outbound Wi-Fi password / PIN leaks when `has_verified_active_stay` is not set)

### Implementation for User Story 3

- [X] T007 [US3] Implement `RentalPolicyGuardrailPlugin(BasePlugin)` in `app/guardrails.py` with `before_agent_callback`, `before_tool_callback`, `after_model_callback` (scanning against `store.get_restricted_secret_values()` + optional Google Cloud Model Armor `MODEL_ARMOR_TEMPLATE_ID` hook), and register `ReflectAndRetryToolPlugin(max_retries=2, throw_exception_if_retry_exceeded=False)`

**Checkpoint**: Runner-wide `BasePlugin` security and retry layer ready to wrap the multi-agent hierarchy.

---

## Phase 5: User Story 2 - Programmatic Human-in-the-Loop Approval for High-Stakes Actions (Priority: P1)

**Goal**: Implement `request_goodwill_refund_or_credit` and `request_emergency_lock_override` wrapped in `FunctionTool(..., require_confirmation=...)` with `ResumabilityConfig(is_resumable=True)` and graceful WhatsApp pause handling (`+4` rubric points: Human-in-the-Loop Hooks `5/5`).

**Independent Test**: Run a session requesting a `$100` credit on `RES-AUST101`; verify `adk_request_confirmation` halts execution before any row is written to `goodwill_credits`, and verify `/whatsapp/inbound` returns `"hitl_status": "pending_confirmation"`.

### Tests for User Story 2

- [X] T008 [P] [US2] Write unit/integration tests in `tests/unit/test_schemas_and_hitl.py` and `tests/unit/test_whatsapp_inbound.py` verifying `goodwill_refund_tool` and `emergency_lock_override_tool` emit `adk_request_confirmation` pauses prior to SQLite mutation and that `POST /whatsapp/inbound` surfaces `hitl_status == "pending_confirmation"` cleanly

### Implementation for User Story 2

- [X] T009 [US2] Implement `request_goodwill_refund_or_credit`, `should_confirm_credit`, `request_emergency_lock_override`, `goodwill_refund_tool = FunctionTool(..., require_confirmation=should_confirm_credit)`, and `emergency_lock_override_tool = FunctionTool(..., require_confirmation=True)` in `app/tools.py`
- [X] T010 [US2] Update `POST /whatsapp/inbound` in `app/whatsapp_inbound.py` to detect `adk_request_confirmation` function-call events when a high-stakes tool pauses and return `"hitl_status": "pending_confirmation"` with a clear guest notification message

**Checkpoint**: Programmatic HITL code stops work across both ADK Playground and WhatsApp inbound turns.

---

## Phase 6: User Story 1 - Specialist Multi-Agent Triage & Gemini 4 Model Routing (Priority: P1) 🎯 Core Orchestration

**Goal**: Refactor `app/agent.py` into a Root Coordinator (`rental_support_agent` on `gemini-4-neon`) delegating to 3 least-privilege domain specialists (`property_concierge_agent` on `gemini-4-hydrogen`, `guest_operations_agent` on `gemini-4-neon`, and `billing_and_escalation_agent` on `gemini-4-carbon`) wrapped by `RentalPolicyGuardrailPlugin`, `ReflectAndRetryToolPlugin`, and `ResumabilityConfig(is_resumable=True)` (`+10` rubric points: Multi-Agent Patterns `5/5`, Strategic Model Routing `5/5`).

**Independent Test**: Inspect `root_agent.sub_agents` model assignments/tool boundaries and run live prompts verifying delegation across `property_concierge_agent`, `guest_operations_agent`, and `billing_and_escalation_agent`.

### Tests for User Story 1

- [X] T011 [P] [US1] Write unit tests in `tests/unit/test_schemas_and_hitl.py` asserting `root_agent` (`name == "rental_support_agent"`) delegates to `property_concierge_agent` (`gemini-4-hydrogen`, public tools only), `guest_operations_agent` (`gemini-4-neon`), and `billing_and_escalation_agent` (`gemini-4-carbon`, HITL tools attached), with `ResumabilityConfig(is_resumable=True)` and both `BasePlugin`s registered on `app`

### Implementation for User Story 1

- [X] T012 [US1] Refactor `app/agent.py` to build `_make_gemini_model(model_name)` (`client_kwargs={"location": "global"}` on Vertex AI), define `property_concierge_agent`, `guest_operations_agent`, `billing_and_escalation_agent`, wire them under `root_agent` (`rental_support_agent`), and configure `app = App(name="app", root_agent=root_agent, plugins=[RentalPolicyGuardrailPlugin(), ReflectAndRetryToolPlugin(...)], resumability_config=ResumabilityConfig(is_resumable=True))`

**Checkpoint**: All 6 Wave 1 rubric criteria implemented (`67 / 95` target architecture active).

---

## Phase 7: Evaluation, Docs & Verification Polish

**Purpose**: Align evaluation judges with Gemini 4 / HITL behavior, run full automated test + eval gates, and update project documentation.

- [X] T013 [P] Update `tests/eval/response_quality.py`, `tests/eval/safety_and_grounding.py`, and `tests/eval/datasets/rental_support.json` to ensure judge clients use `location="global"` when Vertex AI is active and evaluate multi-agent delegation and HITL pause compliance
- [X] T014 [P] Update `README.md` and `GEMINI.md` documenting the multi-agent Gemini 4 topology, `RentalPolicyGuardrailPlugin`, and HITL confirmation workflow
- [X] T015 Run full verification suite (`uv run pytest tests/unit/ -v`, `npm --prefix whatsapp-bridge test`, `uv run ruff check .`, `uv run codespell`, and live `agents-cli eval run`) and update `walkthrough.md` + `rubric_assessment.md` with verified `67 / 95` evidence

---

## Dependencies & Execution Order

- **Phase 1 (`T001`)** & **Phase 2 (`T002`–`T003`)**: Foundation first (`T001` and `T002` in parallel, then `T003`).
- **Phase 3 (`US4`, `T004`–`T005`)**: Upgrades core tools with strict schemas & `recovery_instructions`.
- **Phase 4 (`US3`, `T006`–`T007`)** & **Phase 5 (`US2`, `T008`–`T010`)**: Can run in parallel (`app/guardrails.py` vs HITL tools in `app/tools.py` & `app/whatsapp_inbound.py`).
- **Phase 6 (`US1`, `T011`–`T012`)**: Wires tools, HITL wrappers, and plugins into the multi-agent Gemini 4 hierarchy in `app/agent.py`.
- **Phase 7 (`T013`–`T015`)**: Final lint, unit test, and live `agents-cli eval run` gate.
