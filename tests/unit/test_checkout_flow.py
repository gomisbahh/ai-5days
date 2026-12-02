"""Unit, security, concurrency, and callback tests for Mock Digital Wallet checkout (Feature 003)."""

from __future__ import annotations

import datetime
import re
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from app import store as store_module
from app import whatsapp_inbound
from app.agent import app as adk_app
from app.agent import property_concierge_agent
from app.guardrails import RentalPolicyGuardrailPlugin
from app.store import RentalStore
from app.tools import (
    cancel_reservation,
    check_booking_payment_status,
    create_booking_checkout_link,
    lookup_booking_or_availability,
    manage_stay_checkin_checkout,
    modify_or_reschedule_reservation,
    search_available_properties,
)


class DummySession:
    """Minimal ADK Session stub for unit testing `ToolContext`."""

    def __init__(
        self,
        session_id: str = "sess_unit_1",
        app_name: str = "app",
        user_id: str = "user_unit_1",
        state: dict[str, Any] | None = None,
    ) -> None:
        self.id = session_id
        self.app_name = app_name
        self.user_id = user_id
        self.state = state if state is not None else {}


class DummyContext:
    """Minimal ADK `ToolContext` stub exposing `state`, `session`, and `user_id`."""

    def __init__(
        self,
        state: dict[str, Any] | None = None,
        session_id: str = "sess_unit_1",
        user_id: str = "user_unit_1",
    ) -> None:
        self.state = state if state is not None else {}
        self.user_id = user_id
        self.session = DummySession(
            session_id=session_id,
            app_name="app",
            user_id=user_id,
            state=self.state,
        )
        self._invocation_context = SimpleNamespace(
            session=self.session,
            session_service=None,
            artifact_service=None,
        )


