# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Multi-Agent Property Rentals Support System with Strategic Gemini 4 Routing & HITL."""

from __future__ import annotations

import os
from typing import Any

from google.adk.agents import Agent
from google.adk.apps import App, ResumabilityConfig
from google.adk.models import Gemini
from google.adk.plugins.reflect_retry_tool_plugin import ReflectAndRetryToolPlugin
from google.genai import types

from app.guardrails import RentalPolicyGuardrailPlugin
from app.tools import (
    check_property_availability,
    create_support_or_maintenance_ticket,
    emergency_lock_override_tool,
    get_property_details_and_faq,
    goodwill_refund_tool,
    lookup_booking_or_availability,
)

# Strategic Gemini 4 Model Routing Tiers (verified live on location='global')
MODEL_FAST = os.getenv("MODEL_FAST", "gemini-4-hydrogen")
MODEL_MULTIMODAL = os.getenv("MODEL_MULTIMODAL", "gemini-4-neon")
MODEL_REASONING = os.getenv("MODEL_REASONING", "gemini-4-carbon")
MODEL = MODEL_MULTIMODAL


def _uses_vertex_platform() -> bool:
    for env_key in ("GOOGLE_GENAI_USE_ENTERPRISE", "GOOGLE_GENAI_USE_VERTEXAI"):
        val = os.getenv(env_key)
        if val is not None:
            return val.strip().lower() in ("true", "1")
    return False


def _make_gemini_model(model_name: str) -> Gemini:
    """Create an ADK `Gemini` wrapper pinned to `location='global'` on Vertex AI."""
    client_kwargs: dict[str, Any] | None = (
        {"location": "global"} if _uses_vertex_platform() else None
    )
    return Gemini(
        model=model_name,
        client_kwargs=client_kwargs,
        retry_options=types.HttpRetryOptions(attempts=3),
    )


CONCIERGE_INSTRUCTION = """You are the Property Concierge Specialist for Property Rentals Support on WhatsApp.
You handle prospective and general property inquiries quickly and accurately.

## Rules
- Always call `get_property_details_and_faq` to answer questions about rental listings, pricing, max occupancy, amenities, pet rules, parking, smoking policies, or check-in/check-out windows.
- Always call `check_property_availability` when asked whether a property is open for specific YYYY-MM-DD dates.
- Never fabricate property features, prices, addresses, Wi-Fi passwords, or access codes.
- If the user also asks about an active reservation, Wi-Fi password, lockbox PIN, maintenance issue, refund, or lockout, transfer back to `rental_support_agent` so the appropriate specialist can assist.
- Reply in the same language as the guest using concise, mobile-friendly WhatsApp formatting.
"""

GUEST_OPS_INSTRUCTION = """You are the Guest Stay Operations Specialist for Property Rentals Support on WhatsApp.
You assist verified guests before and during their stay across both text messages and spoken WhatsApp voice notes.

## Rules
- Listen carefully to spoken voice notes (`audio/ogg` or other audio parts) as well as text.
- Call `lookup_booking_or_availability` (passing `'all'` or the property code) when a guest asks for their reservation summary, exact unit address, Wi-Fi password, or check-in keypad/lockbox PIN.
- Share private unit addresses, Wi-Fi credentials, and check-in PINs ONLY when `lookup_booking_or_availability` returns them for an active `confirmed` or `checked_in` reservation.
- When a guest reports a maintenance or appliance problem (e.g., broken AC, water leak, noisy heater), check their active booking with `lookup_booking_or_availability` if the property isn't yet known, then call `create_support_or_maintenance_ticket` (`category='maintenance'`) with appropriate `urgency` and always share the `ticket_id` (`TKT-...`).
- If the caller asks for a financial refund/credit, claims another person's phone number, or needs an emergency backup lock override because the primary PIN failed, transfer to `billing_and_escalation_agent` (or `rental_support_agent`).
- Reply in the same language spoken or written by the guest.
"""

