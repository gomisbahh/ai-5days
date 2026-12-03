"""Parameterized SQLite repository and seed catalog for property rentals support."""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import hmac
import json
import logging
import os
import pathlib
import re
import secrets
import sqlite3
from typing import Any

from app.schemas import build_tool_error

logger = logging.getLogger(__name__)

E164_REGEX = re.compile(r"^\+[1-9][0-9]{6,14}$")
PROPERTY_ID_REGEX = re.compile(r"^[A-Z0-9_-]{3,20}$")
RESERVATION_ID_REGEX = re.compile(r"^RES-[A-Z0-9]{4,12}$")
CHECKOUT_TOKEN_REGEX = re.compile(r"^chk_[A-Za-z0-9_-]{16,60}$")
NOTIFICATION_ID_REGEX = re.compile(r"^NTF-[A-Z0-9]{6,16}$")
ISO_DATE_REGEX = re.compile(r"^\d{4}-\d{2}-\d{2}$")
PIN_TOKEN_REGEX = re.compile(r"\b\d{4,6}#?")

VALID_WALLET_METHODS = frozenset(
    {
        "mockpay_balance",
        "apple_pay_mock",
        "google_pay_mock",
        "card_4242_mock",
    }
)

VALID_TICKET_CATEGORIES = frozenset(
    {
        "maintenance",
        "access_lockout",
        "billing_refund",
        "general_escalation",
        "emergency",
    }
)
VALID_TICKET_URGENCIES = frozenset({"low", "medium", "high", "emergency"})

PUBLIC_PROPERTY_COLUMNS = (
    "property_id",
    "name",
    "city",
    "address_public",
    "nightly_rate_usd",
    "max_guests",
    "amenities_json",
    "house_rules",
    "check_in_window",
    "check_out_time",
)


def normalize_e164_phone(raw_phone: str) -> str:
    """Normalize and validate an E.164 phone number (`+<7..15 digits>`)."""
    if not raw_phone:
        raise ValueError("Caller phone number is required.")
    cleaned = re.sub(r"[\s()-]", "", raw_phone.strip())
    if not cleaned.startswith("+") and cleaned.isdigit():
        cleaned = f"+{cleaned}"
    if not E164_REGEX.match(cleaned):
        raise ValueError("Invalid E.164 phone number format.")
    return cleaned


def resolve_default_db_path() -> str:
    """Resolve writable SQLite database path (`./data/rentals.db` or `/tmp/rentals.db`)."""
    configured = os.getenv("RENTALS_DB_PATH", "").strip()
    if configured:
        return configured

    repo_root = pathlib.Path(__file__).resolve().parent.parent
    local_data_dir = repo_root / "data"
    try:
        local_data_dir.mkdir(parents=True, exist_ok=True)
        probe = local_data_dir / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return str(local_data_dir / "rentals.db")
    except OSError:
        return "/tmp/rentals.db"


