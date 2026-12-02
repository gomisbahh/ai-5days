# Feature Specification: Mock Digital Wallet Payment Link & Automated Booking Confirmation

**Feature Branch**: `[003-mock-wallet-booking-checkout]`

**Created**: 2026-12-02

**Status**: Draft

**Input**: User description: "I tested the agent, when a user attempt to book, he got this message : 'For security reasons, we don't collect payment details or finalize new bookings directly through automated WhatsApp chat.', I want to the agent to use a mockup payment gateway and generate payment link to the user , the user will open the link , it should open a web page showing mockup digital wallet , user makes the payemnt through this web page and the agent receive notification that payment completed to confirm the booking."

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Generate Hosted Payment Link During Booking Chat (Priority: P1)

A prospective guest asks in chat (text or voice note) to book a specific rental property for desired check-in and check-out dates. Instead of declining to finalize bookings, the support assistant verifies that the dates are available and within the property's guest capacity, generates a unique, expiring payment link from the mock payment gateway, and shares the clickable link along with an itemized price summary.

**Why this priority**: Without in-chat payment link generation, prospective guests hit a dead end when trying to convert an availability inquiry into an actual reservation.

**Independent Test**: Message the assistant requesting to book an open property for valid check-in/check-out dates and guest details; verify the assistant responds with the calculated stay total and a working checkout URL rather than refusing booking requests.

**Acceptance Scenarios**:

1. **Given** a rental property is available for the requested check-in and check-out dates and guest count is within capacity, **When** a user asks to book those dates and provides their name (and contact phone if chatting outside WhatsApp), **Then** the assistant generates a unique payment link and replies with the property name, dates, number of nights, total amount in USD, expiration notice, and clickable checkout URL.
2. **Given** a rental property already has an overlapping active reservation on the requested dates, **When** a user asks to book those dates, **Then** the assistant informs the user that the dates are unavailable, does not generate a payment link, and offers to check alternative dates or properties.
3. **Given** a user asks to book a property without specifying check-in/check-out dates or guest name, **When** the assistant processes the request, **Then** the assistant politely asks for the missing booking details before generating the payment link.

---

### User Story 2 - Complete Payment on Mock Digital Wallet Web Page (Priority: P1)

When the guest clicks the payment link shared by the assistant, their browser opens a dedicated, mobile-responsive Mock Digital Wallet checkout page showing the exact booking summary, total amount due, selectable digital wallet payment methods (with masked account identifiers), and a single-click payment confirmation button.

**Why this priority**: Provides a realistic, self-contained digital wallet checkout experience while keeping raw payment credentials completely outside the chat transcript.

**Independent Test**: Open a generated checkout URL in a browser, review the booking details and mock wallet balance/methods, click the pay action, and verify the page transitions cleanly to a paid receipt state showing the confirmed reservation reference.

**Acceptance Scenarios**:

1. **Given** an unpaid, unexpired payment link, **When** the guest opens the URL in a web browser, **Then** the page displays the property name, city, guest name, check-in and check-out dates, nightly rate, total amount due, mock digital wallet payment options (with masked identifiers such as `***-***-4242`), and an active payment button.
2. **Given** the guest is viewing an unpaid checkout page, **When** the guest selects a mock wallet method and submits payment, **Then** the payment gateway validates date availability, processes the mock payment once, displays a confirmed payment receipt with the new reservation ID, and prevents duplicate charges if the page is refreshed or submitted again.
3. **Given** an expired, cancelled, or non-existent checkout link, **When** someone opens the URL or attempts to submit payment, **Then** the page displays a clear status message explaining that the link is invalid or expired and instructs the guest to request a fresh link in chat.

---

### User Story 3 - Automated Agent Payment Notification & Booking Confirmation (Priority: P1)

As soon as the guest completes payment on the Mock Digital Wallet web page, the payment gateway notifies the rental support assistant. The assistant confirms the reservation in the booking system, updates the guest's conversation context, and delivers a confirmation message back to the guest confirming their reservation ID and stay details—immediately unlocking verified-guest self-service (such as Wi-Fi and check-in instructions) for that guest.

**Why this priority**: Closes the loop between the external browser checkout and the conversational assistant so the guest receives immediate confirmation in chat without manual follow-up.

**Independent Test**: Complete payment on the Mock Digital Wallet web page for a booking initiated from chat; verify that the reservation status becomes `confirmed`, the assistant receives the payment notification and records a confirmation message in the conversation, WhatsApp callers receive the proactive confirmation message in their WhatsApp chat, and subsequent guest inquiries for check-in/Wi-Fi details succeed for that reservation.

**Acceptance Scenarios**:

1. **Given** a pending booking checkout created during a WhatsApp chat, **When** the guest completes payment on the Mock Digital Wallet web page, **Then** the assistant receives the payment completion notification, finalizes the reservation as `confirmed`, and automatically sends a WhatsApp confirmation message containing the reservation ID, property name, check-in/check-out dates, and check-in window.
2. **Given** a pending booking checkout created during a web chat session, **When** the guest completes payment on the Mock Digital Wallet web page, **Then** the assistant receives the payment completion notification, records the booking confirmation message inside that same chat session, and recognizes the confirmed booking on the guest's next turn.
3. **Given** a guest has just completed payment for a new booking, **When** the guest messages from that same verified phone/session asking for their booking summary, unit address, or Wi-Fi/check-in instructions, **Then** the assistant recognizes their newly confirmed reservation and provides the authorized arrival details.

---

### Edge Cases

