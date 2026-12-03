"""Schema-constrained ADK domain tools and Human-in-the-Loop gates for rental support."""

from __future__ import annotations

from typing import Any

from google.adk.tools import FunctionTool, ToolContext
from pydantic import ValidationError

from app.checkout_web import resolve_checkout_base_url
from app.schemas import (
    AvailabilityCheckRequest,
    AvailabilityCheckResponse,
    AvailablePropertySearchRequest,
    BookingCheckoutRequest,
    BookingCheckoutResponse,
    CancelReservationRequest,
    EmergencyLockOverrideRequest,
    EmergencyLockOverrideResponse,
    GoodwillCreditRequest,
    GoodwillCreditResponse,
    PropertyIdLiteral,
    PropertyIdOrUnknown,
    PropertySearchRequest,
    PropertySearchResponse,
    ReservationLookupRequest,
    ReservationModifyRequest,
    ReservationPropertyFilter,
    StayActionLiteral,
    StayCheckinCheckoutRequest,
    SupportTicketRequest,
    SupportTicketResponse,
    TicketCategory,
    TicketUrgency,
    WebBookingVerifyRequest,
    WebBookingVerifyResponse,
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


def search_available_properties(
    check_in_date: str,
    check_out_date: str,
    guests_count: int = 1,
    city_or_keyword: str = "",
    max_nightly_rate_usd: int = 0,
    bringing_pet: bool = False,
) -> dict[str, Any]:
    """Find all open, bookable rental properties matching dates, guest count, budget, and pet rules.

    Use this tool whenever a customer asks to find an available room, loft, villa, or
    townhouse for specific dates, group size, city, amenity keyword, pet requirement,
    or nightly budget. Every returned property can be booked immediately in chat via
    `create_booking_checkout_link`.

    Args:
        check_in_date: Desired arrival date in ISO YYYY-MM-DD format.
        check_out_date: Desired departure date in ISO YYYY-MM-DD format.
        guests_count: Number of guests staying (default 1, up to 20).
        city_or_keyword: Optional city ('Austin', 'Jeddah', 'Chicago'), amenity, or '' for all.
        max_nightly_rate_usd: Optional max nightly rate in USD (0 means no budget cap).
        bringing_pet: Set True if bringing a dog/pet to filter pet-friendly listings and include pet fee.

    Returns:
        Dictionary with matching open properties, nights, pet fees, and total USD prices.
    """
    try:
        req = AvailablePropertySearchRequest(
            check_in_date=check_in_date,
            check_out_date=check_out_date,
            guests_count=guests_count,
            city_or_keyword=city_or_keyword,
            max_nightly_rate_usd=max_nightly_rate_usd,
            bringing_pet=bringing_pet,
        )
    except ValidationError as exc:
        return build_tool_error(
            error_code="INVALID_SEARCH_PARAMETERS",
            message=f"Search validation error: {exc.errors()[0]['msg']}",
            recovery_instructions=(
                "Pass valid YYYY-MM-DD check_in_date and check_out_date, and guests_count >= 1."
            ),
        )

    return get_rental_store().search_available_properties(
        check_in_date=req.check_in_date,
        check_out_date=req.check_out_date,
        guests_count=req.guests_count,
        city_or_keyword=req.city_or_keyword,
        max_nightly_rate_usd=req.max_nightly_rate_usd,
        bringing_pet=req.bringing_pet,
    )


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


def create_booking_checkout_link(
    property_id: PropertyIdLiteral,
    check_in_date: str,
    check_out_date: str,
    guest_name: str,
    guests_count: int,
    tool_context: ToolContext,
    contact_phone: str = "",
    bringing_pet: bool = False,
    special_requests: str = "",
) -> dict[str, Any]:
    """Generate a hosted Mock Digital Wallet payment link to book an available property.

    Call this tool when a user wants to book/reserve a property for specific check-in
    and check-out dates. Never refuse booking requests and never collect credit card
    numbers in chat; generate this Digital Wallet payment link so the guest pays in
    their browser and you automatically receive payment confirmation to finalize `RES-...`.

    Args:
        property_id: Managed property code ('PROP-LOFT-01', 'PROP-VILLA-02', or 'PROP-TOWN-03').
        check_in_date: Arrival date in ISO YYYY-MM-DD format (e.g. '2026-12-15').
        check_out_date: Departure date in ISO YYYY-MM-DD format (e.g. '2026-12-18').
        guest_name: Full name of the primary guest (2 to 100 characters).
        guests_count: Total number of guests staying (must be <= property max_guests).
        contact_phone: Guest phone in E.164 format (e.g. '+15550199'). Automatically
            filled on WhatsApp; required when booking from web chat without a bound phone.
        bringing_pet: Set True if the guest is bringing a pet (validates pet policy & $50 fee).
        special_requests: Optional arrival time or special stay notes (up to 500 characters).

    Returns:
        A schema-validated dictionary containing 'payment_url', 'checkout_token',
        'amount_usd', 'nights', and 'expires_at', or a guided error with recovery steps.
    """
    try:
        req = BookingCheckoutRequest(
            property_id=property_id,
            check_in_date=check_in_date,
            check_out_date=check_out_date,
            guest_name=guest_name,
            guests_count=guests_count,
            contact_phone=contact_phone,
            bringing_pet=bringing_pet,
            special_requests=special_requests,
        )
    except ValidationError as exc:
        return build_tool_error(
            error_code="INVALID_BOOKING_INPUT",
            message=f"Booking validation error: {exc.errors()[0]['msg']}",
            recovery_instructions=(
                "Verify property_id ('PROP-LOFT-01', 'PROP-VILLA-02', or 'PROP-TOWN-03'), "
                "YYYY-MM-DD check_in_date/check_out_date, guest_name (2-100 chars), "
                "and guests_count (integer >= 1), asking the guest for any missing field."
            ),
        )

    channel = (
        "whatsapp"
        if tool_context.state.get("channel") == "whatsapp"
        else "web"
    )
    verified_phone = (tool_context.state.get("verified_caller_phone") or "").strip()

    if channel == "whatsapp" or verified_phone:
        resolved_phone = verified_phone
    else:
        resolved_phone = req.contact_phone.strip()

    if not resolved_phone:
        return build_tool_error(
            error_code="MISSING_CONTACT_PHONE",
            message="A guest contact phone number in E.164 format is required to create the booking link.",
            recovery_instructions=(
                "Politely ask the guest for their phone number including country code "
                "(for example '+15550199' or '+966500000199') and then call "
                "create_booking_checkout_link again."
            ),
        )

    session_obj = getattr(tool_context, "session", None)
    app_name = getattr(session_obj, "app_name", None) or "app"
    session_id = getattr(session_obj, "id", None) or "default"
    user_id = getattr(tool_context, "user_id", None) or resolved_phone
    sender_jid = str(tool_context.state.get("sender_jid") or "").strip()

    inv_ctx = getattr(tool_context, "_invocation_context", None)
    sess_svc = getattr(inv_ctx, "session_service", None)
    art_svc = getattr(inv_ctx, "artifact_service", None)

    created = get_rental_store().create_booking_checkout(
        property_id=req.property_id,
        check_in_date=req.check_in_date,
        check_out_date=req.check_out_date,
        guest_name=req.guest_name,
        guest_phone=resolved_phone,
        guests_count=req.guests_count,
        app_name=app_name,
        user_id=user_id,
        session_id=session_id,
        channel=channel,
        sender_jid=sender_jid,
        bringing_pet=req.bringing_pet,
        special_requests=req.special_requests,
    )
    if created.get("status") != "payment_link_created":
        return created

    base_url = resolve_checkout_base_url(
        session_service=sess_svc,
        artifact_service=art_svc,
    )
    payment_url = f"{base_url}/checkout/{created['checkout_token']}"
    tool_context.state["last_checkout_token"] = created["checkout_token"]
    return BookingCheckoutResponse(
        payment_url=payment_url,
        **created,
    ).model_dump()


def check_booking_payment_status(
    tool_context: ToolContext,
    checkout_token: str = "",
) -> dict[str, Any]:
    """Check whether a guest's Mock Digital Wallet payment link is pending, paid, or expired.

    Call this tool when a guest asks 'Did my payment go through?', 'Is my booking confirmed?',
    or asks you to resend their active payment link.

    Args:
        checkout_token: Optional checkout token ('chk_...'). Leave empty to inspect the
            most recent checkout for this caller or chat session.

    Returns:
        Dictionary with payment status ('pending', 'paid', 'expired', or 'conflict'),
        confirmed 'reservation_id' if paid, or clickable 'payment_url' if still pending.
    """
    token = (
        checkout_token.strip()
        or str(tool_context.state.get("last_checkout_token") or "").strip()
    )
    caller_phone = str(tool_context.state.get("verified_caller_phone") or "").strip()
    session_obj = getattr(tool_context, "session", None)
    session_id = str(getattr(session_obj, "id", "") or "").strip()

    checkout = get_rental_store().get_latest_checkout_status(
        checkout_token=token,
        caller_phone=caller_phone,
        session_id=session_id,
    )
    if checkout is None:
        return build_tool_error(
            status="not_found",
            error_code="NO_CHECKOUT_FOUND",
            message="No recent booking payment link was found for this session or phone.",
            recovery_instructions=(
                "Offer to create a fresh booking checkout link via create_booking_checkout_link."
            ),
        )

    inv_ctx = getattr(tool_context, "_invocation_context", None)
    base_url = resolve_checkout_base_url(
        session_service=getattr(inv_ctx, "session_service", None),
        artifact_service=getattr(inv_ctx, "artifact_service", None),
    )
    if checkout["status"] == "paid" and checkout.get("reservation_id"):
        tool_context.state["has_verified_active_stay"] = True
        existing_ids = list(
            tool_context.state.get("confirmed_session_reservation_ids") or []
        )
        if checkout["reservation_id"] not in existing_ids:
            existing_ids.append(checkout["reservation_id"])
            tool_context.state["confirmed_session_reservation_ids"] = existing_ids

    return {
        "status": checkout["status"],
        "checkout_token": checkout["checkout_token"],
        "payment_url": f"{base_url}/checkout/{checkout['checkout_token']}",
        "property_id": checkout["property_id"],
        "property_name": checkout["property_name"],
        "check_in_date": checkout["check_in_date"],
        "check_out_date": checkout["check_out_date"],
        "amount_usd": checkout["amount_usd"],
        "reservation_id": checkout.get("reservation_id"),
        "payment_reference": checkout.get("payment_reference"),
        "expires_at": checkout["expires_at"],
    }


def modify_or_reschedule_reservation(
    reservation_id: str,
    new_check_in_date: str,
    new_check_out_date: str,
    tool_context: ToolContext,
    guests_count: int = 0,
    special_requests: str = "",
) -> dict[str, Any]:
    """Change check-in/check-out dates, guest count, or special requests on an existing booking.

    If the updated stay has the same or fewer nights, the reservation is updated immediately
    (with a simulated MockPay Wallet refund reference if shorter). If extending stay nights,
    returns a Mock Digital Wallet payment link for the extra nights that automatically updates
    the reservation upon payment.

    Args:
        reservation_id: Verified reservation ID (e.g. 'RES-AUST101').
        new_check_in_date: Updated arrival date in ISO YYYY-MM-DD format.
        new_check_out_date: Updated departure date in ISO YYYY-MM-DD format.
        guests_count: Optional updated guest count (pass 0 to keep existing guest count).
        special_requests: Optional updated special requests or arrival notes.

    Returns:
        Updated reservation confirmation or Mock Digital Wallet payment link for extra nights.
    """
    try:
        req = ReservationModifyRequest(
            reservation_id=reservation_id.strip().upper(),
            new_check_in_date=new_check_in_date,
            new_check_out_date=new_check_out_date,
            guests_count=guests_count,
            special_requests=special_requests,
        )
    except ValidationError as exc:
        return build_tool_error(
            error_code="INVALID_MODIFICATION_INPUT",
            message=f"Invalid modification input: {exc.errors()[0]['msg']}",
            recovery_instructions=(
                "Pass a valid 'RES-...' reservation_id and YYYY-MM-DD dates."
            ),
        )

    verified_phone = str(tool_context.state.get("verified_caller_phone") or "").strip()
    session_ids = list(
        tool_context.state.get("confirmed_session_reservation_ids") or []
    )
    session_obj = getattr(tool_context, "session", None)
    channel = "whatsapp" if tool_context.state.get("channel") == "whatsapp" else "web"

    outcome = get_rental_store().modify_reservation(
        reservation_id=req.reservation_id,
        new_check_in_date=req.new_check_in_date,
        new_check_out_date=req.new_check_out_date,
        guests_count=req.guests_count,
        special_requests=req.special_requests,
        verified_caller_phone=verified_phone,
        session_confirmed_ids=session_ids,
        app_name=getattr(session_obj, "app_name", None) or "app",
        user_id=getattr(tool_context, "user_id", None) or verified_phone or "default",
        session_id=getattr(session_obj, "id", None) or "default",
        channel=channel,
        sender_jid=str(tool_context.state.get("sender_jid") or "").strip(),
    )
    if outcome.get("status") == "payment_required_for_extension":
        inv_ctx = getattr(tool_context, "_invocation_context", None)
        base_url = resolve_checkout_base_url(
            session_service=getattr(inv_ctx, "session_service", None),
            artifact_service=getattr(inv_ctx, "artifact_service", None),
        )
        outcome["payment_url"] = f"{base_url}/checkout/{outcome['checkout_token']}"
        tool_context.state["last_checkout_token"] = outcome["checkout_token"]
    return outcome


def manage_stay_checkin_checkout(
    reservation_id: str,
    action: StayActionLiteral,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Perform self check-in, request a complimentary late check-out, or complete check-out.

    Args:
        reservation_id: Verified reservation ID (e.g. 'RES-AUST101').
        action: One of 'check_in' (marks stay checked_in & returns Wi-Fi/door PINs),
            'request_late_checkout' (approves 13:00 checkout if no same-day arrival conflicts),
            or 'check_out' (marks stay completed).

    Returns:
        Updated stay status, arrival credentials (on check_in), or late check-out decision.
    """
    try:
        req = StayCheckinCheckoutRequest(
            reservation_id=reservation_id.strip().upper(),
            action=action,
        )
    except ValidationError as exc:
        return build_tool_error(
            error_code="INVALID_STAY_ACTION_INPUT",
            message=f"Invalid stay action: {exc.errors()[0]['msg']}",
            recovery_instructions=(
                "Pass a valid 'RES-...' reservation_id and action in "
                "('check_in', 'request_late_checkout', 'check_out')."
            ),
        )

    verified_phone = str(tool_context.state.get("verified_caller_phone") or "").strip()
    session_ids = list(
        tool_context.state.get("confirmed_session_reservation_ids") or []
    )
    outcome = get_rental_store().manage_stay_status(
        reservation_id=req.reservation_id,
        action=req.action,
        verified_caller_phone=verified_phone,
        session_confirmed_ids=session_ids,
    )
    if outcome.get("status") == "checked_in":
        tool_context.state["has_verified_active_stay"] = True
    return outcome


def cancel_reservation(
    reservation_id: str,
    tool_context: ToolContext,
    reason: str = "",
) -> dict[str, Any]:
    """Cancel an upcoming confirmed reservation and issue a MockPay Digital Wallet refund.

    Args:
        reservation_id: Verified upcoming reservation ID (e.g. 'RES-AUST101').
        reason: Optional cancellation reason.

    Returns:
        Cancellation confirmation with 'refund_reference' ('RFD-...') and refunded USD amount.
    """
    try:
        req = CancelReservationRequest(
            reservation_id=reservation_id.strip().upper(),
            reason=reason,
        )
    except ValidationError as exc:
        return build_tool_error(
            error_code="INVALID_CANCEL_INPUT",
            message=f"Invalid cancellation request: {exc.errors()[0]['msg']}",
            recovery_instructions="Pass a valid 'RES-...' reservation_id from lookup_booking_or_availability.",
        )

    verified_phone = str(tool_context.state.get("verified_caller_phone") or "").strip()
    session_ids = list(
        tool_context.state.get("confirmed_session_reservation_ids") or []
    )
    return get_rental_store().cancel_reservation(
        reservation_id=req.reservation_id,
        reason=req.reason,
        verified_caller_phone=verified_phone,
        session_confirmed_ids=session_ids,
    )


def verify_booking_for_web_session(
    reservation_id: str,
    registered_phone: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Verify an existing guest's reservation on the Web App using both `RES-...` ID and phone.

    Use this tool ONLY when a returning guest is chatting on the Web App (where no WhatsApp
    caller phone is automatically bound) and wants to access Wi-Fi/door PINs, check in,
    reschedule, cancel, or request a credit for an existing reservation. Both the exact
    `reservation_id` ('RES-...') and matching `registered_phone` ('+1555...') are required.

    Args:
        reservation_id: Exact booking reference (e.g. 'RES-AUST101').
        registered_phone: Phone number registered on the booking in E.164 format (e.g. '+15550101').

    Returns:
        Verified booking summary once matched, unlocking full stay self-service in this web session.
    """
    if tool_context.state.get("channel") == "whatsapp":
        return build_tool_error(
            error_code="WHATSAPP_IDENTITY_IMMUTABLE",
            message=(
                "WhatsApp sessions are permanently bound to your WhatsApp phone number "
                "and cannot switch to a different phone's reservation."
            ),
            recovery_instructions=(
                "Do NOT disclose another phone's reservation on WhatsApp; offer to open "
                "a 'general_escalation' ticket via create_support_or_maintenance_ticket."
            ),
        )

    try:
        req = WebBookingVerifyRequest(
            reservation_id=reservation_id.strip().upper(),
            registered_phone=registered_phone,
        )
    except ValidationError as exc:
        return build_tool_error(
            error_code="INVALID_VERIFICATION_INPUT",
            message=f"Invalid verification input: {exc.errors()[0]['msg']}",
            recovery_instructions=(
                "Ask the guest for both their exact 'RES-...' reservation ID and "
                "their registered phone number in '+countrycode' format."
            ),
        )

    session_obj = getattr(tool_context, "session", None)
    adk_session_id = str(getattr(session_obj, "id", "") or "").strip()

    outcome = get_rental_store().verify_reservation_pnr_and_phone(
        adk_session_id=adk_session_id,
        reservation_id=req.reservation_id,
        registered_phone=req.registered_phone,
    )
    if outcome.get("status") != "verified":
        return outcome

    existing_ids = list(
        tool_context.state.get("confirmed_session_reservation_ids") or []
    )
    if outcome["reservation_id"] not in existing_ids:
        existing_ids.append(outcome["reservation_id"])
    tool_context.state["confirmed_session_reservation_ids"] = existing_ids
    tool_context.state["verified_caller_phone"] = outcome["guest_phone"]
    if outcome["booking_status"] in ("confirmed", "checked_in"):
        tool_context.state["has_verified_active_stay"] = True

    return WebBookingVerifyResponse(
        status="verified",
        reservation_id=outcome["reservation_id"],
        property_id=outcome["property_id"],
        property_name=outcome["property_name"],
        guest_name=outcome["guest_name"],
        check_in_date=outcome["check_in_date"],
        check_out_date=outcome["check_out_date"],
        booking_status=outcome["booking_status"],
    ).model_dump()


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
    session_confirmed_ids = list(
        tool_context.state.get("confirmed_session_reservation_ids") or []
    )
    prop_id = "" if req.property_filter == "all" else req.property_filter

    if not verified_phone and session_confirmed_ids:
        bookings = get_rental_store().get_reservations_by_ids(
            reservation_ids=session_confirmed_ids,
            property_id=prop_id,
        )
        if not bookings:
            return build_tool_error(
                status="not_found",
                error_code="NO_RESERVATIONS_FOR_SESSION",
                message="No confirmed reservations matched that property filter in this session.",
                recovery_instructions=(
                    "Call lookup_booking_or_availability('all') to view the reservation "
                    "confirmed during this session."
                ),
            )
        if any(b.get("status") in ("confirmed", "checked_in") for b in bookings):
            tool_context.state["has_verified_active_stay"] = True
        return {
            "status": "success",
            "verified_caller_phone": "session_paid_checkout",
            "count": len(bookings),
            "reservations": bookings,
        }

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
