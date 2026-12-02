"""Schema-constrained ADK domain tools and Human-in-the-Loop gates for rental support."""

from __future__ import annotations

from typing import Any

from google.adk.tools import FunctionTool, ToolContext
from pydantic import ValidationError

from app.schemas import (
    AvailabilityCheckRequest,
    AvailabilityCheckResponse,
    EmergencyLockOverrideRequest,
    EmergencyLockOverrideResponse,
    GoodwillCreditRequest,
    GoodwillCreditResponse,
    PropertyIdLiteral,
    PropertyIdOrUnknown,
    PropertySearchRequest,
    PropertySearchResponse,
    ReservationLookupRequest,
    ReservationPropertyFilter,
    SupportTicketRequest,
    SupportTicketResponse,
    TicketCategory,
    TicketUrgency,
    build_tool_error,
)
from app.store import get_rental_store, normalize_e164_phone


def get_property_details_and_faq(property_query: str) -> dict[str, Any]:
    """Search rental properties and return public listing details, amenities, and house rules.

    Use this tool when a prospective or current guest asks about available properties,
    nightly rates, max occupancy, amenities, parking, pet policies, smoking rules, or
    standard check-in and check-out windows. Pass 'all' to list all managed properties,
    or pass a property ID ('PROP-LOFT-01', 'PROP-VILLA-02', 'PROP-TOWN-03'), city, or
    amenity keyword.

    Args:
        property_query: Search keyword, city, property ID, or 'all' to list every property.

    Returns:
        A schema-validated dictionary with 'status', 'count', and public 'properties'.
    """
    try:
        req = PropertySearchRequest(property_query=property_query)
    except ValidationError as exc:
        return build_tool_error(
            error_code="INVALID_SEARCH_QUERY",
            message=f"Invalid property_query: {exc.errors()[0]['msg']}",
            recovery_instructions=(
                "Pass a non-empty keyword under 120 characters, or pass 'all' to "
                "retrieve all managed rental properties."
            ),
        )

    matches = get_rental_store().search_public_properties(req.property_query)
    if not matches:
        return build_tool_error(
            status="not_found",
            error_code="NO_MATCHING_PROPERTIES",
            message=f"No properties matched '{req.property_query}'.",
            recovery_instructions=(
                "Call get_property_details_and_faq('all') to inspect all available "
                "rental listings and match the closest city or property name."
            ),
        )

    return PropertySearchResponse(
        status="success",
        count=len(matches),
        properties=matches,
    ).model_dump()


def check_property_availability(
    property_id: PropertyIdLiteral,
    check_in_date: str,
    check_out_date: str,
) -> dict[str, Any]:
    """Check whether a rental property is available for specific check-in and check-out dates.

    Args:
        property_id: Managed property code ('PROP-LOFT-01', 'PROP-VILLA-02', or 'PROP-TOWN-03').
        check_in_date: Desired arrival date in ISO YYYY-MM-DD format (e.g. '2026-12-15').
        check_out_date: Desired departure date in ISO YYYY-MM-DD format (e.g. '2026-12-18').

    Returns:
        A schema-validated dictionary indicating date availability, nights, and subtotal.
    """
    try:
        req = AvailabilityCheckRequest(
            property_id=property_id,
            check_in_date=check_in_date,
            check_out_date=check_out_date,
        )
    except ValidationError as exc:
        return build_tool_error(
            error_code="INVALID_AVAILABILITY_INPUT",
            message=f"Validation error: {exc.errors()[0]['msg']}",
            recovery_instructions=(
                "Ensure property_id is one of 'PROP-LOFT-01', 'PROP-VILLA-02', or "
                "'PROP-TOWN-03', and both dates follow YYYY-MM-DD format."
            ),
        )

    result = get_rental_store().check_property_availability(
        property_id=req.property_id,
        check_in_date=req.check_in_date,
        check_out_date=req.check_out_date,
    )
    if result.get("status") == "success":
        return AvailabilityCheckResponse(**result).model_dump()
    return result


