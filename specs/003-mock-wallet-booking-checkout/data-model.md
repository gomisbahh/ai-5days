# Data Model: Mock Digital Wallet Payment Link & Automated Booking Confirmation

## 1. SQLite Schema Additions (`app/store.py`)

Existing tables (`properties`, `reservations`, `support_tickets`, `goodwill_credits`, `emergency_lock_overrides`) remain intact with 100% backward compatibility. Two new tables are added:

### 1.1 `booking_checkouts`
Tracks hosted Mock Digital Wallet payment links from creation (`pending`) through atomic payment completion (`paid`), expiration (`expired`), or date-race rejection (`conflict`).

| Column | SQLite Type | Constraints & Validation Rules |
| :--- | :--- | :--- |
| `checkout_token` | `TEXT PRIMARY KEY` | `CHECK (length(checkout_token) BETWEEN 20 AND 64)`, format `chk_<24-byte-urlsafe>` (`secrets.token_urlsafe(24)`) |
| `property_id` | `TEXT NOT NULL` | `REFERENCES properties(property_id)` (`PROP-LOFT-01`, `PROP-VILLA-02`, `PROP-TOWN-03`) |
| `guest_name` | `TEXT NOT NULL` | `CHECK (length(guest_name) BETWEEN 2 AND 100)` |
| `guest_phone` | `TEXT NOT NULL` | `CHECK (length(guest_phone) BETWEEN 8 AND 16)`, normalized E.164 (`^\+[1-9][0-9]{6,14}$`) |
| `guests_count` | `INTEGER NOT NULL` | `CHECK (guests_count BETWEEN 1 AND 20)` and `<= properties.max_guests` |
| `check_in_date` | `TEXT NOT NULL` | ISO `YYYY-MM-DD` (`^\d{4}-\d{2}-\d{2}$`) |
| `check_out_date` | `TEXT NOT NULL` | ISO `YYYY-MM-DD` (`CHECK (check_out_date > check_in_date)`), max `60` nights |
| `nights` | `INTEGER NOT NULL` | `CHECK (nights BETWEEN 1 AND 60)` |
| `amount_usd` | `INTEGER NOT NULL` | `CHECK (amount_usd > 0)` (`nights * nightly_rate_usd`) |
| `status` | `TEXT NOT NULL` | `DEFAULT 'pending' CHECK (status IN ('pending', 'paid', 'expired', 'conflict'))` |
| `wallet_method` | `TEXT NULL` | Nullable until paid; `CHECK (wallet_method IS NULL OR wallet_method IN ('mockpay_balance', 'apple_pay_mock', 'google_pay_mock', 'card_4242_mock'))` |
| `payment_reference` | `TEXT NULL` | Nullable until paid; `PAY-<10-hex-upper>` |
| `reservation_id` | `TEXT NULL` | Nullable until paid; `REFERENCES reservations(reservation_id)` (`RES-<8-hex-upper>`) |
| `app_name` | `TEXT NOT NULL` | ADK app name (`'app'`), `CHECK (length(app_name) BETWEEN 1 AND 64)` |
| `user_id` | `TEXT NOT NULL` | Originating ADK session `user_id`, `CHECK (length(user_id) BETWEEN 1 AND 128)` |
| `session_id` | `TEXT NOT NULL` | Originating ADK `session_id`, `CHECK (length(session_id) BETWEEN 1 AND 128)` |
| `channel` | `TEXT NOT NULL` | `'whatsapp'` or `'web'`, `CHECK (channel IN ('whatsapp', 'web'))` |
| `sender_jid` | `TEXT NOT NULL` | `DEFAULT ''`, `CHECK (length(sender_jid) <= 128)` (populated when `channel = 'whatsapp'`) |
| `checkout_type` | `TEXT NOT NULL` | `DEFAULT 'new_booking' CHECK (checkout_type IN ('new_booking', 'modification'))` |
| `target_reservation_id` | `TEXT NULL` | Nullable; populated when `checkout_type = 'modification'` to update existing `RES-...` upon payment |
| `special_requests` | `TEXT NOT NULL` | `DEFAULT '' CHECK (length(special_requests) <= 500)` |
| `bringing_pet` | `INTEGER NOT NULL` | `DEFAULT 0 CHECK (bringing_pet IN (0, 1))` |
| `created_at` | `TEXT NOT NULL` | ISO-8601 UTC timestamp |
| `expires_at` | `TEXT NOT NULL` | ISO-8601 UTC timestamp (`created_at + 30 minutes`) |
| `paid_at` | `TEXT NULL` | ISO-8601 UTC timestamp when `status` transitions to `'paid'` |

