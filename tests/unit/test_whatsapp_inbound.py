"""Unit and security tests for the FastAPI `/whatsapp/inbound` multipart router."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.adk.sessions import InMemorySessionService

from app import store as store_module
from app import whatsapp_inbound as inbound_module
from app.store import RentalStore
from app.whatsapp_inbound import MAX_VOICE_NOTE_BYTES, whatsapp_router


class _StubEvent:
    def __init__(self, text: str) -> None:
        self._text = text
        self.content = type(
            "Content",
            (),
            {"parts": [type("Part", (), {"text": text})()]},
        )()

    def is_final_response(self) -> bool:
        return True


class _StubRunner:
    """Deterministic stub runner recording inbound `Content` parts and session state."""

    def __init__(self) -> None:
        self.session_service = InMemorySessionService()
        self.recorded_calls: list[dict[str, Any]] = []

    async def run_async(
        self, *, user_id: str, session_id: str, new_message: Any
    ) -> AsyncIterator[_StubEvent]:
        session = await self.session_service.get_session(
            app_name="app", user_id=user_id, session_id=session_id
        )
        self.recorded_calls.append(
            {
                "user_id": user_id,
                "session_id": session_id,
                "state": dict(session.state) if session else {},
                "parts": list(new_message.parts or []),
            }
        )
        yield _StubEvent(f"Ack for {user_id} in {session_id}")


@pytest.fixture()
def test_client(tmp_path, monkeypatch) -> tuple[TestClient, _StubRunner]:
    test_secret = "test-secret-99887766554433221100"
    monkeypatch.setenv("BRIDGE_SHARED_SECRET", test_secret)
    inbound_module._rate_buckets.clear()

    db_file = tmp_path / "inbound_test.db"
    monkeypatch.setattr(
        store_module, "_default_store", RentalStore(db_path=str(db_file))
    )

    test_app = FastAPI()
    stub_runner = _StubRunner()
    test_app.state.runner = stub_runner
    test_app.state.agent_app_name = "app"
    test_app.include_router(whatsapp_router)
    return TestClient(test_app), stub_runner


def test_health_endpoint_sets_security_headers(test_client) -> None:
    client, _ = test_client
    resp = client.get("/whatsapp/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "healthy"
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert resp.headers["Cache-Control"] == "no-store"
    assert "default-src 'none'" in resp.headers["Content-Security-Policy"]


def test_inbound_rejects_missing_or_wrong_bridge_secret(test_client) -> None:
    client, _ = test_client
    form = {
        "sender_phone": "+15550101",
        "sender_jid": "15550101@s.whatsapp.net",
        "message_id": "MSG-001",
        "text": "Hello",
    }
    no_auth = client.post("/whatsapp/inbound", data=form)
    assert no_auth.status_code == 401

    bad_auth = client.post(
        "/whatsapp/inbound",
        data=form,
        headers={"X-Bridge-Secret": "wrong-secret"},
    )
    assert bad_auth.status_code == 401


def test_inbound_text_turn_locks_session_phone_and_persists_across_turns(
    test_client,
) -> None:
    client, runner = test_client
    headers = {"X-Bridge-Secret": "test-secret-99887766554433221100"}

    r1 = client.post(
        "/whatsapp/inbound",
        data={
            "sender_phone": "+15550101",
            "sender_jid": "15550101@s.whatsapp.net",
            "message_id": "MSG-101",
            "text": "What is the Wi-Fi password?",
        },
        headers=headers,
    )
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["session_id"] == "wa_15550101"

    r2 = client.post(
        "/whatsapp/inbound",
        data={
            "sender_phone": "+15550101",
            "sender_jid": "15550101@s.whatsapp.net",
            "message_id": "MSG-102",
            "text": "And what time is checkout?",
        },
        headers=headers,
    )
    assert r2.status_code == 200
    assert len(runner.recorded_calls) == 2
    assert runner.recorded_calls[0]["state"]["verified_caller_phone"] == "+15550101"
    assert runner.recorded_calls[0]["state"]["channel"] == "whatsapp"
    assert runner.recorded_calls[1]["session_id"] == "wa_15550101"


def test_inbound_ogg_voice_note_builds_multimodal_bytes_part(test_client) -> None:
    client, runner = test_client
    headers = {"X-Bridge-Secret": "test-secret-99887766554433221100"}
    fake_ogg = b"OggS\x00\x02\x00\x00\x00\x00\x00\x00\x00\x00opus-payload"

    resp = client.post(
        "/whatsapp/inbound",
        data={
            "sender_phone": "+966500000101",
            "sender_jid": "966500000101@s.whatsapp.net",
            "message_id": "MSG-VOICE-1",
        },
        files={"voice_note": ("voice.ogg", fake_ogg, "audio/ogg; codecs=opus")},
        headers=headers,
    )
    assert resp.status_code == 200
    call = runner.recorded_calls[-1]
    inline_part = call["parts"][0]
    assert inline_part.inline_data.mime_type == "audio/ogg"
    assert inline_part.inline_data.data == fake_ogg


def test_inbound_rejects_disallowed_mime_and_spoofed_magic_bytes(test_client) -> None:
    client, _ = test_client
    headers = {"X-Bridge-Secret": "test-secret-99887766554433221100"}
    base_data = {
        "sender_phone": "+15550101",
        "sender_jid": "15550101@s.whatsapp.net",
        "message_id": "MSG-BAD-MIME",
    }

    bad_mime = client.post(
        "/whatsapp/inbound",
        data=base_data,
        files={
            "voice_note": ("evil.html", b"<html><script></script></html>", "text/html")
        },
        headers=headers,
    )
    assert bad_mime.status_code == 415

    spoofed_ogg = client.post(
        "/whatsapp/inbound",
        data=base_data,
        files={"voice_note": ("spoof.ogg", b"NOT_AN_OGG_HEADER_12345", "audio/ogg")},
        headers=headers,
    )
    assert spoofed_ogg.status_code == 415


def test_inbound_rejects_oversized_voice_note(test_client) -> None:
    client, _ = test_client
    headers = {"X-Bridge-Secret": "test-secret-99887766554433221100"}
    oversized = b"OggS" + (b"\x00" * (MAX_VOICE_NOTE_BYTES + 1024))

    resp = client.post(
        "/whatsapp/inbound",
        data={
            "sender_phone": "+15550101",
            "sender_jid": "15550101@s.whatsapp.net",
            "message_id": "MSG-HUGE",
        },
        files={"voice_note": ("huge.ogg", oversized, "audio/ogg")},
        headers=headers,
    )
    assert resp.status_code == 413


def test_unified_fast_api_app_mounts_whatsapp_and_a2a() -> None:
    """Verify unified FastAPI lifespan mounts both `/whatsapp/health` and A2A agent card."""
    from app.fast_api_app import app as unified_app

    with TestClient(unified_app) as client:
        health = client.get("/whatsapp/health")
        assert health.status_code == 200
        assert health.json()["store_ready"] is True

        card = client.get("/a2a/app/.well-known/agent-card.json")
        assert card.status_code == 200
        assert card.json()["name"] == "rental_support_agent"


def test_inbound_surfaces_hitl_pending_confirmation_cleanly(
    tmp_path, monkeypatch
) -> None:
    """Verify `POST /whatsapp/inbound` handles `adk_request_confirmation` pauses cleanly."""
    test_secret = "test-secret-hitl-1122334455"
    monkeypatch.setenv("BRIDGE_SHARED_SECRET", test_secret)
    inbound_module._rate_buckets.clear()
    monkeypatch.setattr(
        store_module,
        "_default_store",
        RentalStore(db_path=str(tmp_path / "hitl_inbound.db")),
    )

    class _HitlPauseRunner:
        def __init__(self) -> None:
            self.session_service = InMemorySessionService()

        async def run_async(
            self, *, user_id: str, session_id: str, new_message: Any
        ) -> AsyncIterator[Any]:
            _ = (user_id, session_id, new_message)
            fn_call = type("FnCall", (), {"name": "adk_request_confirmation"})()
            part = type("Part", (), {"function_call": fn_call, "text": None})()
            evt = type(
                "Evt",
                (),
                {
                    "content": type("Content", (), {"parts": [part]})(),
                    "is_final_response": lambda self: False,
                },
            )()
            yield evt

    hitl_app = FastAPI()
    hitl_app.state.runner = _HitlPauseRunner()
    hitl_app.state.agent_app_name = "app"
    hitl_app.include_router(whatsapp_router)

    with TestClient(hitl_app) as client:
        resp = client.post(
            "/whatsapp/inbound",
            data={
                "sender_phone": "+15550101",
                "sender_jid": "15550101@s.whatsapp.net",
                "message_id": "MSG-HITL-1",
                "text": "Please issue a $75 goodwill credit on RES-AUST101",
            },
            headers={"X-Bridge-Secret": test_secret},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["hitl_status"] == "pending_confirmation"
        assert "confirmation" in body["reply_text"].lower()
