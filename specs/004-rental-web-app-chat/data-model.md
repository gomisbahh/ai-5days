# Data Model: Basic Property Rentals Web App with Floating Agent Chat & Omnichannel Parity

## 1. SQLite Schema Additions (`app/store.py`)

### 1.1 `web_chat_sessions`
Tracks active browser chat widget sessions bound to `HttpOnly` cookies (never exposed to `localStorage`).

| Column | SQLite Type | Constraints & Validation Rules |
| :--- | :--- | :--- |
| `web_session_token_hash` | `TEXT PRIMARY KEY` | SHA-256 hex digest (`64` chars) of the raw `HttpOnly` `rental_web_sid` cookie token (raw token never stored in plaintext in DB) |
| `adk_session_id` | `TEXT NOT NULL` | `web_<12-hex>`, `CHECK (length(adk_session_id) BETWEEN 6 AND 64)` |
| `adk_user_id` | `TEXT NOT NULL` | `web_user_<12-hex>`, `CHECK (length(adk_user_id) BETWEEN 6 AND 64)` |
| `csrf_token_hash` | `TEXT NOT NULL` | SHA-256 hex digest (`64` chars) of the session's CSRF token |
| `failed_verify_attempts` | `INTEGER NOT NULL` | `DEFAULT 0 CHECK (failed_verify_attempts >= 0)` (locked at `>= 5`) |
| `invalidated` | `INTEGER NOT NULL` | `DEFAULT 0 CHECK (invalidated IN (0, 1))` |
| `created_at` | `TEXT NOT NULL` | ISO-8601 UTC timestamp |
| `expires_at` | `TEXT NOT NULL` | ISO-8601 UTC timestamp (`created_at + 2 hours`) |

**Indexes**:
- `idx_web_chat_sessions_adk ON web_chat_sessions(adk_session_id)`

---

### 1.2 `web_chat_messages`
Ordered transcript & proactive notification stream for a Web App `adk_session_id`.

| Column | SQLite Type | Constraints & Validation Rules |
| :--- | :--- | :--- |
| `message_id` | `INTEGER PRIMARY KEY AUTOINCREMENT` | Monotonic cursor used by `GET /web/chat/events?after_id=...` |
| `adk_session_id` | `TEXT NOT NULL` | `CHECK (length(adk_session_id) BETWEEN 6 AND 64)` |
| `sender_role` | `TEXT NOT NULL` | `CHECK (sender_role IN ('user', 'agent', 'system_notice'))` |
| `message_text` | `TEXT NOT NULL` | `CHECK (length(message_text) BETWEEN 1 AND 8000)` |
| `hitl_status` | `TEXT NOT NULL` | `DEFAULT 'none' CHECK (hitl_status IN ('none', 'pending_confirmation'))` |
| `created_at` | `TEXT NOT NULL` | ISO-8601 UTC timestamp |

**Indexes**:
- `idx_web_chat_messages_session_id ON web_chat_messages(adk_session_id, message_id)`

---

## 2. Pydantic Input/Output Contracts (`app/schemas.py`)

### 2.1 `WebBookingVerifyRequest`
- `reservation_id`: `str` (`pattern=r"^RES-[A-Z0-9]{4,12}$"`, description: `"Booking reference ID such as 'RES-AUST101'."`)
- `registered_phone`: `str` (`min_length=7`, `max_length=24`, description: `"Phone number registered on the reservation in E.164 format such as '+15550101'."`)

### 2.2 `WebBookingVerifyResponse`
- `status`: `Literal["verified"]`
- `reservation_id`: `str`
- `property_id`: `str`
- `property_name`: `str`
- `guest_name`: `str`
- `check_in_date`: `str`
- `check_out_date`: `str`
- `booking_status`: `str`
