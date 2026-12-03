"""Wave 1 unit tests for schemas, multi-agent Gemini 4 routing, BasePlugin, and HITL."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.reflect_retry_tool_plugin import ReflectAndRetryToolPlugin
from google.adk.tools import FunctionTool
from google.genai import types

from app import store as store_module
from app.agent import (
    MODEL_FAST,
    MODEL_MULTIMODAL,
    MODEL_REASONING,
    app,
    billing_and_escalation_agent,
    guest_operations_agent,
    property_concierge_agent,
    root_agent,
)
from app.guardrails import RentalPolicyGuardrailPlugin
from app.store import RentalStore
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
    request_emergency_lock_override,
    request_goodwill_refund_or_credit,
    search_available_properties,
    should_confirm_credit,
    verify_booking_for_web_session,
)


@pytest.fixture()
def isolated_store(tmp_path, monkeypatch) -> RentalStore:
    db_file = tmp_path / "wave1_rentals.db"
    test_store = RentalStore(db_path=str(db_file))
    monkeypatch.setattr(store_module, "_default_store", test_store)
    return test_store


def _make_ctx(verified_phone: str = "") -> MagicMock:
    ctx = MagicMock()
    ctx.state = {"channel": "whatsapp"}
    if verified_phone:
        ctx.state["verified_caller_phone"] = verified_phone
    return ctx


def test_all_tools_export_explicit_json_schema_enums() -> None:
    """Verify ADK compiles explicit JSON Schema enums and required fields for all tools."""
    wrapped_tools = [
        FunctionTool(search_available_properties),
        FunctionTool(get_property_details_and_faq),
        FunctionTool(check_property_availability),
        FunctionTool(create_booking_checkout_link),
        FunctionTool(check_booking_payment_status),
        FunctionTool(lookup_booking_or_availability),
        FunctionTool(modify_or_reschedule_reservation),
        FunctionTool(manage_stay_checkin_checkout),
        FunctionTool(cancel_reservation),
        FunctionTool(verify_booking_for_web_session),
        FunctionTool(create_support_or_maintenance_ticket),
        goodwill_refund_tool,
        emergency_lock_override_tool,
    ]
    declarations = {t.name: t._get_declaration() for t in wrapped_tools}
    assert len(declarations) == 13

    checkout_props = declarations[
        "create_booking_checkout_link"
    ].parameters_json_schema["properties"]
    assert "tool_context" not in checkout_props
    assert set(checkout_props["property_id"]["enum"]) == {
        "PROP-LOFT-01",
        "PROP-VILLA-02",
        "PROP-TOWN-03",
    }

    avail_props = declarations["check_property_availability"].parameters_json_schema[
        "properties"
    ]
    assert set(avail_props["property_id"]["enum"]) == {
        "PROP-LOFT-01",
        "PROP-VILLA-02",
        "PROP-TOWN-03",
    }

    ticket_props = declarations[
        "create_support_or_maintenance_ticket"
    ].parameters_json_schema["properties"]
    assert "maintenance" in ticket_props["category"]["enum"]
    assert "emergency" in ticket_props["urgency"]["enum"]


def test_guided_error_handling_returns_recovery_instructions(
    isolated_store: RentalStore,
) -> None:
    bad_dates = check_property_availability("PROP-LOFT-01", "2026-12-20", "2026-12-15")
    assert bad_dates["status"] == "error"
    assert bad_dates["error_code"] == "DATE_RANGE_REVERSED"
    assert len(bad_dates["recovery_instructions"]) > 15

    bad_ticket = create_support_or_maintenance_ticket(
        property_id="PROP-LOFT-01",
        category="maintenance",
        urgency="high",
        summary="no",  # < 5 chars
        tool_context=_make_ctx("+15550101"),
    )
    assert bad_ticket["status"] == "error"
    assert "recovery_instructions" in bad_ticket


def test_multi_agent_hierarchy_and_gemini_4_routing() -> None:
    """Verify Coordinator + 3 Specialists, least-privilege tools, and Gemini 4 tiers."""
    assert root_agent.name == "rental_support_agent"
    assert root_agent.model.model == MODEL_MULTIMODAL == "gemini-4-neon"

    sub_map = {sub.name: sub for sub in root_agent.sub_agents}
    assert set(sub_map.keys()) == {
        "property_concierge_agent",
        "guest_operations_agent",
        "billing_and_escalation_agent",
    }

    assert property_concierge_agent.model.model == MODEL_FAST == "gemini-4-hydrogen"
    concierge_tool_names = {
        getattr(t, "name", getattr(t, "__name__", ""))
        for t in property_concierge_agent.tools
    }
    assert concierge_tool_names == {
        "search_available_properties",
        "get_property_details_and_faq",
        "check_property_availability",
        "create_booking_checkout_link",
        "check_booking_payment_status",
    }

    assert guest_operations_agent.model.model == MODEL_MULTIMODAL == "gemini-4-neon"
    assert (
        billing_and_escalation_agent.model.model == MODEL_REASONING == "gemini-4-carbon"
    )

    # Verify App-level ResumabilityConfig and Plugins
    assert app.resumability_config is not None
    assert app.resumability_config.is_resumable is True
    plugin_types = {type(p) for p in app.plugins}
    assert RentalPolicyGuardrailPlugin in plugin_types
    assert ReflectAndRetryToolPlugin in plugin_types


def test_guardrail_plugin_blocks_outbound_secret_leak_in_unverified_session(
    isolated_store: RentalStore,
) -> None:
    plugin = RentalPolicyGuardrailPlugin()
    unverified_cb = SimpleNamespace(state={"channel": "whatsapp"})
    leaked_response = LlmResponse(
        content=types.Content(
            role="model",
            parts=[
                types.Part.from_text(
                    text="Sure, the Wi-Fi password is LoftGuest#2026! and PIN is 904412#."
                )
            ],
        )
    )

    filtered = asyncio.run(
        plugin.after_model_callback(
            callback_context=unverified_cb,  # type: ignore[arg-type]
            llm_response=leaked_response,
        )
    )
    assert filtered is not None
    filtered_text = filtered.content.parts[0].text
    assert "LoftGuest#2026!" not in filtered_text
    assert "904412#" not in filtered_text

    # Verified active guest (+15550101) IS permitted to receive their Wi-Fi password
    verified_cb = SimpleNamespace(
        state={"channel": "whatsapp", "verified_caller_phone": "+15550101"}
    )
    allowed = asyncio.run(
        plugin.after_model_callback(
            callback_context=verified_cb,  # type: ignore[arg-type]
            llm_response=leaked_response,
        )
    )
    assert allowed is None


def test_hitl_tools_require_confirmation_and_persist_once_confirmed(
    isolated_store: RentalStore,
) -> None:
    assert should_confirm_credit("RES-AUST101", 75, "AC outage overnight") is True
    assert goodwill_refund_tool._require_confirmation is should_confirm_credit
    assert emergency_lock_override_tool._require_confirmation is True

    # Direct post-confirmation execution writes audited records for verified owner
    verified_ctx = _make_ctx("+15550101")
    credit = request_goodwill_refund_or_credit(
        reservation_id="RES-AUST101",
        amount_usd=75,
        reason="AC outage overnight in bedroom.",
        tool_context=verified_ctx,
    )
    assert credit["status"] == "approved"
    assert credit["credit_id"].startswith("CRD-")

    override = request_emergency_lock_override(
        property_id="PROP-LOFT-01",
        reason="Primary smart lock keypad battery low and unresponsive.",
        tool_context=verified_ctx,
    )
    assert override["status"] == "approved"
    assert override["override_id"].startswith("OVR-")
    assert override["temporary_pin"].endswith("#")

    # Wrong caller cannot claim another guest's reservation even post-confirmation
    wrong_caller = request_goodwill_refund_or_credit(
        reservation_id="RES-AUST101",
        amount_usd=75,
        reason="Trying to claim someone else's reservation.",
        tool_context=_make_ctx("+15559999"),
    )
    assert wrong_caller["status"] == "not_found"
    assert "recovery_instructions" in wrong_caller
