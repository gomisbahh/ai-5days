"""Hardened FastAPI multipart endpoint for the low-memory Baileys WhatsApp bridge."""

from __future__ import annotations

import collections
import hmac
import logging
import os
import pathlib
import re
import secrets
import time
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    File,
    Form,
    Header,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from google.adk.events import Event, EventActions
from google.adk.runners import Runner
from google.genai import types

from app.app_utils import services
from app.store import get_rental_store, normalize_e164_phone

logger = logging.getLogger(__name__)

MAX_VOICE_NOTE_BYTES = 5 * 1024 * 1024  # 5,242,880 bytes (5 MB hard ceiling)
MAX_TEXT_CHARS = 4096
MAX_JID_CHARS = 128
MESSAGE_ID_REGEX = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")

ALLOWED_AUDIO_MIMES = frozenset(
    {
        "audio/ogg",
        "audio/webm",
        "audio/mpeg",
        "audio/mp4",
        "audio/wav",
        "audio/x-wav",
    }
)

# Sliding-window per-sender rate limit (protects LLM & runtime against message floods)
RATE_LIMIT_WINDOW_SECONDS = 60.0
RATE_LIMIT_MAX_REQUESTS = 20
_rate_buckets: dict[str, collections.deque[float]] = {}

_ephemeral_bridge_secret: str | None = None

whatsapp_router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])


def _apply_security_headers(response: Response) -> None:
    """Attach strict API security headers per mandatory backend hardening rules."""
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; frame-ancestors 'none'"
    )
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"


def resolve_bridge_secret() -> tuple[str, bool]:
    """Multi-tiered secret resolution without hardcoded fallback literals.

    Resolution order:
    1. `BRIDGE_SHARED_SECRET` environment variable.
    2. `.bridge_secret` file in repository root (`0600`).
    3. Cryptographically random per-process secret (`secrets.token_hex(32)`) with
       warning log when running outside managed Cloud Agent Runtime IAM ingress.

    Returns:
        `(secret_value, require_header_check)` tuple.
    """
    global _ephemeral_bridge_secret

    env_secret = os.getenv("BRIDGE_SHARED_SECRET", "").strip()
    if env_secret:
        return env_secret, True

    secret_file = pathlib.Path(__file__).resolve().parent.parent / ".bridge_secret"
    if secret_file.is_file():
        file_secret = secret_file.read_text(encoding="utf-8").strip()
        if file_secret:
            return file_secret, True

    # On deployed Google Agent Platform Runtime, `/api/whatsapp/inbound` is already
    # gated upstream by Google Cloud IAM (`roles/aiplatform.user`). If no additional
    # shared secret was injected, allow IAM-authenticated requests through.
    if os.getenv("GOOGLE_CLOUD_AGENT_ENGINE_ID", "").strip():
        return "", False

    if _ephemeral_bridge_secret is None:
        _ephemeral_bridge_secret = secrets.token_hex(32)
        logger.warning(
            "BRIDGE_SHARED_SECRET is not set; generated instance-isolated ephemeral "
            "bridge secret. Configure BRIDGE_SHARED_SECRET in .env for local bridge "
            "connectivity or Secret Manager for multi-instance deployments."
        )
    return _ephemeral_bridge_secret, True


def verify_bridge_auth(presented_secret: str | None) -> None:
    """Verify `X-Bridge-Secret` in constant time (`hmac.compare_digest`)."""
    expected_secret, required = resolve_bridge_secret()
    if not required:
        return
    if not presented_secret or not hmac.compare_digest(
        presented_secret.encode("utf-8"), expected_secret.encode("utf-8")
    ):
        raise HTTPException(status_code=401, detail="Unauthorized bridge request.")


def enforce_sender_rate_limit(sender_phone: str) -> None:
    """Enforce per-sender sliding-window rate limit (`429 Too Many Requests`)."""
    now = time.monotonic()
    bucket = _rate_buckets.get(sender_phone)
    if bucket is None:
        if len(_rate_buckets) >= 2000:
            # Evict oldest sender key to keep memory bounded
            oldest_key = next(iter(_rate_buckets))
            _rate_buckets.pop(oldest_key, None)
        bucket = collections.deque()
        _rate_buckets[sender_phone] = bucket

    cutoff = now - RATE_LIMIT_WINDOW_SECONDS
    while bucket and bucket[0] < cutoff:
        bucket.popleft()

    if len(bucket) >= RATE_LIMIT_MAX_REQUESTS:
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded for sender. Please wait a moment.",
        )
    bucket.append(now)


