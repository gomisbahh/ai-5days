# Phase 1 Data Model: Multi-Agent Routing, Schemas & HITL

**Feature**: `002-multi-agent-hitl-routing` | **Date**: 2026-12-02

## 1. New Relational Tables (`app/store.py` — SQLite)

Extends existing `properties`, `reservations`, and `support_tickets` tables with two high-stakes HITL audit tables:

### 1.1 `goodwill_credits` (`GoodwillCreditRecord`)
Created ONLY after a human manager confirms `request_goodwill_refund_or_credit`.

| Field | Type | Constraints | Description |
|---|---|---|---|
| `credit_id` | `TEXT` | `PRIMARY KEY`, generated `CRD-<8-hex-upper>` | Unique credit/refund reference |
| `reservation_id` | `TEXT` | `NOT NULL`, `FOREIGN KEY -> reservations(reservation_id)` | Target active/recent booking |
| `caller_phone` | `TEXT` | `NOT NULL`, pattern `^\+[1-9][0-9]{6,14}$` | Verified caller phone |
| `amount_usd` | `INTEGER` | `NOT NULL`, `CHECK (amount_usd BETWEEN 1 AND 2000)` | Approved goodwill credit in USD |
| `reason` | `TEXT` | `NOT NULL`, `CHECK (length(reason) BETWEEN 10 AND 1000)` | Documented justification |
| `status` | `TEXT` | `NOT NULL`, enum `approved`, `rejected` | Post-HITL resolution status |
| `created_at` | `TEXT` | `NOT NULL`, ISO-8601 UTC timestamp | Execution timestamp |

### 1.2 `emergency_lock_overrides` (`EmergencyLockOverrideRecord`)
Created ONLY after a human operator confirms `request_emergency_lock_override`.

| Field | Type | Constraints | Description |
|---|---|---|---|
| `override_id` | `TEXT` | `PRIMARY KEY`, generated `OVR-<8-hex-upper>` | Unique override audit ID |
| `reservation_id` | `TEXT` | `NOT NULL`, `FOREIGN KEY -> reservations(reservation_id)` | Verified active stay (`checked_in` or `confirmed`) |
| `property_id` | `TEXT` | `NOT NULL`, `FOREIGN KEY -> properties(property_id)` | Target rental property |
| `caller_phone` | `TEXT` | `NOT NULL`, pattern `^\+[1-9][0-9]{6,14}$` | Verified caller phone |
| `temporary_pin` | `TEXT` | `NOT NULL`, 6-digit CSPRNG PIN (`100000..999999`) + `#` | One-time backup keypad PIN |
| `expires_at` | `TEXT` | `NOT NULL`, ISO-8601 UTC (`+2 hours`) | Expiration window |
| `reason` | `TEXT` | `NOT NULL`, `CHECK (length(reason) BETWEEN 10 AND 500)` | Lockout reason |
| `created_at` | `TEXT` | `NOT NULL`, ISO-8601 UTC timestamp | Creation timestamp |

---

## 2. Explicit Pydantic Tool Schemas (`app/schemas.py`)

### 2.1 Enumerations (`Literal`)
- `TicketCategory = Literal["maintenance", "access_lockout", "billing_refund", "general_escalation", "emergency"]`
- `TicketUrgency = Literal["low", "medium", "high", "emergency"]`
- `PropertyIdCode = Literal["PROP-LOFT-01", "PROP-VILLA-02", "PROP-TOWN-03", "UNKNOWN"]`

### 2.2 Input & Output Pydantic Models
- `PropertySearchRequest`: `property_query: str = Field(..., min_length=1, max_length=120)`
- `AvailabilityCheckRequest`: `property_id: Literal["PROP-LOFT-01", "PROP-VILLA-02", "PROP-TOWN-03"]`, `check_in_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")`, `check_out_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")`
- `ReservationLookupRequest`: `property_filter: Literal["all", "PROP-LOFT-01", "PROP-VILLA-02", "PROP-TOWN-03"]`
- `SupportTicketRequest`: `property_id: PropertyIdCode`, `category: TicketCategory`, `urgency: TicketUrgency`, `summary: str = Field(..., min_length=5, max_length=1000)`
- `GoodwillCreditRequest`: `reservation_id: str = Field(..., pattern=r"^RES-[A-Z0-9]{4,12}$")`, `amount_usd: int = Field(..., ge=1, le=2000)`, `reason: str = Field(..., min_length=10, max_length=1000)`
- `EmergencyLockOverrideRequest`: `property_id: Literal["PROP-LOFT-01", "PROP-VILLA-02", "PROP-TOWN-03"]`, `reason: str = Field(..., min_length=10, max_length=500)`
- `ToolErrorResponse`: `status: Literal["error", "not_found", "unverified_caller"]`, `error_code: str`, `message: str`, `recovery_instructions: str`
