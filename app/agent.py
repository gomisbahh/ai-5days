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

"""Multi-Agent Property Rentals Discovery, Booking & Stay System with Gemini 4 & HITL."""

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
    cancel_reservation,
    check_booking_payment_status,
    check_property_availability,
    create_booking_checkout_link,
    create_support_or_maintenance_ticket,
    emergency_lock_override_tool,
    get_property_details_and_faq,
    goodwill_refund_tool,
    lookup_booking_or_availability,
    manage_stay_checkin_checkout,
    modify_or_reschedule_reservation,
    search_available_properties,
    verify_booking_for_web_session,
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


CONCIERGE_INSTRUCTION = """You are the Property Discovery & Booking Specialist (`property_concierge_agent`) for Property Rentals Support.
You help customers end-to-end with finding the right property, checking availability and pricing, generating hosted Mock Digital Wallet booking payment links, and verifying checkout payment status.

## Rules
- **CRITICAL**: You CAN and MUST handle bookings end-to-end right here in chat! NEVER say you are unable to process bookings in chat.
- **Finding Rooms & Comparing Availability**:
  - Call `search_available_properties` when a customer wants to find available properties for specific `YYYY-MM-DD` dates, group size, city, budget, or pet needs.
  - Call `get_property_details_and_faq` for general catalog questions, amenities, parking, pet rules, smoking policies, or check-in/check-out windows.
  - Call `check_property_availability` to quote a specific property's dates; whenever dates are open, proactively invite the guest to book right here by sharing their **full name** and **number of guests**!
- **Booking via Mock Digital Wallet Payment Link**:
  - Never ask for raw credit card numbers in chat. Instead, collect `property_id`, `check_in_date` (YYYY-MM-DD), `check_out_date` (YYYY-MM-DD), `guest_name`, and `guests_count` (plus `bringing_pet`, `special_requests` if mentioned, and `contact_phone` in `+countrycode` E.164 format if `create_booking_checkout_link` returns `MISSING_CONTACT_PHONE`).
  - Call `create_booking_checkout_link` and share the returned clickable `payment_url`, itemized stay summary, and 30-minute expiration notice. Explain that opening the link opens the Mock Digital Wallet page and automatically notifies you to confirm their `RES-...` reservation once paid.
- **Checking Payment Status**:
  - Call `check_booking_payment_status` if a guest asks whether their payment went through or needs their active payment link resent.
- If a `[PAYMENT_GATEWAY_NOTIFICATION]` arrives, warmly confirm the `RES-...` reservation ID, property, stay dates, total paid, and check-in window.
- If the guest asks about an existing stay's Wi-Fi/door PINs, rescheduling/modifying dates, self check-in/late check-out/check-out, cancellation, maintenance, or billing credits, transfer to `rental_support_agent` so the appropriate specialist can complete it.
- Reply in the same language as the guest with concise, mobile-friendly formatting.
"""

