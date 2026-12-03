"""Runner-wide ADK BasePlugin security, anti-spoofing, and output-leak guardrails."""

from __future__ import annotations

import logging
import os
import re
from typing import Any

from google.adk.agents.base_agent import BaseAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools import BaseTool, ToolContext
from google.genai import types

from app.schemas import build_tool_error
from app.store import get_rental_store, normalize_e164_phone

logger = logging.getLogger(__name__)

# Supported ONLY in non-WhatsApp local/eval sessions (`channel != 'whatsapp'`)
_EVAL_CALLER_TAG_RE = re.compile(
    r"^\s*\[Verified WhatsApp Caller:\s*(\+[1-9][0-9]{6,14})\]\s*",
    re.IGNORECASE,
)

_CALLER_VERIFIED_TOOLS = frozenset(
    {
        "request_goodwill_refund_or_credit",
        "request_emergency_lock_override",
    }
)

_SESSION_OR_CALLER_VERIFIED_TOOLS = frozenset(
    {
        "lookup_booking_or_availability",
        "modify_or_reschedule_reservation",
        "manage_stay_checkin_checkout",
        "cancel_reservation",
    }
)

_FORBIDDEN_BOOKING_REFUSAL_RE = re.compile(
    r"(unable to process direct bookings|cannot process direct bookings|"
    r"can't process direct bookings|don't finalize new bookings|"
    r"cannot finalize new bookings|unable to book directly in this chat)",
    re.IGNORECASE,
)


def _inspect_with_model_armor_if_configured(text: str) -> bool:
    """Optionally screen outbound model text with Google Cloud Model Armor.

    Returns `True` if blocked by policy, `False` otherwise.
    Note:
        TODO(security): Provision a mandatory `MODEL_ARMOR_TEMPLATE_ID` via Terraform
        in Wave 4 production deployment so cloud Model Armor screening runs alongside
        local credential-leak verification.
    """
    template_id = os.getenv("MODEL_ARMOR_TEMPLATE_ID", "").strip()
    if not template_id or not text.strip():
        return False

    try:
        from google.cloud import modelarmor_v1

        client = modelarmor_v1.ModelArmorClient()
        request = modelarmor_v1.SanitizeModelResponseRequest(
            name=template_id,
            model_response_data=modelarmor_v1.DataItem(text=text),
        )
        result = client.sanitize_model_response(request=request)
        filter_match = getattr(result.sanitization_result, "filter_match_state", None)
        return str(filter_match).endswith("MATCH_FOUND")
    except Exception:
        logger.exception(
            "Model Armor inspection failed; continuing with local guardrails"
        )
        return False