class RentalStore:
    """SQLite-backed rental catalog, booking lookup, ticket, and HITL audit store.

    Note:
        TODO(security): Migrate local SQLite store to Cloud SQL / AlloyDB with mTLS
        and least-privilege read/write DB roles in Phase 2 production infrastructure.
    """

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = db_path or resolve_default_db_path()
        parent = pathlib.Path(self.db_path).parent
        parent.mkdir(parents=True, exist_ok=True)
        self._init_and_seed()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        return conn

    def _init_and_seed(self) -> None:
        schema_sql = """
        CREATE TABLE IF NOT EXISTS properties (
            property_id TEXT PRIMARY KEY
                CHECK (length(property_id) BETWEEN 3 AND 20),
            name TEXT NOT NULL
                CHECK (length(name) BETWEEN 3 AND 120),
            city TEXT NOT NULL
                CHECK (length(city) BETWEEN 2 AND 80),
            address_public TEXT NOT NULL
                CHECK (length(address_public) BETWEEN 5 AND 200),
            address_private TEXT NOT NULL
                CHECK (length(address_private) BETWEEN 5 AND 250),
            nightly_rate_usd INTEGER NOT NULL
                CHECK (nightly_rate_usd > 0),
            max_guests INTEGER NOT NULL
                CHECK (max_guests BETWEEN 1 AND 20),
            amenities_json TEXT NOT NULL,
            house_rules TEXT NOT NULL
                CHECK (length(house_rules) <= 1000),
            check_in_window TEXT NOT NULL
                CHECK (length(check_in_window) <= 80),
            check_out_time TEXT NOT NULL
                CHECK (length(check_out_time) <= 40),
            wifi_ssid TEXT NOT NULL
                CHECK (length(wifi_ssid) <= 64),
            wifi_password TEXT NOT NULL
                CHECK (length(wifi_password) <= 64),
            access_instructions TEXT NOT NULL
                CHECK (length(access_instructions) <= 500)
        );

        CREATE TABLE IF NOT EXISTS reservations (
            reservation_id TEXT PRIMARY KEY
                CHECK (length(reservation_id) BETWEEN 8 AND 16),
            property_id TEXT NOT NULL
                REFERENCES properties(property_id),
            guest_name TEXT NOT NULL
                CHECK (length(guest_name) BETWEEN 2 AND 100),
            guest_phone TEXT NOT NULL
                CHECK (length(guest_phone) BETWEEN 8 AND 16),
            check_in_date TEXT NOT NULL,
            check_out_date TEXT NOT NULL
                CHECK (check_out_date > check_in_date),
            status TEXT NOT NULL
                CHECK (status IN ('confirmed', 'checked_in', 'completed', 'cancelled')),
            guests_count INTEGER NOT NULL DEFAULT 2,
            special_requests TEXT NOT NULL DEFAULT '',
            late_checkout_time TEXT NOT NULL DEFAULT '',
            total_paid_usd INTEGER NOT NULL DEFAULT 0,
            refund_reference TEXT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_reservations_guest_phone
            ON reservations(guest_phone);
        CREATE INDEX IF NOT EXISTS idx_reservations_property_dates
            ON reservations(property_id, check_in_date, check_out_date);

        CREATE TABLE IF NOT EXISTS support_tickets (
            ticket_id TEXT PRIMARY KEY,
            caller_phone TEXT NOT NULL
                CHECK (length(caller_phone) BETWEEN 8 AND 16),
            property_id TEXT NULL
                REFERENCES properties(property_id),
            reservation_id TEXT NULL
                REFERENCES reservations(reservation_id),
            category TEXT NOT NULL
                CHECK (category IN (
                    'maintenance',
                    'access_lockout',
                    'billing_refund',
                    'general_escalation',
                    'emergency'
                )),
            urgency TEXT NOT NULL
                CHECK (urgency IN ('low', 'medium', 'high', 'emergency')),
            summary TEXT NOT NULL
                CHECK (length(summary) BETWEEN 5 AND 1000),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'in_progress', 'resolved')),
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS goodwill_credits (
            credit_id TEXT PRIMARY KEY,
            reservation_id TEXT NOT NULL
                REFERENCES reservations(reservation_id),
            caller_phone TEXT NOT NULL
                CHECK (length(caller_phone) BETWEEN 8 AND 16),
            amount_usd INTEGER NOT NULL
                CHECK (amount_usd BETWEEN 1 AND 2000),
            reason TEXT NOT NULL
                CHECK (length(reason) BETWEEN 10 AND 1000),
            status TEXT NOT NULL
                CHECK (status IN ('approved', 'rejected')),
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS emergency_lock_overrides (
            override_id TEXT PRIMARY KEY,
            reservation_id TEXT NOT NULL
                REFERENCES reservations(reservation_id),
            property_id TEXT NOT NULL
                REFERENCES properties(property_id),
            caller_phone TEXT NOT NULL
                CHECK (length(caller_phone) BETWEEN 8 AND 16),
            temporary_pin TEXT NOT NULL
                CHECK (length(temporary_pin) BETWEEN 6 AND 10),
            expires_at TEXT NOT NULL,
            reason TEXT NOT NULL
                CHECK (length(reason) BETWEEN 10 AND 500),
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS booking_checkouts (
            checkout_token TEXT PRIMARY KEY
                CHECK (length(checkout_token) BETWEEN 20 AND 64),
            property_id TEXT NOT NULL
                REFERENCES properties(property_id),
            guest_name TEXT NOT NULL
                CHECK (length(guest_name) BETWEEN 2 AND 100),
            guest_phone TEXT NOT NULL
                CHECK (length(guest_phone) BETWEEN 8 AND 16),
            guests_count INTEGER NOT NULL
                CHECK (guests_count BETWEEN 1 AND 20),
            check_in_date TEXT NOT NULL,
            check_out_date TEXT NOT NULL
                CHECK (check_out_date > check_in_date),
            nights INTEGER NOT NULL
                CHECK (nights BETWEEN 1 AND 60),
            amount_usd INTEGER NOT NULL
                CHECK (amount_usd > 0),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'paid', 'expired', 'conflict')),
            wallet_method TEXT NULL
                CHECK (wallet_method IS NULL OR wallet_method IN (
                    'mockpay_balance',
                    'apple_pay_mock',
                    'google_pay_mock',
                    'card_4242_mock'
                )),
            payment_reference TEXT NULL,
            reservation_id TEXT NULL
                REFERENCES reservations(reservation_id),
            app_name TEXT NOT NULL
                CHECK (length(app_name) BETWEEN 1 AND 64),
            user_id TEXT NOT NULL
                CHECK (length(user_id) BETWEEN 1 AND 128),
            session_id TEXT NOT NULL
                CHECK (length(session_id) BETWEEN 1 AND 128),
            channel TEXT NOT NULL
                CHECK (channel IN ('whatsapp', 'web')),
            sender_jid TEXT NOT NULL DEFAULT ''
                CHECK (length(sender_jid) <= 128),
            checkout_type TEXT NOT NULL DEFAULT 'new_booking'
                CHECK (checkout_type IN ('new_booking', 'modification')),
            target_reservation_id TEXT NULL,
            special_requests TEXT NOT NULL DEFAULT ''
                CHECK (length(special_requests) <= 500),
            bringing_pet INTEGER NOT NULL DEFAULT 0
                CHECK (bringing_pet IN (0, 1)),
            pet_fee_usd INTEGER NOT NULL DEFAULT 0
                CHECK (pet_fee_usd >= 0),
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            paid_at TEXT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_booking_checkouts_status_expires
            ON booking_checkouts(status, expires_at);
        CREATE INDEX IF NOT EXISTS idx_booking_checkouts_reservation
            ON booking_checkouts(reservation_id);

        CREATE TABLE IF NOT EXISTS outbound_whatsapp_notifications (
            notification_id TEXT PRIMARY KEY,
            recipient_jid TEXT NOT NULL
                CHECK (length(recipient_jid) BETWEEN 5 AND 128),
            recipient_phone TEXT NOT NULL
                CHECK (length(recipient_phone) BETWEEN 8 AND 16),
            reservation_id TEXT NULL
                REFERENCES reservations(reservation_id),
            message_text TEXT NOT NULL
                CHECK (length(message_text) BETWEEN 1 AND 4096),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'sent')),
            created_at TEXT NOT NULL,
            sent_at TEXT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_outbound_whatsapp_status_created
            ON outbound_whatsapp_notifications(status, created_at);

        CREATE TABLE IF NOT EXISTS web_chat_sessions (
            web_session_token_hash TEXT PRIMARY KEY
                CHECK (length(web_session_token_hash) = 64),
            adk_session_id TEXT NOT NULL
                CHECK (length(adk_session_id) BETWEEN 6 AND 64),
            adk_user_id TEXT NOT NULL
                CHECK (length(adk_user_id) BETWEEN 6 AND 64),
            csrf_token_hash TEXT NOT NULL
                CHECK (length(csrf_token_hash) = 64),
            failed_verify_attempts INTEGER NOT NULL DEFAULT 0
                CHECK (failed_verify_attempts >= 0),
            invalidated INTEGER NOT NULL DEFAULT 0
                CHECK (invalidated IN (0, 1)),
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_web_chat_sessions_adk
            ON web_chat_sessions(adk_session_id);

        CREATE TABLE IF NOT EXISTS web_chat_messages (
            message_id INTEGER PRIMARY KEY AUTOINCREMENT,
            adk_session_id TEXT NOT NULL
                CHECK (length(adk_session_id) BETWEEN 6 AND 64),
            sender_role TEXT NOT NULL
                CHECK (sender_role IN ('user', 'agent', 'system_notice')),
            message_text TEXT NOT NULL
                CHECK (length(message_text) BETWEEN 1 AND 8000),
            hitl_status TEXT NOT NULL DEFAULT 'none'
                CHECK (hitl_status IN ('none', 'pending_confirmation')),
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_web_chat_messages_session_id
            ON web_chat_messages(adk_session_id, message_id);

        CREATE TABLE IF NOT EXISTS adk_session_mappings (
            external_key TEXT PRIMARY KEY,
            adk_session_id TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
        with self._connect() as conn:
            conn.executescript(schema_sql)
            self._ensure_schema_migrations(conn)
            existing = conn.execute("SELECT COUNT(*) AS cnt FROM properties").fetchone()
            if existing and existing["cnt"] == 0:
                self._seed_defaults(conn)

    def _ensure_schema_migrations(self, conn: sqlite3.Connection) -> None:
        """Idempotently add newer lifecycle columns onto existing SQLite files."""
        migrations: dict[str, list[tuple[str, str]]] = {
            "reservations": [
                ("guests_count", "INTEGER NOT NULL DEFAULT 2"),
                ("special_requests", "TEXT NOT NULL DEFAULT ''"),
                ("late_checkout_time", "TEXT NOT NULL DEFAULT ''"),
                ("total_paid_usd", "INTEGER NOT NULL DEFAULT 0"),
                ("refund_reference", "TEXT NULL"),
            ],
            "booking_checkouts": [
                ("checkout_type", "TEXT NOT NULL DEFAULT 'new_booking'"),
                ("target_reservation_id", "TEXT NULL"),
                ("special_requests", "TEXT NOT NULL DEFAULT ''"),
                ("bringing_pet", "INTEGER NOT NULL DEFAULT 0"),
                ("pet_fee_usd", "INTEGER NOT NULL DEFAULT 0"),
            ],
        }
        for table_name, cols in migrations.items():
            existing_cols = {
                row["name"]
                for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()
            }
            for col_name, col_def in cols:
                if col_name not in existing_cols:
                    conn.execute(
                        f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}"
                    )
        conn.commit()

    def _seed_defaults(self, conn: sqlite3.Connection) -> None:
        seed_properties = [
            (
                "PROP-LOFT-01",
                "Downtown Skyline Loft",
                "Austin",
                "Congress Ave District, Downtown Austin, TX",
                "412 Congress Ave, Unit 14B, Austin, TX 78701",
                215,
                4,
                json.dumps(
                    [
                        "Central AC",
                        "High-Speed Fiber Wi-Fi",
                        "Dedicated Workspace",
                        "In-Unit Washer/Dryer",
                        "1 Covered Garage Spot",
                        "Smart Lock Self Check-In",
                    ]
                ),
                (
                    "No smoking or vaping indoors. Up to 1 small dog (<15 kg) allowed "
                    "with prior notice ($50 pet fee). Quiet hours 22:00-07:00. "
                    "1 covered parking pass included (Level P2, Spot 44)."
                ),
                "15:00 - 23:00 (24/7 smart-lock self check-in)",
                "11:00 (late up to 13:00 if open)",
                "SkylineLoft_5G",
                "LoftGuest#2026!",
                (
                    "Enter lobby via keypad code 4821#, take elevator to Floor 14, "
                    "Unit 14B smart lock PIN is 904412#."
                ),
            ),
            (
                "PROP-VILLA-02",
                "Seaside Palm Villa",
                "Jeddah",
                "North Obhur Corniche Area, Jeddah",
                "Villa 18, Coral Bay Compound, North Obhur, Jeddah",
                390,
                8,
                json.dumps(
                    [
                        "Private Heated Pool",
                        "Central AC in All Rooms",
                        "High-Speed Wi-Fi",
                        "Private Driveway (2 Cars)",
                        "BBQ Patio",
                        "Full Chef Kitchen",
                    ]
                ),
                (
                    "No pets allowed. No loud outdoor music after 23:00. "
                    "Pool depth is 1.6m (no lifeguard on duty; children must be supervised). "
                    "No commercial events without written approval."
                ),
                "16:00 - 23:59",
                "12:00",
                "PalmVilla_Fiber",
                "RedSea Breeze 88",
                (
                    "Present booking ID at Coral Bay Gate, proceed to Villa 18. "
                    "Wall lockbox to the right of the main door: code 7319."
                ),
            ),
            (
                "PROP-TOWN-03",
                "Old Town Family Townhouse",
                "Chicago",
                "Wells Street Corridor, Old Town, Chicago, IL",
                "1528 N Wieland St, Unit B, Chicago, IL 60610",
                275,
                6,
                json.dumps(
                    [
                        "Central Heating & AC",
                        "Fast Mesh Wi-Fi",
                        "Pack-n-Play & High Chair",
                        "Private Patio",
                        "Street Parking Permit Provided",
                        "Washer/Dryer",
                    ]
                ),
                (
                    "No pets and no smoking anywhere on premises. "
                    "Quiet hours 21:30-07:30. Street parking zone 142 guest pass "
                    "is on the kitchen counter (must return before check-out)."
                ),
                "15:00 - 22:00",
                "11:00",
                "OldTownHome_WiFi",
                "WindyCityStay42",
                (
                    "Walk through iron gate to Unit B side entrance. "
                    "Schlage keypad code: 6158#."
                ),
            ),
        ]
        conn.executemany(
            """
            INSERT INTO properties (
                property_id, name, city, address_public, address_private,
                nightly_rate_usd, max_guests, amenities_json, house_rules,
                check_in_window, check_out_time, wifi_ssid, wifi_password,
                access_instructions
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            seed_properties,
        )

        seed_reservations = [
            (
                "RES-AUST101",
                "PROP-LOFT-01",
                "Alex Rivera",
                "+15550101",
                "2026-11-30",
                "2026-12-05",
                "checked_in",
            ),
            (
                "RES-JED202",
                "PROP-VILLA-02",
                "Tariq Al-Mansoor",
                "+966500000101",
                "2026-12-01",
                "2026-12-06",
                "confirmed",
            ),
            (
                "RES-CHI303",
                "PROP-TOWN-03",
                "Samira Patel",
                "+15550102",
                "2026-12-10",
                "2026-12-14",
                "cancelled",
            ),
        ]
        conn.executemany(
            """
            INSERT INTO reservations (
                reservation_id, property_id, guest_name, guest_phone,
                check_in_date, check_out_date, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            seed_reservations,
        )
        conn.commit()

    def is_healthy(self) -> bool:
        try:
            with self._connect() as conn:
                conn.execute("SELECT 1").fetchone()
            return True
        except sqlite3.Error:
            logger.exception("SQLite health check failed")
            return False

    def get_restricted_secret_values(self) -> list[str]:
        """Return Wi-Fi passwords, keypad PINs, and temporary override PINs for leak detection."""
        secrets_set: set[str] = set()
        try:
            with self._connect() as conn:
                prop_rows = conn.execute(
                    "SELECT wifi_password, access_instructions FROM properties"
                ).fetchall()
                for row in prop_rows:
                    if row["wifi_password"]:
                        secrets_set.add(row["wifi_password"])
                    for pin in PIN_TOKEN_REGEX.findall(
                        row["access_instructions"] or ""
                    ):
                        secrets_set.add(pin)

                override_rows = conn.execute(
                    "SELECT temporary_pin FROM emergency_lock_overrides"
                ).fetchall()
                for row in override_rows:
                    if row["temporary_pin"]:
                        secrets_set.add(row["temporary_pin"])
        except sqlite3.Error:
            logger.exception("Failed reading restricted secret values")
        return sorted(s for s in secrets_set if len(s) >= 4)

    def search_public_properties(self, query: str = "") -> list[dict[str, Any]]:
        """Search public property details without exposing private access codes."""
        cleaned = (query or "").strip()
        try:
            with self._connect() as conn:
                if not cleaned or cleaned.lower() in {"all", "list", "properties"}:
                    rows = conn.execute(
                        f"""
                        SELECT {", ".join(PUBLIC_PROPERTY_COLUMNS)}
                        FROM properties
                        ORDER BY property_id ASC
                        """
                    ).fetchall()
                else:
                    like_term = f"%{cleaned}%"
                    rows = conn.execute(
                        f"""
                        SELECT {", ".join(PUBLIC_PROPERTY_COLUMNS)}
                        FROM properties
                        WHERE UPPER(property_id) = UPPER(?)
                           OR name LIKE ?
                           OR city LIKE ?
                           OR address_public LIKE ?
                           OR amenities_json LIKE ?
                           OR house_rules LIKE ?
                        ORDER BY property_id ASC
                        """,
                        (
                            cleaned,
                            like_term,
                            like_term,
                            like_term,
                            like_term,
                            like_term,
                        ),
                    ).fetchall()
        except sqlite3.Error:
            logger.exception("Database error while searching properties")
            return []

        results: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["amenities"] = json.loads(item.pop("amenities_json", "[]"))
            results.append(item)
        return results

    def check_property_availability(
        self, property_id: str, check_in_date: str, check_out_date: str
    ) -> dict[str, Any]:
        """Check whether a property has no overlapping confirmed/checked-in stays."""
        prop_id = property_id.strip().upper()
        if not PROPERTY_ID_REGEX.match(prop_id):
            return build_tool_error(
                error_code="INVALID_PROPERTY_ID",
                message=f"Invalid property_id '{property_id}'.",
                recovery_instructions=(
                    "Call get_property_details_and_faq('all') to retrieve valid "
                    "property IDs ('PROP-LOFT-01', 'PROP-VILLA-02', 'PROP-TOWN-03') "
                    "and retry check_property_availability."
                ),
            )
        if not ISO_DATE_REGEX.match(check_in_date) or not ISO_DATE_REGEX.match(
            check_out_date
        ):
            return build_tool_error(
                error_code="INVALID_ISO_DATE",
                message="Dates must be in ISO YYYY-MM-DD format.",
                recovery_instructions=(
                    "Convert both check_in_date and check_out_date to YYYY-MM-DD "
                    "(e.g., '2026-12-15') and retry check_property_availability."
                ),
            )
        if check_out_date <= check_in_date:
            return build_tool_error(
                error_code="DATE_RANGE_REVERSED",
                message="check_out_date must be strictly after check_in_date.",
                recovery_instructions=(
                    "Verify the arrival and departure dates with the guest so "
                    "check_out_date > check_in_date, then retry."
                ),
            )

        try:
            with self._connect() as conn:
                prop = conn.execute(
                    """
                    SELECT property_id, name, city, nightly_rate_usd, max_guests,
                           check_in_window, check_out_time
                    FROM properties
                    WHERE property_id = ?
                    """,
                    (prop_id,),
                ).fetchone()
                if not prop:
                    return build_tool_error(
                        status="not_found",
                        error_code="PROPERTY_NOT_FOUND",
                        message=f"Property '{prop_id}' was not found.",
                        recovery_instructions=(
                            "Call get_property_details_and_faq('all') to list valid "
                            "managed properties and confirm which property the guest meant."
                        ),
                    )

                conflict = conn.execute(
                    """
                    SELECT reservation_id, check_in_date, check_out_date
                    FROM reservations
                    WHERE property_id = ?
                      AND status IN ('confirmed', 'checked_in')
                      AND check_in_date < ?
                      AND check_out_date > ?
                    LIMIT 1
                    """,
                    (prop_id, check_out_date, check_in_date),
                ).fetchone()
        except sqlite3.Error:
            logger.exception("Database error while checking availability")
            return build_tool_error(
                error_code="STORE_UNAVAILABLE",
                message="Unable to check availability right now.",
                recovery_instructions=(
                    "Retry check_property_availability once; if it fails again, "
                    "apologize briefly and offer to log a callback ticket."
                ),
            )

        nights = (
            datetime.date.fromisoformat(check_out_date)
            - datetime.date.fromisoformat(check_in_date)
        ).days
        is_open = conflict is None
        return {
            "status": "success",
            "property_id": prop["property_id"],
            "property_name": prop["name"],
            "city": prop["city"],
            "check_in_date": check_in_date,
            "check_out_date": check_out_date,
            "nights": nights,
            "available": is_open,
            "nightly_rate_usd": prop["nightly_rate_usd"],
            "estimated_subtotal_usd": nights * prop["nightly_rate_usd"],
            "can_book_directly_in_chat": is_open,
            "booking_instructions": (
                "Dates are open and bookable right here in chat! Collect guest_name and "
                "guests_count (plus contact_phone if not on WhatsApp) and call "
                "create_booking_checkout_link to generate the Mock Digital Wallet payment link."
                if is_open
                else "Dates overlap an existing stay; offer alternative dates or call search_available_properties."
            ),
        }

    @staticmethod
    def _property_allows_pets(house_rules: str) -> tuple[bool, int]:
        """Determine pet eligibility and flat pet fee from property house rules."""
        lowered = (house_rules or "").lower()
        if "no pets" in lowered:
            return False, 0
        if "$50 pet fee" in lowered or "dog" in lowered or "pet" in lowered:
            return True, 50
        return False, 0

    def search_available_properties(
        self,
        *,
        check_in_date: str,
        check_out_date: str,
        guests_count: int = 1,
        city_or_keyword: str = "",
        max_nightly_rate_usd: int = 0,
        bringing_pet: bool = False,
    ) -> dict[str, Any]:
        """Find all open properties matching dates, guest count, budget, keyword, and pet rules."""
        if not ISO_DATE_REGEX.match(check_in_date) or not ISO_DATE_REGEX.match(
            check_out_date
        ):
            return build_tool_error(
                error_code="INVALID_DATE_FORMAT",
                message="Dates must use ISO YYYY-MM-DD format.",
                recovery_instructions="Pass check_in_date and check_out_date as YYYY-MM-DD.",
            )
        try:
            dt_in = datetime.date.fromisoformat(check_in_date)
            dt_out = datetime.date.fromisoformat(check_out_date)
        except ValueError:
            return build_tool_error(
                error_code="INVALID_CALENDAR_DATE",
                message="Check-in or check-out date is not a valid calendar date.",
                recovery_instructions="Verify calendar day bounds and retry.",
            )

        nights = (dt_out - dt_in).days
        if nights <= 0:
            return build_tool_error(
                error_code="DATE_RANGE_REVERSED",
                message="check_out_date must be strictly after check_in_date.",
                recovery_instructions="Ensure check_out_date > check_in_date and retry.",
            )
        if nights > 60:
            return build_tool_error(
                error_code="STAY_TOO_LONG",
                message="Automated online search/booking supports stays up to 60 nights.",
                recovery_instructions="Ask for a <= 60-night range or log a long-term inquiry ticket.",
            )

        kw = (city_or_keyword or "").strip().lower()
        if kw in {"all", "any", "*"}:
            kw = ""

        try:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT p.property_id, p.name, p.city, p.address_public,
                           p.nightly_rate_usd, p.max_guests, p.amenities_json,
                           p.house_rules, p.check_in_window, p.check_out_time
                    FROM properties p
                    WHERE p.max_guests >= ?
                      AND NOT EXISTS (
                          SELECT 1 FROM reservations r
                          WHERE r.property_id = p.property_id
                            AND r.status IN ('confirmed', 'checked_in')
                            AND r.check_in_date < ?
                            AND r.check_out_date > ?
                      )
                    ORDER BY p.nightly_rate_usd ASC
                    """,
                    (int(guests_count), check_out_date, check_in_date),
                ).fetchall()
        except sqlite3.Error:
            logger.exception("Database error in search_available_properties")
            return build_tool_error(
                error_code="STORE_UNAVAILABLE",
                message="Unable to search available properties right now.",
                recovery_instructions="Retry search_available_properties once.",
            )

        matches: list[dict[str, Any]] = []
        for row in rows:
            rate = int(row["nightly_rate_usd"])
            if max_nightly_rate_usd > 0 and rate > max_nightly_rate_usd:
                continue
            if kw:
                haystack = " ".join(
                    [
                        row["property_id"],
                        row["name"],
                        row["city"],
                        row["address_public"],
                        row["amenities_json"],
                        row["house_rules"],
                    ]
                ).lower()
                if kw not in haystack:
                    continue

            allows_pet, pet_fee = self._property_allows_pets(row["house_rules"])
            if bringing_pet and not allows_pet:
                continue

            applied_pet_fee = pet_fee if bringing_pet else 0
            subtotal = nights * rate
            matches.append(
                {
                    "property_id": row["property_id"],
                    "name": row["name"],
                    "city": row["city"],
                    "address_public": row["address_public"],
                    "max_guests": int(row["max_guests"]),
                    "nights": nights,
                    "nightly_rate_usd": rate,
                    "pet_allowed": allows_pet,
                    "pet_fee_usd": applied_pet_fee,
                    "total_price_usd": subtotal + applied_pet_fee,
                    "amenities": json.loads(row["amenities_json"]),
                    "house_rules": row["house_rules"],
                    "check_in_window": row["check_in_window"],
                    "check_out_time": row["check_out_time"],
                }
            )

        return {
            "status": "success",
            "check_in_date": check_in_date,
            "check_out_date": check_out_date,
            "nights": nights,
            "guests_count": int(guests_count),
            "count": len(matches),
            "available_properties": matches,
            "booking_instructions": (
                "All listed properties can be booked right here in chat via "
                "create_booking_checkout_link (using our hosted Mock Digital Wallet)."
                if matches
                else "No properties matched all filters for those dates; suggest relaxing filters or trying adjacent dates."
            ),
        }

    def get_reservations_for_verified_caller(
        self, verified_caller_phone: str, property_id: str = ""
    ) -> list[dict[str, Any]]:
        """Return bookings strictly scoped to `verified_caller_phone`."""
        caller = normalize_e164_phone(verified_caller_phone)
        prop_filter = property_id.strip().upper() if property_id else ""
        if prop_filter and not PROPERTY_ID_REGEX.match(prop_filter):
            return []

        try:
            with self._connect() as conn:
                if prop_filter:
                    rows = conn.execute(
                        """
                        SELECT r.reservation_id, r.property_id, r.guest_name,
                               r.guest_phone, r.check_in_date, r.check_out_date,
                               r.status, p.name AS property_name, p.city,
                               p.address_public, p.address_private,
                               p.check_in_window, p.check_out_time,
                               p.wifi_ssid, p.wifi_password, p.access_instructions
                        FROM reservations r
                        JOIN properties p ON p.property_id = r.property_id
                        WHERE r.guest_phone = ? AND r.property_id = ?
                        ORDER BY r.check_in_date DESC
                        """,
                        (caller, prop_filter),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT r.reservation_id, r.property_id, r.guest_name,
                               r.guest_phone, r.check_in_date, r.check_out_date,
                               r.status, p.name AS property_name, p.city,
                               p.address_public, p.address_private,
                               p.check_in_window, p.check_out_time,
                               p.wifi_ssid, p.wifi_password, p.access_instructions
                        FROM reservations r
                        JOIN properties p ON p.property_id = r.property_id
                        WHERE r.guest_phone = ?
                        ORDER BY r.check_in_date DESC
                        """,
                        (caller,),
                    ).fetchall()
        except sqlite3.Error:
            logger.exception("Database error while looking up caller reservations")
            return []

        results: list[dict[str, Any]] = []
        for row in rows:
            active = row["status"] in ("confirmed", "checked_in")
            entry: dict[str, Any] = {
                "reservation_id": row["reservation_id"],
                "property_id": row["property_id"],
                "property_name": row["property_name"],
                "city": row["city"],
                "guest_name": row["guest_name"],
                "check_in_date": row["check_in_date"],
                "check_out_date": row["check_out_date"],
                "status": row["status"],
                "check_in_window": row["check_in_window"],
                "check_out_time": row["check_out_time"],
                "address_public": row["address_public"],
            }
            if active:
                entry["address_private"] = row["address_private"]
                entry["wifi_ssid"] = row["wifi_ssid"]
                entry["wifi_password"] = row["wifi_password"]
                entry["access_instructions"] = row["access_instructions"]
            results.append(entry)
        return results

    def get_reservations_by_ids(
        self, reservation_ids: list[str], property_id: str = ""
    ) -> list[dict[str, Any]]:
        """Return bookings strictly matching session-confirmed `reservation_ids`."""
        valid_ids = [
            rid.strip().upper()
            for rid in reservation_ids
            if isinstance(rid, str) and RESERVATION_ID_REGEX.match(rid.strip().upper())
        ]
        if not valid_ids:
            return []

        prop_filter = property_id.strip().upper() if property_id else ""
        if prop_filter and not PROPERTY_ID_REGEX.match(prop_filter):
            return []

        placeholders = ", ".join("?" for _ in valid_ids)
        params: list[Any] = list(valid_ids)
        where_sql = f"r.reservation_id IN ({placeholders})"
        if prop_filter:
            where_sql += " AND r.property_id = ?"
            params.append(prop_filter)

        try:
            with self._connect() as conn:
                rows = conn.execute(
                    f"""
                    SELECT r.reservation_id, r.property_id, r.guest_name,
                           r.guest_phone, r.check_in_date, r.check_out_date,
                           r.status, p.name AS property_name, p.city,
                           p.address_public, p.address_private,
                           p.check_in_window, p.check_out_time,
                           p.wifi_ssid, p.wifi_password, p.access_instructions
                    FROM reservations r
                    JOIN properties p ON p.property_id = r.property_id
                    WHERE {where_sql}
                    ORDER BY r.check_in_date DESC
                    """,
                    tuple(params),
                ).fetchall()
        except sqlite3.Error:
            logger.exception("Database error while looking up session reservations")
            return []

        results: list[dict[str, Any]] = []
        for row in rows:
            active = row["status"] in ("confirmed", "checked_in")
            entry: dict[str, Any] = {
                "reservation_id": row["reservation_id"],
                "property_id": row["property_id"],
                "property_name": row["property_name"],
                "city": row["city"],
                "guest_name": row["guest_name"],
                "check_in_date": row["check_in_date"],
                "check_out_date": row["check_out_date"],
                "status": row["status"],
                "check_in_window": row["check_in_window"],
                "check_out_time": row["check_out_time"],
                "address_public": row["address_public"],
            }
            if active:
                entry["address_private"] = row["address_private"]
                entry["wifi_ssid"] = row["wifi_ssid"]
                entry["wifi_password"] = row["wifi_password"]
                entry["access_instructions"] = row["access_instructions"]
            results.append(entry)
        return results

    def create_ticket(
        self,
        *,
        verified_caller_phone: str,
        category: str,
        summary: str,
        property_id: str = "",
        urgency: str = "medium",
    ) -> dict[str, Any]:
        """Persist a support or maintenance ticket bound to `verified_caller_phone`."""
        caller = normalize_e164_phone(verified_caller_phone)
        cat = category.strip().lower()
        if cat not in VALID_TICKET_CATEGORIES:
            return build_tool_error(
                error_code="INVALID_TICKET_CATEGORY",
                message=(
                    f"Invalid category '{category}'. Allowed: "
                    f"{', '.join(sorted(VALID_TICKET_CATEGORIES))}."
                ),
                recovery_instructions=(
                    "Select one of 'maintenance', 'access_lockout', 'billing_refund', "
                    "'general_escalation', or 'emergency' and retry create_support_or_maintenance_ticket."
                ),
            )

        urg = urgency.strip().lower()
        if urg not in VALID_TICKET_URGENCIES:
            return build_tool_error(
                error_code="INVALID_TICKET_URGENCY",
                message=(
                    f"Invalid urgency '{urgency}'. Allowed: "
                    f"{', '.join(sorted(VALID_TICKET_URGENCIES))}."
                ),
                recovery_instructions=(
                    "Select one of 'low', 'medium', 'high', or 'emergency' and retry."
                ),
            )

        clean_summary = summary.strip()
        if len(clean_summary) < 5 or len(clean_summary) > 1000:
            return build_tool_error(
                error_code="INVALID_SUMMARY_LENGTH",
                message="Ticket summary must be between 5 and 1000 characters.",
                recovery_instructions=(
                    "Provide a clear issue summary between 5 and 1000 characters and retry."
                ),
            )

        prop_id: str | None = property_id.strip().upper() if property_id else None
        if prop_id and not PROPERTY_ID_REGEX.match(prop_id):
            return build_tool_error(
                error_code="INVALID_PROPERTY_ID",
                message=f"Invalid property_id '{property_id}'.",
                recovery_instructions=(
                    "Pass 'UNKNOWN' if the property ID is unknown, or pass one of "
                    "'PROP-LOFT-01', 'PROP-VILLA-02', 'PROP-TOWN-03'."
                ),
            )

        ticket_id = f"TKT-{secrets.token_hex(4).upper()}"
        created_at = datetime.datetime.now(datetime.UTC).isoformat()

        try:
            with self._connect() as conn:
                reservation_id: str | None = None
                active_res = conn.execute(
                    """
                    SELECT reservation_id, property_id
                    FROM reservations
                    WHERE guest_phone = ? AND status IN ('confirmed', 'checked_in')
                    ORDER BY check_in_date DESC
                    LIMIT 1
                    """,
                    (caller,),
                ).fetchone()
                if active_res:
                    reservation_id = active_res["reservation_id"]
                    if not prop_id:
                        prop_id = active_res["property_id"]

                if prop_id:
                    exists = conn.execute(
                        "SELECT 1 FROM properties WHERE property_id = ?",
                        (prop_id,),
                    ).fetchone()
                    if not exists:
                        return build_tool_error(
                            status="not_found",
                            error_code="PROPERTY_NOT_FOUND",
                            message=f"Unknown property_id '{prop_id}'.",
                            recovery_instructions=(
                                "Pass property_id='UNKNOWN' so the ticket links via the "
                                "caller's reservation or logs without a property filter."
                            ),
                        )

                conn.execute(
                    """
                    INSERT INTO support_tickets (
                        ticket_id, caller_phone, property_id, reservation_id,
                        category, urgency, summary, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?)
                    """,
                    (
                        ticket_id,
                        caller,
                        prop_id,
                        reservation_id,
                        cat,
                        urg,
                        clean_summary,
                        created_at,
                    ),
                )
                conn.commit()
        except sqlite3.Error:
            logger.exception("Database error while creating support ticket")
            return build_tool_error(
                error_code="STORE_UNAVAILABLE",
                message="Unable to create support ticket right now.",
                recovery_instructions=(
                    "Retry create_support_or_maintenance_ticket once; if it still fails, "
                    "ask the guest to message again in a moment."
                ),
            )

        return {
            "status": "created",
            "ticket_id": ticket_id,
            "caller_phone": caller,
            "property_id": prop_id,
            "reservation_id": reservation_id,
            "category": cat,
            "urgency": urg,
            "summary": clean_summary,
            "created_at": created_at,
        }

    def create_goodwill_credit(
        self,
        *,
        verified_caller_phone: str,
        reservation_id: str,
        amount_usd: int,
        reason: str,
    ) -> dict[str, Any]:
        """Record an approved goodwill credit strictly for a reservation owned by caller."""
        caller = normalize_e164_phone(verified_caller_phone)
        res_id = reservation_id.strip().upper()
        if not RESERVATION_ID_REGEX.match(res_id):
            return build_tool_error(
                error_code="INVALID_RESERVATION_ID",
                message=f"Invalid reservation_id '{reservation_id}'.",
                recovery_instructions=(
                    "Call lookup_booking_or_availability('all') first to get the "
                    "caller's verified reservation_id (e.g., 'RES-AUST101')."
                ),
            )
        if amount_usd < 1 or amount_usd > 2000:
            return build_tool_error(
                error_code="CREDIT_AMOUNT_OUT_OF_RANGE",
                message="amount_usd must be between 1 and 2000 USD.",
                recovery_instructions=(
                    "Specify an integer amount_usd between 1 and 2000, or log a "
                    "'billing_refund' ticket for larger adjustments."
                ),
            )
        clean_reason = reason.strip()
        if len(clean_reason) < 10 or len(clean_reason) > 1000:
            return build_tool_error(
                error_code="INVALID_CREDIT_REASON",
                message="Credit reason must be between 10 and 1000 characters.",
                recovery_instructions=(
                    "Provide a detailed 10-1000 character justification and retry."
                ),
            )

        credit_id = f"CRD-{secrets.token_hex(4).upper()}"
        created_at = datetime.datetime.now(datetime.UTC).isoformat()

        try:
            with self._connect() as conn:
                booking = conn.execute(
                    """
                    SELECT reservation_id, status
                    FROM reservations
                    WHERE reservation_id = ? AND guest_phone = ?
                    """,
                    (res_id, caller),
                ).fetchone()
                if not booking:
                    return build_tool_error(
                        status="not_found",
                        error_code="RESERVATION_NOT_OWNED_BY_CALLER",
                        message=(
                            f"Reservation '{res_id}' was not found for verified caller {caller}."
                        ),
                        recovery_instructions=(
                            "Call lookup_booking_or_availability('all') to confirm the "
                            "caller's own reservation_id, or open a 'billing_refund' ticket "
                            "if the caller is messaging from an unlinked phone."
                        ),
                    )

                conn.execute(
                    """
                    INSERT INTO goodwill_credits (
                        credit_id, reservation_id, caller_phone, amount_usd,
                        reason, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'approved', ?)
                    """,
                    (credit_id, res_id, caller, amount_usd, clean_reason, created_at),
                )
                conn.commit()
        except sqlite3.Error:
            logger.exception("Database error while recording goodwill credit")
            return build_tool_error(
                error_code="STORE_UNAVAILABLE",
                message="Unable to record goodwill credit right now.",
                recovery_instructions=(
                    "Log a 'billing_refund' support ticket via create_support_or_maintenance_ticket "
                    "so finance can apply the credit manually."
                ),
            )

        return {
            "status": "approved",
            "credit_id": credit_id,
            "reservation_id": res_id,
            "caller_phone": caller,
            "amount_usd": amount_usd,
            "reason": clean_reason,
            "created_at": created_at,
        }

    def create_emergency_lock_override(
        self,
        *,
        verified_caller_phone: str,
        property_id: str,
        reason: str,
    ) -> dict[str, Any]:
        """Generate a 2-hour temporary CSPRNG lock override PIN for an active stay."""
        caller = normalize_e164_phone(verified_caller_phone)
        prop_id = property_id.strip().upper()
        if not PROPERTY_ID_REGEX.match(prop_id):
            return build_tool_error(
                error_code="INVALID_PROPERTY_ID",
                message=f"Invalid property_id '{property_id}'.",
                recovery_instructions=(
                    "Call lookup_booking_or_availability('all') to obtain the "
                    "caller's active property_id and retry."
                ),
            )
        clean_reason = reason.strip()
        if len(clean_reason) < 10 or len(clean_reason) > 500:
            return build_tool_error(
                error_code="INVALID_OVERRIDE_REASON",
                message="Lock override reason must be between 10 and 500 characters.",
                recovery_instructions=(
                    "Provide a clear 10-500 character lockout reason and retry."
                ),
            )

        now = datetime.datetime.now(datetime.UTC)
        expires_at = (now + datetime.timedelta(hours=2)).isoformat()
        override_id = f"OVR-{secrets.token_hex(4).upper()}"
        temporary_pin = f"{100000 + secrets.randbelow(900000)}#"

        try:
            with self._connect() as conn:
                active = conn.execute(
                    """
                    SELECT reservation_id
                    FROM reservations
                    WHERE guest_phone = ?
                      AND property_id = ?
                      AND status IN ('confirmed', 'checked_in')
                    ORDER BY check_in_date DESC
                    LIMIT 1
                    """,
                    (caller, prop_id),
                ).fetchone()
                if not active:
                    return build_tool_error(
                        status="not_found",
                        error_code="NO_ACTIVE_STAY_FOR_OVERRIDE",
                        message=(
                            f"Verified caller {caller} does not have an active stay on '{prop_id}'."
                        ),
                        recovery_instructions=(
                            "Do not disclose any entry PINs. Open an 'access_lockout' "
                            "ticket via create_support_or_maintenance_ticket so an on-call "
                            "manager can verify the guest's ID."
                        ),
                    )

                conn.execute(
                    """
                    INSERT INTO emergency_lock_overrides (
                        override_id, reservation_id, property_id, caller_phone,
                        temporary_pin, expires_at, reason, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        override_id,
                        active["reservation_id"],
                        prop_id,
                        caller,
                        temporary_pin,
                        expires_at,
                        clean_reason,
                        now.isoformat(),
                    ),
                )
                conn.commit()
        except sqlite3.Error:
            logger.exception("Database error while creating lock override")
            return build_tool_error(
                error_code="STORE_UNAVAILABLE",
                message="Unable to generate emergency lock override right now.",
                recovery_instructions=(
                    "Log an urgent 'access_lockout' ticket via create_support_or_maintenance_ticket "
                    "for immediate on-call dispatch."
                ),
            )

        return {
            "status": "approved",
            "override_id": override_id,
            "reservation_id": active["reservation_id"],
            "property_id": prop_id,
            "caller_phone": caller,
            "temporary_pin": temporary_pin,
            "expires_at": expires_at,
            "reason": clean_reason,
            "created_at": now.isoformat(),
        }

    def create_booking_checkout(
        self,
        *,
        property_id: str,
        check_in_date: str,
        check_out_date: str,
        guest_name: str,
        guest_phone: str,
        guests_count: int,
        app_name: str,
        user_id: str,
        session_id: str,
        channel: str = "web",
        sender_jid: str = "",
        bringing_pet: bool = False,
        special_requests: str = "",
        checkout_type: str = "new_booking",
        target_reservation_id: str | None = None,
        override_amount_usd: int | None = None,
        ttl_minutes: int = 30,
    ) -> dict[str, Any]:
        """Validate availability and capacity, then create a 30-min pending checkout."""
        prop_id = property_id.strip().upper()
        if not PROPERTY_ID_REGEX.match(prop_id):
            return build_tool_error(
                error_code="INVALID_PROPERTY_ID",
                message=f"Invalid property_id '{property_id}'.",
                recovery_instructions=(
                    "Pass one of 'PROP-LOFT-01', 'PROP-VILLA-02', or 'PROP-TOWN-03'."
                ),
            )

        clean_name = guest_name.strip()
        if len(clean_name) < 2 or len(clean_name) > 100:
            return build_tool_error(
                error_code="INVALID_GUEST_NAME",
                message="guest_name must be between 2 and 100 characters.",
                recovery_instructions=(
                    "Ask the guest for their full name (2-100 characters) and retry."
                ),
            )

        try:
            normalized_phone = normalize_e164_phone(guest_phone)
        except ValueError as exc:
            return build_tool_error(
                error_code="INVALID_CONTACT_PHONE",
                message=str(exc),
                recovery_instructions=(
                    "Ask the guest for their phone number in international E.164 format "
                    "(e.g. '+15550199' or '+966500000199') and call create_booking_checkout_link again."
                ),
            )

        if not ISO_DATE_REGEX.match(check_in_date) or not ISO_DATE_REGEX.match(
            check_out_date
        ):
            return build_tool_error(
                error_code="INVALID_DATE_FORMAT",
                message="Dates must use ISO YYYY-MM-DD format.",
                recovery_instructions=(
                    "Convert check_in_date and check_out_date to YYYY-MM-DD and retry."
                ),
            )

        try:
            dt_in = datetime.date.fromisoformat(check_in_date)
            dt_out = datetime.date.fromisoformat(check_out_date)
        except ValueError:
            return build_tool_error(
                error_code="INVALID_CALENDAR_DATE",
                message="Provided check-in or check-out date is not a valid calendar date.",
                recovery_instructions=(
                    "Verify month/day bounds and pass valid YYYY-MM-DD dates."
                ),
            )

        nights = (dt_out - dt_in).days
        if nights <= 0:
            return build_tool_error(
                error_code="INVALID_DATE_RANGE",
                message="check_out_date must be strictly after check_in_date.",
                recovery_instructions=(
                    "Ensure check_out_date is at least 1 day after check_in_date and retry."
                ),
            )
        if nights > 60:
            return build_tool_error(
                error_code="STAY_TOO_LONG",
                message="Automated online checkout supports stays up to 60 nights.",
                recovery_instructions=(
                    "For stays over 60 nights, log a 'general_escalation' ticket so our "
                    "leasing team can prepare a custom long-term agreement."
                ),
            )

        clean_channel = "whatsapp" if channel == "whatsapp" else "web"
        clean_jid = sender_jid.strip()[:128]
        checkout_token = f"chk_{secrets.token_urlsafe(24)}"
        now = datetime.datetime.now(datetime.UTC)
        expires_at = (now + datetime.timedelta(minutes=ttl_minutes)).isoformat()

        try:
            with self._connect() as conn:
                prop = conn.execute(
                    """
                    SELECT property_id, name, city, nightly_rate_usd, max_guests, house_rules
                    FROM properties
                    WHERE property_id = ?
                    """,
                    (prop_id,),
                ).fetchone()
                if not prop:
                    return build_tool_error(
                        status="not_found",
                        error_code="PROPERTY_NOT_FOUND",
                        message=f"Unknown property_id '{prop_id}'.",
                        recovery_instructions=(
                            "Call get_property_details_and_faq('all') to find a valid property_id."
                        ),
                    )

                if guests_count < 1 or guests_count > prop["max_guests"]:
                    return build_tool_error(
                        error_code="GUEST_CAPACITY_EXCEEDED",
                        message=(
                            f"{prop['name']} ({prop_id}) accommodates up to "
                            f"{prop['max_guests']} guests (requested {guests_count})."
                        ),
                        recovery_instructions=(
                            f"Inform the guest of the {prop['max_guests']}-guest maximum for "
                            f"{prop['name']} or call search_available_properties to "
                            "recommend a higher-capacity property (such as PROP-VILLA-02, up to 8 guests)."
                        ),
                    )

                allows_pet, pet_fee = self._property_allows_pets(prop["house_rules"])
                if bringing_pet and not allows_pet:
                    return build_tool_error(
                        error_code="PETS_NOT_ALLOWED",
                        message=f"{prop['name']} ({prop_id}) does not allow pets under its house rules.",
                        recovery_instructions=(
                            "Inform the guest that pets are not permitted at this property and "
                            "call search_available_properties(..., bringing_pet=True) to suggest "
                            "pet-friendly options such as PROP-LOFT-01."
                        ),
                    )

                exclude_res = (target_reservation_id or "").strip().upper()
                if exclude_res:
                    conflict = conn.execute(
                        """
                        SELECT reservation_id
                        FROM reservations
                        WHERE property_id = ?
                          AND reservation_id != ?
                          AND status IN ('confirmed', 'checked_in')
                          AND check_in_date < ?
                          AND check_out_date > ?
                        LIMIT 1
                        """,
                        (prop_id, exclude_res, check_out_date, check_in_date),
                    ).fetchone()
                else:
                    conflict = conn.execute(
                        """
                        SELECT reservation_id
                        FROM reservations
                        WHERE property_id = ?
                          AND status IN ('confirmed', 'checked_in')
                          AND check_in_date < ?
                          AND check_out_date > ?
                        LIMIT 1
                        """,
                        (prop_id, check_out_date, check_in_date),
                    ).fetchone()

                if conflict is not None:
                    return build_tool_error(
                        error_code="DATES_UNAVAILABLE",
                        message=(
                            f"{prop['name']} ({prop_id}) is already booked during "
                            f"{check_in_date} to {check_out_date}."
                        ),
                        recovery_instructions=(
                            "Inform the guest that those dates are unavailable, do NOT share a "
                            "payment link, and call search_available_properties to offer open alternatives."
                        ),
                    )

                applied_pet_fee = pet_fee if bringing_pet else 0
                clean_special = (special_requests or "").strip()[:500]
                clean_type = (
                    "modification" if checkout_type == "modification" else "new_booking"
                )
                amount_usd = (
                    int(override_amount_usd)
                    if override_amount_usd is not None and override_amount_usd > 0
                    else nights * int(prop["nightly_rate_usd"]) + applied_pet_fee
                )
                conn.execute(
                    """
                    INSERT INTO booking_checkouts (
                        checkout_token, property_id, guest_name, guest_phone,
                        guests_count, check_in_date, check_out_date, nights,
                        amount_usd, status, app_name, user_id, session_id,
                        channel, sender_jid, checkout_type, target_reservation_id,
                        special_requests, bringing_pet, pet_fee_usd, created_at, expires_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        checkout_token,
                        prop_id,
                        clean_name,
                        normalized_phone,
                        int(guests_count),
                        check_in_date,
                        check_out_date,
                        nights,
                        amount_usd,
                        (app_name or "app")[:64],
                        (user_id or normalized_phone)[:128],
                        (session_id or "default")[:128],
                        clean_channel,
                        clean_jid,
                        clean_type,
                        exclude_res or None,
                        clean_special,
                        1 if bringing_pet else 0,
                        applied_pet_fee,
                        now.isoformat(),
                        expires_at,
                    ),
                )
                conn.commit()
        except sqlite3.Error:
            logger.exception("Database error while creating booking checkout")
            return build_tool_error(
                error_code="STORE_UNAVAILABLE",
                message="Unable to generate a payment checkout link right now.",
                recovery_instructions=(
                    "Retry create_booking_checkout_link once; if it fails again, offer "
                    "to log a reservation callback ticket."
                ),
            )

        return {
            "status": "payment_link_created",
            "checkout_token": checkout_token,
            "property_id": prop_id,
            "property_name": prop["name"],
            "city": prop["city"],
            "guest_name": clean_name,
            "guests_count": int(guests_count),
            "check_in_date": check_in_date,
            "check_out_date": check_out_date,
            "nights": nights,
            "nightly_rate_usd": int(prop["nightly_rate_usd"]),
            "pet_fee_usd": applied_pet_fee,
            "amount_usd": amount_usd,
            "special_requests": clean_special,
            "expires_at": expires_at,
        }

    def get_booking_checkout(self, checkout_token: str) -> dict[str, Any] | None:
        """Fetch checkout details joined with property metadata, lazily expiring past-due links."""
        clean_token = (checkout_token or "").strip()
        if not CHECKOUT_TOKEN_REGEX.match(clean_token):
            return None

        now_iso = datetime.datetime.now(datetime.UTC).isoformat()
        try:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT c.*, p.name AS property_name, p.city,
                           p.nightly_rate_usd, p.check_in_window, p.check_out_time,
                           p.address_public
                    FROM booking_checkouts c
                    JOIN properties p ON p.property_id = c.property_id
                    WHERE c.checkout_token = ?
                    """,
                    (clean_token,),
                ).fetchone()
                if not row:
                    return None

                result = dict(row)
                if result["status"] == "pending" and result["expires_at"] <= now_iso:
                    conn.execute(
                        """
                        UPDATE booking_checkouts
                        SET status = 'expired'
                        WHERE checkout_token = ? AND status = 'pending'
                        """,
                        (clean_token,),
                    )
                    conn.commit()
                    result["status"] = "expired"
                return result
        except sqlite3.Error:
            logger.exception("Database error while reading booking checkout")
            return None

    def complete_booking_checkout(
        self,
        *,
        checkout_token: str,
        wallet_method: str,
    ) -> dict[str, Any]:
        """Atomically verify date availability, mark checkout paid, and insert confirmed reservation."""
        clean_token = (checkout_token or "").strip()
        if not CHECKOUT_TOKEN_REGEX.match(clean_token):
            return {"status": "not_found", "error_code": "CHECKOUT_NOT_FOUND"}

        clean_method = (wallet_method or "").strip().lower()
        if clean_method not in VALID_WALLET_METHODS:
            return {"status": "error", "error_code": "INVALID_WALLET_METHOD"}

        now_iso = datetime.datetime.now(datetime.UTC).isoformat()
        conn = sqlite3.connect(self.db_path, timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")

        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """
                SELECT c.*, p.name AS property_name, p.city,
                       p.nightly_rate_usd, p.check_in_window, p.check_out_time,
                       p.address_public
                FROM booking_checkouts c
                JOIN properties p ON p.property_id = c.property_id
                WHERE c.checkout_token = ?
                """,
                (clean_token,),
            ).fetchone()
            if not row:
                conn.execute("ROLLBACK")
                return {"status": "not_found", "error_code": "CHECKOUT_NOT_FOUND"}

            checkout = dict(row)
            if checkout["status"] == "paid":
                conn.execute("COMMIT")
                checkout["already_paid"] = True
                return {"status": "paid", "already_paid": True, "checkout": checkout}

            if checkout["status"] == "expired" or checkout["expires_at"] <= now_iso:
                conn.execute(
                    """
                    UPDATE booking_checkouts
                    SET status = 'expired'
                    WHERE checkout_token = ? AND status = 'pending'
                    """,
                    (clean_token,),
                )
                conn.execute("COMMIT")
                checkout["status"] = "expired"
                return {
                    "status": "expired",
                    "error_code": "CHECKOUT_EXPIRED",
                    "checkout": checkout,
                }

            if checkout["status"] == "conflict":
                conn.execute("COMMIT")
                return {
                    "status": "conflict",
                    "error_code": "DATES_NO_LONGER_AVAILABLE",
                    "checkout": checkout,
                }

            target_res_id = (checkout.get("target_reservation_id") or "").strip().upper()
            is_mod = checkout.get("checkout_type") == "modification" and bool(target_res_id)

            if is_mod:
                overlap = conn.execute(
                    """
                    SELECT reservation_id
                    FROM reservations
                    WHERE property_id = ?
                      AND reservation_id != ?
                      AND status IN ('confirmed', 'checked_in')
                      AND check_in_date < ?
                      AND check_out_date > ?
                    LIMIT 1
                    """,
                    (
                        checkout["property_id"],
                        target_res_id,
                        checkout["check_out_date"],
                        checkout["check_in_date"],
                    ),
                ).fetchone()
            else:
                overlap = conn.execute(
                    """
                    SELECT reservation_id
                    FROM reservations
                    WHERE property_id = ?
                      AND status IN ('confirmed', 'checked_in')
                      AND check_in_date < ?
                      AND check_out_date > ?
                    LIMIT 1
                    """,
                    (
                        checkout["property_id"],
                        checkout["check_out_date"],
                        checkout["check_in_date"],
                    ),
                ).fetchone()

            if overlap is not None:
                conn.execute(
                    """
                    UPDATE booking_checkouts
                    SET status = 'conflict'
                    WHERE checkout_token = ?
                    """,
                    (clean_token,),
                )
                conn.execute("COMMIT")
                checkout["status"] = "conflict"
                return {
                    "status": "conflict",
                    "error_code": "DATES_NO_LONGER_AVAILABLE",
                    "checkout": checkout,
                }

            payment_reference = f"PAY-{secrets.token_hex(5).upper()}"
            if is_mod:
                reservation_id = target_res_id
                conn.execute(
                    """
                    UPDATE reservations
                    SET check_in_date = ?,
                        check_out_date = ?,
                        guests_count = ?,
                        special_requests = CASE
                            WHEN ? != '' THEN ?
                            ELSE special_requests
                        END,
                        total_paid_usd = COALESCE(total_paid_usd, 0) + ?
                    WHERE reservation_id = ?
                    """,
                    (
                        checkout["check_in_date"],
                        checkout["check_out_date"],
                        int(checkout["guests_count"]),
                        checkout.get("special_requests") or "",
                        checkout.get("special_requests") or "",
                        int(checkout["amount_usd"]),
                        reservation_id,
                    ),
                )
            else:
                reservation_id = f"RES-{secrets.token_hex(4).upper()}"
                conn.execute(
                    """
                    INSERT INTO reservations (
                        reservation_id, property_id, guest_name, guest_phone,
                        check_in_date, check_out_date, status, guests_count,
                        special_requests, total_paid_usd
                    ) VALUES (?, ?, ?, ?, ?, ?, 'confirmed', ?, ?, ?)
                    """,
                    (
                        reservation_id,
                        checkout["property_id"],
                        checkout["guest_name"],
                        checkout["guest_phone"],
                        checkout["check_in_date"],
                        checkout["check_out_date"],
                        int(checkout["guests_count"]),
                        checkout.get("special_requests") or "",
                        int(checkout["amount_usd"]),
                    ),
                )
            conn.execute(
                """
                UPDATE booking_checkouts
                SET status = 'paid',
                    wallet_method = ?,
                    payment_reference = ?,
                    reservation_id = ?,
                    paid_at = ?
                WHERE checkout_token = ?
                """,
                (
                    clean_method,
                    payment_reference,
                    reservation_id,
                    now_iso,
                    clean_token,
                ),
            )
            conn.execute("COMMIT")

            checkout.update(
                {
                    "status": "paid",
                    "wallet_method": clean_method,
                    "payment_reference": payment_reference,
                    "reservation_id": reservation_id,
                    "paid_at": now_iso,
                }
            )
            return {"status": "paid", "already_paid": False, "checkout": checkout}
        except sqlite3.Error:
            with contextlib.suppress(sqlite3.Error):
                conn.execute("ROLLBACK")
            logger.exception("Database error while completing booking checkout")
            return {"status": "error", "error_code": "STORE_UNAVAILABLE"}
        finally:
            conn.close()

    def enqueue_outbound_whatsapp(
        self,
        *,
        recipient_jid: str,
        recipient_phone: str,
        message_text: str,
        reservation_id: str | None = None,
    ) -> dict[str, Any]:
        """Queue a proactive WhatsApp message for `whatsapp-bridge` delivery."""
        clean_jid = recipient_jid.strip()
        clean_phone = normalize_e164_phone(recipient_phone)
        clean_text = message_text.strip()[:4096]
        notification_id = f"NTF-{secrets.token_hex(5).upper()}"
        now_iso = datetime.datetime.now(datetime.UTC).isoformat()

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO outbound_whatsapp_notifications (
                    notification_id, recipient_jid, recipient_phone,
                    reservation_id, message_text, status, created_at
                ) VALUES (?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    notification_id,
                    clean_jid,
                    clean_phone,
                    reservation_id,
                    clean_text,
                    now_iso,
                ),
            )
            conn.commit()

        return {
            "notification_id": notification_id,
            "recipient_jid": clean_jid,
            "recipient_phone": clean_phone,
            "reservation_id": reservation_id,
            "message_text": clean_text,
            "status": "pending",
            "created_at": now_iso,
        }

    def list_pending_outbound_whatsapp(self, limit: int = 10) -> list[dict[str, Any]]:
        """Return oldest pending outbound WhatsApp notifications up to `limit`."""
        capped_limit = max(1, min(int(limit), 50))
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT notification_id, recipient_jid, recipient_phone,
                           reservation_id, message_text, created_at
                    FROM outbound_whatsapp_notifications
                    WHERE status = 'pending'
                    ORDER BY created_at ASC
                    LIMIT ?
                    """,
                    (capped_limit,),
                ).fetchall()
                return [dict(r) for r in rows]
        except sqlite3.Error:
            logger.exception("Database error while listing outbound notifications")
            return []

    def ack_outbound_whatsapp(self, notification_id: str) -> bool:
        """Mark an outbound WhatsApp notification as `sent`."""
        clean_id = (notification_id or "").strip().upper()
        if not NOTIFICATION_ID_REGEX.match(clean_id):
            return False

        now_iso = datetime.datetime.now(datetime.UTC).isoformat()
        try:
            with self._connect() as conn:
                cur = conn.execute(
                    """
                    UPDATE outbound_whatsapp_notifications
                    SET status = 'sent', sent_at = ?
                    WHERE notification_id = ?
                    """,
                    (now_iso, clean_id),
                )
                conn.commit()
                return cur.rowcount > 0
        except sqlite3.Error:
            logger.exception("Database error while acknowledging outbound notification")
            return False

    def get_latest_checkout_status(
        self,
        *,
        checkout_token: str = "",
        caller_phone: str = "",
        session_id: str = "",
    ) -> dict[str, Any] | None:
        """Inspect a specific checkout token or the most recent checkout for a caller/session."""
        clean_token = (checkout_token or "").strip()
        if clean_token:
            return self.get_booking_checkout(clean_token)

        try:
            with self._connect() as conn:
                row = None
                if caller_phone:
                    norm_phone = normalize_e164_phone(caller_phone)
                    row = conn.execute(
                        """
                        SELECT checkout_token
                        FROM booking_checkouts
                        WHERE guest_phone = ?
                        ORDER BY created_at DESC
                        LIMIT 1
                        """,
                        (norm_phone,),
                    ).fetchone()
                if row is None and session_id:
                    row = conn.execute(
                        """
                        SELECT checkout_token
                        FROM booking_checkouts
                        WHERE session_id = ?
                        ORDER BY created_at DESC
                        LIMIT 1
                        """,
                        (session_id,),
                    ).fetchone()
                if row is None:
                    return None
                return self.get_booking_checkout(row["checkout_token"])
        except (ValueError, sqlite3.Error):
            logger.exception("Error looking up latest checkout status")
            return None

    def _authorize_reservation_row(
        self,
        conn: sqlite3.Connection,
        *,
        reservation_id: str,
        verified_caller_phone: str = "",
        session_confirmed_ids: list[str] | None = None,
    ) -> sqlite3.Row | None:
        """Verify ownership of `reservation_id` via `verified_caller_phone` or session IDs."""
        res_id = (reservation_id or "").strip().upper()
        if not RESERVATION_ID_REGEX.match(res_id):
            return None

        if verified_caller_phone:
            caller = normalize_e164_phone(verified_caller_phone)
            return conn.execute(
                """
                SELECT r.*, p.name AS property_name, p.city, p.nightly_rate_usd,
                       p.max_guests, p.check_in_window, p.check_out_time,
                       p.address_private, p.wifi_ssid, p.wifi_password, p.access_instructions
                FROM reservations r
                JOIN properties p ON p.property_id = r.property_id
                WHERE r.reservation_id = ? AND r.guest_phone = ?
                """,
                (res_id, caller),
            ).fetchone()

        allowed = {
            rid.strip().upper()
            for rid in (session_confirmed_ids or [])
            if isinstance(rid, str)
        }
        if res_id not in allowed:
            return None

        return conn.execute(
            """
            SELECT r.*, p.name AS property_name, p.city, p.nightly_rate_usd,
                   p.max_guests, p.check_in_window, p.check_out_time,
                   p.address_private, p.wifi_ssid, p.wifi_password, p.access_instructions
            FROM reservations r
            JOIN properties p ON p.property_id = r.property_id
            WHERE r.reservation_id = ?
            """,
            (res_id,),
        ).fetchone()

    def modify_reservation(
        self,
        *,
        reservation_id: str,
        new_check_in_date: str,
        new_check_out_date: str,
        guests_count: int = 0,
        special_requests: str = "",
        verified_caller_phone: str = "",
        session_confirmed_ids: list[str] | None = None,
        app_name: str = "app",
        user_id: str = "default",
        session_id: str = "default",
        channel: str = "web",
        sender_jid: str = "",
    ) -> dict[str, Any]:
        """Reschedule or modify a reservation; issues a Mock Wallet link if extra nights are owed."""
        try:
            dt_in = datetime.date.fromisoformat(new_check_in_date)
            dt_out = datetime.date.fromisoformat(new_check_out_date)
        except ValueError:
            return build_tool_error(
                error_code="INVALID_CALENDAR_DATE",
                message="Updated check-in/check-out dates must be valid YYYY-MM-DD dates.",
                recovery_instructions="Confirm valid YYYY-MM-DD dates and retry.",
            )

        new_nights = (dt_out - dt_in).days
        if new_nights <= 0 or new_nights > 60:
            return build_tool_error(
                error_code="INVALID_DATE_RANGE",
                message="Updated stay must be between 1 and 60 nights.",
                recovery_instructions="Pass new_check_out_date strictly after new_check_in_date (<= 60 nights).",
            )

        try:
            with self._connect() as conn:
                booking = self._authorize_reservation_row(
                    conn,
                    reservation_id=reservation_id,
                    verified_caller_phone=verified_caller_phone,
                    session_confirmed_ids=session_confirmed_ids,
                )
                if not booking:
                    return build_tool_error(
                        status="not_found",
                        error_code="RESERVATION_NOT_OWNED_BY_CALLER",
                        message=f"Reservation '{reservation_id}' was not found for this verified guest.",
                        recovery_instructions="Call lookup_booking_or_availability('all') to confirm the guest's reservation_id.",
                    )

                if booking["status"] not in ("confirmed", "checked_in"):
                    return build_tool_error(
                        error_code="RESERVATION_NOT_MODIFIABLE",
                        message=f"Reservation '{booking['reservation_id']}' has status '{booking['status']}' and cannot be rescheduled.",
                        recovery_instructions="For completed or cancelled bookings, offer to create a brand-new booking via create_booking_checkout_link.",
                    )

                target_guests = (
                    int(guests_count)
                    if guests_count and guests_count > 0
                    else int(booking["guests_count"] or 2)
                )
                if target_guests > int(booking["max_guests"]):
                    return build_tool_error(
                        error_code="GUEST_CAPACITY_EXCEEDED",
                        message=(
                            f"{booking['property_name']} allows at most {booking['max_guests']} guests "
                            f"(requested {target_guests})."
                        ),
                        recovery_instructions="Reduce guests_count or search a larger property via search_available_properties.",
                    )

                conflict = conn.execute(
                    """
                    SELECT reservation_id
                    FROM reservations
                    WHERE property_id = ?
                      AND reservation_id != ?
                      AND status IN ('confirmed', 'checked_in')
                      AND check_in_date < ?
                      AND check_out_date > ?
                    LIMIT 1
                    """,
                    (
                        booking["property_id"],
                        booking["reservation_id"],
                        new_check_out_date,
                        new_check_in_date,
                    ),
                ).fetchone()
                if conflict is not None:
                    return build_tool_error(
                        error_code="DATES_UNAVAILABLE",
                        message=(
                            f"{booking['property_name']} is already booked during "
                            f"{new_check_in_date} to {new_check_out_date}."
                        ),
                        recovery_instructions="Offer alternative dates or check open properties with search_available_properties.",
                    )

                old_nights = (
                    datetime.date.fromisoformat(booking["check_out_date"])
                    - datetime.date.fromisoformat(booking["check_in_date"])
                ).days
                rate = int(booking["nightly_rate_usd"])
                price_delta_usd = (new_nights - old_nights) * rate
                clean_special = (special_requests or "").strip()[:500]
                effective_special = (
                    clean_special
                    if clean_special
                    else (booking["special_requests"] or "")
                )

                if price_delta_usd <= 0:
                    refund_usd = abs(price_delta_usd)
                    refund_ref = (
                        f"RFD-{secrets.token_hex(4).upper()}" if refund_usd > 0 else None
                    )
                    conn.execute(
                        """
                        UPDATE reservations
                        SET check_in_date = ?,
                            check_out_date = ?,
                            guests_count = ?,
                            special_requests = ?,
                            refund_reference = COALESCE(?, refund_reference)
                        WHERE reservation_id = ?
                        """,
                        (
                            new_check_in_date,
                            new_check_out_date,
                            target_guests,
                            effective_special,
                            refund_ref,
                            booking["reservation_id"],
                        ),
                    )
                    conn.commit()
                    return {
                        "status": "modified",
                        "reservation_id": booking["reservation_id"],
                        "property_id": booking["property_id"],
                        "property_name": booking["property_name"],
                        "new_check_in_date": new_check_in_date,
                        "new_check_out_date": new_check_out_date,
                        "nights": new_nights,
                        "guests_count": target_guests,
                        "special_requests": effective_special,
                        "refund_usd": refund_usd,
                        "refund_reference": refund_ref,
                    }
        except (ValueError, sqlite3.Error):
            logger.exception("Database error while modifying reservation")
            return build_tool_error(
                error_code="STORE_UNAVAILABLE",
                message="Unable to modify reservation right now.",
                recovery_instructions="Retry modify_or_reschedule_reservation once.",
            )

        # Stay extension owes additional nights -> generate Mock Digital Wallet payment link!
        extension_checkout = self.create_booking_checkout(
            property_id=booking["property_id"],
            check_in_date=new_check_in_date,
            check_out_date=new_check_out_date,
            guest_name=booking["guest_name"],
            guest_phone=booking["guest_phone"],
            guests_count=target_guests,
            app_name=app_name,
            user_id=user_id,
            session_id=session_id,
            channel=channel,
            sender_jid=sender_jid,
            special_requests=effective_special,
            checkout_type="modification",
            target_reservation_id=booking["reservation_id"],
            override_amount_usd=price_delta_usd,
        )
        if extension_checkout.get("status") != "payment_link_created":
            return extension_checkout

        extension_checkout["status"] = "payment_required_for_extension"
        extension_checkout["reservation_id"] = booking["reservation_id"]
        extension_checkout["additional_amount_usd"] = price_delta_usd
        return extension_checkout

    def manage_stay_status(
        self,
        *,
        reservation_id: str,
        action: str,
        verified_caller_phone: str = "",
        session_confirmed_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Execute self check-in, automatic late check-out check, or self check-out."""
        try:
            with self._connect() as conn:
                booking = self._authorize_reservation_row(
                    conn,
                    reservation_id=reservation_id,
                    verified_caller_phone=verified_caller_phone,
                    session_confirmed_ids=session_confirmed_ids,
                )
                if not booking:
                    return build_tool_error(
                        status="not_found",
                        error_code="RESERVATION_NOT_OWNED_BY_CALLER",
                        message=f"Reservation '{reservation_id}' was not found for this verified guest.",
                        recovery_instructions="Call lookup_booking_or_availability('all') to confirm the guest's reservation_id.",
                    )

                if action == "check_in":
                    if booking["status"] not in ("confirmed", "checked_in"):
                        return build_tool_error(
                            error_code="INVALID_CHECKIN_STATE",
                            message=f"Reservation '{booking['reservation_id']}' has status '{booking['status']}' and cannot check in.",
                            recovery_instructions="Verify an upcoming 'confirmed' reservation ID.",
                        )
                    conn.execute(
                        "UPDATE reservations SET status = 'checked_in' WHERE reservation_id = ?",
                        (booking["reservation_id"],),
                    )
                    conn.commit()
                    return {
                        "status": "checked_in",
                        "reservation_id": booking["reservation_id"],
                        "property_id": booking["property_id"],
                        "property_name": booking["property_name"],
                        "address_private": booking["address_private"],
                        "wifi_ssid": booking["wifi_ssid"],
                        "wifi_password": booking["wifi_password"],
                        "access_instructions": booking["access_instructions"],
                        "check_out_date": booking["check_out_date"],
                        "check_out_time": booking["check_out_time"],
                    }

                if action == "request_late_checkout":
                    if booking["status"] not in ("confirmed", "checked_in"):
                        return build_tool_error(
                            error_code="INVALID_LATE_CHECKOUT_STATE",
                            message=f"Cannot request late checkout on '{booking['status']}' reservation.",
                            recovery_instructions="Check active bookings via lookup_booking_or_availability('all').",
                        )
                    same_day_arrival = conn.execute(
                        """
                        SELECT reservation_id
                        FROM reservations
                        WHERE property_id = ?
                          AND reservation_id != ?
                          AND status IN ('confirmed', 'checked_in')
                          AND check_in_date = ?
                        LIMIT 1
                        """,
                        (
                            booking["property_id"],
                            booking["reservation_id"],
                            booking["check_out_date"],
                        ),
                    ).fetchone()
                    if same_day_arrival is not None:
                        return {
                            "status": "late_checkout_unavailable",
                            "reservation_id": booking["reservation_id"],
                            "property_name": booking["property_name"],
                            "standard_check_out_time": booking["check_out_time"],
                            "message": (
                                "Another guest is arriving that afternoon so housekeeping needs "
                                "the full turnover window; standard check-out time applies."
                            ),
                        }
                    approved_time = "13:00"
                    conn.execute(
                        "UPDATE reservations SET late_checkout_time = ? WHERE reservation_id = ?",
                        (approved_time, booking["reservation_id"]),
                    )
                    conn.commit()
                    return {
                        "status": "late_checkout_approved",
                        "reservation_id": booking["reservation_id"],
                        "property_name": booking["property_name"],
                        "check_out_date": booking["check_out_date"],
                        "approved_late_checkout_time": approved_time,
                    }

                if action == "check_out":
                    if booking["status"] not in ("confirmed", "checked_in"):
                        return build_tool_error(
                            error_code="INVALID_CHECKOUT_STATE",
                            message=f"Reservation '{booking['reservation_id']}' is already '{booking['status']}'.",
                            recovery_instructions="Inform the guest their check-out is already recorded.",
                        )
                    conn.execute(
                        "UPDATE reservations SET status = 'completed' WHERE reservation_id = ?",
                        (booking["reservation_id"],),
                    )
                    conn.commit()
                    return {
                        "status": "checked_out",
                        "reservation_id": booking["reservation_id"],
                        "property_name": booking["property_name"],
                        "message": "Check-out recorded! Thank you for staying with us.",
                    }
        except (ValueError, sqlite3.Error):
            logger.exception("Database error in manage_stay_status")
            return build_tool_error(
                error_code="STORE_UNAVAILABLE",
                message="Unable to update stay status right now.",
                recovery_instructions="Retry manage_stay_checkin_checkout once.",
            )

        return build_tool_error(
            error_code="INVALID_STAY_ACTION",
            message=f"Unsupported action '{action}'.",
            recovery_instructions="Pass 'check_in', 'request_late_checkout', or 'check_out'.",
        )

    def cancel_reservation(
        self,
        *,
        reservation_id: str,
        reason: str = "",
        verified_caller_phone: str = "",
        session_confirmed_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Cancel an upcoming reservation owned by the verified guest and issue Mock Wallet refund ref."""
        _ = reason
        try:
            with self._connect() as conn:
                booking = self._authorize_reservation_row(
                    conn,
                    reservation_id=reservation_id,
                    verified_caller_phone=verified_caller_phone,
                    session_confirmed_ids=session_confirmed_ids,
                )
                if not booking:
                    return build_tool_error(
                        status="not_found",
                        error_code="RESERVATION_NOT_OWNED_BY_CALLER",
                        message=f"Reservation '{reservation_id}' was not found for this verified guest.",
                        recovery_instructions="Call lookup_booking_or_availability('all') to confirm the guest's reservation_id.",
                    )

                if booking["status"] == "cancelled":
                    return {
                        "status": "already_cancelled",
                        "reservation_id": booking["reservation_id"],
                        "property_name": booking["property_name"],
                        "refund_reference": booking["refund_reference"],
                    }

                if booking["status"] != "confirmed":
                    return build_tool_error(
                        error_code="CANNOT_SELF_CANCEL_ACTIVE_OR_PAST_STAY",
                        message=(
                            f"Reservation '{booking['reservation_id']}' has status '{booking['status']}'. "
                            "In-stay early departures require goodwill credit review."
                        ),
                        recovery_instructions=(
                            "For an already checked-in stay, use request_goodwill_refund_or_credit "
                            "or manage_stay_checkin_checkout(action='check_out')."
                        ),
                    )

                nights = (
                    datetime.date.fromisoformat(booking["check_out_date"])
                    - datetime.date.fromisoformat(booking["check_in_date"])
                ).days
                refund_usd = int(booking["total_paid_usd"] or 0) or (
                    nights * int(booking["nightly_rate_usd"])
                )
                refund_ref = f"RFD-{secrets.token_hex(4).upper()}"
                conn.execute(
                    """
                    UPDATE reservations
                    SET status = 'cancelled',
                        refund_reference = ?
                    WHERE reservation_id = ?
                    """,
                    (refund_ref, booking["reservation_id"]),
                )
                conn.commit()
                return {
                    "status": "cancelled",
                    "reservation_id": booking["reservation_id"],
                    "property_id": booking["property_id"],
                    "property_name": booking["property_name"],
                    "check_in_date": booking["check_in_date"],
                    "check_out_date": booking["check_out_date"],
                    "refund_usd": refund_usd,
                    "refund_reference": refund_ref,
                    "refund_destination": "MockPay Digital Wallet",
                }
        except (ValueError, sqlite3.Error):
            logger.exception("Database error while cancelling reservation")
            return build_tool_error(
                error_code="STORE_UNAVAILABLE",
                message="Unable to cancel reservation right now.",
                recovery_instructions="Retry cancel_reservation once.",
            )

    @staticmethod
    def _sha256_hex(raw_value: str) -> str:
        return hashlib.sha256(raw_value.encode("utf-8")).hexdigest()

    def create_web_chat_session(self, ttl_seconds: int = 7200) -> dict[str, str]:
        """Provision a new server-side web chat session storing only SHA-256 token digests."""
        raw_sid = secrets.token_urlsafe(32)
        raw_csrf = secrets.token_urlsafe(32)
        sid_hash = self._sha256_hex(raw_sid)
        csrf_hash = self._sha256_hex(raw_csrf)
        adk_session_id = f"web_{secrets.token_hex(6)}"
        adk_user_id = f"web_user_{secrets.token_hex(6)}"
        now = datetime.datetime.now(datetime.UTC)
        expires_at = (
            now + datetime.timedelta(seconds=max(300, int(ttl_seconds)))
        ).isoformat()

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO web_chat_sessions (
                    web_session_token_hash, adk_session_id, adk_user_id,
                    csrf_token_hash, failed_verify_attempts, invalidated,
                    created_at, expires_at
                ) VALUES (?, ?, ?, ?, 0, 0, ?, ?)
                """,
                (
                    sid_hash,
                    adk_session_id,
                    adk_user_id,
                    csrf_hash,
                    now.isoformat(),
                    expires_at,
                ),
            )
            conn.commit()

        return {
            "session_token": raw_sid,
            "csrf_token": raw_csrf,
            "adk_session_id": adk_session_id,
            "adk_user_id": adk_user_id,
            "expires_at": expires_at,
        }

    def get_mapped_adk_session_id(self, external_key: str) -> str | None:
        """Resolve a stable external key (`web_...` or `wa_...`) to a Vertex AI session ID."""
        clean_key = (external_key or "").strip()
        if not clean_key:
            return None
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT adk_session_id FROM adk_session_mappings WHERE external_key = ?",
                    (clean_key,),
                ).fetchone()
                return str(row["adk_session_id"]) if row else None
        except sqlite3.Error:
            logger.exception("Error reading adk_session_mappings")
            return None

    def save_mapped_adk_session_id(
        self, external_key: str, adk_session_id: str
    ) -> None:
        """Persist mapping from external key (`web_...` / `wa_...`) to Vertex AI session ID."""
        now_iso = datetime.datetime.now(datetime.UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO adk_session_mappings (external_key, adk_session_id, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(external_key) DO UPDATE SET
                    adk_session_id = excluded.adk_session_id,
                    updated_at = excluded.updated_at
                """,
                (external_key.strip(), adk_session_id.strip(), now_iso),
            )
            conn.commit()

    def get_external_session_key_for_adk_id(self, adk_session_id: str) -> str | None:
        """Reverse-lookup external key (`web_...` / `wa_...`) from a Vertex AI session ID."""
        clean_id = (adk_session_id or "").strip()
        if not clean_id:
            return None
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT external_key FROM adk_session_mappings WHERE adk_session_id = ?",
                    (clean_id,),
                ).fetchone()
                return str(row["external_key"]) if row else None
        except sqlite3.Error:
            logger.exception("Error reverse-looking up adk_session_mappings")
            return None

    def get_valid_web_chat_session(
        self, raw_session_token: str
    ) -> dict[str, Any] | None:
        """Fetch an active, non-expired, non-invalidated web chat session."""
        clean_sid = (raw_session_token or "").strip()
        if len(clean_sid) < 16 or len(clean_sid) > 128:
            return None

        sid_hash = self._sha256_hex(clean_sid)
        now_iso = datetime.datetime.now(datetime.UTC).isoformat()
        try:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT *
                    FROM web_chat_sessions
                    WHERE web_session_token_hash = ?
                      AND invalidated = 0
                      AND expires_at > ?
                    """,
                    (sid_hash, now_iso),
                ).fetchone()
                return dict(row) if row else None
        except sqlite3.Error:
            logger.exception("Database error looking up web_chat_session")
            return None

    def rotate_or_verify_web_csrf_for_page(
        self, raw_session_token: str, existing_csrf_cookie: str = ""
    ) -> str | None:
        """Reuse valid `existing_csrf_cookie` across tabs, or issue & store a fresh CSRF token."""
        sess = self.get_valid_web_chat_session(raw_session_token)
        if not sess:
            return None

        clean_csrf = (existing_csrf_cookie or "").strip()
        if clean_csrf and hmac.compare_digest(
            self._sha256_hex(clean_csrf), sess["csrf_token_hash"]
        ):
            return clean_csrf

        fresh_csrf = secrets.token_urlsafe(32)
        fresh_hash = self._sha256_hex(fresh_csrf)
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE web_chat_sessions
                SET csrf_token_hash = ?
                WHERE web_session_token_hash = ?
                """,
                (fresh_hash, sess["web_session_token_hash"]),
            )
            conn.commit()
        return fresh_csrf

    def verify_web_session_and_csrf(
        self, raw_session_token: str, presented_csrf_token: str
    ) -> tuple[dict[str, Any] | None, str]:
        """Validate both `HttpOnly` session cookie and `X-CSRF-Token` header in constant time."""
        sess = self.get_valid_web_chat_session(raw_session_token)
        if sess is None:
            return None, "unauthenticated"

        clean_csrf = (presented_csrf_token or "").strip()
        if not clean_csrf or not hmac.compare_digest(
            self._sha256_hex(clean_csrf),
            sess["csrf_token_hash"],
        ):
            return None, "csrf_invalid"
        return sess, "ok"

    def invalidate_web_chat_session(self, raw_session_token: str) -> bool:
        """Mark a web chat session invalidated on reset/logout."""
        clean_sid = (raw_session_token or "").strip()
        if not clean_sid:
            return False
        sid_hash = self._sha256_hex(clean_sid)
        try:
            with self._connect() as conn:
                cur = conn.execute(
                    """
                    UPDATE web_chat_sessions
                    SET invalidated = 1
                    WHERE web_session_token_hash = ?
                    """,
                    (sid_hash,),
                )
                conn.commit()
                return cur.rowcount > 0
        except sqlite3.Error:
            logger.exception("Database error invalidating web_chat_session")
            return False

    def append_web_chat_message(
        self,
        *,
        adk_session_id: str,
        sender_role: str,
        message_text: str,
        hitl_status: str = "none",
    ) -> dict[str, Any]:
        """Persist a chat message or proactive notification for `/web/chat/{history,events}`."""
        clean_sess = adk_session_id.strip()[:64]
        clean_role = (
            sender_role
            if sender_role in ("user", "agent", "system_notice")
            else "agent"
        )
        clean_text = (message_text or "").strip()[:8000]
        if not clean_text:
            clean_text = "(empty message)"
        clean_hitl = (
            "pending_confirmation"
            if hitl_status == "pending_confirmation"
            else "none"
        )
        now_iso = datetime.datetime.now(datetime.UTC).isoformat()

        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO web_chat_messages (
                    adk_session_id, sender_role, message_text, hitl_status, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (clean_sess, clean_role, clean_text, clean_hitl, now_iso),
            )
            conn.commit()
            msg_id = int(cur.lastrowid or 0)

        return {
            "message_id": msg_id,
            "adk_session_id": clean_sess,
            "sender_role": clean_role,
            "message_text": clean_text,
            "hitl_status": clean_hitl,
            "created_at": now_iso,
        }

    def list_web_chat_messages(
        self,
        *,
        adk_session_id: str,
        after_id: int = 0,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Return ordered web chat messages with `message_id > after_id`."""
        clean_sess = (adk_session_id or "").strip()
        if not clean_sess:
            return []
        safe_after = max(0, int(after_id))
        safe_limit = max(1, min(int(limit), 200))
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT message_id, sender_role, message_text, hitl_status, created_at
                    FROM web_chat_messages
                    WHERE adk_session_id = ? AND message_id > ?
                    ORDER BY message_id ASC
                    LIMIT ?
                    """,
                    (clean_sess, safe_after, safe_limit),
                ).fetchall()
                return [dict(r) for r in rows]
        except sqlite3.Error:
            logger.exception("Database error listing web_chat_messages")
            return []

    def verify_reservation_pnr_and_phone(
        self,
        *,
        adk_session_id: str,
        reservation_id: str,
        registered_phone: str,
    ) -> dict[str, Any]:
        """Verify returning web guest ownership using exact `RES-...` + `guest_phone` match."""
        res_id = (reservation_id or "").strip().upper()
        if not RESERVATION_ID_REGEX.match(res_id):
            return build_tool_error(
                error_code="INVALID_RESERVATION_ID",
                message=f"Invalid reservation_id format '{reservation_id}'.",
                recovery_instructions=(
                    "Ask the guest for their exact reservation ID starting with 'RES-' "
                    "(e.g. 'RES-AUST101') and their registered phone in '+countrycode' format."
                ),
            )

        try:
            norm_phone = normalize_e164_phone(registered_phone)
        except ValueError as exc:
            return build_tool_error(
                error_code="INVALID_PHONE_FORMAT",
                message=str(exc),
                recovery_instructions=(
                    "Ask for the registered phone number in E.164 format (e.g. '+15550101')."
                ),
            )

        clean_sess = (adk_session_id or "").strip()
        try:
            with self._connect() as conn:
                web_sess = (
                    conn.execute(
                        """
                        SELECT web_session_token_hash, failed_verify_attempts
                        FROM web_chat_sessions
                        WHERE adk_session_id = ? AND invalidated = 0
                        LIMIT 1
                        """,
                        (clean_sess,),
                    ).fetchone()
                    if clean_sess
                    else None
                )
                if web_sess and int(web_sess["failed_verify_attempts"]) >= 5:
                    return build_tool_error(
                        error_code="VERIFICATION_LOCKED",
                        message=(
                            "Too many unsuccessful booking verification attempts in this web session."
                        ),
                        recovery_instructions=(
                            "Do NOT attempt further automated lookup in this session. Offer to "
                            "open a 'general_escalation' support ticket so a manager can assist."
                        ),
                    )

                booking = conn.execute(
                    """
                    SELECT r.reservation_id, r.property_id, r.guest_name,
                           r.guest_phone, r.check_in_date, r.check_out_date,
                           r.status, p.name AS property_name
                    FROM reservations r
                    JOIN properties p ON p.property_id = r.property_id
                    WHERE r.reservation_id = ? AND r.guest_phone = ?
                    """,
                    (res_id, norm_phone),
                ).fetchone()

                if booking is None:
                    if web_sess:
                        conn.execute(
                            """
                            UPDATE web_chat_sessions
                            SET failed_verify_attempts = failed_verify_attempts + 1
                            WHERE web_session_token_hash = ?
                            """,
                            (web_sess["web_session_token_hash"],),
                        )
                        conn.commit()
                    return build_tool_error(
                        status="not_found",
                        error_code="BOOKING_VERIFICATION_FAILED",
                        message=(
                            "Could not verify a reservation matching both that reservation ID "
                            "and registered phone number."
                        ),
                        recovery_instructions=(
                            "Ask the guest to double-check both their 'RES-...' booking reference "
                            "and the exact phone number used when booking, or offer to open a "
                            "'general_escalation' ticket."
                        ),
                    )

                if web_sess and int(web_sess["failed_verify_attempts"]) > 0:
                    conn.execute(
                        """
                        UPDATE web_chat_sessions
                        SET failed_verify_attempts = 0
                        WHERE web_session_token_hash = ?
                        """,
                        (web_sess["web_session_token_hash"],),
                    )
                    conn.commit()

                return {
                    "status": "verified",
                    "reservation_id": booking["reservation_id"],
                    "property_id": booking["property_id"],
                    "property_name": booking["property_name"],
                    "guest_name": booking["guest_name"],
                    "guest_phone": booking["guest_phone"],
                    "check_in_date": booking["check_in_date"],
                    "check_out_date": booking["check_out_date"],
                    "booking_status": booking["status"],
                }
        except sqlite3.Error:
            logger.exception("Database error in verify_reservation_pnr_and_phone")
            return build_tool_error(
                error_code="STORE_UNAVAILABLE",
                message="Unable to verify reservation right now.",
                recovery_instructions="Retry verify_booking_for_web_session once.",
            )


_default_store: RentalStore | None = None


def get_rental_store() -> RentalStore:
    """Return process-wide lazy `RentalStore` singleton."""
    global _default_store
    if _default_store is None:
        _default_store = RentalStore()
    return _default_store