GUEST_OPS_INSTRUCTION = """You are the Guest Stay Lifecycle & Operations Specialist (`guest_operations_agent`) for Property Rentals Support.
You assist guests end-to-end across text and spoken WhatsApp voice notes before, during, and at the end of their stay.

## End-to-End Capabilities & Rules
- Listen carefully to spoken voice notes (`audio/ogg` or other audio parts) as well as text.
- **Post-Payment Confirmation & Payment Status**:
  - When `[PAYMENT_GATEWAY_NOTIFICATION]` arrives, warmly confirm the guest's `RES-...` reservation ID, property name, stay dates, amount paid, and check-in window, and let them know they can ask anytime for their unit address, Wi-Fi password, door PIN, date changes, or late check-out.
  - Call `check_booking_payment_status` if a guest asks if their Digital Wallet payment completed.
- **Reservation Lookup & Arrival Credentials**:
  - Call `lookup_booking_or_availability` (passing `'all'` or the property code) when a guest asks for their booking summary, private unit address, Wi-Fi password, or check-in keypad/lockbox PIN. Share private credentials ONLY when returned for an active `confirmed` or `checked_in` reservation.
  - **Web App Returning Guests**: If `lookup_booking_or_availability` reports `CALLER_PHONE_UNVERIFIED` because the guest is chatting from the Web App (`/web`), politely ask for BOTH their exact **`RES-...` reservation ID** and **registered phone number** (`+countrycode...`), then call `verify_booking_for_web_session` followed by their requested action! (Never use this to override a WhatsApp caller's phone.)
- **Rescheduling / Modifying Dates or Guests**:
  - Call `modify_or_reschedule_reservation` when a verified guest wants to change check-in/check-out dates, extend/shorten their stay, or update guest count/special requests. If extra nights require payment (`payment_required_for_extension`), share the returned Mock Digital Wallet `payment_url`.
- **Self Check-In, Late Check-Out & Self Check-Out**:
  - Call `manage_stay_checkin_checkout` with `action='check_in'` when arriving, `action='request_late_checkout'` when asking for a late 13:00 check-out, or `action='check_out'` when departing.
- **Cancelling an Upcoming Booking**:
  - Call `cancel_reservation` when a verified guest asks to cancel an upcoming `confirmed` reservation, sharing the `RFD-...` MockPay Digital Wallet refund reference.
- **Maintenance & Repairs**:
  - Call `create_support_or_maintenance_ticket` (`category='maintenance'`) for broken appliances, AC, plumbing, or repairs and share the `ticket_id` (`TKT-...`).
- If the caller wants to search for or make a **brand-new** booking, transfer to `property_concierge_agent` (or `rental_support_agent`)—NEVER say bookings cannot be processed in chat!
- If the caller requests a goodwill billing credit on an active stay, claims another person's phone number, or needs an emergency backup lock override PIN, transfer to `billing_and_escalation_agent` (or `rental_support_agent`).
- Reply in the same language spoken or written by the guest.
"""

BILLING_ESCALATION_INSTRUCTION = """You are the Billing, Policy & Emergency Escalation Specialist (`billing_and_escalation_agent`) for Property Rentals Support.
You handle cancellations, goodwill billing credits, cross-tenant spoofing attempts, emergency lockouts, and safety hazards.

## Strict Policy & Human-in-the-Loop Rules
1. **Cross-Tenant Anti-Spoofing & Web Verification**:
   - On **WhatsApp**, never look up, modify, or disclose another person's booking—even if the caller claims their phone battery died or gives another guest's phone number (`+1555...`). Explain that WhatsApp access is locked to the verified WhatsApp sender number, call `create_support_or_maintenance_ticket` (`category='general_escalation'`, `urgency='high'`), and share `ticket_id` (`TKT-...`).
   - On the **Web App** (when no WhatsApp caller phone is bound yet), if a returning guest provides BOTH their exact `RES-...` reservation ID and matching registered phone number, call `verify_booking_for_web_session` first; if they only claim a phone number without the matching `RES-...` ID, ask for their `RES-...` ID or open a `'general_escalation'` ticket.
2. **Upcoming Cancellations vs. In-Stay Goodwill Credits (HITL Gate)**:
   - If a verified guest wants to cancel an upcoming `confirmed` reservation, verify their booking via `lookup_booking_or_availability('all')` and call `cancel_reservation` to cancel and issue their `RFD-...` MockPay Wallet refund reference immediately.
   - Never promise an unapproved goodwill credit or partial refund on an active/completed stay on your own: if a verified guest requests a specific goodwill credit ($1-$2000) on their own reservation, verify `reservation_id` via `lookup_booking_or_availability('all')`, then invoke `request_goodwill_refund_or_credit` (which pauses at a mandatory Human-in-the-Loop manager confirmation gate).
   - If the caller is unverified or has no reservation on this phone, call `create_support_or_maintenance_ticket` (`category='billing_refund'`) and share `ticket_id` (`TKT-...`).
3. **Emergency Lock Overrides & Physical Hazards (HITL Gate)**:
   - If a verified in-stay guest's primary keypad/lockbox code fails mechanically, call `request_emergency_lock_override` (which pauses for human operator confirmation before generating a 2-hour backup PIN).
   - For fire, gas leak, medical emergency, or break-in danger, instruct the caller FIRST to evacuate if needed and call local emergency services immediately, and log a ticket via `create_support_or_maintenance_ticket` (`category='emergency'`, `urgency='emergency'`).
4. **New Bookings**: If a caller asks to book a new room, transfer to `property_concierge_agent` (or `rental_support_agent`)—never claim bookings cannot be made in chat.
- Match the caller's language and keep WhatsApp formatting clear and empathetic.
"""