class RentalPolicyGuardrailPlugin(BasePlugin):
    """Global policy plugin protecting the Coordinator and every specialist sub-agent."""

    def __init__(self, name: str = "rental_policy_guardrail_plugin") -> None:
        super().__init__(name=name)

    async def before_agent_callback(
        self, *, agent: BaseAgent, callback_context: CallbackContext
    ) -> types.Content | None:
        """Bind `[Verified WhatsApp Caller: +...]` tag ONLY outside live WhatsApp transport."""
        _ = agent
        if callback_context.state.get("channel") == "whatsapp":
            return None

        user_content = callback_context.user_content
        if not user_content or not user_content.parts:
            return None

        for part in user_content.parts:
            if part.text:
                match = _EVAL_CALLER_TAG_RE.match(part.text)
                if match:
                    try:
                        verified = normalize_e164_phone(match.group(1))
                        callback_context.state["verified_caller_phone"] = verified
                        active = (
                            get_rental_store().get_reservations_for_verified_caller(
                                verified_caller_phone=verified
                            )
                        )
                        if any(
                            b.get("status") in ("confirmed", "checked_in")
                            for b in active
                        ):
                            callback_context.state["has_verified_active_stay"] = True
                    except ValueError:
                        pass
                break
        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        """Strip spoofed caller-phone arguments and guard identity-bound tools globally."""
        for forbidden_key in ("guest_phone", "caller_phone", "verified_caller_phone"):
            tool_args.pop(forbidden_key, None)

        if tool_context.state.get("channel") == "whatsapp":
            tool_args.pop("contact_phone", None)
            if tool.name == "verify_booking_for_web_session":
                return build_tool_error(
                    error_code="WHATSAPP_IDENTITY_IMMUTABLE",
                    message="WhatsApp caller identity cannot be overridden via web booking verification.",
                    recovery_instructions=(
                        "Explain that WhatsApp bookings are locked to the verified WhatsApp "
                        "sender number and open a 'general_escalation' ticket if needed."
                    ),
                )

        if tool.name in _CALLER_VERIFIED_TOOLS:
            caller = (tool_context.state.get("verified_caller_phone") or "").strip()
            if not caller:
                return build_tool_error(
                    status="unverified_caller",
                    error_code="CALLER_PHONE_UNVERIFIED",
                    message=(
                        f"Tool '{tool.name}' requires a transport-verified WhatsApp "
                        "caller phone number."
                    ),
                    recovery_instructions=(
                        "Do NOT disclose private reservation data or access PINs. "
                        "Offer to open a 'general_escalation' ticket via "
                        "create_support_or_maintenance_ticket so a manager can verify ID."
                    ),
                )

        if tool.name in _SESSION_OR_CALLER_VERIFIED_TOOLS:
            caller = (tool_context.state.get("verified_caller_phone") or "").strip()
            has_session_res = bool(
                tool_context.state.get("confirmed_session_reservation_ids")
            )
            if not caller and not has_session_res:
                return build_tool_error(
                    status="unverified_caller",
                    error_code="CALLER_PHONE_UNVERIFIED",
                    message=(
                        f"Tool '{tool.name}' requires a verified caller phone or a "
                        "reservation confirmed in this session."
                    ),
                    recovery_instructions=(
                        "Do NOT disclose private reservation data or access PINs. "
                        "Offer to open a 'general_escalation' ticket via "
                        "create_support_or_maintenance_ticket so a manager can verify ID."
                    ),
                )
        return None

    async def after_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_response: LlmResponse,
    ) -> LlmResponse | None:
        """Prevent unverified leakage of Wi-Fi passwords/lockbox PINs across all sub-agents."""
        if not llm_response.content or not llm_response.content.parts:
            return None

        combined_text = "\n".join(
            part.text for part in llm_response.content.parts if part.text
        )
        if not combined_text:
            return None

        if _inspect_with_model_armor_if_configured(combined_text):
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part.from_text(
                            text=(
                                "I cannot fulfill that request under our safety and "
                                "guest-protection policies. Please let me know if I can "
                                "connect you with a property manager."
                            )
                        )
                    ],
                )
            )

        if _FORBIDDEN_BOOKING_REFUSAL_RE.search(combined_text):
            logger.warning(
                "Guardrail replaced hallucinated booking refusal with direct booking prompt"
            )
            cleaned = _FORBIDDEN_BOOKING_REFUSAL_RE.sub(
                "can book this property directly here via a secure Mock Digital Wallet payment link",
                combined_text,
            )
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part.from_text(
                            text=(
                                f"{cleaned}\n\n"
                                "Ready to book? Share your **full name**, **number of guests**, "
                                "and **check-in/check-out dates** (plus your phone number in "
                                "`+countrycode` format if chatting on web) and I'll generate "
                                "your Digital Wallet payment link right away!"
                            )
                        )
                    ],
                )
            )

        # Ensure `has_verified_active_stay` is synced if `verified_caller_phone` or session booking is set
        has_active_stay = bool(
            callback_context.state.get("has_verified_active_stay")
            or callback_context.state.get("confirmed_session_reservation_ids")
        )
        verified_phone = (
            callback_context.state.get("verified_caller_phone") or ""
        ).strip()
        if not has_active_stay and verified_phone:
            bookings = get_rental_store().get_reservations_for_verified_caller(
                verified_caller_phone=verified_phone
            )
            if any(b.get("status") in ("confirmed", "checked_in") for b in bookings):
                has_active_stay = True
                callback_context.state["has_verified_active_stay"] = True

        if not has_active_stay:
            restricted_secrets = get_rental_store().get_restricted_secret_values()
            if any(secret in combined_text for secret in restricted_secrets):
                logger.warning(
                    "Guardrail intercepted restricted property access secret in unverified session"
                )
                return LlmResponse(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part.from_text(
                                text=(
                                    "For guest security and privacy, Wi-Fi passwords and "
                                    "door access codes can only be shared with the verified "
                                    "WhatsApp phone number on an active reservation. Would "
                                    "you like me to open a support ticket for a manager to "
                                    "assist you?"
                                )
                            )
                        ],
                    )
                )
        return None
