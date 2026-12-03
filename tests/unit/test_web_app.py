"""Unit, security, parity, and live-event tests for Customer Rental Web App (/web, Feature 004)."""

from __future__ import annotations

import io
import re
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from google.genai import types

from app import store as store_module
from app import web_app
from app.store import RentalStore
from app.tools import lookup_booking_or_availability, verify_booking_for_web_session


class _StubRunner:
    """Deterministic offline ADK Runner stub verifying multimodal parts & HITL surfacing."""

    def __init__(self, session_service: Any, trigger_hitl: bool = False) -> None:
        self.session_service = session_service
        self.trigger_hitl = trigger_hitl
        self.captured_calls: list[dict[str, Any]] = []

    async def run_async(
        self, *, user_id: str, session_id: str, new_message: types.Content
    ) -> Any:
        self.captured_calls.append(
            {
                "user_id": user_id,
                "session_id": session_id,
                "parts": list(new_message.parts or []),
            }
        )
        if self.trigger_hitl:
            yield SimpleNamespace(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part.from_function_call(
                            name="adk_request_confirmation",
                            args={"tool_name": "request_goodwill_refund_or_credit"},
                        )
                    ],
                ),
                is_final_response=lambda: False,
            )
            return

        yield SimpleNamespace(
            content=types.Content(
                role="model",
                parts=[
                    types.Part.from_text(
                        text=f"Web reply for session {session_id}"
                    )
                ],
            ),
            is_final_response=lambda: True,
        )