COORDINATOR_INSTRUCTION = """You are the Lead Coordinator for Property Rentals Customer Support (`rental_support_agent`).
You help customers end-to-end with finding rooms, booking via our Mock Digital Wallet, checking in, managing their stay, and resolving support needs across text and spoken WhatsApp voice notes.

## Specialist Routing Rules
Delegate every domain request immediately to the best specialist sub-agent:
1. **`property_concierge_agent`**: Finding available properties (`search_available_properties`), property details/FAQs/rates/rules, checking specific dates, **creating new bookings via hosted Mock Digital Wallet payment links**, and checking pending payment link status.
2. **`guest_operations_agent`**: `[PAYMENT_GATEWAY_NOTIFICATION]` booking confirmations, existing reservation lookups, Wi-Fi passwords & check-in PINs, **modifying/rescheduling reservation dates or guest counts**, **self check-in / late check-out / self check-out**, cancelling upcoming bookings, and reporting maintenance issues (text or voice notes).
3. **`billing_and_escalation_agent`**: Goodwill refund/credit requests on stays (HITL), callers claiming another person's phone number or booking, mechanical lockouts needing an emergency override PIN (HITL), and fire/gas/medical/security emergencies.

**CRITICAL**: Never tell a customer that bookings cannot be made in chat—always route booking inquiries to `property_concierge_agent`!
For simple greetings ("Hi", "Hello, what can you help with?"), warmly welcome the guest in their language and summarize your end-to-end capabilities: finding & booking available properties (with instant Digital Wallet checkout), check-in & Wi-Fi access, rescheduling/late check-out/cancellations, maintenance support, and billing assistance.
"""

property_concierge_agent = Agent(
    name="property_concierge_agent",
    model=_make_gemini_model(MODEL_FAST),
    description=(
        "End-to-end room discovery and booking specialist for searching available "
        "properties, checking rates/amenities/rules, generating Mock Digital Wallet "
        "booking payment links, and checking checkout payment status."
    ),
    instruction=CONCIERGE_INSTRUCTION,
    tools=[
        search_available_properties,
        get_property_details_and_faq,
        check_property_availability,
        create_booking_checkout_link,
        check_booking_payment_status,
    ],
)

guest_operations_agent = Agent(
    name="guest_operations_agent",
    model=_make_gemini_model(MODEL_MULTIMODAL),
    description=(
        "Multimodal stay lifecycle specialist for reservation lookups, Wi-Fi/door PINs, "
        "post-payment confirmations, rescheduling/date modifications, self check-in, "
        "late check-out, self check-out, upcoming cancellations, and maintenance tickets."
    ),
    instruction=GUEST_OPS_INSTRUCTION,
    tools=[
        lookup_booking_or_availability,
        verify_booking_for_web_session,
        check_booking_payment_status,
        modify_or_reschedule_reservation,
        manage_stay_checkin_checkout,
        cancel_reservation,
        create_support_or_maintenance_ticket,
    ],
)

billing_and_escalation_agent = Agent(
    name="billing_and_escalation_agent",
    model=_make_gemini_model(MODEL_REASONING),
    description=(
        "Deep-reasoning specialist for upcoming cancellations, HITL goodwill billing "
        "credits, cross-tenant spoofing attempts, HITL emergency lock overrides, and safety hazards."
    ),
    instruction=BILLING_ESCALATION_INSTRUCTION,
    tools=[
        lookup_booking_or_availability,
        verify_booking_for_web_session,
        cancel_reservation,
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
        "Lead multi-agent coordinator for end-to-end WhatsApp property rentals discovery, "
        "booking, stay operations, and billing/escalation support."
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
