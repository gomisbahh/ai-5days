# Feature Specification: Basic Property Rentals Web App with Floating Agent Chat & Omnichannel Parity

**Feature Branch**: `[004-rental-web-app-chat]`

**Created**: 2026-12-02

**Status**: Draft

**Input**: User description: "I like to make improvment by introduing a web interface for the the rental agentic solution. the web interface / app will be basic . the web app will have icon to start chatting with the agent. so beside whatsapp interface, there will be the web app. the agent behaviour should be identical as much as possible across all interfaces."

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Browse Basic Rental Web App & Open Floating Chat Icon (Priority: P1)

A prospective or current guest visits the Property Rentals web application in their desktop or mobile browser. They see a clean, lightweight storefront showcasing the managed rental properties (city, nightly price, guest capacity, check-in/check-out hours, and key amenities) along with a floating chat launcher icon in the bottom-right corner. Clicking the chat icon (or clicking a quick "Ask / Book" action on any property card) opens a conversational chat drawer where they can message the rental assistant immediately and continue multi-turn conversations seamlessly.

**Why this priority**: Provides the customer-facing web channel alongside WhatsApp with a familiar floating chat-icon entry point.

**Independent Test**: Open the web app URL in a browser, verify all public rental listings render without private access credentials, click the floating chat icon to open the chat drawer, send a message, and verify the assistant replies in-drawer and preserves conversation history across follow-up turns and page reloads.

**Acceptance Scenarios**:

1. **Given** a visitor opens the rental web app, **When** the page loads, **Then** they see the public property catalog cards (with zero private addresses, Wi-Fi passwords, or door PINs exposed) and a visible floating chat icon in the bottom-right corner while the chat drawer starts collapsed.
2. **Given** the chat drawer is collapsed, **When** the visitor clicks the floating chat icon (or clicks "Ask / Book with AI" on a property card), **Then** the chat drawer opens smoothly, focuses the message input (pre-filling or sending the property inquiry when triggered from a card), and displays a welcome prompt.
3. **Given** an active web chat conversation, **When** the visitor sends multiple follow-up messages or refreshes the browser page, **Then** the web app restores their ongoing session messages and preserves multi-turn context.

---

### User Story 2 - Identical End-to-End Agent Behavior Across Web App & WhatsApp (Priority: P1)

Whether a customer interacts via WhatsApp or via the Web App chat widget, the assistant behaves identically across the entire rental lifecycle: answering text and spoken voice notes, searching available properties, generating clickable Mock Digital Wallet booking links, pushing automatic booking confirmation messages into the chat as soon as payment completes, verifying existing reservations so returning guests can check Wi-Fi/door PINs or modify/cancel stays, logging maintenance tickets, and surfacing manager-approval notices for high-stakes requests.

**Why this priority**: Ensures one unified, consistent customer experience across both channels rather than a degraded web chatbot.

**Independent Test**: From the Web App chat drawer, test (a) recording/uploading a short voice note or text to search & book a property, (b) paying in the opened Mock Digital Wallet tab and observing the confirmation message appear automatically in the Web App chat drawer, and (c) verifying an existing booking with its reservation ID + phone number to retrieve arrival instructions or reschedule.

**Acceptance Scenarios**:

1. **Given** a customer chatting in the Web App asks to book an open property, **When** the assistant generates a Mock Digital Wallet payment link, **Then** the link renders as a clickable link in the chat bubble, and completing payment in the Digital Wallet tab automatically delivers the assistant's `RES-...` booking confirmation message into the Web App chat drawer (displaying an unread badge on the floating icon if the drawer is minimized).
2. **Given** a customer in the Web App clicks the voice-note control to record or attach a short spoken audio message (`<= 5 MB`), **When** the audio is sent, **Then** the assistant listens to the audio and responds in the same language with identical tool capabilities as WhatsApp voice notes.
3. **Given** an existing guest opens the Web App (where no WhatsApp phone identity is automatically attached) and wants to check Wi-Fi/door PINs, check in, reschedule, cancel, or request a goodwill credit for a prior booking, **When** the guest provides both their matching reservation ID (`RES-...`) and registered phone number, **Then** the assistant verifies ownership for that web session and performs the exact same stay operations as on WhatsApp—while rejecting mismatched reservation/phone pairs.

---

### User Story 3 - Safe Session Reset / End Chat on Shared Browsers (Priority: P2)

A guest using the Web App can end or reset their chat session at any time via a clear header control inside the chat drawer, invalidating the active web session so subsequent users on that browser cannot view prior messages or verified booking context.

