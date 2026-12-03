"""Explicit Pydantic input/output JSON schemas and enums for ADK rental tools."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

PropertyIdLiteral = Literal["PROP-LOFT-01", "PROP-VILLA-02", "PROP-TOWN-03"]
PropertyIdOrUnknown = Literal[
    "PROP-LOFT-01",
    "PROP-VILLA-02",
    "PROP-TOWN-03",
    "UNKNOWN",
]
ReservationPropertyFilter = Literal[
    "all",
    "PROP-LOFT-01",
    "PROP-VILLA-02",
    "PROP-TOWN-03",
]
TicketCategory = Literal[
    "maintenance",
    "access_lockout",
    "billing_refund",
    "general_escalation",
    "emergency",
]
TicketUrgency = Literal["low", "medium", "high", "emergency"]
WalletMethodLiteral = Literal[
    "mockpay_balance",
    "apple_pay_mock",
    "google_pay_mock",
    "card_4242_mock",
]
StayActionLiteral = Literal["check_in", "request_late_checkout", "check_out"]


class PropertySearchRequest(BaseModel):
    """Strict input contract for `get_property_details_and_faq`."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    property_query: str = Field(
        ...,
        min_length=1,
        max_length=120,
        description=(
            "Search keyword, city name, property code ('PROP-LOFT-01', "
            "'PROP-VILLA-02', 'PROP-TOWN-03'), or 'all' to list all properties."
        ),
    )


class AvailabilityCheckRequest(BaseModel):
    """Strict input contract for `check_property_availability`."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    property_id: PropertyIdLiteral = Field(
        ...,
        description="Managed rental property code to check availability for.",
    )
    check_in_date: str = Field(
        ...,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="Desired check-in date in ISO YYYY-MM-DD format.",
    )
    check_out_date: str = Field(
        ...,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="Desired check-out date in ISO YYYY-MM-DD format (must be after check_in_date).",
    )


class BookingCheckoutRequest(BaseModel):
    """Strict input contract for `create_booking_checkout_link`."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    property_id: PropertyIdLiteral = Field(
        ...,
        description="Managed rental property code to book ('PROP-LOFT-01', 'PROP-VILLA-02', or 'PROP-TOWN-03').",
    )
    check_in_date: str = Field(
        ...,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="Desired check-in date in ISO YYYY-MM-DD format.",
    )
    check_out_date: str = Field(
        ...,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="Desired check-out date in ISO YYYY-MM-DD format (must be after check_in_date).",
    )
    guest_name: str = Field(
        ...,
        min_length=2,
        max_length=100,
        description="Full name of the primary guest making the reservation (2 to 100 characters).",
    )
    guests_count: int = Field(
        ...,
        ge=1,
        le=20,
        description="Total number of guests staying (1 to 20; must not exceed property max_guests).",
    )
    contact_phone: str = Field(
        default="",
        max_length=24,
        description=(
            "Guest E.164 phone number (e.g. '+15550199'). Optional on WhatsApp where "
            "the caller's phone is verified automatically; required in web sessions."
        ),
    )
    bringing_pet: bool = Field(
        default=False,
        description="True if the guest is bringing a pet (applies $50 pet fee on pet-friendly properties).",
    )
    special_requests: str = Field(
        default="",
        max_length=500,
        description="Optional arrival notes or special requests (up to 500 characters).",
    )


