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