- **Concurrent booking race condition**: Two prospective guests generate payment links for overlapping dates on the same property; the first guest to complete payment secures the `confirmed` reservation, while the second guest's payment attempt fails safely without charging or double-booking and prompts them to choose different dates.
- **Duplicate button clicks / browser refresh**: Submitting payment multiple times on the same checkout link is idempotent—it returns the existing confirmed reservation without creating duplicate reservations or sending duplicate confirmation notifications.
- **Expired payment link**: Checkout links expire automatically after 30 minutes if unpaid so stale pricing or abandoned links cannot be completed hours later.
- **Non-WhatsApp testing channel (web playground)**: When a user tests booking in the web playground where no WhatsApp sender phone is automatically attached, the assistant asks for the guest's contact phone number in international format (or uses a guest-supplied E.164 phone for that web checkout) while continuing to enforce strict transport-bound phone identity on WhatsApp.
- **Chat card-number safety**: If a guest pastes raw credit card digits directly into chat instead of using the link, the assistant instructs them not to share card details in chat and directs them to the secure Digital Wallet payment link.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The assistant MUST support new reservation booking requests by verifying property existence, guest count limits, and open check-in/check-out date availability before creating a payment link.
- **FR-002**: The system MUST generate a unique, cryptographically unguessable payment checkout URL associated with the property, check-in/check-out dates, guest name, guest phone number, itemized total in USD, and originating chat session, expiring 30 minutes after creation.
- **FR-003**: The assistant MUST never ask for or accept raw credit card numbers, CVVs, or wallet PINs inside chat messages, directing all payment actions to the hosted Digital Wallet link.
- **FR-004**: Opening a valid payment checkout URL MUST render a responsive Mock Digital Wallet web page showing the property name, city, stay dates, night count, nightly rate, total amount in USD, masked mock wallet options, and a payment action control.
- **FR-005**: Submitting payment on the Mock Digital Wallet web page MUST verify anti-forgery protection, link validity/expiration, and real-time property date availability before marking the payment as `paid` and creating a `confirmed` reservation.
- **FR-006**: Payment submission MUST be idempotent so repeated clicks or page reloads on an already-paid checkout never create duplicate reservations or send duplicate notifications.
- **FR-007**: Immediately upon successful payment completion, the mock payment gateway MUST notify the rental support assistant on the originating conversation session so the assistant generates and records a booking confirmation message containing the `RES-...` reservation ID, property name, stay dates, total paid, and check-in window.
- **FR-008**: When the booking originated from WhatsApp, the system MUST proactively deliver the assistant's booking confirmation message to the guest's WhatsApp chat without requiring the guest to send another message first.
- **FR-009**: Once a reservation is confirmed via payment completion, the guest's session and reservation record MUST immediately qualify for verified-guest self-service (reservation lookup, arrival instructions, and support ticketing).
- **FR-010**: The assistant MUST handle the complete customer room-finding and stay lifecycle end-to-end within chat—multi-property availability & budget discovery, special requests & pet-fee calculation, payment link status checks, date/guest modifications (with Mock Digital Wallet top-up when extending nights or simulated wallet refund when shortening), self check-in, automatic late check-out approval when turnover allows, self check-out, and upcoming reservation cancellation—never claiming it cannot process bookings or reservation actions in chat.

### Key Entities *(include if feature involves data)*

- **Booking Checkout Session**: Represents a pending or completed mock payment link, tracking the unguessable checkout token, property reference, guest name, guest phone, guest count, check-in/check-out dates, nights, total USD amount, payment status (`pending`, `paid`, `expired`, `conflict`), selected mock wallet method, linked reservation ID (once paid), originating chat channel/session identifiers, creation timestamp, and expiration timestamp.
- **Reservation**: Represents an official property booking (`RES-...`), created in `confirmed` status atomically when a Booking Checkout Session transitions to `paid`.
- **Outbound Chat Notification**: Represents a proactive assistant message queued upon asynchronous events (such as payment completion) for reliable delivery to the guest's active WhatsApp chat and acknowledgment once sent.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Prospective guests requesting available dates receive an accurate quote and working Digital Wallet payment link in a single assistant turn (under 10 seconds).
- **SC-002**: Guests can open the Digital Wallet web page and complete mock payment in under 30 seconds on desktop or mobile browsers with zero raw payment credentials entered in chat.
- **SC-003**: 100% of completed mock wallet payments result in exactly one `confirmed` reservation record, an updated conversation history confirmation from the assistant, and (for WhatsApp chats) proactive WhatsApp message delivery within 10 seconds of payment.
- **SC-004**: 0% of overlapping concurrent payment attempts result in double-booked reservation dates for the same property.

## Assumptions

- Checkout links do not lock or block property dates while `pending`; dates are atomically verified and reserved at the moment payment is completed (standard instant-checkout hotel/short-term rental model), with a 30-minute checkout link TTL.
- Currency is standardized in USD matching existing property nightly rates (`nightly_rate_usd × nights`, no extra hidden fees in the prototype).
- In the local/prototype environment, the Mock Digital Wallet offers pre-populated simulated payment methods (such as MockPay Wallet Balance, Apple Pay Mock, and Visa `***-***-4242`) plus an optional simulated failure/cancel toggle for testing, without connecting to live banking rails.
- On WhatsApp, the booking guest's phone number defaults automatically to their authenticated WhatsApp phone number (`verified_caller_phone`); in non-WhatsApp web playground sessions where no caller phone is bound, the assistant collects the guest's E.164 contact phone number when creating the checkout link.