class AvailablePropertySearchRequest(BaseModel):
    """Strict input contract for `search_available_properties`."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    check_in_date: str = Field(
        ...,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="Desired check-in date in ISO YYYY-MM-DD format.",
    )
    check_out_date: str = Field(
        ...,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="Desired check-out date in ISO YYYY-MM-DD format.",
    )
    guests_count: int = Field(
        default=1,
        ge=1,
        le=20,
        description="Number of guests staying (1 to 20).",
    )
    city_or_keyword: str = Field(
        default="",
        max_length=120,
        description="Optional city, property name, or amenity keyword filter (pass '' or 'all' for any).",
    )
    max_nightly_rate_usd: int = Field(
        default=0,
        ge=0,
        le=10000,
        description="Optional maximum nightly rate in USD (0 means no budget cap).",
    )
    bringing_pet: bool = Field(
        default=False,
        description="If True, filters strictly to pet-friendly properties and includes pet fee in total.",
    )


class ReservationModifyRequest(BaseModel):
    """Strict input contract for `modify_or_reschedule_reservation`."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reservation_id: str = Field(
        ...,
        pattern=r"^RES-[A-Z0-9]{4,12}$",
        description="Existing reservation ID (e.g. 'RES-AUST101').",
    )
    new_check_in_date: str = Field(
        ...,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="Updated check-in date in ISO YYYY-MM-DD format.",
    )
    new_check_out_date: str = Field(
        ...,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="Updated check-out date in ISO YYYY-MM-DD format.",
    )
    guests_count: int = Field(
        default=0,
        ge=0,
        le=20,
        description="Updated guest count (0 keeps existing guest count).",
    )
    special_requests: str = Field(
        default="",
        max_length=500,
        description="Optional updated special requests ('' keeps existing notes).",
    )


class StayCheckinCheckoutRequest(BaseModel):
    """Strict input contract for `manage_stay_checkin_checkout`."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reservation_id: str = Field(
        ...,
        pattern=r"^RES-[A-Z0-9]{4,12}$",
        description="Verified reservation ID (e.g. 'RES-AUST101').",
    )
    action: StayActionLiteral = Field(
        ...,
        description="One of 'check_in', 'request_late_checkout', or 'check_out'.",
    )


class CancelReservationRequest(BaseModel):
    """Strict input contract for `cancel_reservation`."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reservation_id: str = Field(
        ...,
        pattern=r"^RES-[A-Z0-9]{4,12}$",
        description="Verified reservation ID to cancel (e.g. 'RES-AUST101').",
    )
    reason: str = Field(
        default="",
        max_length=500,
        description="Optional cancellation reason.",
    )


class WebBookingVerifyRequest(BaseModel):
    """Strict input contract for `verify_booking_for_web_session`."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reservation_id: str = Field(
        ...,
        pattern=r"^RES-[A-Z0-9]{4,12}$",
        description="Exact reservation ID (e.g. 'RES-AUST101').",
    )
    registered_phone: str = Field(
        ...,
        min_length=7,
        max_length=24,
        description="Phone number registered on the reservation in E.164 format (e.g. '+15550101').",
    )


class WebBookingVerifyResponse(BaseModel):
    """Validated output contract for `verify_booking_for_web_session`."""

    status: Literal["verified"]
    reservation_id: str
    property_id: str
    property_name: str
    guest_name: str
    check_in_date: str
    check_out_date: str
    booking_status: str


class ReservationLookupRequest(BaseModel):
    """Strict input contract for `lookup_booking_or_availability`."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    property_filter: ReservationPropertyFilter = Field(
        ...,
        description="Pass 'all' for all caller bookings, or a specific property code.",
    )


class SupportTicketRequest(BaseModel):
    """Strict input contract for `create_support_or_maintenance_ticket`."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    property_id: PropertyIdOrUnknown = Field(
        ...,
        description="Target property code, or 'UNKNOWN' to auto-link from active booking.",
    )
    category: TicketCategory = Field(
        ...,
        description="Operational ticket category.",
    )
    urgency: TicketUrgency = Field(
        ...,
        description="Operational urgency tier.",
    )
    summary: str = Field(
        ...,
        min_length=5,
        max_length=1000,
        description="Concise summary of the issue or escalation (5 to 1000 characters).",
    )


class GoodwillCreditRequest(BaseModel):
    """Strict input contract for HITL-gated `request_goodwill_refund_or_credit`."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reservation_id: str = Field(
        ...,
        pattern=r"^RES-[A-Z0-9]{4,12}$",
        description="Verified reservation ID (e.g., 'RES-AUST101').",
    )
    amount_usd: int = Field(
        ...,
        ge=1,
        le=2000,
        description="Requested goodwill credit or partial refund in USD (1 to 2000).",
    )
    reason: str = Field(
        ...,
        min_length=10,
        max_length=1000,
        description="Detailed reason for the credit request (10 to 1000 characters).",
    )


