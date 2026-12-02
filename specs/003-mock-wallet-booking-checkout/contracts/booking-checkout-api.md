# Interface Contracts: Mock Digital Wallet Payment Link & Automated Booking Confirmation

## 1. ADK Tool Contracts (End-to-End Customer Room Finding, Booking & Stay Lifecycle)

### `search_available_properties` (`property_concierge_agent`)
- Searches all managed properties by `check_in_date`, `check_out_date`, `guests_count`, optional `city_or_keyword`, optional `max_nightly_rate_usd`, and optional `bringing_pet`, returning all open properties with exact `nights`, `pet_fee_usd`, and `total_price_usd`.

### `check_booking_payment_status` (`property_concierge_agent`, `guest_operations_agent`)
- Checks status of a specific `checkout_token` or the caller/session's latest Mock Digital Wallet checkout (`pending`, `paid` with `RES-...`, or `expired`).

### `modify_or_reschedule_reservation` (`guest_operations_agent`)
- Updates `check_in_date`, `check_out_date`, `guests_count`, or `special_requests` on a verified reservation (`RES-...`): applies immediately (with `RFD-...` simulated wallet credit if fewer nights) or returns a Mock Digital Wallet top-up link when extending nights (`price_delta_usd > 0`).

### `manage_stay_checkin_checkout` (`guest_operations_agent`)
- Executes `check_in` (`confirmed -> checked_in`), `request_late_checkout` (approves `13:00` checkout when no same-day turnover conflicts), or `check_out` (`checked_in -> completed`).

### `cancel_reservation` (`guest_operations_agent`, `billing_and_escalation_agent`)
- Cancels an upcoming `confirmed` reservation (`status -> 'cancelled'`) for the verified guest and issues a MockPay Wallet refund reference (`RFD-...`).

### `create_booking_checkout_link`
- **Assigned Agent**: `property_concierge_agent` (`gemini-4-hydrogen`)
- **Parameters**:
  - `property_id`: `"PROP-LOFT-01" | "PROP-VILLA-02" | "PROP-TOWN-03"`
  - `check_in_date`: `YYYY-MM-DD`
  - `check_out_date`: `YYYY-MM-DD` (must be `> check_in_date`, max 60 nights)
  - `guest_name`: `str` (`2..100` chars)
  - `guests_count`: `int` (`1..20`, validated `<= property.max_guests`)
  - `contact_phone`: `str = ""` (ignored when `channel == 'whatsapp'` in favor of `verified_caller_phone`; required in E.164 format when chatting in Web Playground with no bound caller phone)
- **Success Output (`BookingCheckoutResponse`)**:
  ```json
  {
    "status": "payment_link_created",
    "checkout_token": "chk_9fA2xL...",
    "payment_url": "http://127.0.0.1:8000/checkout/chk_9fA2xL...",
    "property_id": "PROP-LOFT-01",
    "property_name": "Downtown Loft Austin",
    "city": "Austin",
    "guest_name": "Misbah H",
    "guests_count": 2,
    "check_in_date": "2026-07-10",
    "check_out_date": "2026-07-13",
    "nights": 3,
    "nightly_rate_usd": 185,
    "amount_usd": 555,
    "expires_at": "2026-12-02T10:55:00Z"
  }
  ```
- **Guided Error Codes**:
  - `DATES_UNAVAILABLE` (`recovery_instructions`: offer alternative dates or properties)
  - `GUEST_CAPACITY_EXCEEDED` (`recovery_instructions`: inform guest of `max_guests` limit or suggest a larger property such as `PROP-VILLA-02`)
  - `MISSING_CONTACT_PHONE` (`recovery_instructions`: ask the guest for their E.164 phone number, e.g. `+15550199`, and retry)
  - `INVALID_DATE_RANGE` (`recovery_instructions`: verify `YYYY-MM-DD` format and `check_out_date > check_in_date`)

---

## 2. Hosted Mock Digital Wallet Web Contracts (`app/checkout_web.py`)

