# Phase 1 Data Model: WhatsApp Property Rentals Customer Support

**Feature**: `001-whatsapp-rental-support` | **Date**: 2026-12-01

## 1. Relational Entities (`app/store.py` — SQLite)

### 1.1 `Property` (`properties` table)
Represents a managed short-term or residential rental unit.

| Field | Type | Constraints | Description |
|---|---|---|---|
| `property_id` | `TEXT` | `PRIMARY KEY`, required, pattern `^[A-Z0-9_-]{3,20}$` | Unique property code (e.g., `PROP-LOFT-01`) |
| `name` | `TEXT` | `NOT NULL`, length `3..120` | Human-readable listing title |
| `city` | `TEXT` | `NOT NULL`, length `2..80` | City / neighborhood |
| `address_public` | `TEXT` | `NOT NULL`, length `5..200` | General street/area safe for prospective guests |
| `address_private` | `TEXT` | `NOT NULL`, length `5..250` | Full building/unit number (restricted to confirmed guests) |
| `nightly_rate_usd` | `INTEGER` | `NOT NULL`, `> 0` | Standard nightly rate in USD |
| `max_guests` | `INTEGER` | `NOT NULL`, `1..20` | Maximum occupancy |
| `amenities_json` | `TEXT` | `NOT NULL` (JSON string array) | Amenities list (AC, Parking, Pool, Workspace, etc.) |
| `house_rules` | `TEXT` | `NOT NULL`, max `1000` chars | Pet, smoking, quiet-hours, and parking rules |
| `check_in_window` | `TEXT` | `NOT NULL`, max `80` chars | Standard check-in window (e.g., `15:00 - 22:00`) |
| `check_out_time` | `TEXT` | `NOT NULL`, max `40` chars | Standard check-out deadline (e.g., `11:00`) |
| `wifi_ssid` | `TEXT` | `NOT NULL`, max `64` chars | Restricted Wi-Fi network name |
| `wifi_password` | `TEXT` | `NOT NULL`, max `64` chars | Restricted Wi-Fi password |
| `access_instructions` | `TEXT` | `NOT NULL`, max `500` chars | Restricted lockbox/smart-lock instructions |

### 1.2 `Reservation` (`reservations` table)
Represents a guest stay linked to a `Property` and keyed by E.164 WhatsApp phone.

| Field | Type | Constraints | Description |
|---|---|---|---|
| `reservation_id` | `TEXT` | `PRIMARY KEY`, required, pattern `^RES-[A-Z0-9]{4,12}$` | Unique booking reference |
| `property_id` | `TEXT` | `NOT NULL`, `FOREIGN KEY -> properties(property_id)` | Booked property |
| `guest_name` | `TEXT` | `NOT NULL`, length `2..100` | Registered primary guest name |
| `guest_phone` | `TEXT` | `NOT NULL`, pattern `^\+[1-9][0-9]{6,14}$` | Verified E.164 WhatsApp phone number (indexed) |
| `check_in_date` | `TEXT` | `NOT NULL`, ISO `YYYY-MM-DD` | Stay start date |
| `check_out_date` | `TEXT` | `NOT NULL`, ISO `YYYY-MM-DD`, `> check_in_date` | Stay end date |
| `status` | `TEXT` | `NOT NULL`, enum `confirmed`, `checked_in`, `completed`, `cancelled` | Current reservation lifecycle status |

**Authorization Rule**: `wifi_ssid`, `wifi_password`, `address_private`, and `access_instructions` are joined and returned ONLY when `guest_phone == session.state["verified_caller_phone"]` AND `status IN ('confirmed', 'checked_in')`.

### 1.3 `SupportTicket` (`support_tickets` table)
Represents a maintenance report or human-escalation request created during a WhatsApp session.

| Field | Type | Constraints | Description |
|---|---|---|---|
| `ticket_id` | `TEXT` | `PRIMARY KEY`, generated `TKT-<8-hex-upper>` | Unique ticket reference |
| `caller_phone` | `TEXT` | `NOT NULL`, pattern `^\+[1-9][0-9]{6,14}$` | Verified caller phone from session state |
| `property_id` | `TEXT` | `NULLABLE`, `FOREIGN KEY -> properties(property_id)` | Linked property if known |
| `reservation_id` | `TEXT` | `NULLABLE`, `FOREIGN KEY -> reservations(reservation_id)` | Linked active booking if matched |
| `category` | `TEXT` | `NOT NULL`, enum `maintenance`, `access_lockout`, `billing_refund`, `general_escalation`, `emergency` | Ticket classification |
| `urgency` | `TEXT` | `NOT NULL`, enum `low`, `medium`, `high`, `emergency` | Operational priority |
| `summary` | `TEXT` | `NOT NULL`, length `5..1000` | Concise issue description |
| `status` | `TEXT` | `NOT NULL`, enum `open`, `in_progress`, `resolved` (default `open`) | Ticket lifecycle state |
| `created_at` | `TEXT` | `NOT NULL`, ISO-8601 UTC timestamp | Creation timestamp |

---

## 2. Transport & Session State Models

### 2.1 `InboundWhatsAppTurn` (`app/whatsapp_inbound.py` — Validated Multipart Input)
- `sender_phone`: Required `str`, E.164 pattern `^\+[1-9][0-9]{6,14}$`
- `sender_jid`: Required `str`, max `128` chars (e.g., `15550101@s.whatsapp.net`)
- `message_id`: Required `str`, pattern `^[A-Za-z0-9._-]{1,128}$`
- `text`: Optional `str`, max `4096` chars (trimmed)
- `voice_note`: Optional `UploadFile`, max `5,242,880` bytes (5 MB), allowed `content_type` base MIME in `{"audio/ogg", "audio/mpeg", "audio/mp4", "audio/wav"}` plus Ogg/RIFF/MP3/MP4 header magic-byte check.
- **Constraint**: At least one of non-empty `text` or valid `voice_note` MUST be supplied.

### 2.2 `ADK Session State` (`VertexAiSessionService` / `InMemorySessionService`)
- `user_id`: Set to normalized `sender_phone` (e.g., `+15550101`).
- `session_id`: Deterministic active thread key `wa_<digits>` (rotatable via reset command or TTL).
- `state["verified_caller_phone"]`: Authoritative E.164 caller phone written by `whatsapp_inbound.py` prior to `runner.run_async(...)`.
- `state["channel"]`: `"whatsapp"`.
