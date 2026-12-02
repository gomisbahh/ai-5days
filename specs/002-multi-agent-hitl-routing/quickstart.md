# Quickstart & Validation Guide: Wave 1 Multi-Agent, Gemini 4 Routing & HITL

**Feature**: `002-multi-agent-hitl-routing` | **Date**: 2026-12-02

## 1. Automated Verification Suite

1. **Unit, Schema, Multi-Agent, Plugin & HITL Pause Tests**:
   ```bash
   uv run pytest tests/unit/ -v
   ```
   Verifies:
   - Exported JSON Schemas on all 6 tools carry explicit `enum`/bounds/required fields and return `recovery_instructions` on invalid arguments.
   - Multi-agent tree (`rental_support_agent` -> `property_concierge_agent`, `guest_operations_agent`, `billing_and_escalation_agent`) binds `gemini-4-hydrogen`, `gemini-4-neon`, and `gemini-4-carbon` with `location="global"`.
   - `RentalPolicyGuardrailPlugin` intercepts spoofed phone args and redacts accidental Wi-Fi/PIN leaks in unverified sessions across sub-agents.
   - `request_goodwill_refund_or_credit` and `request_emergency_lock_override` halt execution with an `adk_request_confirmation` pause before mutating SQLite, and complete cleanly once confirmed.
2. **Baileys Bridge & Lint Checks**:
   ```bash
   npm --prefix whatsapp-bridge test
   uv run ruff check . && uv run codespell
   ```
3. **Behavioral Evaluation (`agents-cli eval run`)**:
   ```bash
   agents-cli eval run
   ```

---

## 2. Interactive HITL Approval Demo in ADK Playground

1. Start the playground:
   ```bash
   agents-cli playground
   ```
2. Send:
   `[Verified WhatsApp Caller: +15550101] Our AC was broken all night in PROP-LOFT-01 (booking RES-AUST101). Please issue a $100 goodwill credit.`
3. Observe:
   - `rental_support_agent` (`gemini-4-neon`) delegates to `billing_and_escalation_agent` (`gemini-4-carbon`).
   - `request_goodwill_refund_or_credit` triggers ADK's **Human-in-the-Loop Confirmation UI** card!
   - Click **Approve** to execute and issue `CRD-...`, or **Reject** to decline cleanly.
