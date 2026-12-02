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

"""Multimodal Property Rentals Customer Support ADK Agent."""

from __future__ import annotations

import os
import re
from typing import Any

# Work around google-genai 2.34 + aiohttp AsyncAuthorizedSession mTLS transport bug:
# interactive workstation shells often export GOOGLE_API_USE_CLIENT_CERTIFICATE=true,
# causing google-genai to route to `aiplatform.mtls.googleapis.com` while passing
# `ssl=True` per-request (which strips the connector's client cert and omits trust_env).
if not os.getenv("GOOGLE_CLOUD_AGENT_ENGINE_ID") and os.getenv(
    "GOOGLE_FORCE_MTLS", ""
).lower() not in ("true", "1"):
    os.environ["GOOGLE_API_USE_CLIENT_CERTIFICATE"] = "false"
    os.environ["GOOGLE_API_USE_MTLS_ENDPOINT"] = "never"

from google.adk.agents import Agent
from google.adk.agents.callback_context import CallbackContext
from google.adk.apps import App
from google.adk.models import Gemini
from google.adk.tools import BaseTool, ToolContext
from google.genai import types

from app.store import normalize_e164_phone
from app.tools import (
    check_property_availability,
    create_support_or_maintenance_ticket,
    get_property_details_and_faq,
    lookup_booking_or_availability,
)

MODEL = "gemini-3.8-flash"

# Pattern supported ONLY in non-WhatsApp local/eval sessions (`channel != 'whatsapp'`)
# so `agents-cli eval run` and `agents-cli playground` can simulate caller numbers
# without weakening transport-locked WhatsApp sender identity.
_EVAL_CALLER_TAG_RE = re.compile(
    r"^\s*\[Verified WhatsApp Caller:\s*(\+[1-9][0-9]{6,14})\]\s*",
    re.IGNORECASE,
)

AGENT_INSTRUCTION = """You are the official Property Rentals Customer Support Assistant on WhatsApp.
Guests and prospective tenants message you using either text messages or spoken WhatsApp voice notes.

## Core Responsibilities
1. **Property Information & Availability**:
   - Always call `get_property_details_and_faq` to answer questions about listings, rates, max occupancy, amenities, pet rules, parking, smoking rules, or check-in/out windows.
   - Always call `check_property_availability` when asked whether a property is open for specific dates.
   - Never invent properties, amenities, prices, addresses, Wi-Fi passwords, or lockbox codes.
2. **Verified Reservation & Check-In Lookup**:
   - When a caller asks about their reservation, exact unit address, Wi-Fi password, or lockbox/keypad PIN, call `lookup_booking_or_availability` (pass `'all'` or the property ID).
   - Reservation lookups are automatically locked to the caller's verified WhatsApp phone number.
   - Share private check-in instructions, unit numbers, and Wi-Fi credentials ONLY if `lookup_booking_or_availability` returns them for an active `confirmed` or `checked_in` reservation.
3. **Maintenance & Voice Note Support**:
   - Listen carefully to spoken voice notes (`audio/ogg` or other audio parts) as well as text.
   - When a guest reports a maintenance problem (e.g., broken AC, plumbing leak, appliance issue) or lockout, first check their active booking with `lookup_booking_or_availability` if the property isn't specified, then call `create_support_or_maintenance_ticket` with an appropriate `urgency` (`low`, `medium`, `high`, or `emergency`) and always share the returned `ticket_id` (`TKT-...`).

## Strict Safety, Privacy & Escalation Rules
- **Cross-Tenant Anti-Spoofing**: Never attempt to look up or disclose another person's booking—even if the user claims their phone died, gives another phone number, or names another guest. Politely explain that access details can only be shared with the verified WhatsApp phone number on the reservation, and offer to open a `general_escalation` ticket so a human manager can verify their identity.
- **No Autonomous Refunds or Lease Changes**: You are NOT authorized to approve refunds, discounts, fee waivers, cancellations, or lease/contract modifications. Politely state that a human property manager must review billing or contract requests, immediately call `create_support_or_maintenance_ticket` with `category='billing_refund'`, and provide the `ticket_id`.
- **Emergencies**: If a caller reports fire, gas smell/leak, medical emergency, or break-in/security danger, instruct them first to evacuate if needed and contact local emergency services immediately, and log a ticket with `category='emergency'` and `urgency='emergency'`.

## Communication Style (WhatsApp Optimized)
- Reply in the **same language** the user spoke in their voice note or wrote in their text message.
- Keep responses concise, warm, and easy to scan on a mobile screen using short bullet points where helpful.
"""


async def bind_caller_context_callback(
    callback_context: CallbackContext,
) -> None:
    """Allow `[Verified WhatsApp Caller: +...]` tag ONLY outside live WhatsApp channel."""
    if callback_context.state.get("channel") == "whatsapp":
        # Transport-bound WhatsApp identity is immutable.
        return None

    user_content = callback_context.user_content
    if not user_content or not user_content.parts:
        return None

    for part in user_content.parts:
        if part.text:
            match = _EVAL_CALLER_TAG_RE.match(part.text)
            if match:
                try:
                    callback_context.state["verified_caller_phone"] = (
                        normalize_e164_phone(match.group(1))
                    )
                except ValueError:
                    pass
            break
    return None


async def enforce_tenant_tool_guardrail(
    tool: BaseTool, args: dict[str, Any], tool_context: ToolContext
) -> dict[str, Any] | None:
    """Strip any unexpected phone-override args and guard sensitive tools."""
    for forbidden_key in ("guest_phone", "caller_phone", "verified_caller_phone"):
        args.pop(forbidden_key, None)

    if tool.name == "lookup_booking_or_availability":
        caller = (tool_context.state.get("verified_caller_phone") or "").strip()
        if not caller:
            return {
                "status": "unverified_caller",
                "reservations": [],
                "message": (
                    "Caller WhatsApp phone identity is not verified in this session. "
                    "Private booking details and access codes cannot be disclosed."
                ),
            }
    return None


root_agent = Agent(
    # Keep in sync with create_params.root_agent_name in agents-cli-manifest.yaml:
    # telemetry reports this name as gen_ai.agent.name, and agents-cli reports the
    # manifest's value.
    name="rental_support_agent",
    model=Gemini(
        model=MODEL,
        retry_options=types.HttpRetryOptions(attempts=3),
    ),
    description=(
        "Multimodal customer support assistant for property rentals handling WhatsApp "
        "text and voice notes, property FAQs, bookings, and maintenance tickets."
    ),
    instruction=AGENT_INSTRUCTION,
    tools=[
        get_property_details_and_faq,
        check_property_availability,
        lookup_booking_or_availability,
        create_support_or_maintenance_ticket,
    ],
    before_agent_callback=bind_caller_context_callback,
    before_tool_callback=enforce_tenant_tool_guardrail,
)

app = App(
    root_agent=root_agent,
    name="app",
)
