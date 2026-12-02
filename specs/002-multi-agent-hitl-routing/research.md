# Phase 0 Research: Multi-Agent Routing, Guardrail Plugins, Strict Schemas & HITL

**Feature**: `002-multi-agent-hitl-routing` | **Date**: 2026-12-02

## 1. Gemini 4 Multi-Tier Model Routing

- **Decision**: Route requests across three verified live **Gemini 4** tiers served on the `global` endpoint (`client_kwargs={"location": "global"}` when Vertex AI is enabled):
  1. **Fast / Concierge Tier (`MODEL_FAST = "gemini-4-hydrogen"`)**: Powers `property_concierge_agent` for low-latency public listing FAQs and date-availability checks.
  2. **Multimodal Operations Tier (`MODEL_MULTIMODAL = "gemini-4-neon"`)**: Powers the root Coordinator (`rental_support_agent`) and `guest_operations_agent` for spoken `.ogg` voice-note comprehension, verified check-in/Wi-Fi lookup, and maintenance ticketing.
  3. **Deep Reasoning / Policy Tier (`MODEL_REASONING = "gemini-4-carbon"`)**: Powers `billing_and_escalation_agent` for nuanced refund/credit disputes, identity verification failures, and emergency smart-lock override evaluation.
- **Rationale**: Live Vertex AI probe confirmed `gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-argon`, and `gemini-4-carbon` all respond cleanly in `global` and `us-central1` (while `us-east1` only serves `gemini-2.5-*`). Pinning `client_kwargs={"location": "global"}` inside our model factory guarantees zero `404` errors even when the Agent Runtime container itself is deployed to a regional endpoint such as `us-east1`.
- **Alternatives Considered**:
  - Single-model `gemini-3.8-flash` everywhere: Rejected because it scores `0 / 5` on Strategic Model Routing and under-allocates reasoning depth on sensitive financial/escalation disputes.
  - Hardcoding regional `us-east1` model endpoints: Rejected because Gemini 4 models are not served on `us-east1`.

## 2. Multi-Agent Topology (`Coordinator` + 3 Domain Specialists)

- **Decision**: Keep the root agent named `rental_support_agent` (so `agents-cli-manifest.yaml` `root_agent_name` and telemetry `gen_ai.agent.name` remain 100% synchronized) acting as an ADK **Coordinator** with `sub_agents=[property_concierge_agent, guest_operations_agent, billing_and_escalation_agent]`.
- **Rationale**: Satisfies the AgentOps rubric's Multi-Agent Patterns criterion (`5 / 5`) using ADK's native LLM delegation while isolating tool sets per specialist (for example, `property_concierge_agent` has zero access to reservation or refund tools—principle of least privilege!).
- **Alternatives Considered**:
  - `SequentialAgent` pipeline running every specialist on every turn: Rejected because running 3 sequential LLM calls on a simple "Do you allow dogs?" WhatsApp question triples latency unnecessarily.

## 3. Programmatic Human-in-the-Loop (HITL) Pause & Resume

- **Decision**: Configure `App(..., resumability_config=ResumabilityConfig(is_resumable=True))` and wrap two high-stakes tools on `billing_and_escalation_agent` with ADK's native `FunctionTool(..., require_confirmation=...)`:
  1. `request_goodwill_refund_or_credit`: Conditional confirmation (`require_confirmation=should_confirm_credit` returning `True` for all credit amounts `> 0`, pausing execution until human manager confirmation).
  2. `request_emergency_lock_override`: Unconditional confirmation (`require_confirmation=True`), halting before generating or releasing a temporary emergency smart-lock PIN.
  Additionally, enhance `app/whatsapp_inbound.py` to inspect `adk_request_confirmation` function-call events emitted when a tool pauses so WhatsApp callers immediately receive a clear "Pending manager confirmation" message rather than a generic fallback.
- **Rationale**: Uses ADK 2.14's first-party `FunctionTool(require_confirmation=...)` + `ResumabilityConfig` code stop—working natively in both ADK Web Playground (`agents-cli playground` renders interactive Approve/Reject buttons!) and asynchronous WhatsApp turns.
- **Alternatives Considered**:
  - Prompt-only instruction ("Do not approve refunds"): Only scored `1 / 5` on the rubric because there was no programmatic code stop halting high-stakes tool execution.

## 4. Runner-Wide Policy & Retry Plugins (`BasePlugin`)

- **Decision**: Implement `RentalPolicyGuardrailPlugin(BasePlugin)` in `app/guardrails.py` and register `plugins=[RentalPolicyGuardrailPlugin(), ReflectAndRetryToolPlugin(max_retries=2, throw_exception_if_retry_exceeded=False)]` on `App(...)`.
- **Rationale**: Moving guardrails from single-agent callbacks onto `App(plugins=[...])` automatically protects the Coordinator **and all 3 sub-agents** in one place (`core/python/safety-plugins` pattern):
  - `before_agent_callback` / `on_user_message_callback`: Binds `[Verified WhatsApp Caller: +...]` only when `channel != "whatsapp"`.
  - `before_tool_callback`: Strips spoofed phone keys (`guest_phone`, `caller_phone`) and blocks unverified callers from reservation/credit/override tools across every sub-agent.
  - `after_model_callback`: Scans outbound `LlmResponse` text across every sub-agent against restricted Wi-Fi passwords/PINs when the caller has no verified active stay (preventing prompt-injection or context leaks), plus an opt-in Google Cloud Model Armor (`MODEL_ARMOR_TEMPLATE_ID`) hook.

## 5. Explicit Pydantic JSON Schemas & Guided Error Recovery

- **Decision**: Define Pydantic `BaseModel` input/output models (`Field(description=..., min_length=..., max_length=..., pattern=..., ge=..., le=...)` and `Literal[...]` enums) in `app/schemas.py`, type all tool signatures with explicit `Literal`/validated schemas, and standardize all error payloads to include `error_code` and `recovery_instructions`.
- **Rationale**: Compiles strict JSON Schema `enum`, `minimum`, `maximum`, and `description` constraints directly into Gemini's `FunctionDeclaration` and gives `ReflectAndRetryToolPlugin` + the specialist LLM explicit recovery steps whenever validation fails.