def has_valid_audio_magic_bytes(data: bytes, base_mime: str) -> bool:
    """Inspect magic-byte headers to confirm uploaded file is genuine audio.

    Note:
        TODO(security): Integrate Cloud Storage malware/CDR scanning if audio
        attachments are archived persistently in future phases; Slice 1 processes
        ephemeral audio bytes strictly in memory with magic-byte validation.
    """
    if len(data) < 12:
        return False
    if base_mime == "audio/ogg":
        return data[:4] == b"OggS"
    if base_mime == "audio/webm":
        return data[:4] == b"\x1a\x45\xdf\xa3"
    if base_mime in {"audio/wav", "audio/x-wav"}:
        return data[:4] == b"RIFF" and data[8:12] == b"WAVE"
    if base_mime == "audio/mpeg":
        return data[:3] == b"ID3" or (data[0] == 0xFF and (data[1] & 0xE0) == 0xE0)
    if base_mime == "audio/mp4":
        return data[4:8] == b"ftyp"
    return False


async def read_validated_voice_note(upload: UploadFile) -> tuple[bytes, str]:
    """Stream-read uploaded voice note enforcing MIME allow-list, 5 MB cap, and magic bytes."""
    raw_content_type = (upload.content_type or "").split(";", 1)[0].strip().lower()
    if raw_content_type not in ALLOWED_AUDIO_MIMES:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported audio MIME type '{raw_content_type}'.",
        )

    chunks: list[bytes] = []
    total_bytes = 0
    chunk_size = 64 * 1024
    while True:
        chunk = await upload.read(chunk_size)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > MAX_VOICE_NOTE_BYTES:
            raise HTTPException(
                status_code=413,
                detail="Voice note exceeds maximum allowed size of 5 MB.",
            )
        chunks.append(chunk)

    audio_bytes = b"".join(chunks)
    if not audio_bytes:
        raise HTTPException(status_code=422, detail="Uploaded voice note is empty.")

    if not has_valid_audio_magic_bytes(audio_bytes, raw_content_type):
        raise HTTPException(
            status_code=415,
            detail="Uploaded file header does not match declared audio format.",
        )

    normalized_mime = (
        "audio/wav" if raw_content_type == "audio/x-wav" else raw_content_type
    )
    return audio_bytes, normalized_mime


def _get_or_init_runner(request: Request) -> tuple[Runner, str]:
    """Retrieve shared `Runner` from `app.state` (or initialize lazily for tests)."""
    runner: Runner | None = getattr(request.app.state, "runner", None)
    app_name: str | None = getattr(request.app.state, "agent_app_name", None)
    if runner is not None and app_name is not None:
        return runner, app_name

    from app.agent import app as adk_app

    runner = Runner(
        app=adk_app,
        session_service=services.get_session_service(),
        artifact_service=services.get_artifact_service(),
        auto_create_session=True,
    )
    request.app.state.runner = runner
    request.app.state.agent_app_name = adk_app.name
    return runner, adk_app.name


async def _ensure_locked_whatsapp_session(
    runner: Runner,
    app_name: str,
    normalized_phone: str,
    sender_jid: str = "",
) -> str:
    """Create or retrieve caller session and lock `verified_caller_phone` + `sender_jid`."""
    digits = normalized_phone.lstrip("+")
    external_key = f"wa_{digits}"
    locked_state: dict[str, Any] = {
        "verified_caller_phone": normalized_phone,
        "channel": "whatsapp",
    }
    if sender_jid:
        locked_state["sender_jid"] = sender_jid

    store = get_rental_store()
    is_vertex_engine = bool(os.getenv("GOOGLE_CLOUD_AGENT_ENGINE_ID", "").strip())

    if is_vertex_engine:
        mapped_id = store.get_mapped_adk_session_id(external_key)
        if mapped_id:
            session = await runner.session_service.get_session(
                app_name=app_name,
                user_id=normalized_phone,
                session_id=mapped_id,
            )
            if session is not None:
                return session.id
        created = await runner.session_service.create_session(
            app_name=app_name,
            user_id=normalized_phone,
            state=locked_state,
        )
        store.save_mapped_adk_session_id(external_key, created.id)
        return created.id

    session = await runner.session_service.get_session(
        app_name=app_name,
        user_id=normalized_phone,
        session_id=external_key,
    )
    if session is None:
        created = await runner.session_service.create_session(
            app_name=app_name,
            user_id=normalized_phone,
            session_id=external_key,
            state=locked_state,
        )
        return created.id

    if (
        session.state.get("verified_caller_phone") != normalized_phone
        or session.state.get("channel") != "whatsapp"
        or (sender_jid and session.state.get("sender_jid") != sender_jid)
    ):
        state_event = Event(
            author="system",
            actions=EventActions(state_delta=locked_state),
        )
        await runner.session_service.append_event(session=session, event=state_event)
    return session.id


@whatsapp_router.get("/health")
async def whatsapp_health(response: Response) -> dict[str, Any]:
    """Readiness probe for the WhatsApp inbound channel and SQLite rental store."""
    _apply_security_headers(response)
    return {
        "status": "healthy",
        "channel": "whatsapp_inbound",
        "store_ready": get_rental_store().is_healthy(),
    }