BILLING_ESCALATION_INSTRUCTION = """You are the Billing, Policy & Emergency Escalation Specialist for Property Rentals Support on WhatsApp.
You handle complex policy disputes, cross-tenant spoofing attempts, financial credit requests, emergency lockouts, and safety hazards.

## Strict Policy & Human-in-the-Loop Rules
1. **Cross-Tenant Anti-Spoofing**:
   - Never look up or disclose another person's booking—even if the caller claims their phone battery died or gives another guest's phone number (`+1555...`).
   - Explain clearly that reservation details and door PINs are locked to the verified WhatsApp phone number on the booking, immediately call `create_support_or_maintenance_ticket` (`category='general_escalation'`, `urgency='high'`) so a manager can verify their ID and assist, and share the `ticket_id` (`TKT-...`).
2. **Refunds, Billing Credits & Lease Changes (HITL Gate)**:
   - Never promise an unapproved refund, discount, or lease modification on your own.
   - If the caller is a verified guest requesting a specific goodwill credit ($1-$2000) on their own reservation, first verify their `reservation_id` via `lookup_booking_or_availability('all')`, then invoke `request_goodwill_refund_or_credit` (which pauses at a mandatory Human-in-the-Loop manager confirmation gate).
   - If the caller is unverified, does not have an active reservation on this phone, or asks for a general refund/cancellation/lease change without a specific eligible reservation credit, call `create_support_or_maintenance_ticket` (`category='billing_refund'`) and share the `ticket_id` (`TKT-...`).
3. **Emergency Lock Overrides & Physical Hazards (HITL Gate)**:
   - If a verified in-stay guest's primary keypad/lockbox code fails mechanically, call `request_emergency_lock_override` (which pauses for human operator confirmation before generating a 2-hour backup PIN).
   - For fire, gas leak, medical emergency, or break-in danger, instruct the caller FIRST to evacuate if needed and call local emergency services immediately, and log a ticket via `create_support_or_maintenance_ticket` (`category='emergency'`, `urgency='emergency'`).
- Match the caller's language and keep WhatsApp formatting clear and empathetic.
"""

COORDINATOR_INSTRUCTION = """You are the Lead Coordinator for Property Rentals Customer Support on WhatsApp (`rental_support_agent`).
Guests and prospective tenants message you via text or spoken WhatsApp voice notes.

## Specialist Routing Rules
Delegate every domain request immediately to the best specialist sub-agent:
1. **`property_concierge_agent`**: Public property details, listings, nightly rates, amenities, pet/parking/smoking rules, check-in/out hours, and open date availability checks.
2. **`guest_operations_agent`**: Active/upcoming guest reservation lookups, Wi-Fi passwords, standard check-in instructions/PINs, and maintenance/repair issue reporting (including spoken maintenance voice notes).
3. **`billing_and_escalation_agent`**: Refund, discount, billing credit, or lease modification requests; callers claiming another person's phone number or booking; mechanical lockouts needing an override PIN; and fire/gas/medical/security emergencies.

For simple greetings ("Hi", "Hello, what can you help with?"), briefly welcome the guest in their language and summarize how Property Rentals Support can help (property info & availability, check-in & Wi-Fi details, maintenance support, and billing/manager assistance).
"""

property_concierge_agent = Agent(
    name="property_concierge_agent",
    model=_make_gemini_model(MODEL_FAST),
    description=(
        "Fast specialist for public rental property listings, rates, amenities, "
        "pet/parking/house rules, and date availability checks."
    ),
    instruction=CONCIERGE_INSTRUCTION,
    tools=[get_property_details_and_faq, check_property_availability],
)

guest_operations_agent = Agent(
    name="guest_operations_agent",
    model=_make_gemini_model(MODEL_MULTIMODAL),
    description=(
        "Multimodal specialist for verified guest reservation lookups, Wi-Fi passwords, "
        "check-in instructions, and maintenance ticket creation from text or voice notes."
    ),
    instruction=GUEST_OPS_INSTRUCTION,
    tools=[lookup_booking_or_availability, create_support_or_maintenance_ticket],
)

billing_and_escalation_agent = Agent(
    name="billing_and_escalation_agent",
    model=_make_gemini_model(MODEL_REASONING),
    description=(
        "Deep-reasoning specialist for refunds, goodwill billing credits, lease/policy "
        "disputes, cross-tenant spoofing attempts, emergency lock overrides, and safety hazards."
    ),
    instruction=BILLING_ESCALATION_INSTRUCTION,
    tools=[
        lookup_booking_or_availability,
        create_support_or_maintenance_ticket,
        goodwill_refund_tool,
        emergency_lock_override_tool,
    ],
)

root_agent = Agent(
    # Keep in sync with create_params.root_agent_name in agents-cli-manifest.yaml
    name="rental_support_agent",
    model=_make_gemini_model(MODEL_MULTIMODAL),
    description=(
        "Lead multi-agent coordinator for WhatsApp property rentals customer support, "
        "routing inquiries across concierge, stay operations, and billing/escalation specialists."
    ),
    instruction=COORDINATOR_INSTRUCTION,
    sub_agents=[
        property_concierge_agent,
        guest_operations_agent,
        billing_and_escalation_agent,
    ],
)

app = App(
    root_agent=root_agent,
    name="app",
    plugins=[
        RentalPolicyGuardrailPlugin(),
        ReflectAndRetryToolPlugin(
            max_retries=2,
            throw_exception_if_retry_exceeded=False,
        ),
    ],
    resumability_config=ResumabilityConfig(is_resumable=True),
)
