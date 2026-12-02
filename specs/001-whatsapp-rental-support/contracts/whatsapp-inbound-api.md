# Interface Contract: Baileys Bridge <-> ADK Support Agent

**Feature**: `001-whatsapp-rental-support` | **Date**: 2026-12-01

## 1. Inbound WhatsApp Turn Endpoint

- **Local Development URL**: `POST http://127.0.0.1:8000/whatsapp/inbound`
- **Google Agent Platform Runtime URL**:
  `POST https://{location}-aiplatform.googleapis.com/reasoningEngines/v1/{agent_runtime_resource}/api/whatsapp/inbound`
- **Content-Type**: `multipart/form-data`

### Authentication Headers

| Environment | Header | Validation Rule |
|---|---|---|
| Local / Direct (`BRIDGE_SHARED_SECRET` set) | `X-Bridge-Secret: <secret>` | Constant-time `hmac.compare_digest` check; missing/mismatch returns `401 Unauthorized` |
| Google Agent Platform Runtime | `Authorization: Bearer <gcp_iam_oauth_token>` | Verified by Google Cloud IAM (`roles/aiplatform.user`) before container ingress; `X-Bridge-Secret` remains supported as defense-in-depth when set in container env |

### Response Security Headers
All `/whatsapp/*` JSON responses include:
- `X-Content-Type-Options: nosniff`
- `X-Frame-Options: DENY`
- `Cache-Control: no-store`
- `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`

### Multipart Form Fields

| Field | Type | Required | Constraints |
|---|---|---|---|
| `sender_phone` | `string` | Yes | Normalized E.164 (`^\+[1-9][0-9]{6,14}$`) |
| `sender_jid` | `string` | Yes | Max `128` chars |
| `message_id` | `string` | Yes | `^[A-Za-z0-9._-]{1,128}$` |
| `text` | `string` | Conditional | Optional caption or text message, max `4096` chars |
| `voice_note` | `file` | Conditional | Streamed binary audio (`audio/ogg`, `audio/mpeg`, `audio/mp4`, `audio/wav`), max `5,242,880` bytes (5 MB), verified via magic bytes (`OggS`, `ID3`/`\xff\xfb`, `RIFF`, `ftyp`) |

*(At least one of `text` or `voice_note` is required; otherwise `422 Unprocessable Entity`.)*

### Responses

- **`200 OK`**:
  ```json
  {
    "status": "ok",
    "session_id": "wa_15550101",
    "message_id": "3EB0C767D26A...",
    "reply_text": "I've logged urgent maintenance ticket TKT-9F2A11BC for the Downtown Loft AC..."
  }
  ```
- **`401 Unauthorized`**: Missing or invalid `X-Bridge-Secret`.
- **`413 Content Too Large`**: `voice_note` exceeds `5,242,880` bytes.
- **`415 Unsupported Media Type`**: Disallowed MIME type or failed audio magic-byte header check.
- **`422 Unprocessable Entity`**: Invalid E.164 phone format or empty turn (no text and no audio).
- **`429 Too Many Requests`**: Per-sender rate limit exceeded (sliding window guard).

---

## 2. Health & Readiness Probe

- **Route**: `GET /whatsapp/health`
- **Response (`200 OK`)**:
  ```json
  {
    "status": "healthy",
    "channel": "whatsapp_inbound",
    "store_ready": true
  }
  ```

---

## 3. Built-in ADK & A2A Surfaces (Preserved from `agents-cli` Scaffold)

- **ADK Streaming**: `POST /run_sse` and `/apps/app/...`
- **Agent Runtime Native Contract**: `/api/reasoning_engine` and `/api/stream_reasoning_engine`
- **A2A Protocol**: `/a2a/app/.well-known/agent-card.json`
