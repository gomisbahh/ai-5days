# rental-support-agent

Multimodal **Property Rentals Customer Support AI Solution** built with **Google ADK (`adk_python`)**, governed by **GitHub Spec Kit (`specify`)**, connected to live WhatsApp chats (Text + Voice Notes) via an ultra-low-memory **Baileys (`@whiskeysockets/baileys`)** bridge, and deployed to **Google Agent Platform Runtime (`agent_runtime`)**.

## Project Structure

```text
ai-5days/
├── .specify/                        # GitHub Spec Kit constitution, templates & scripts
│   └── memory/constitution.md       # Project-wide binding principles
├── specs/001-whatsapp-rental-support/
│   ├── spec.md                      # User stories & functional requirements
│   ├── plan.md                      # Architecture & security verification plan
│   ├── data-model.md                # SQLite & ADK session schemas
│   ├── contracts/                   # Baileys <-> ADK multipart & IAM contract
│   └── tasks.md                     # Dependency-ordered implementation checklist
├── .agents-cli-spec.md              # Synchronized ADK specification
├── app/                             # Python ADK Multi-Agent Service (Agent Runtime)
│   ├── agent.py                     # Gemini 4 Coordinator + 3 Specialists + Resumability
│   ├── checkout_web.py              # CSP/CSRF-hardened Mock Digital Wallet web checkout + ADK callback
│   ├── guardrails.py                # Runner-wide RentalPolicyGuardrailPlugin(BasePlugin)
│   ├── schemas.py                   # Explicit Pydantic input/output JSON schemas & enums
│   ├── tools.py                     # Domain tools, checkout link generator & HITL tools
│   ├── store.py                     # Parameterized SQLite catalog, bookings, checkouts, tickets & HITL audit
│   ├── web_app.py                   # Customer Rental Web App (/web) + floating Agent Chat drawer
│   ├── whatsapp_inbound.py          # Hardened /whatsapp/inbound & /whatsapp/outbound router
│   ├── fast_api_app.py              # Unified FastAPI app (ADK + A2A + Checkout + WhatsApp)
│   └── app_utils/                   # Session/artifact/A2A utilities
├── whatsapp-bridge/                 # Low-Memory Baileys Companion Worker (~50-75 MB RAM)
│   ├── src/index.js                 # QR / Pairing Code auth & auto-reconnect loop
│   ├── src/handler.js               # Bounded 500-ID dedupe & turn routing
│   ├── src/media.js                 # Streaming .ogg voice-note decryption (5 MB cap)
│   ├── src/notifier.js              # Proactive outbound WhatsApp payment confirmation poller
│   └── src/adk-client.js            # Local (X-Bridge-Secret) & Cloud (GCP IAM) client
└── tests/                           # Unit, integration, and ADK behavioral evaluations
```

---

## Quick Start (Local End-to-End WhatsApp Testing)

### 1. Install Dependencies

```bash
uv sync --all-extras
npm --prefix whatsapp-bridge install
```

### 2. Run Automated Tests & Lint

```bash
uv run pytest tests/unit/
npm --prefix whatsapp-bridge test
agents-cli lint
```

### 3. Start Local ADK Server + Link WhatsApp via Baileys

In **Terminal 1** (ADK FastAPI server bound strictly to `127.0.0.1:8000` with auto-reload):
```bash
uv run uvicorn app.fast_api_app:app --host 127.0.0.1 --port 8000 --reload
```
- **Customer Web App Interface**: Open **`http://127.0.0.1:8000/web`** in your browser to browse rental listings and click the bottom-right **Chat with Agent** icon (supports text, voice notes, clickable Mock Digital Wallet booking links, live post-payment confirmations, and `RES-...` + phone booking verification—identical to WhatsApp!).

In **Terminal 2** (Low-memory Baileys worker, capped at `--max-old-space-size=128`):
```bash
npm --prefix whatsapp-bridge start
```

- Scan the printed QR code in **WhatsApp -> Settings -> Linked Devices -> Link a Device** (or set `PAIRING_PHONE_NUMBER=15550199999` in `whatsapp-bridge/.env` for an 8-digit pairing code).
- Both local processes automatically share `.bridge_secret` (`0600` permissions) for constant-time `X-Bridge-Secret` authentication—or set `BRIDGE_SHARED_SECRET` explicitly in `.env` and `whatsapp-bridge/.env`.
- Send either a **WhatsApp text message** or a **spoken WhatsApp voice note** from another phone!
- **Book via Mock Digital Wallet**: Ask to book an available property (e.g., `"Book Downtown Skyline Loft from 2027-02-10 to 2027-02-13 for 2 guests under Misbah"`). Open the returned `http://127.0.0.1:8000/checkout/chk_...` link in your browser, pay with the Mock Digital Wallet, and watch the agent automatically receive the payment notification and send your `RES-...` confirmation back to WhatsApp!

---

## Evaluation & Deployment to Google Agent Platform Runtime

### Run Behavioral Evaluation Suite
```bash
agents-cli eval run
```

### Deploy ADK Container to Agent Runtime
After human review and approval:
```bash
agents-cli deploy
```

### Point Baileys Bridge at Deployed Agent Runtime
Copy `remote_agent_runtime_id` from `deployment_metadata.json` into `whatsapp-bridge/.env`:
```env
AGENT_MODE=agent_runtime
AGENT_RUNTIME_RESOURCE=projects/<PROJECT>/locations/<LOCATION>/reasoningEngines/<ID>
```
Restart `npm --prefix whatsapp-bridge start`—the bridge authenticates directly with Google Cloud IAM (`google-auth-library`) against Agent Runtime's `/api/whatsapp/inbound` passthrough route while staying under `~75 MB` RAM.

---

## Adding New Features with GitHub Spec Kit

1. `/speckit-specify` — Define new user stories and acceptance criteria
2. `/speckit-plan` — Generate technical design & Constitution Check
3. `/speckit-tasks` — Generate dependency-ordered tasks
4. `/speckit-implement` — Execute tasks, run `pytest` + `node --test` + `agents-cli eval run`
