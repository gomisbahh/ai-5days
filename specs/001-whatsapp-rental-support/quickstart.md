# Quickstart & Validation Guide: WhatsApp Property Rentals Support

**Feature**: `001-whatsapp-rental-support` | **Date**: 2026-12-01

## Prerequisites

- Python `3.11+` and `uv`
- `google-agents-cli ~= 1.16.0` (`agents-cli --version`)
- Node.js `22+` and `npm`
- Google Cloud project with Vertex AI / Agent Platform API enabled (`gcloud auth application-default login`)
- A dedicated WhatsApp phone number (secondary SIM / test device recommended) for QR or Pairing Code linking

---

## 1. Local Setup

1. Install Python dependencies:
   ```bash
   uv sync
   ```
2. Copy `.env.example` to `.env` and set:
   - `GOOGLE_CLOUD_PROJECT=<your-gcp-project-id>`
   - `GOOGLE_CLOUD_LOCATION=us-east1`
   - `BRIDGE_SHARED_SECRET=<32-byte-hex-secret>` (generate with `openssl rand -hex 32`)
3. Install Baileys companion bridge dependencies:
   ```bash
   npm --prefix whatsapp-bridge install
   ```
4. Copy `whatsapp-bridge/.env.example` to `whatsapp-bridge/.env` and set matching `BRIDGE_SHARED_SECRET` and `ADK_BASE_URL=http://127.0.0.1:8000`.

---

## 2. Automated Verification Suite

1. **Python Unit & Security Tests** (database parameterization, tenant isolation, secret check, 5 MB file cap, magic-byte validation):
   ```bash
   uv run pytest tests/unit/
   ```
2. **Baileys Bridge Unit & Memory-Guard Tests** (bounded deduplication ring buffer, 5 MB stream cutoff, temp file cleanup, JID phone extraction):
   ```bash
   npm --prefix whatsapp-bridge test
   ```
3. **Lint & Static Checks**:
   ```bash
   agents-cli lint
   ```
4. **ADK Behavioral Evaluation**:
   ```bash
   agents-cli eval run
   ```
   Expected result: `RESULT: PASS` across `final_response_quality`, `safety`, and `hallucination`.

---

## 3. Live End-to-End WhatsApp Test (Local ADK -> Cloud Agent Runtime)

### A. Against Local ADK Server (`127.0.0.1:8000`)
1. Start the ADK server bound strictly to localhost:
   ```bash
   uv run uvicorn app.fast_api_app:app --host 127.0.0.1 --port 8000
   ```
2. In a second terminal, start the low-memory Baileys bridge:
   ```bash
   npm --prefix whatsapp-bridge start
   ```
3. Scan the printed QR code in WhatsApp (**Linked Devices -> Link a Device**) or set `PAIRING_PHONE_NUMBER` in `whatsapp-bridge/.env` for an 8-digit pairing code.
4. Send a text inquiry and a spoken WhatsApp voice note from another phone; verify reply accuracy and check memory footprint:
   ```bash
   ps -o pid,rss,command | grep "src/index.js"
   ```
   Expected RSS: `~45,000 - 90,000 KB` (`< 128 MB`).

### B. Against Deployed Google Agent Platform Runtime
1. After human approval, deploy the ADK container:
   ```bash
   agents-cli deploy
   ```
2. Copy `remote_agent_runtime_id` from `deployment_metadata.json` into `whatsapp-bridge/.env`:
   ```env
   AGENT_MODE=agent_runtime
   AGENT_RUNTIME_RESOURCE=projects/<PROJECT>/locations/<LOCATION>/reasoningEngines/<ID>
   ```
3. Restart `npm --prefix whatsapp-bridge start` and send a WhatsApp voice note to verify live end-to-end execution through Google Agent Platform Runtime.