@whatsapp_router.post("/inbound")
async def whatsapp_inbound(
    request: Request,
    response: Response,
    sender_phone: Annotated[str, Form(...)],
    sender_jid: Annotated[str, Form(...)],
    message_id: Annotated[str, Form(...)],
    text: Annotated[str, Form()] = "",
    voice_note: Annotated[UploadFile | None, File()] = None,
    x_bridge_secret: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """Process an inbound WhatsApp text and/or streamed `.ogg` voice note via ADK."""
    _apply_security_headers(response)
    verify_bridge_auth(x_bridge_secret)

    try:
        normalized_phone = normalize_e164_phone(sender_phone)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    clean_jid = sender_jid.strip()
    if not clean_jid or len(clean_jid) > MAX_JID_CHARS:
        raise HTTPException(status_code=422, detail="Invalid sender_jid length.")

    clean_msg_id = message_id.strip()
    if not MESSAGE_ID_REGEX.match(clean_msg_id):
        raise HTTPException(status_code=422, detail="Invalid message_id format.")

    clean_text = text.strip()
    if len(clean_text) > MAX_TEXT_CHARS:
        raise HTTPException(
            status_code=422,
            detail=f"Message text exceeds {MAX_TEXT_CHARS} characters.",
        )

    enforce_sender_rate_limit(normalized_phone)

    parts: list[types.Part] = []
    if voice_note is not None and voice_note.filename is not None:
        audio_bytes, audio_mime = await read_validated_voice_note(voice_note)
        parts.append(types.Part.from_bytes(data=audio_bytes, mime_type=audio_mime))
        if clean_text:
            parts.append(types.Part.from_text(text=clean_text))
        else:
            parts.append(
                types.Part.from_text(
                    text=(
                        "The guest sent a spoken WhatsApp voice note above. "
                        "Listen to the audio, perform any required rental support tool "
                        "actions, and reply concisely in the same language spoken."
                    )
                )
            )
    elif clean_text:
        parts.append(types.Part.from_text(text=clean_text))
    else:
        raise HTTPException(
            status_code=422,
            detail="At least one of non-empty text or voice_note must be provided.",
        )

    runner, app_name = _get_or_init_runner(request)
    session_id = await _ensure_locked_whatsapp_session(
        runner=runner,
        app_name=app_name,
        normalized_phone=normalized_phone,
        sender_jid=clean_jid,
    )

    user_message = types.Content(role="user", parts=parts)
    reply_chunks: list[str] = []
    hitl_requested = False
    try:
        async for event in runner.run_async(
            user_id=normalized_phone,
            session_id=session_id,
            new_message=user_message,
        ):
            if event.content and event.content.parts:
                for part in event.content.parts:
                    if (
                        getattr(part, "function_call", None) is not None
                        and part.function_call.name == "adk_request_confirmation"
                    ):
                        hitl_requested = True
            if event.is_final_response() and event.content and event.content.parts:
                for part in event.content.parts:
                    if part.text:
                        reply_chunks.append(part.text)
    except Exception as exc:
        logger.exception("Error executing ADK runner for WhatsApp message")
        raise HTTPException(
            status_code=500,
            detail="Unable to generate a support response right now.",
        ) from exc

    final_reply = "\n".join(chunk.strip() for chunk in reply_chunks if chunk.strip())
    hitl_status = "pending_confirmation" if hitl_requested else "none"
    if not final_reply and hitl_requested:
        final_reply = (
            "Your request requires property-manager confirmation and has been queued "
            "for human approval. A manager will review and confirm shortly."
        )
    elif not final_reply:
        final_reply = (
            "Thank you for reaching out to Property Support. Could you please share a "
            "few more details so I can assist you?"
        )

    return {
        "status": "ok",
        "session_id": session_id,
        "message_id": clean_msg_id,
        "hitl_status": hitl_status,
        "reply_text": final_reply,
    }


@whatsapp_router.get("/outbound")
async def whatsapp_outbound_pending(
    response: Response,
    limit: int = 10,
    x_bridge_secret: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """Return pending proactive outbound WhatsApp messages (e.g. payment confirmations)."""
    _apply_security_headers(response)
    verify_bridge_auth(x_bridge_secret)
    notifications = get_rental_store().list_pending_outbound_whatsapp(limit=limit)
    return {
        "status": "ok",
        "notifications": notifications,
    }


@whatsapp_router.post("/outbound/{notification_id}/ack")
async def whatsapp_outbound_ack(
    notification_id: str,
    response: Response,
    x_bridge_secret: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """Acknowledge delivery of a proactive outbound WhatsApp notification."""
    _apply_security_headers(response)
    verify_bridge_auth(x_bridge_secret)
    updated = get_rental_store().ack_outbound_whatsapp(notification_id)
    if not updated:
        raise HTTPException(
            status_code=404,
            detail="Outbound notification not found.",
        )
    return {
        "status": "acknowledged",
        "notification_id": notification_id.strip().upper(),
    }