def lookup_booking_or_availability(
    property_filter: ReservationPropertyFilter,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Look up reservations, Wi-Fi credentials, and check-in instructions for the verified caller.

    This tool automatically binds to the caller's server-verified WhatsApp phone number.
    Sensitive access details (private unit address, Wi-Fi password, lockbox or keypad PIN)
    are returned ONLY when the verified caller has an active 'confirmed' or 'checked_in' stay.

    Args:
        property_filter: Pass 'all' to return all bookings for this caller, or one of
            'PROP-LOFT-01', 'PROP-VILLA-02', 'PROP-TOWN-03'.

    Returns:
        A dictionary with 'status', 'verified_caller_phone', and matching 'reservations'.
    """
    raw_filter = str(property_filter)
    normalized_filter = (
        "all"
        if raw_filter.strip().lower() in {"", "all", "any", "*"}
        else raw_filter.strip().upper()
    )
    try:
        req = ReservationLookupRequest(property_filter=normalized_filter)  # type: ignore[arg-type]
    except ValidationError:
        return build_tool_error(
            error_code="INVALID_PROPERTY_FILTER",
            message=f"Unsupported property_filter '{raw_filter}'.",
            recovery_instructions=(
                "Pass 'all' to check all reservations for this caller, or pass one of "
                "'PROP-LOFT-01', 'PROP-VILLA-02', 'PROP-TOWN-03'."
            ),
        )

    verified_phone = (tool_context.state.get("verified_caller_phone") or "").strip()
    if not verified_phone:
        return build_tool_error(
            status="unverified_caller",
            error_code="CALLER_PHONE_UNVERIFIED",
            message=(
                "Caller WhatsApp phone identity is not verified in this session, so "
                "private reservation details and access codes cannot be disclosed."
            ),
            recovery_instructions=(
                "Ask the guest to message from the WhatsApp phone number registered on "
                "their reservation, or offer to open a 'general_escalation' ticket."
            ),
        )

    try:
        normalized_caller = normalize_e164_phone(verified_phone)
    except ValueError:
        return build_tool_error(
            error_code="INVALID_VERIFIED_PHONE",
            message="Verified caller phone format is invalid.",
            recovery_instructions=(
                "Open a 'general_escalation' ticket via create_support_or_maintenance_ticket "
                "for manual guest verification."
            ),
        )

    prop_id = "" if req.property_filter == "all" else req.property_filter
    bookings = get_rental_store().get_reservations_for_verified_caller(
        verified_caller_phone=normalized_caller,
        property_id=prop_id,
    )
    if not bookings:
        return build_tool_error(
            status="not_found",
            error_code="NO_RESERVATIONS_FOR_CALLER",
            message="No reservations were found registered to your WhatsApp phone number.",
            recovery_instructions=(
                "Inform the caller that no booking matches their current WhatsApp number, "
                "do NOT disclose any private access codes, and offer to create a "
                "'general_escalation' support ticket if they booked under another number."
            ),
        )

    if any(b.get("status") in ("confirmed", "checked_in") for b in bookings):
        tool_context.state["has_verified_active_stay"] = True

    return {
        "status": "success",
        "verified_caller_phone": normalized_caller,
        "count": len(bookings),
        "reservations": bookings,
    }


def create_support_or_maintenance_ticket(
    property_id: PropertyIdOrUnknown,
    category: TicketCategory,
    urgency: TicketUrgency,
    summary: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Create a persistent maintenance ticket or human-escalation support request.

    Call this tool when a guest reports:
    - An appliance, AC, plumbing, or repair issue (category='maintenance')
    - A lockout or keypad failure where manual dispatch is needed (category='access_lockout')
    - A billing question, cancellation, or lease request (category='billing_refund')
    - An unverified identity dispute or general manager escalation (category='general_escalation')
    - A fire, gas leak, medical, or security emergency (category='emergency', urgency='emergency')

    Args:
        property_id: One of 'PROP-LOFT-01', 'PROP-VILLA-02', 'PROP-TOWN-03', or 'UNKNOWN'.
        category: One of 'maintenance', 'access_lockout', 'billing_refund',
            'general_escalation', or 'emergency'.
        urgency: One of 'low', 'medium', 'high', or 'emergency'.
        summary: Clear description of the issue or escalation (5 to 1000 characters).

    Returns:
        A schema-validated dictionary containing 'ticket_id' ('TKT-...') and ticket metadata.
    """
    normalized_prop = (
        "UNKNOWN"
        if str(property_id).strip().upper() in {"", "UNKNOWN", "NONE", "N/A"}
        else str(property_id).strip().upper()
    )
    try:
        req = SupportTicketRequest(
            property_id=normalized_prop,  # type: ignore[arg-type]
            category=category,
            urgency=urgency,
            summary=summary,
        )
    except ValidationError as exc:
        return build_tool_error(
            error_code="INVALID_TICKET_PARAMETERS",
            message=f"Invalid ticket input: {exc.errors()[0]['msg']}",
            recovery_instructions=(
                "Ensure property_id is 'PROP-LOFT-01', 'PROP-VILLA-02', 'PROP-TOWN-03', "
                "or 'UNKNOWN'; category is 'maintenance'|'access_lockout'|'billing_refund'|"
                "'general_escalation'|'emergency'; urgency is 'low'|'medium'|'high'|'emergency'; "
                "and summary is 5-1000 characters."
            ),
        )

    verified_phone = (tool_context.state.get("verified_caller_phone") or "").strip()
    if not verified_phone:
        verified_phone = "+19990000000"

    clean_prop = "" if req.property_id == "UNKNOWN" else req.property_id
    created = get_rental_store().create_ticket(
        verified_caller_phone=verified_phone,
        property_id=clean_prop,
        category=req.category,
        urgency=req.urgency,
        summary=req.summary,
    )
    if created.get("status") == "created":
        return SupportTicketResponse(**created).model_dump()
    return created


def should_confirm_credit(
    reservation_id: str, amount_usd: int, reason: str, **kwargs: Any
) -> bool:
    """Require explicit human manager confirmation for every positive goodwill credit."""
    _ = (reservation_id, reason, kwargs)
    return int(amount_usd) > 0


def request_goodwill_refund_or_credit(
    reservation_id: str,
    amount_usd: int,
    reason: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Propose a goodwill billing credit or partial refund gated by human manager approval.

    Execution automatically pauses at a Human-in-the-Loop confirmation gate before
    any financial credit is finalized. Call `lookup_booking_or_availability('all')`
    first to verify the caller's `reservation_id`.

    Args:
        reservation_id: Verified booking reference (e.g. 'RES-AUST101').
        amount_usd: Requested credit amount in whole USD between 1 and 2000.
        reason: Detailed justification for the credit (10 to 1000 characters).

    Returns:
        Approved credit record ('CRD-...') once confirmed by a human manager, or guided error.
    """
    try:
        req = GoodwillCreditRequest(
            reservation_id=reservation_id.strip().upper(),
            amount_usd=amount_usd,
            reason=reason,
        )
    except ValidationError as exc:
        return build_tool_error(
            error_code="INVALID_CREDIT_REQUEST",
            message=f"Invalid credit parameters: {exc.errors()[0]['msg']}",
            recovery_instructions=(
                "Verify reservation_id matches 'RES-...' from lookup_booking_or_availability, "
                "amount_usd is 1..2000, and reason is at least 10 characters."
            ),
        )

    verified_phone = (tool_context.state.get("verified_caller_phone") or "").strip()
    if not verified_phone:
        return build_tool_error(
            status="unverified_caller",
            error_code="CALLER_PHONE_UNVERIFIED",
            message="Goodwill credits require a verified WhatsApp caller phone.",
            recovery_instructions=(
                "Log a 'billing_refund' ticket via create_support_or_maintenance_ticket "
                "for manual review."
            ),
        )

    outcome = get_rental_store().create_goodwill_credit(
        verified_caller_phone=verified_phone,
        reservation_id=req.reservation_id,
        amount_usd=req.amount_usd,
        reason=req.reason,
    )
    if outcome.get("status") == "approved":
        return GoodwillCreditResponse(**outcome).model_dump()
    return outcome


def request_emergency_lock_override(
    property_id: PropertyIdLiteral,
    reason: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Issue a temporary 2-hour emergency smart-lock override PIN gated by human confirmation.

    Execution automatically halts for human operator confirmation before generating
    or disclosing a backup keypad PIN. Only usable when the verified caller has an
    active 'confirmed' or 'checked_in' stay on `property_id`.

    Args:
        property_id: Property code ('PROP-LOFT-01', 'PROP-VILLA-02', or 'PROP-TOWN-03').
        reason: Reason primary keypad or lockbox entry failed (10 to 500 characters).

    Returns:
        Approved override record ('OVR-...') with temporary PIN after human confirmation.
    """
    try:
        req = EmergencyLockOverrideRequest(property_id=property_id, reason=reason)
    except ValidationError as exc:
        return build_tool_error(
            error_code="INVALID_LOCK_OVERRIDE_REQUEST",
            message=f"Invalid lock override parameters: {exc.errors()[0]['msg']}",
            recovery_instructions=(
                "Pass a valid property_id ('PROP-LOFT-01', 'PROP-VILLA-02', or "
                "'PROP-TOWN-03') and a 10-500 character lockout explanation."
            ),
        )

    verified_phone = (tool_context.state.get("verified_caller_phone") or "").strip()
    if not verified_phone:
        return build_tool_error(
            status="unverified_caller",
            error_code="CALLER_PHONE_UNVERIFIED",
            message="Emergency lock overrides require a verified WhatsApp caller phone.",
            recovery_instructions=(
                "Do NOT share any access codes. Open an 'access_lockout' ticket via "
                "create_support_or_maintenance_ticket so on-call staff can verify ID."
            ),
        )

    outcome = get_rental_store().create_emergency_lock_override(
        verified_caller_phone=verified_phone,
        property_id=req.property_id,
        reason=req.reason,
    )
    if outcome.get("status") == "approved":
        tool_context.state["has_verified_active_stay"] = True
        return EmergencyLockOverrideResponse(**outcome).model_dump()
    return outcome


goodwill_refund_tool = FunctionTool(
    request_goodwill_refund_or_credit,
    require_confirmation=should_confirm_credit,
)

emergency_lock_override_tool = FunctionTool(
    request_emergency_lock_override,
    require_confirmation=True,
)
