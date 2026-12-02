"""Parameterized SQLite repository and seed catalog for property rentals support."""

from __future__ import annotations

import datetime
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
ISO_DATE_REGEX = re.compile(r"^\d{4}-\d{2}-\d{2}$")
PIN_TOKEN_REGEX = re.compile(r"\b\d{4,6}#?")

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
                CHECK (status IN ('confirmed', 'checked_in', 'completed', 'cancelled'))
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
        """
        with self._connect() as conn:
            conn.executescript(schema_sql)
            existing = conn.execute("SELECT COUNT(*) AS cnt FROM properties").fetchone()
            if existing and existing["cnt"] == 0:
                self._seed_defaults(conn)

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
        return {
            "status": "success",
            "property_id": prop["property_id"],
            "property_name": prop["name"],
            "city": prop["city"],
            "check_in_date": check_in_date,
            "check_out_date": check_out_date,
            "nights": nights,
            "available": conflict is None,
            "nightly_rate_usd": prop["nightly_rate_usd"],
            "estimated_subtotal_usd": nights * prop["nightly_rate_usd"],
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


_default_store: RentalStore | None = None


def get_rental_store() -> RentalStore:
    """Return process-wide lazy `RentalStore` singleton."""
    global _default_store
    if _default_store is None:
        _default_store = RentalStore()
    return _default_store
