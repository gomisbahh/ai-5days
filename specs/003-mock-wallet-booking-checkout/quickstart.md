# Quickstart Validation Guide: Mock Digital Wallet Payment Link & Booking Confirmation

## Prerequisites

- Python 3.12 virtual environment synced (`uv sync --all-extras`)
- Node.js 22+ installed for WhatsApp testing (`npm --prefix whatsapp-bridge install`)
- Active Google Cloud ADC credentials (`gcloud auth application-default print-access-token`) and `.env` configured

---

## Scenario A: End-to-End Test via Unified Local Server + Browser (Fastest)

1. **Start the ADK + Checkout + WhatsApp FastAPI Server** (serves ADK Web UI, `/checkout/*`, and `/whatsapp/*` on `127.0.0.1:8000`):
   ```bash
   uv run uvicorn app.fast_api_app:app --host 127.0.0.1 --port 8000
   ```
2. **Open ADK Web UI** at `http://127.0.0.1:8000` (select `app`) and send:
   > `I want to book Downtown Loft Austin from 2026-08-10 to 2026-08-13 for 2 guests. My name is Misbah H and my phone is +15550199.`
3. **Verify Payment Link**:
   - Confirm `property_concierge_agent` checks availability, calculates `3 nights × $185 = $555`, and returns a clickable `http://127.0.0.1:8000/checkout/chk_...` link (instead of declining booking requests).
4. **Pay in Mock Digital Wallet**:
   - Open the `http://127.0.0.1:8000/checkout/chk_...` link in your browser.
   - Select a Mock Digital Wallet option (e.g., **MockPay Wallet Balance** or **Apple Pay Mock**) and click **Pay $555 USD Now**.
   - Confirm the browser renders a **Payment Confirmed** receipt showing your new `RES-...` reservation ID and `PAY-...` payment reference.
5. **Verify Agent Notification & Self-Service Unlock**:
   - Refresh or continue in the chat session: confirm the agent received the payment notification, posted a booking confirmation message with your `RES-...` ID, and answers `"What is my Wi-Fi password and check-in code?"` with the verified arrival instructions for that booking.

---

## Scenario B: Live End-to-End WhatsApp Chat + Proactive Confirmation Push

1. **Terminal 1 — Start Python Backend**:
   ```bash
   uv run uvicorn app.fast_api_app:app --host 127.0.0.1 --port 8000
   ```
2. **Terminal 2 — Start Low-Memory Baileys Bridge**:
   ```bash
   npm --prefix whatsapp-bridge start
   ```
3. **Book from WhatsApp**:
   - Send a WhatsApp message: `"Hi, I'd like to book Red Sea Villa Jeddah from 2026-09-01 to 2026-09-04 for 4 guests under Misbah."`
   - Tap the Mock Digital Wallet link sent back in WhatsApp (`http://127.0.0.1:8000/checkout/chk_...` or your configured `CHECKOUT_BASE_URL`).
   - Complete payment on the Mock Digital Wallet page.
   - Within ~3 seconds (without sending any new WhatsApp message), verify your WhatsApp chat automatically receives the agent's booking confirmation message with `RES-...`!

---

## Scenario C: Standalone `adk web` / `agents-cli playground` Fallback

If you launch `adk web` directly instead of `uvicorn app.fast_api_app:app`:
```bash
uv run adk web --port 8000
```
`create_booking_checkout_link` automatically boots the loopback checkout listener on `http://127.0.0.1:8088/checkout/chk_...` wired to the live `adk web` session service so clicking the link still opens the Mock Digital Wallet and notifies the agent session.

---

## Automated Test & Eval Commands

```bash
uv run pytest tests/unit/ -v
npm --prefix whatsapp-bridge test
uv run ruff check . && uv run codespell
agents-cli eval run --dataset tests/eval/datasets/rental_support.json
```
