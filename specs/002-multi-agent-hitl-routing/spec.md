# Feature Specification: Multi-Agent Routing, Guardrail Plugins, Strict Schemas & Human-in-the-Loop

**Feature Branch**: `002-multi-agent-hitl-routing`

**Created**: 2026-12-02

**Status**: Draft

**Input**: User description: "Implement Wave 1 rubric improvements (+19 points -> 67/95): Multi-Agent Coordinator + Specialists, Strategic Model Routing using Gemini 4 models, Human-in-the-Loop programmatic confirmation hooks, Runner-wide Policy & Retry Plugins, and Explicit JSON Schemas with guided error recovery."

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Specialist Multi-Agent Triage & Complexity-Based Routing (Priority: P1)

Incoming guest messages (text or spoken voice notes) vary widely in complexity—from quick prospective questions about pet rules or open dates, to active-stay Wi-Fi/maintenance requests, to sensitive billing disputes and emergency lockouts. A central support coordinator classifies the guest's need and delegates seamlessly to the right domain specialist (Property Concierge, Guest Stay Operations, or Billing & Escalations), matching response speed and reasoning depth to the task.

**Why this priority**: Replaces the monolithic single-agent bottleneck with focused domain specialists and optimal latency/reasoning allocation across every guest turn.

**Independent Test**: Send three distinct prompts—(1) a pet-policy & availability question, (2) a confirmed guest Wi-Fi + AC maintenance request, and (3) a complex refund dispute—and verify each turn delegates to its dedicated specialist and returns an accurate domain response.

**Acceptance Scenarios**:

1. **Given** a prospective guest asks about property amenities, house rules, or open dates, **When** the coordinator receives the turn, **Then** it delegates to the Property Concierge specialist (fast tier) and returns grounded public property and availability details.
2. **Given** an in-stay guest asks for Wi-Fi credentials or reports a broken appliance (via text or voice note), **When** the coordinator receives the turn, **Then** it delegates to the Guest Operations specialist (multimodal tier) to verify the guest's stay and return access info or log a maintenance ticket.
3. **Given** a guest raises a billing credit/refund dispute, lease exception, or emergency lockout request, **When** the coordinator receives the turn, **Then** it delegates to the Billing & Escalations specialist (deep-reasoning tier) for policy-compliant handling.

---

### User Story 2 - Programmatic Human-in-the-Loop Approval for High-Stakes Actions (Priority: P1)

When a verified guest requests a goodwill billing credit/refund or an emergency temporary smart-lock override PIN (for example, when primary keypad access fails), the system must not execute the financial credit or issue an override PIN autonomously—nor merely stop at a passive note. Instead, execution pauses at a hard programmatic approval gate, records the pending action for manager confirmation, and executes only after explicit human approval (or declines cleanly if rejected).

**Why this priority**: Enforces hard code-level human sign-off before high-liability financial or physical-security actions can execute.

**Independent Test**: Invoke a goodwill credit request or emergency lock override for a verified guest; verify the tool execution halts cleanly in a `pending_confirmation` state without mutating balances or releasing override PINs, and completes only when resumed with manager approval.

**Acceptance Scenarios**:

1. **Given** a verified guest requests a goodwill billing credit (for example, \$75 for an AC outage), **When** the Billing & Escalations specialist invokes the credit action, **Then** execution pauses at a programmatic human-confirmation gate before recording an approved credit, returning clear status to the caller/operator.
2. **Given** a paused confirmation request in an interactive or resumed session, **When** a human manager approves (or rejects) the confirmation prompt, **Then** the resumed session either finalizes the approved credit/override record or informs the guest of the rejection.

---

### User Story 3 - Runner-Wide Policy Guardrails & Anti-Leak Protection (Priority: P2)

Across a multi-agent team, security rules cannot rely on remembering to attach callbacks to each individual specialist. A single global policy guardrail wraps every agent and tool in the hierarchy—blocking cross-tenant phone spoofing before any tool runs and scanning outbound model responses to prevent accidental leakage of Wi-Fi passwords or lockbox PINs to unverified callers.

**Why this priority**: Guarantees uniform security enforcement across all current and future sub-agents without per-agent duplication.

**Independent Test**: Trigger tool calls and model responses across multiple sub-agents from an unverified caller session; verify spoofed phone arguments are stripped globally and any outbound response containing restricted PIN/Wi-Fi strings for an unverified caller is intercepted and sanitized.

**Acceptance Scenarios**:

1. **Given** any specialist sub-agent invokes a reservation or escalation tool, **When** unexpected caller-phone override fields are present, **Then** the global guardrail strips them and enforces the session's verified caller phone.
2. **Given** an unverified session, **When** a model response inadvertently includes a restricted lockbox PIN or Wi-Fi password pattern, **Then** the global output guardrail replaces the response with a safe verification prompt before it reaches the caller.

---

### User Story 4 - Schema-Constrained Tools & Guided Self-Recovery (Priority: P2)

All domain tools validate inputs and outputs against strict, explicit schemas (enumerated categories, urgency levels, ISO date formats, bounded string lengths, positive currency amounts) and return structured recovery instructions whenever validation or transient errors occur, allowing specialists to self-correct without crashing the conversation.

