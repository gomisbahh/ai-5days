"""ADK domain tools for property rentals customer support."""

from __future__ import annotations

from typing import Any

from google.adk.tools import ToolContext

from app.store import get_rental_store, normalize_e164_phone


def get_property_details_and_faq(property_query: str) -> dict[str, Any]:
    """Search rental properties and return public listing details, amenities, and house rules.

    Use this tool when a prospective or current guest asks about available properties,
    pricing, max occupancy, amenities, parking, pet policies, smoking rules, or standard
    check-in and check-out times. Pass 'all' to list all managed properties, or pass a
    property ID (e.g. 'PROP-LOFT-01'), property name, city, or amenity keyword.

    Args:
        property_query: Search keyword, city, property ID, or 'all' to list every property.

    Returns:
        A dictionary with 'status', 'count', and 'properties' (public fields only).
    """
    matches = get_rental_store().search_public_properties(property_query)
    if not matches:
        return {
            "status": "not_found",
            "count": 0,
            "properties": [],
            "message": (
                f"No properties matched '{property_query}'. Pass 'all' to view every "
                "available rental property."
            ),
        }
    return {
        "status": "success",
        "count": len(matches),
        "properties": matches,
    }


def check_property_availability(
    property_id: str, check_in_date: str, check_out_date: str
) -> dict[str, Any]:
    """Check whether a rental property is available for specific check-in and check-out dates.

    Args:
        property_id: Property identifier such as 'PROP-LOFT-01', 'PROP-VILLA-02', or 'PROP-TOWN-03'.
        check_in_date: Desired arrival date in ISO YYYY-MM-DD format.
        check_out_date: Desired departure date in ISO YYYY-MM-DD format.

    Returns:
        A dictionary indicating whether the dates are open, night count, and estimated rate.
    """
    return get_rental_store().check_property_availability(
        property_id=property_id,
        check_in_date=check_in_date,
        check_out_date=check_out_date,
    )


def lookup_booking_or_availability(
    property_filter: str, tool_context: ToolContext
) -> dict[str, Any]:
    """Look up reservations, Wi-Fi credentials, and check-in instructions for the verified caller.

    This tool automatically uses the caller's server-verified WhatsApp phone number.
    Sensitive access details (unit address, Wi-Fi password, lockbox or keypad PIN) are
    returned only when the verified caller has an active 'confirmed' or 'checked_in' stay.

    Args:
        property_filter: Pass 'all' to return all bookings for this caller, or a specific
            property ID such as 'PROP-LOFT-01' to filter to one property.

    Returns:
        A dictionary with 'status', 'verified_caller_phone', and matching 'reservations'.
    """
    verified_phone = (tool_context.state.get("verified_caller_phone") or "").strip()
    if not verified_phone:
        return {
            "status": "unverified_caller",
            "reservations": [],
            "message": (
                "Caller WhatsApp phone identity is not verified in this session, so "
                "private reservation details and access codes cannot be disclosed."
            ),
        }

    try:
        normalized_caller = normalize_e164_phone(verified_phone)
    except ValueError:
        return {
            "status": "error",
            "reservations": [],
            "message": "Verified caller phone format is invalid.",
        }

    prop_id = (
        ""
        if property_filter.strip().lower() in {"", "all", "any", "*"}
        else property_filter.strip().upper()
    )
    bookings = get_rental_store().get_reservations_for_verified_caller(
        verified_caller_phone=normalized_caller,
        property_id=prop_id,
    )
    if not bookings:
        return {
            "status": "no_reservations_found",
            "verified_caller_phone": normalized_caller,
            "reservations": [],
            "message": (
                "No reservations were found registered to your WhatsApp phone number."
            ),
        }

    return {
        "status": "success",
        "verified_caller_phone": normalized_caller,
        "count": len(bookings),
        "reservations": bookings,
    }


def create_support_or_maintenance_ticket(
    property_id: str,
    category: str,
    urgency: str,
    summary: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Create a persistent maintenance ticket or human-escalation support request.

    Always call this tool when a guest reports:
    - A maintenance or appliance issue (category='maintenance')
    - A lockout or smart-lock failure (category='access_lockout')
    - A refund, billing credit, discount, cancellation, or lease change request (category='billing_refund')
    - A request for another person's booking or unresolved dispute (category='general_escalation')
    - A fire, gas leak, medical, or security hazard (category='emergency', urgency='emergency')

    Args:
        property_id: Property code such as 'PROP-LOFT-01', or 'UNKNOWN' if not yet known
            (if the caller has an active booking, their property is linked automatically).
        category: One of 'maintenance', 'access_lockout', 'billing_refund',
            'general_escalation', or 'emergency'.
        urgency: One of 'low', 'medium', 'high', or 'emergency'.
        summary: Clear description of the issue or escalation (5 to 1000 characters).

    Returns:
        A dictionary containing 'status', 'ticket_id', and recorded ticket metadata.
    """
    verified_phone = (tool_context.state.get("verified_caller_phone") or "").strip()
    if not verified_phone:
        verified_phone = "+19990000000"

    clean_prop = (
        ""
        if property_id.strip().upper() in {"", "UNKNOWN", "NONE", "N/A"}
        else property_id.strip().upper()
    )
    return get_rental_store().create_ticket(
        verified_caller_phone=verified_phone,
        property_id=clean_prop,
        category=category,
        urgency=urgency,
        summary=summary,
    )