@pytest.fixture()
def isolated_store(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> RentalStore:
    db_file = tmp_path / "test_checkout.db"
    test_store = RentalStore(db_path=str(db_file))
    monkeypatch.setattr(store_module, "_default_store", test_store)
    monkeypatch.setenv("BRIDGE_SHARED_SECRET", "unit-test-checkout-secret-123456")
    whatsapp_inbound._rate_buckets.clear()
    return test_store


def test_concierge_agent_exposes_create_booking_checkout_link_tool() -> None:
    tool_names = [
        getattr(t, "name", getattr(t, "__name__", ""))
        for t in property_concierge_agent.tools
    ]
    assert "create_booking_checkout_link" in tool_names


def test_create_booking_checkout_link_validations_and_happy_path(
    isolated_store: RentalStore,
) -> None:
    _ = isolated_store

    # 1. Missing contact_phone in unverified web session returns guided error
    web_ctx = DummyContext(state={})
    missing_phone = create_booking_checkout_link(
        property_id="PROP-LOFT-01",
        check_in_date="2026-08-10",
        check_out_date="2026-08-13",
        guest_name="Misbah H",
        guests_count=2,
        contact_phone="",
        tool_context=web_ctx,  # type: ignore[arg-type]
    )
    assert missing_phone["status"] == "error"
    assert missing_phone["error_code"] == "MISSING_CONTACT_PHONE"
    assert len(missing_phone["recovery_instructions"]) >= 10

    # 2. Guest capacity exceeded returns guided error
    over_cap = create_booking_checkout_link(
        property_id="PROP-LOFT-01",  # max_guests = 4
        check_in_date="2026-08-10",
        check_out_date="2026-08-13",
        guest_name="Misbah H",
        guests_count=6,
        contact_phone="+15550199",
        tool_context=web_ctx,  # type: ignore[arg-type]
    )
    assert over_cap["status"] == "error"
    assert over_cap["error_code"] == "GUEST_CAPACITY_EXCEEDED"

    # 3. Overlapping dates with seeded confirmed booking on PROP-LOFT-01 rejected
    existing = isolated_store.get_reservations_for_verified_caller("+15550101")
    booked = next(b for b in existing if b["property_id"] == "PROP-LOFT-01")
    overlap_res = create_booking_checkout_link(
        property_id="PROP-LOFT-01",
        check_in_date=booked["check_in_date"],
        check_out_date=booked["check_out_date"],
        guest_name="Misbah H",
        guests_count=2,
        contact_phone="+15550199",
        tool_context=web_ctx,  # type: ignore[arg-type]
    )
    assert overlap_res["status"] == "error"
    assert overlap_res["error_code"] == "DATES_UNAVAILABLE"

    # 4. Valid WhatsApp booking ignores spoofed contact_phone and binds verified_caller_phone
    wa_ctx = DummyContext(
        state={
            "channel": "whatsapp",
            "verified_caller_phone": "+15550188",
            "sender_jid": "15550188@s.whatsapp.net",
        },
        session_id="wa_15550188",
        user_id="+15550188",
    )
    created = create_booking_checkout_link(
        property_id="PROP-LOFT-01",
        check_in_date="2027-02-10",
        check_out_date="2027-02-13",
        guest_name="Misbah H",
        guests_count=2,
        contact_phone="+15550101",  # Spoof attempt ignored on WhatsApp
        tool_context=wa_ctx,  # type: ignore[arg-type]
    )
    assert created["status"] == "payment_link_created"
    assert created["nights"] == 3
    assert created["amount_usd"] == 3 * 215
    assert "/checkout/chk_" in created["payment_url"]

    stored = isolated_store.get_booking_checkout(created["checkout_token"])
    assert stored is not None
    assert stored["guest_phone"] == "+15550188"
    assert stored["sender_jid"] == "15550188@s.whatsapp.net"


@pytest.mark.asyncio
async def test_guardrail_strips_contact_phone_on_whatsapp_channel() -> None:
    plugin = RentalPolicyGuardrailPlugin()
    wa_ctx = DummyContext(
        state={"channel": "whatsapp", "verified_caller_phone": "+15550188"}
    )
    fake_tool = SimpleNamespace(name="create_booking_checkout_link")
    tool_args = {
        "property_id": "PROP-LOFT-01",
        "contact_phone": "+15550101",
        "guest_phone": "+15550101",
    }
    res = await plugin.before_tool_callback(
        tool=fake_tool,  # type: ignore[arg-type]
        tool_args=tool_args,
        tool_context=wa_ctx,  # type: ignore[arg-type]
    )
    assert res is None
    assert "contact_phone" not in tool_args
    assert "guest_phone" not in tool_args


def _extract_csrf_token(html_body: str) -> str:
    match = re.search(
        r'name="csrf_token"\s+value="([^"]+)"',
        html_body,
    )
    assert match is not None, "Expected hidden csrf_token input in checkout HTML"
    return match.group(1)


def test_checkout_web_security_headers_xss_csrf_idempotency_and_whatsapp_push(
    isolated_store: RentalStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import checkout_web
    from app.fast_api_app import app

    # Stub LLM confirmation text generation so unit test runs 100% offline & deterministically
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

    checkout = isolated_store.create_booking_checkout(
        property_id="PROP-VILLA-02",
        check_in_date="2027-03-01",
        check_out_date="2027-03-04",
        guest_name='Misbah <script>alert("xss")</script>',
        guest_phone="+15550199",
        guests_count=4,
        app_name=adk_app.name,
        user_id="+15550199",
        session_id="wa_15550199",
        channel="whatsapp",
        sender_jid="15550199@s.whatsapp.net",
    )
    token = checkout["checkout_token"]

    with TestClient(app) as client:
        # 1. GET /checkout/{token} sets strict CSP nonce, security headers, CSRF cookie, and escapes XSS
        get_resp = client.get(f"/checkout/{token}")
        assert get_resp.status_code == 200
        csp = get_resp.headers.get("Content-Security-Policy", "")
        assert "'nonce-" in csp
        assert "unsafe-inline" not in csp
        assert get_resp.headers.get("X-Frame-Options") == "DENY"
        assert get_resp.headers.get("X-Content-Type-Options") == "nosniff"
        assert get_resp.headers.get("Cache-Control") == "no-store"

        body = get_resp.text
        assert '<script>alert("xss")</script>' not in body
        assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in body
        # Phone must be masked on page
        assert "+15550199" not in body
        assert "***-***-0199" in body

        csrf_token = _extract_csrf_token(body)

        # 2. POST without matching CSRF token is rejected with 403 Forbidden
        bad_csrf = client.post(
            f"/checkout/{token}/pay",
            data={"csrf_token": "forged-token", "wallet_method": "apple_pay_mock"},
        )
        assert bad_csrf.status_code == 403

        # 3. Valid POST completes payment, creates RES-..., updates ADK session, and queues WhatsApp push
        pay_resp = client.post(
            f"/checkout/{token}/pay",
            data={"csrf_token": csrf_token, "wallet_method": "apple_pay_mock"},
        )
        assert pay_resp.status_code == 200
        assert "RES-" in pay_resp.text
        assert "PAY-" in pay_resp.text

        updated = isolated_store.get_booking_checkout(token)
        assert updated is not None
        assert updated["status"] == "paid"
        res_id = updated["reservation_id"]
        assert res_id.startswith("RES-")

        # 4. Idempotent re-submit returns 200 with same RES-... and does NOT duplicate outbound notifications
        repeat_resp = client.post(
            f"/checkout/{token}/pay",
            data={"csrf_token": csrf_token, "wallet_method": "apple_pay_mock"},
        )
        assert repeat_resp.status_code == 200
        assert res_id in repeat_resp.text

        # 5. Outbound WhatsApp endpoints require X-Bridge-Secret and return exactly 1 notification
        unauth_out = client.get("/whatsapp/outbound")
        assert unauth_out.status_code == 401

        auth_headers = {"X-Bridge-Secret": "unit-test-checkout-secret-123456"}
        out_resp = client.get("/whatsapp/outbound", headers=auth_headers)
        assert out_resp.status_code == 200
        notifications = out_resp.json()["notifications"]
        assert len(notifications) == 1
        notif = notifications[0]
        assert notif["recipient_jid"] == "15550199@s.whatsapp.net"
        assert res_id in notif["message_text"]

        ack_resp = client.post(
            f"/whatsapp/outbound/{notif['notification_id']}/ack",
            headers=auth_headers,
        )
        assert ack_resp.status_code == 200
        assert (
            client.get("/whatsapp/outbound", headers=auth_headers).json()[
                "notifications"
            ]
            == []
        )


def test_checkout_prevents_concurrent_double_booking_and_handles_expiry(
    isolated_store: RentalStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import checkout_web
    from app.fast_api_app import app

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

    # Two guests create pending payment links for overlapping dates on PROP-TOWN-03
    c1 = isolated_store.create_booking_checkout(
        property_id="PROP-TOWN-03",
        check_in_date="2027-05-10",
        check_out_date="2027-05-14",
        guest_name="Guest One",
        guest_phone="+15550201",
        guests_count=2,
        app_name="app",
        user_id="u1",
        session_id="s1",
        channel="web",
    )
    c2 = isolated_store.create_booking_checkout(
        property_id="PROP-TOWN-03",
        check_in_date="2027-05-12",
        check_out_date="2027-05-15",
        guest_name="Guest Two",
        guest_phone="+15550202",
        guests_count=2,
        app_name="app",
        user_id="u2",
        session_id="s2",
        channel="web",
    )

    # Expired checkout
    expired = isolated_store.create_booking_checkout(
        property_id="PROP-TOWN-03",
        check_in_date="2027-06-01",
        check_out_date="2027-06-03",
        guest_name="Late Guest",
        guest_phone="+15550203",
        guests_count=1,
        app_name="app",
        user_id="u3",
        session_id="s3",
        channel="web",
        ttl_minutes=-5,
    )
    _ = datetime.UTC

    with TestClient(app) as client:
        g1 = client.get(f"/checkout/{c1['checkout_token']}")
        csrf1 = _extract_csrf_token(g1.text)
        p1 = client.post(
            f"/checkout/{c1['checkout_token']}/pay",
            data={"csrf_token": csrf1, "wallet_method": "mockpay_balance"},
        )
        assert p1.status_code == 200

        # Second overlapping checkout fails safely with 409 Conflict
        g2 = client.get(f"/checkout/{c2['checkout_token']}")
        csrf2 = _extract_csrf_token(g2.text)
        p2 = client.post(
            f"/checkout/{c2['checkout_token']}/pay",
            data={"csrf_token": csrf2, "wallet_method": "mockpay_balance"},
        )
        assert p2.status_code == 409

        # Expired link returns 410 Gone
        exp_resp = client.get(f"/checkout/{expired['checkout_token']}")
        assert exp_resp.status_code == 410


def test_web_session_confirmed_reservation_lookup_does_not_leak_other_bookings(
    isolated_store: RentalStore,
) -> None:
    # Simulate a web tester who typed +15550101 (who already owns RES-AUST101)
    # on a brand-new paid reservation for PROP-TOWN-03
    c_web = isolated_store.create_booking_checkout(
        property_id="PROP-TOWN-03",
        check_in_date="2027-07-01",
        check_out_date="2027-07-04",
        guest_name="Web Tester",
        guest_phone="+15550101",
        guests_count=2,
        app_name="app",
        user_id="web_user",
        session_id="web_sess",
        channel="web",
    )
    paid = isolated_store.complete_booking_checkout(
        checkout_token=c_web["checkout_token"],
        wallet_method="mockpay_balance",
    )
    new_res_id = paid["checkout"]["reservation_id"]

    # Web session only has confirmed_session_reservation_ids (NOT verified_caller_phone)
    web_ctx = DummyContext(
        state={"confirmed_session_reservation_ids": [new_res_id]}
    )
    lookup = lookup_booking_or_availability(
        property_filter="all",
        tool_context=web_ctx,  # type: ignore[arg-type]
    )
    assert lookup["status"] == "success"
    returned_ids = [r["reservation_id"] for r in lookup["reservations"]]
    assert returned_ids == [new_res_id]
    assert "RES-AUST101" not in returned_ids


@pytest.mark.asyncio
async def test_end_to_end_discovery_reschedule_checkin_late_checkout_cancel_and_anti_refusal(
    isolated_store: RentalStore,
) -> None:
    # 1. Multi-property discovery with pet filter returns only PROP-LOFT-01 + $50 pet fee
    pet_search = search_available_properties(
        check_in_date="2027-09-10",
        check_out_date="2027-09-12",
        guests_count=2,
        bringing_pet=True,
    )
    assert pet_search["status"] == "success"
    assert [p["property_id"] for p in pet_search["available_properties"]] == [
        "PROP-LOFT-01"
    ]
    assert pet_search["available_properties"][0]["pet_fee_usd"] == 50
    assert (
        pet_search["available_properties"][0]["total_price_usd"] == 2 * 215 + 50
    )

    # 2. Booking villa with pet returns guided PETS_NOT_ALLOWED error
    wa_ctx = DummyContext(
        state={
            "channel": "whatsapp",
            "verified_caller_phone": "+15550777",
            "sender_jid": "15550777@s.whatsapp.net",
        },
        session_id="wa_15550777",
        user_id="+15550777",
    )
    pet_err = create_booking_checkout_link(
        property_id="PROP-VILLA-02",
        check_in_date="2027-09-10",
        check_out_date="2027-09-13",
        guest_name="Misbah H",
        guests_count=4,
        bringing_pet=True,
        tool_context=wa_ctx,  # type: ignore[arg-type]
    )
    assert pet_err["error_code"] == "PETS_NOT_ALLOWED"

    # 3. Valid villa booking -> pending status check -> paid completion -> paid status check
    link = create_booking_checkout_link(
        property_id="PROP-VILLA-02",
        check_in_date="2027-09-10",
        check_out_date="2027-09-13",
        guest_name="Misbah H",
        guests_count=4,
        special_requests="Need baby high chair if available",
        tool_context=wa_ctx,  # type: ignore[arg-type]
    )
    assert link["status"] == "payment_link_created"

    pending_stat = check_booking_payment_status(tool_context=wa_ctx)  # type: ignore[arg-type]
    assert pending_stat["status"] == "pending"

    paid = isolated_store.complete_booking_checkout(
        checkout_token=link["checkout_token"],
        wallet_method="mockpay_balance",
    )
    res_id = paid["checkout"]["reservation_id"]

    paid_stat = check_booking_payment_status(tool_context=wa_ctx)  # type: ignore[arg-type]
    assert paid_stat["status"] == "paid"
    assert paid_stat["reservation_id"] == res_id

    # 4. Extend stay by 1 night -> requires Mock Digital Wallet top-up -> pay top-up -> dates updated!
    ext = modify_or_reschedule_reservation(
        reservation_id=res_id,
        new_check_in_date="2027-09-10",
        new_check_out_date="2027-09-14",
        tool_context=wa_ctx,  # type: ignore[arg-type]
    )
    assert ext["status"] == "payment_required_for_extension"
    assert ext["additional_amount_usd"] == 390
    assert "/checkout/chk_" in ext["payment_url"]

    ext_paid = isolated_store.complete_booking_checkout(
        checkout_token=ext["checkout_token"],
        wallet_method="apple_pay_mock",
    )
    assert ext_paid["status"] == "paid"
    assert ext_paid["checkout"]["reservation_id"] == res_id

    # 5. Shorten stay back to 2 nights -> instant modification + RFD-... refund reference
    shortened = modify_or_reschedule_reservation(
        reservation_id=res_id,
        new_check_in_date="2027-09-10",
        new_check_out_date="2027-09-12",
        tool_context=wa_ctx,  # type: ignore[arg-type]
    )
    assert shortened["status"] == "modified"
    assert shortened["refund_usd"] == 2 * 390
    assert shortened["refund_reference"].startswith("RFD-")

    # 6. Check-in, request late checkout, and check-out
    ci = manage_stay_checkin_checkout(
        reservation_id=res_id,
        action="check_in",
        tool_context=wa_ctx,  # type: ignore[arg-type]
    )
    assert ci["status"] == "checked_in"
    assert "7319" in ci["access_instructions"]

    late = manage_stay_checkin_checkout(
        reservation_id=res_id,
        action="request_late_checkout",
        tool_context=wa_ctx,  # type: ignore[arg-type]
    )
    assert late["status"] == "late_checkout_approved"
    assert late["approved_late_checkout_time"] == "13:00"

    co = manage_stay_checkin_checkout(
        reservation_id=res_id,
        action="check_out",
        tool_context=wa_ctx,  # type: ignore[arg-type]
    )
    assert co["status"] == "checked_out"

    # 7. Create another upcoming booking and self-cancel it -> RFD-... issued
    link2 = create_booking_checkout_link(
        property_id="PROP-TOWN-03",
        check_in_date="2027-10-01",
        check_out_date="2027-10-03",
        guest_name="Misbah H",
        guests_count=2,
        tool_context=wa_ctx,  # type: ignore[arg-type]
    )
    paid2 = isolated_store.complete_booking_checkout(
        checkout_token=link2["checkout_token"],
        wallet_method="google_pay_mock",
    )
    cancelled = cancel_reservation(
        reservation_id=paid2["checkout"]["reservation_id"],
        reason="Flight schedule changed",
        tool_context=wa_ctx,  # type: ignore[arg-type]
    )
    assert cancelled["status"] == "cancelled"
    assert cancelled["refund_reference"].startswith("RFD-")

    # 8. Guardrail rewrites hallucinated booking refusal phrasing automatically
    plugin = RentalPolicyGuardrailPlugin()
    bad_resp = LlmResponse(
        content=types.Content(
            role="model",
            parts=[
                types.Part.from_text(
                    text="I'm unable to process direct bookings in this chat."
                )
            ],
        )
    )
    rewritten = await plugin.after_model_callback(
        callback_context=SimpleNamespace(state={"channel": "whatsapp"}),  # type: ignore[arg-type]
        llm_response=bad_resp,
    )
    assert rewritten is not None
    rewritten_text = rewritten.content.parts[0].text
    assert "unable to process direct bookings" not in rewritten_text.lower()
    assert "Digital Wallet payment link" in rewritten_text
