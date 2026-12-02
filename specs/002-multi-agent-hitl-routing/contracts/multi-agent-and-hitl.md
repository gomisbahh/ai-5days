# Interface & Orchestration Contracts: Multi-Agent, Plugins & HITL

**Feature**: `002-multi-agent-hitl-routing` | **Date**: 2026-12-02

## 1. Multi-Agent & Gemini 4 Model Routing Contract (`app/agent.py`)

| Agent Name | Role | Default Gemini 4 Model | Env Override | Bound Tools |
|---|---|---|---|---|
| `rental_support_agent` | Root Coordinator (preserves `agents-cli-manifest.yaml` `root_agent_name`) | `gemini-4-neon` | `MODEL_MULTIMODAL` | Delegates to `sub_agents` (`property_concierge_agent`, `guest_operations_agent`, `billing_and_escalation_agent`) |
| `property_concierge_agent` | Fast public catalog & date availability specialist | `gemini-4-hydrogen` | `MODEL_FAST` | `get_property_details_and_faq`, `check_property_availability` |
| `guest_operations_agent` | Multimodal active-stay check-in, Wi-Fi & maintenance specialist | `gemini-4-neon` | `MODEL_MULTIMODAL` | `lookup_booking_or_availability`, `create_support_or_maintenance_ticket` |
| `billing_and_escalation_agent` | Deep policy reasoning, billing credits, disputes & emergency overrides | `gemini-4-carbon` | `MODEL_REASONING` | `lookup_booking_or_availability`, `create_support_or_maintenance_ticket`, `goodwill_refund_tool` (HITL), `emergency_lock_override_tool` (HITL) |

All `Gemini(...)` model instances use `client_kwargs={"location": "global"}` when Vertex AI is enabled (`GOOGLE_GENAI_USE_ENTERPRISE` or `GOOGLE_GENAI_USE_VERTEXAI` is truthy), ensuring regional Agent Runtime deployments still reach Gemini 4 on `global`.

---

## 2. Runner-Wide Plugin Contract (`app/guardrails.py`)

Registered on `App(name="app", root_agent=root_agent, plugins=[RentalPolicyGuardrailPlugin(), ReflectAndRetryToolPlugin(max_retries=2, throw_exception_if_retry_exceeded=False)], resumability_config=ResumabilityConfig(is_resumable=True))`:

- `before_agent_callback(self, *, agent: BaseAgent, callback_context: CallbackContext) -> Optional[types.Content]`:
  Allows `[Verified WhatsApp Caller: +...]` tag binding ONLY when `callback_context.state.get("channel") != "whatsapp"`.
- `before_tool_callback(self, *, tool: BaseTool, tool_args: dict[str, Any], tool_context: ToolContext) -> Optional[dict[str, Any]]`:
  Strips spoofed phone keys (`guest_phone`, `caller_phone`, `verified_caller_phone`) from `tool_args` across all agents, and blocks `lookup_booking_or_availability`, `request_goodwill_refund_or_credit`, and `request_emergency_lock_override` with structured `recovery_instructions` when `verified_caller_phone` is absent.
- `after_model_callback(self, *, callback_context: CallbackContext, llm_response: LlmResponse) -> Optional[LlmResponse]`:
  When the session lacks a verified active reservation (`state.get("has_verified_active_stay") != True`), scans outbound model text for restricted Wi-Fi passwords and lockbox/keypad PINs (plus optional Google Cloud Model Armor `MODEL_ARMOR_TEMPLATE_ID`), replacing leaked credentials with a safe verification message.

---

## 3. Programmatic HITL Contract (`FunctionTool` + `/whatsapp/inbound`)

### 3.1 High-Stakes Tools
1. `goodwill_refund_tool = FunctionTool(request_goodwill_refund_or_credit, require_confirmation=should_confirm_credit)`
   - `should_confirm_credit(reservation_id: str, amount_usd: int, reason: str, **kwargs) -> bool`: Returns `True` whenever `amount_usd > 0`, triggering an ADK `adk_request_confirmation` code stop before inserting into `goodwill_credits`.
2. `emergency_lock_override_tool = FunctionTool(request_emergency_lock_override, require_confirmation=True)`
   - Always pauses execution for human operator confirmation before generating a 2-hour CSPRNG temporary smart-lock PIN in `emergency_lock_overrides`.

### 3.2 WhatsApp Inbound HITL Pause Handling (`POST /whatsapp/inbound`)
When `runner.run_async(...)` yields an event containing a `function_call` with `name == "adk_request_confirmation"` and no subsequent final text response in that turn:
- `POST /whatsapp/inbound` returns `200 OK` with `"hitl_status": "pending_confirmation"` and a clear guest-facing `reply_text` confirming that the high-stakes request has been paused for property-manager approval.