**Indexes**:
- `idx_booking_checkouts_status_expires ON booking_checkouts(status, expires_at)`
- `idx_booking_checkouts_reservation ON booking_checkouts(reservation_id)`

**State Transitions**:
- `pending -> paid`: Atomic `BEGIN IMMEDIATE` check verifying `expires_at > now` and zero overlap in `reservations` (`status IN ('confirmed', 'checked_in')`), inserting `reservations` row (`RES-<8-hex-upper>`, `status='confirmed'`) and updating `booking_checkouts`.
- `pending -> expired`: Lazy transition when accessed or submitted after `expires_at <= now`.
- `pending -> conflict`: Transition when `POST /checkout/{checkout_token}/pay` detects another reservation claimed overlapping dates while checkout was `pending`.
- `paid -> paid` (Idempotent re-submit): Returns existing `reservation_id` and `payment_reference` with `already_paid = True` and triggers zero duplicate notifications.

---

### 1.2 `outbound_whatsapp_notifications`
Durable, bounded delivery queue for asynchronous outbound WhatsApp messages (such as payment-completed booking confirmations).

| Column | SQLite Type | Constraints & Validation Rules |
| :--- | :--- | :--- |
| `notification_id` | `TEXT PRIMARY KEY` | `NTF-<10-hex-upper>` |
| `recipient_jid` | `TEXT NOT NULL` | `CHECK (length(recipient_jid) BETWEEN 5 AND 128)` |
| `recipient_phone` | `TEXT NOT NULL` | `CHECK (length(recipient_phone) BETWEEN 8 AND 16)`, E.164 format |
| `reservation_id` | `TEXT NULL` | `REFERENCES reservations(reservation_id)` |
| `message_text` | `TEXT NOT NULL` | `CHECK (length(message_text) BETWEEN 1 AND 4096)` |
| `status` | `TEXT NOT NULL` | `DEFAULT 'pending' CHECK (status IN ('pending', 'sent'))` |
| `created_at` | `TEXT NOT NULL` | ISO-8601 UTC timestamp |
| `sent_at` | `TEXT NULL` | ISO-8601 UTC timestamp set upon `/whatsapp/outbound/{notification_id}/ack` |

**Indexes**:
- `idx_outbound_whatsapp_status_created ON outbound_whatsapp_notifications(status, created_at)`

---

## 2. Pydantic Input/Output Contracts (`app/schemas.py`)

### 2.1 `WalletMethodLiteral`
```python
WalletMethodLiteral = Literal[
    "mockpay_balance",
    "apple_pay_mock",
    "google_pay_mock",
    "card_4242_mock",
]
```

### 2.2 `BookingCheckoutRequest`
- `property_id`: `PropertyIdLiteral` (`"PROP-LOFT-01"`, `"PROP-VILLA-02"`, `"PROP-TOWN-03"`)
- `check_in_date`: `str` (`pattern=r"^\d{4}-\d{2}-\d{2}$"`)
- `check_out_date`: `str` (`pattern=r"^\d{4}-\d{2}-\d{2}$"`)
- `guest_name`: `str` (`min_length=2`, `max_length=100`)
- `guests_count`: `int` (`ge=1`, `le=20`)
- `contact_phone`: `str = ""` (`max_length=24`, optional when `verified_caller_phone` is already bound in session; required E.164 phone in web playground sessions without a bound phone)

### 2.3 `BookingCheckoutResponse`
- `status`: `Literal["payment_link_created"]`
- `checkout_token`: `str`
- `payment_url`: `str`
- `property_id`: `str`
- `property_name`: `str`
- `city`: `str`
- `guest_name`: `str`
- `guests_count`: `int`
- `check_in_date`: `str`
- `check_out_date`: `str`
- `nights`: `int`
- `nightly_rate_usd`: `int`
- `amount_usd`: `int`
- `expires_at`: `str`