class EmergencyLockOverrideRequest(BaseModel):
    """Strict input contract for HITL-gated `request_emergency_lock_override`."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    property_id: PropertyIdLiteral = Field(
        ...,
        description="Property code where the verified guest is experiencing a lockout.",
    )
    reason: str = Field(
        ...,
        min_length=10,
        max_length=500,
        description="Explanation of why primary keypad/lockbox entry failed (10 to 500 characters).",
    )


class ToolErrorResponse(BaseModel):
    """Standardized guided error output contract returned to specialists."""

    status: Literal["error", "not_found", "unverified_caller"]
    error_code: str = Field(..., min_length=2, max_length=64)
    message: str = Field(..., min_length=3, max_length=500)
    recovery_instructions: str = Field(..., min_length=10, max_length=600)


class PublicPropertyItem(BaseModel):
    """Validated public property schema (never contains private Wi-Fi or PINs)."""

    property_id: str
    name: str
    city: str
    address_public: str
    nightly_rate_usd: int
    max_guests: int
    amenities: list[str]
    house_rules: str
    check_in_window: str
    check_out_time: str


class PropertySearchResponse(BaseModel):
    """Validated output contract for `get_property_details_and_faq`."""

    status: Literal["success"]
    count: int
    properties: list[PublicPropertyItem]


class AvailabilityCheckResponse(BaseModel):
    """Validated output contract for `check_property_availability`."""

    status: Literal["success"]
    property_id: str
    property_name: str
    city: str
    check_in_date: str
    check_out_date: str
    nights: int
    available: bool
    nightly_rate_usd: int
    estimated_subtotal_usd: int
    can_book_directly_in_chat: bool = True
    booking_instructions: str = ""


class BookingCheckoutResponse(BaseModel):
    """Validated output contract for `create_booking_checkout_link`."""

    status: Literal["payment_link_created"]
    checkout_token: str
    payment_url: str
    property_id: str
    property_name: str
    city: str
    guest_name: str
    guests_count: int
    check_in_date: str
    check_out_date: str
    nights: int
    nightly_rate_usd: int
    pet_fee_usd: int = 0
    amount_usd: int
    special_requests: str = ""
    expires_at: str


class SupportTicketResponse(BaseModel):
    """Validated output contract for `create_support_or_maintenance_ticket`."""

    status: Literal["created"]
    ticket_id: str
    caller_phone: str
    property_id: str | None
    reservation_id: str | None
    category: TicketCategory
    urgency: TicketUrgency
    summary: str
    created_at: str


class GoodwillCreditResponse(BaseModel):
    """Validated output contract for HITL-confirmed `request_goodwill_refund_or_credit`."""

    status: Literal["approved"]
    credit_id: str
    reservation_id: str
    caller_phone: str
    amount_usd: int
    reason: str
    created_at: str


class EmergencyLockOverrideResponse(BaseModel):
    """Validated output contract for HITL-confirmed `request_emergency_lock_override`."""

    status: Literal["approved"]
    override_id: str
    reservation_id: str
    property_id: str
    caller_phone: str
    temporary_pin: str
    expires_at: str
    reason: str
    created_at: str


def build_tool_error(
    *,
    error_code: str,
    message: str,
    recovery_instructions: str,
    status: Literal["error", "not_found", "unverified_caller"] = "error",
) -> dict[str, Any]:
    """Construct a schema-validated guided error dictionary for ADK tools."""
    return ToolErrorResponse(
        status=status,
        error_code=error_code,
        message=message,
        recovery_instructions=recovery_instructions,
    ).model_dump()