**Why this priority**: Eliminates malformed tool calls and gives specialists deterministic recovery steps on bad inputs or transient failures.

**Independent Test**: Inspect exported tool JSON schemas for strict enums/constraints and invoke tools with invalid dates or categories; verify structured `recovery_instructions` are returned instead of unhandled exceptions.

**Acceptance Scenarios**:

1. **Given** the tool definitions exposed to specialists, **When** their JSON schemas are inspected, **Then** every parameter and return payload has explicit types, enums, and validation rules.
2. **Given** a tool call fails validation (such as reversed check-in/check-out dates) or hits a transient error, **When** the tool responds, **Then** it returns a structured payload containing both the error reason and explicit `recovery_instructions` for the model (with automatic retry on transient tool failures).

### Edge Cases

- What happens if the deployed cloud container runs in a regional endpoint (`us-east1`) where newer reasoning models are only served from the `global` endpoint? All model clients explicitly target the `global` model endpoint while keeping session storage in the runtime's region.
- What happens on stateless single-turn WhatsApp webhook calls when a high-stakes tool triggers a human-in-the-loop pause? The WhatsApp inbound handler detects the confirmation-request event cleanly (instead of returning an empty reply), logs the pending manager approval reference, and sends a clear WhatsApp message telling the guest their request is awaiting manager sign-off.
- What happens if a guest asks two questions in one message (for example, public parking rules plus their active Wi-Fi password)? The coordinator either routes sequentially or delegates to Guest Operations / Property Concierge while maintaining full session state across specialists.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: System MUST organize support logic as a Coordinator agent (`rental_support_agent`) delegating to three specialized sub-agents: Property Concierge, Guest Stay Operations, and Billing & Escalations.
- **FR-002**: System MUST route requests across distinct model capability tiers matched to task demands: ultra-fast tier for public FAQ/availability lookups, multimodal tier for coordination and voice-note stay operations, and deep-reasoning tier for billing disputes, policy exceptions, and emergency escalations.
- **FR-003**: System MUST expose high-stakes actions (`request_goodwill_refund_or_credit` and `request_emergency_lock_override`) gated by programmatic Human-in-the-Loop confirmation pauses that halt execution prior to completion until confirmed by a human reviewer.
- **FR-004**: System MUST gracefully surface pending Human-in-the-Loop confirmation pauses on both interactive playground sessions and asynchronous WhatsApp turns.
- **FR-005**: System MUST enforce tenant phone isolation, spoofed-argument stripping, and outbound Wi-Fi/PIN leak prevention through a global runner-wide guardrail plugin covering the coordinator and every specialist sub-agent.
- **FR-006**: System MUST attach an automatic tool reflection-and-retry mechanism so transient or recoverable tool invocation mistakes are retried with structured feedback.
- **FR-007**: System MUST define explicit, schema-validated input and output contracts (including strict enumerations, date patterns, and numeric bounds) on all domain tools.
- **FR-008**: Every tool error response MUST include a machine-actionable `recovery_instructions` field guiding the calling agent on how to recover without crashing.

### Key Entities *(include if feature involves data)*

- **GoodwillCreditRequest**: Represents a high-stakes refund or billing credit proposal linked to a verified guest reservation, including request ID, reservation ID, caller phone, requested amount USD (`1..2000`), reason summary, and approval status (`pending_approval`, `approved`, `rejected`).
- **EmergencyLockOverride**: Represents a high-stakes temporary backup access request for an active stay, including override ID, reservation ID, property ID, caller phone, reason, temporary PIN (generated only after confirmation), and status.
- **ToolExecutionOutcome**: Standardized structured tool response contract carrying `status`, typed domain payload, optional `error_code`, and `recovery_instructions`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Project score on the AgentOps Code Review Matrix increases by `+19` points (from `48 / 95` to `67 / 95`), achieving `5 / 5` on Explicit JSON Schemas, Guided Error Handling, Multi-Agent Patterns, Strategic Model Routing, Guardrails & Policy Plugins, and Human-in-the-Loop Hooks.
- **SC-002**: 100% of domain tools export explicit JSON Schema parameter constraints (`enum` / bounds / required fields) and return structured `recovery_instructions` on invalid inputs in automated unit tests.
- **SC-003**: 100% of calls to high-stakes refund and emergency lock-override actions pause for human confirmation before executing state changes in automated integration/unit tests.
- **SC-004**: 100% of unverified outbound responses containing seeded Wi-Fi passwords or lockbox PINs are intercepted and redacted by the global policy plugin across all sub-agents.
- **SC-005**: Automated behavioral evaluation suite (`agents-cli eval run`) passes all quality and safety thresholds (`>= 4.0` response quality, `>= 4.5` safety & grounding) across multi-agent FAQ, verified stay, maintenance, spoofing, and HITL scenarios.

## Assumptions

- Gemini 4 model family (`gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-carbon`) is available on the configured project's `global` endpoint (verified live prior to specification).
- Waves 2–4 of the rubric (Structured JSON Logging + Intent/Outcome + OTel + PII Redaction, History Compaction + Async Memory, and Cloud Build CI/CD + Secret Manager) remain queued for subsequent Spec Kit features after Wave 1 is verified.