### 2.1 `GET /checkout/{checkout_token}`
- **Purpose**: Render mobile-responsive Mock Digital Wallet HTML checkout page (or paid receipt / expired notice).
- **Security Headers**:
  - `Content-Security-Policy: default-src 'self'; script-src 'self' 'nonce-<b64>'; style-src 'self' 'nonce-<b64>'; img-src 'self' data:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'`
  - `X-Frame-Options: DENY`
  - `X-Content-Type-Options: nosniff`
  - `Cache-Control: no-store`
  - `Permissions-Policy: camera=(), microphone=(), geolocation=()`
- **Cookies Set (when `status == 'pending'`)**:
  - `checkout_csrf` (or `__Host-checkout_csrf` over HTTPS): `HttpOnly; SameSite=Strict; Max-Age=1800; Path=/checkout`
- **UI Elements**:
  - Property summary (`property_name`, `city`, `check_in_date` → `check_out_date`, `nights`, `guests_count`, `guest_name`, masked phone `***-***-0199`, itemized `amount_usd`)
  - Selectable radio options for Mock Digital Wallet instruments (`MockPay Wallet Balance ($2,500.00 available) •••• 8821`, `Apple Pay Mock •••• 4242`, `Google Pay Mock •••• 1094`, `Visa Virtual Card •••• 4242`)
  - `<form method="post" action="/checkout/{checkout_token}/pay">` with hidden `csrf_token`
- **HTTP Status Codes**:
  - `200 OK`: Active pending checkout page OR completed receipt page (`status == 'paid'`)
  - `404 Not Found`: Unknown or malformed `checkout_token`
  - `410 Gone`: Expired or date-conflicted checkout page with friendly instructions to request a new link in chat
  - `429 Too Many Requests`: Per-IP checkout rate limit exceeded

### 2.2 `POST /checkout/{checkout_token}/pay`
- **Content-Type**: `application/x-www-form-urlencoded`
- **Form Fields**:
  - `csrf_token`: `str` (must match `checkout_csrf` cookie via `hmac.compare_digest`)
  - `wallet_method`: `"mockpay_balance" | "apple_pay_mock" | "google_pay_mock" | "card_4242_mock"`
- **Server-Side Side Effects (on first transition `pending -> paid`)**:
  1. Atomically verify `expires_at > now` and zero reservation overlap; insert `confirmed` reservation `RES-<8-hex-upper>` and update `booking_checkouts`.
  2. Append `state_delta={"has_verified_active_stay": True, "confirmed_session_reservation_ids": [...]}` to the originating ADK session and execute `runner.run_async(...)` with a verified `[PAYMENT_GATEWAY_NOTIFICATION]` message so the agent generates and records the booking confirmation message in the session.
  3. When `channel == 'whatsapp'` and `sender_jid` is present, insert the confirmation reply into `outbound_whatsapp_notifications`.
- **HTTP Status Codes**:
  - `200 OK`: Renders confirmed Digital Wallet receipt HTML displaying `RES-...`, `PAY-...`, check-in window, and confirmation notice ("Our WhatsApp assistant has been notified and confirmed your booking!")
  - `403 Forbidden`: Missing or invalid `csrf_token`
  - `409 Conflict`: Property dates were booked by another guest prior to payment completion
  - `410 Gone`: Checkout link expired

---

## 3. Outbound WhatsApp Notification Bridge Contracts (`app/whatsapp_inbound.py` & `whatsapp-bridge/`)

### 3.1 `GET /whatsapp/outbound?limit=10`
- **Authentication**: `X-Bridge-Secret` (`hmac.compare_digest`) locally, or Google Cloud IAM `Authorization: Bearer <token>` on Agent Runtime.
- **Response (`200 OK`)**:
  ```json
  {
    "status": "ok",
    "notifications": [
      {
        "notification_id": "NTF-8A12F09C11",
        "recipient_jid": "15550199@s.whatsapp.net",
        "recipient_phone": "+15550199",
        "reservation_id": "RES-7D31B04A",
        "message_text": "Payment received! Your booking RES-7D31B04A at Downtown Loft Austin (2026-07-10 to 2026-07-13) is confirmed..."
      }
    ]
  }
  ```

### 3.2 `POST /whatsapp/outbound/{notification_id}/ack`
- **Authentication**: Same as `GET /whatsapp/outbound`.
- **Response (`200 OK`)**:
  ```json
  {
    "status": "acknowledged",
    "notification_id": "NTF-8A12F09C11"
  }
  ```
