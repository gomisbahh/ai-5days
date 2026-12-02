# Quickstart Validation Guide: Customer Property Rentals Web App & Floating Chat

## 1. Start the Unified Server

```bash
uv run uvicorn app.fast_api_app:app --host 127.0.0.1 --port 8000 --reload
```

## 2. Test the Customer Web App & Floating Chat Icon

1. Open **`http://127.0.0.1:8000/web`** in your browser.
2. Verify the basic rental storefront displays the 3 property cards (**Downtown Skyline Loft** in Austin, **Seaside Palm Villa** in Jeddah, **Old Town Family Townhouse** in Chicago) and the floating **Chat with Agent** icon button in the bottom-right corner.
3. Click the floating chat icon (or click **Ask / Book with AI** on any property card) to open the chat drawer.

## 3. Verify Identical Omnichannel Agent Journeys on `/web`

- **Journey A — Search, Book & Live Payment Confirmation**:
  1. Ask in the chat drawer: `"Book Seaside Palm Villa from 2027-04-10 to 2027-04-13 for 4 guests under Misbah H, phone +15550199"`.
  2. Click the `/checkout/chk_...` link directly inside the agent's chat bubble (opens the Mock Digital Wallet in a new tab).
  3. Click **Pay Now** in the Mock Digital Wallet tab and switch back to `http://127.0.0.1:8000/web`—within ~2.5 seconds, watch the agent's `RES-...` booking confirmation message appear **automatically** inside the chat drawer!
- **Journey B — Voice Note Parity**:
  1. Click the microphone button in the chat drawer, speak a short question (e.g., `"Does the Austin loft allow small dogs?"`), and click Stop/Send—verify the agent answers your spoken question.
- **Journey C — Returning Guest Verification (`RES-...` + Phone)**:
  1. Click **New Chat** in the chat header to start a clean session.
  2. Send: `"Hi, my booking is RES-AUST101 and my registered phone is +15550101. What is my Wi-Fi password and door code?"`
  3. Verify the agent verifies your reservation + phone pair and shares the arrival instructions identically to WhatsApp!

## 4. Automated Test & Eval Suite

```bash
uv run pytest tests/unit/ -v
npm --prefix whatsapp-bridge test
uv run ruff check . && uv run codespell
agents-cli eval run --dataset tests/eval/datasets/rental_support.json
```