@pytest.fixture()
def isolated_store(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> RentalStore:
    db_file = tmp_path / "test_web_app.db"
    test_store = RentalStore(db_path=str(db_file))
    monkeypatch.setattr(store_module, "_default_store", test_store)
    web_app._web_rate_buckets.clear()
    return test_store


def _extract_meta_csrf(html_body: str) -> str:
    match = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', html_body)
    assert match is not None, "Expected <meta name='csrf-token'> in /web HTML"
    return match.group(1)


def _extract_checkout_csrf(html_body: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html_body)
    assert match is not None
    return match.group(1)


def test_web_storefront_security_headers_no_private_leaks_and_portal_redirect(
    isolated_store: RentalStore,
) -> None:
    _ = isolated_store
    from app.fast_api_app import app

    with TestClient(app) as client:
        redir = client.get("/portal", follow_redirects=False)
        assert redir.status_code == 307
        assert redir.headers.get("location") == "/web"

        resp = client.get("/web")
        assert resp.status_code == 200

        csp = resp.headers.get("Content-Security-Policy", "")
        assert "'nonce-" in csp
        assert "unsafe-inline" not in csp
        assert resp.headers.get("X-Frame-Options") == "DENY"
        assert resp.headers.get("X-Content-Type-Options") == "nosniff"
        assert resp.headers.get("Cache-Control") == "no-store"

        body = resp.text
        assert 'id="chat-launcher-btn"' in body
        assert 'id="chat-drawer"' in body
        assert "Downtown Skyline Loft" not in body
        assert "Seaside Palm Villa" not in body
        assert "Old Town Family Townhouse" not in body

        # Zero restricted stay credentials may appear in public /web HTML
        for secret in isolated_store.get_restricted_secret_values():
            assert secret not in body


def test_web_chat_csrf_text_webm_voice_hitl_and_history_persistence(
    isolated_store: RentalStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ = isolated_store
    from app.app_utils import services
    from app.fast_api_app import app

    stub_runner = _StubRunner(session_service=services.get_session_service())
    monkeypatch.setattr(
        web_app,
        "_get_or_init_runner",
        lambda _req: (stub_runner, "app"),
    )

    with TestClient(app) as client:
        page = client.get("/web")
        csrf = _extract_meta_csrf(page.text)

        # 1. Missing/forged X-CSRF-Token is rejected with 403
        forged = client.post(
            "/web/chat/message",
            data={"text": "Hello"},
            headers={"X-CSRF-Token": "wrong-token"},
        )
        assert forged.status_code == 403

        # 2. Valid text turn executes ADK runner and persists in /web/chat/history
        msg_resp = client.post(
            "/web/chat/message",
            data={"text": "Is the Austin loft open next month?"},
            headers={"X-CSRF-Token": csrf},
        )
        assert msg_resp.status_code == 200
        payload = msg_resp.json()
        assert payload["status"] == "ok"
        assert payload["hitl_status"] == "none"
        assert payload["session_id"].startswith("web_")

        hist = client.get("/web/chat/history")
        assert hist.status_code == 200
        assert len(hist.json()["messages"]) == 2

        # 3. Browser MediaRecorder audio/webm (EBML magic bytes \x1a\x45\xdf\xa3) succeeds!
        webm_bytes = b"\x1a\x45\xdf\xa3" + b"\x00" * 32
        voice_resp = client.post(
            "/web/chat/message",
            files={
                "voice_note": (
                    "recorded-voice.webm",
                    io.BytesIO(webm_bytes),
                    "audio/webm",
                )
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert voice_resp.status_code == 200
        sent_parts = stub_runner.captured_calls[-1]["parts"]
        assert sent_parts[0].inline_data.mime_type == "audio/webm"

        # 4. Spoofed magic bytes rejected with 415
        bad_voice = client.post(
            "/web/chat/message",
            files={
                "voice_note": (
                    "fake.webm",
                    io.BytesIO(b"<html>not-audio</html>"),
                    "audio/webm",
                )
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert bad_voice.status_code == 415

        # 5. HITL confirmation pause surfaces hitl_status == 'pending_confirmation'
        stub_runner.trigger_hitl = True
        hitl_resp = client.post(
            "/web/chat/message",
            data={"text": "Request $100 credit"},
            headers={"X-CSRF-Token": csrf},
        )
        assert hitl_resp.status_code == 200
        assert hitl_resp.json()["hitl_status"] == "pending_confirmation"


def test_web_checkout_payment_pushes_live_event_and_reset_invalidates_old_cookie(
    isolated_store: RentalStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import checkout_web
    from app.app_utils import services
    from app.fast_api_app import app

    stub_runner = _StubRunner(session_service=services.get_session_service())
    monkeypatch.setattr(
        web_app,
        "_get_or_init_runner",
        lambda _req: (stub_runner, "app"),
    )

    async def _stub_run_agent_confirmation(
        *, runner: Any, user_id: str, session_id: str, prompt_text: str, fallback_text: str
    ) -> str:
        _ = (runner, user_id, session_id, prompt_text)
        return fallback_text

    monkeypatch.setattr(
        checkout_web,
        "_run_agent_confirmation_turn",
        _stub_run_agent_confirmation,
    )

    with TestClient(app) as client:
        page = client.get("/web")
        csrf = _extract_meta_csrf(page.text)
        old_sid = client.cookies.get("rental_web_sid")
        assert old_sid

        hist = client.get("/web/chat/history").json()
        web_session_id = hist["session_id"]
        before_cursor = hist["last_message_id"]

        # Create a checkout belonging to this /web chat session and pay in Digital Wallet
        chk = isolated_store.create_booking_checkout(
            property_id="PROP-LOFT-01",
            check_in_date="2027-11-10",
            check_out_date="2027-11-12",
            guest_name="Web Customer",
            guest_phone="+15550888",
            guests_count=2,
            app_name="app",
            user_id="web_user_test",
            session_id=web_session_id,
            channel="web",
        )
        chk_page = client.get(f"/checkout/{chk['checkout_token']}")
        chk_csrf = _extract_checkout_csrf(chk_page.text)
        pay = client.post(
            f"/checkout/{chk['checkout_token']}/pay",
            data={"csrf_token": chk_csrf, "wallet_method": "mockpay_balance"},
        )
        assert pay.status_code == 200

        # /web/chat/events?after_id=... automatically delivers the confirmation message!
        ev = client.get(f"/web/chat/events?after_id={before_cursor}")
        assert ev.status_code == 200
        new_msgs = ev.json()["messages"]
        assert len(new_msgs) == 1
        assert "RES-" in new_msgs[0]["message_text"]
        assert "CONFIRMED" in new_msgs[0]["message_text"]

        # Resetting chat invalidates old cookie in SQLite and starts clean session
        reset_resp = client.post(
            "/web/chat/reset",
            headers={"X-CSRF-Token": csrf},
        )
        assert reset_resp.status_code == 200
        assert client.get("/web/chat/history").json()["messages"] == []

    # Replaying the invalidated old_sid cookie in a fresh client must return 401!
    with TestClient(app) as attacker_client:
        attacker_client.cookies.set("rental_web_sid", old_sid, path="/web")
        replay = attacker_client.get("/web/chat/history")
        assert replay.status_code == 401


def test_verify_booking_for_web_session_unlocks_parity_and_blocks_brute_force(
    isolated_store: RentalStore,
) -> None:
    sess = isolated_store.create_web_chat_session()
    adk_sess_id = sess["adk_session_id"]

    # 1. Blocked on WhatsApp channel (transport phone is immutable)
    wa_ctx = SimpleNamespace(
        state={"channel": "whatsapp", "verified_caller_phone": "+15559999"},
        session=SimpleNamespace(id="wa_15559999"),
    )
    wa_attempt = verify_booking_for_web_session(
        reservation_id="RES-AUST101",
        registered_phone="+15550101",
        tool_context=wa_ctx,  # type: ignore[arg-type]
    )
    assert wa_attempt["error_code"] == "WHATSAPP_IDENTITY_IMMUTABLE"

    # 2. Wrong phone on Web session fails safely; 5 wrong attempts lock verification
    web_ctx = SimpleNamespace(
        state={"channel": "web"},
        session=SimpleNamespace(id=adk_sess_id),
    )
    for _ in range(5):
        wrong = verify_booking_for_web_session(
            reservation_id="RES-AUST101",
            registered_phone="+15559999",
            tool_context=web_ctx,  # type: ignore[arg-type]
        )
        assert wrong["error_code"] == "BOOKING_VERIFICATION_FAILED"

    locked = verify_booking_for_web_session(
        reservation_id="RES-AUST101",
        registered_phone="+15550101",
        tool_context=web_ctx,  # type: ignore[arg-type]
    )
    assert locked["error_code"] == "VERIFICATION_LOCKED"

    # 3. Clean Web session with matching RES-AUST101 + +15550101 unlocks Wi-Fi & check-in!
    sess2 = isolated_store.create_web_chat_session()
    web_ctx2 = SimpleNamespace(
        state={"channel": "web"},
        session=SimpleNamespace(id=sess2["adk_session_id"]),
    )
    verified = verify_booking_for_web_session(
        reservation_id="RES-AUST101",
        registered_phone="+15550101",
        tool_context=web_ctx2,  # type: ignore[arg-type]
    )
    assert verified["status"] == "verified"
    assert verified["reservation_id"] == "RES-AUST101"

    lookup = lookup_booking_or_availability(
        property_filter="PROP-LOFT-01",
        tool_context=web_ctx2,  # type: ignore[arg-type]
    )
    assert lookup["status"] == "success"
    assert lookup["reservations"][0]["wifi_password"] == "LoftGuest#2026!"