**Why this priority**: Protects guest privacy on shared computers and makes testing fresh customer journeys effortless.

**Independent Test**: Verify a booking in the Web App chat drawer, click the "New Chat" reset control, and confirm the chat transcript clears and a new unverified session is started.

**Acceptance Scenarios**:

1. **Given** an active Web App chat session with prior messages or verified reservation state, **When** the user clicks the "New Chat" control, **Then** the server invalidates the previous web session identifier, clears client chat state, and starts a clean session.

---

### Edge Cases

- **Minimized chat drawer during payment completion**: If the user minimizes the chat drawer while completing payment in another browser tab, the floating chat icon displays an unread notification badge so the user sees their booking confirmation arrived.
- **Mismatched reservation verification attempt**: If a web visitor guesses a phone number (`+15550101`) without the matching `RES-...` reservation ID (or provides a wrong phone for a reservation ID), verification fails safely without disclosing whether other bookings exist on that phone.
- **Microphone permission denied or unsupported browser**: If browser microphone access is denied or unavailable, the user can still attach an audio file or type text messages seamlessly with a clear inline status notice (no blocking browser popups).
- **Oversized audio or flood protection**: Audio clips exceeding 5 MB or rapid message floods receive polite inline error feedback without crashing the chat drawer.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The system MUST serve a responsive, customer-facing Property Rentals web application displaying public property cards (name, city, public neighborhood, nightly rate, max guests, check-in/out windows, and amenities) without exposing restricted stay credentials.
- **FR-002**: The web application MUST display a persistent floating chat launcher icon that toggles an interactive assistant chat drawer (plus quick-launch triggers on property cards).
- **FR-003**: The Web App chat channel MUST execute against the identical multi-agent assistant, domain tools, safety guardrails, and Human-in-the-Loop confirmation rules used by the WhatsApp interface.
- **FR-004**: The Web App chat drawer MUST support both text messages and spoken voice-note audio messages (up to 5 MB) in parity with WhatsApp.
- **FR-005**: Clickable Mock Digital Wallet checkout URLs shared by the assistant MUST open safely from the Web App chat drawer, and asynchronous payment-completion confirmations MUST appear automatically in the originating Web App chat drawer (with an unread badge when minimized) within 10 seconds of payment.
- **FR-006**: For returning guests on the Web App who booked previously (such as over WhatsApp), the assistant MUST support verifying booking ownership when the guest supplies both their exact reservation ID (`RES-...`) and matching registered phone number, unlocking identical post-booking stay self-service and HITL escalation capabilities for that session while blocking phone-only spoofing.
- **FR-007**: Web chat sessions MUST use secure, expiring server-managed cookies (`HttpOnly`, anti-forgery protected, zero sensitive tokens in browser local storage) and provide a one-click session reset ("New Chat") action.

### Key Entities *(include if feature involves data)*

- **Web Chat Session**: Represents an active browser customer conversation bound to an `HttpOnly` session identifier, storing its linked assistant session ID, CSRF token, read cursor for proactive notifications, and expiration timestamp.
- **Proactive Web Chat Event**: Represents an asynchronous assistant message (such as a post-payment `RES-...` confirmation) delivered to the originating Web Chat Session's event stream and unread indicator.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Visitors loading the rental web app see property listings and the floating chat icon in under 1 second on standard connections.
- **SC-002**: 100% of core customer journeys (property search, availability check, Mock Digital Wallet booking + proactive confirmation, verified Wi-Fi/check-in lookup, date rescheduling, self check-in/late check-out/check-out, upcoming cancellation, maintenance ticketing, and HITL credit/override pause) function identically across both WhatsApp and the Web App chat drawer.
- **SC-003**: Asynchronous payment confirmations appear automatically in the Web App chat drawer within 5 seconds of completing Mock Digital Wallet payment without requiring the user to send another chat prompt.
- **SC-004**: 0% of unauthenticated Web App visitors can access another guest's private stay details by supplying only a phone number without either completing payment in that session or matching both `RES-...` and registered phone.

## Assumptions

- The Customer Web App is mounted at `/web` (with `/portal` redirecting to `/web`) on the unified application server so existing developer tooling (`/dev-ui`), `/checkout/*`, `/whatsapp/*`, and A2A routes remain 100% preserved.
- Because the customer asked for a **basic** web interface focused on parity with WhatsApp, the storefront intentionally keeps a clean single-page layout (property cards + floating chat icon/drawer) with zero external frontend framework build steps or third-party CDN dependencies.
