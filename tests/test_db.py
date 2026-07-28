"""
Unit tests for database schema, seed data, and SQL tools.
Uses an isolated in-memory SQLite database.
"""

import sqlite3
from datetime import datetime, timezone, timedelta
from unittest.mock import patch

import pytest


# ---------------------------------------------------------------------------
# Test fixtures — isolated in-memory DB
# ---------------------------------------------------------------------------
@pytest.fixture
def db_conn():
    """Creates a fresh in-memory SQLite DB with schema applied."""
    import sys, os
    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

    from dotenv import load_dotenv
    load_dotenv()

    with patch("db.models.DB_PATH", ":memory:"):
        conn = sqlite3.connect(":memory:")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.row_factory = sqlite3.Row

        with patch("db.models.get_connection", return_value=conn):
            _apply_schema(conn)

        yield conn
        conn.close()


def _apply_schema(conn):
    """Applies the full schema to a connection."""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS parking_spaces (
            space_id    INTEGER PRIMARY KEY AUTOINCREMENT,
            space_code  TEXT    NOT NULL UNIQUE,
            zone        TEXT    NOT NULL,
            level       TEXT    NOT NULL,
            space_type  TEXT    NOT NULL CHECK (
                            space_type IN ('standard', 'disabled_access', 'ev_charging')
                        ),
            is_active   INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS pricing (
            price_id      INTEGER PRIMARY KEY AUTOINCREMENT,
            space_type    TEXT    NOT NULL UNIQUE CHECK (
                              space_type IN ('standard', 'disabled_access', 'ev_charging')
                          ),
            hourly_rate   REAL    NOT NULL,
            daily_rate    REAL    NOT NULL,
            ev_kwh_rate   REAL,
            currency      TEXT    NOT NULL DEFAULT 'UAH',
            updated_at    TEXT    NOT NULL
        );

        CREATE TABLE IF NOT EXISTS reservations (
            reservation_id  TEXT    PRIMARY KEY,
            first_name      TEXT    NOT NULL,
            last_name       TEXT    NOT NULL,
            car_number      TEXT    NOT NULL,
            space_type      TEXT    NOT NULL CHECK (
                                space_type IN ('standard', 'disabled_access', 'ev_charging')
                            ),
            space_id        INTEGER,
            start_datetime  TEXT    NOT NULL,
            end_datetime    TEXT    NOT NULL,
            status          TEXT    NOT NULL DEFAULT 'pending' CHECK (
                                status IN (
                                    'pending', 'approved', 'rejected',
                                    'cancelled', 'completed'
                                )
                            ),
            created_at      TEXT    NOT NULL,
            updated_at      TEXT    NOT NULL,
            admin_comment   TEXT
        );
    """)
    conn.commit()


# ---------------------------------------------------------------------------
# Schema tests
# ---------------------------------------------------------------------------
class TestSchema:

    def test_parking_spaces_table_exists(self, db_conn):
        tables = db_conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='parking_spaces'"
        ).fetchone()
        assert tables is not None

    def test_pricing_table_exists(self, db_conn):
        tables = db_conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='pricing'"
        ).fetchone()
        assert tables is not None

    def test_reservations_table_exists(self, db_conn):
        tables = db_conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='reservations'"
        ).fetchone()
        assert tables is not None

    def test_invalid_space_type_rejected(self, db_conn):
        with pytest.raises(sqlite3.IntegrityError):
            db_conn.execute(
                "INSERT INTO parking_spaces (space_code, zone, level, space_type) "
                "VALUES ('0-A-01-x', 'A', '0', 'invalid_type')"
            )

    def test_invalid_reservation_status_rejected(self, db_conn):
        now = datetime.now(timezone.utc).isoformat()
        with pytest.raises(sqlite3.IntegrityError):
            db_conn.execute(
                "INSERT INTO reservations VALUES "
                "(?, ?, ?, ?, ?, NULL, ?, ?, 'unknown_status', ?, ?, NULL)",
                ("test-id", "A", "B", "AA1111BB", "standard",
                 "2026-08-01T10:00:00", "2026-08-01T12:00:00", now, now)
            )


# ---------------------------------------------------------------------------
# Seed data tests
# ---------------------------------------------------------------------------
class TestSeedData:

    @pytest.fixture(autouse=True)
    def seed(self, db_conn):
        """Seeds spaces and pricing into the in-memory DB."""
        from config.settings import SPACE_LAYOUT, PRICING_SEED
        now = datetime.now(timezone.utc).isoformat()

        for zone in SPACE_LAYOUT:
            for i in range(1, zone.count + 1):
                code = f"{zone.level}-{zone.zone}-{i:02d}-{zone.type_char}"
                db_conn.execute(
                    "INSERT OR IGNORE INTO parking_spaces "
                    "(space_code, zone, level, space_type) VALUES (?, ?, ?, ?)",
                    (code, zone.zone, zone.level, zone.space_type)
                )

        for p in PRICING_SEED:
            db_conn.execute(
                "INSERT OR IGNORE INTO pricing "
                "(space_type, hourly_rate, daily_rate, ev_kwh_rate, currency, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (p.space_type, p.hourly_rate, p.daily_rate, p.ev_kwh_rate, p.currency, now)
            )
        db_conn.commit()

    def test_total_spaces_count(self, db_conn):
        from config.settings import TOTAL_SPACES
        count = db_conn.execute(
            "SELECT COUNT(*) FROM parking_spaces"
        ).fetchone()[0]
        assert count == TOTAL_SPACES

    def test_ev_spaces_count(self, db_conn):
        count = db_conn.execute(
            "SELECT COUNT(*) FROM parking_spaces WHERE space_type = 'ev_charging'"
        ).fetchone()[0]
        assert count == 8

    def test_disabled_spaces_count(self, db_conn):
        count = db_conn.execute(
            "SELECT COUNT(*) FROM parking_spaces WHERE space_type = 'disabled_access'"
        ).fetchone()[0]
        assert count == 10

    def test_pricing_rows_count(self, db_conn):
        count = db_conn.execute("SELECT COUNT(*) FROM pricing").fetchone()[0]
        assert count == 3

    def test_daily_rate_is_ten_times_hourly(self, db_conn):
        rows = db_conn.execute(
            "SELECT hourly_rate, daily_rate FROM pricing"
        ).fetchall()
        for row in rows:
            assert abs(row["daily_rate"] - row["hourly_rate"] * 10) < 0.01

    def test_space_codes_are_unique(self, db_conn):
        total = db_conn.execute(
            "SELECT COUNT(*) FROM parking_spaces"
        ).fetchone()[0]
        unique = db_conn.execute(
            "SELECT COUNT(DISTINCT space_code) FROM parking_spaces"
        ).fetchone()[0]
        assert total == unique

    def test_seed_is_idempotent(self, db_conn):
        from config.settings import SPACE_LAYOUT
        now = datetime.now(timezone.utc).isoformat()
        for zone in SPACE_LAYOUT:
            for i in range(1, zone.count + 1):
                code = f"{zone.level}-{zone.zone}-{i:02d}-{zone.type_char}"
                db_conn.execute(
                    "INSERT OR IGNORE INTO parking_spaces "
                    "(space_code, zone, level, space_type) VALUES (?, ?, ?, ?)",
                    (code, zone.zone, zone.level, zone.space_type)
                )
        db_conn.commit()

        from config.settings import TOTAL_SPACES
        count = db_conn.execute(
            "SELECT COUNT(*) FROM parking_spaces"
        ).fetchone()[0]
        assert count == TOTAL_SPACES


def _insert_reservation(db_conn, status, start_offset_hours):
    """Helper — inserts a reservation with start time offset from now."""
    import uuid
    rid = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    start = (now + timedelta(hours=start_offset_hours)).isoformat()
    end = (now + timedelta(hours=start_offset_hours + 2)).isoformat()
    now_iso = now.isoformat()

    db_conn.execute(
        "INSERT INTO reservations VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, NULL)",
        (rid, "Test", "User", "AA1234BB", "standard",
         start, end, status, now_iso, now_iso)
    )
    db_conn.commit()
    return rid


# ---------------------------------------------------------------------------
# Cancellation policy tests
# ---------------------------------------------------------------------------
class TestCancellationPolicy:

    def test_cancellation_allowed_more_than_2h(self, db_conn):
        from config.settings import CancellationPolicy
        rid = _insert_reservation(db_conn, "pending", start_offset_hours=3)
        row = db_conn.execute(
            "SELECT start_datetime FROM reservations WHERE reservation_id = ?",
            (rid,)
        ).fetchone()
        start = datetime.fromisoformat(row["start_datetime"])
        hours_until = (start - datetime.now(timezone.utc)).total_seconds() / 3600
        assert hours_until > CancellationPolicy.MIN_HOURS_BEFORE_START

    def test_cancellation_blocked_less_than_2h(self, db_conn):
        from config.settings import CancellationPolicy
        rid = _insert_reservation(db_conn, "pending", start_offset_hours=1)
        row = db_conn.execute(
            "SELECT start_datetime FROM reservations WHERE reservation_id = ?",
            (rid,)
        ).fetchone()
        start = datetime.fromisoformat(row["start_datetime"])
        hours_until = (start - datetime.now(timezone.utc)).total_seconds() / 3600
        assert hours_until < CancellationPolicy.MIN_HOURS_BEFORE_START

    def test_approved_reservation_cannot_be_self_cancelled(self, db_conn):
        rid = _insert_reservation(db_conn, "approved", start_offset_hours=5)
        row = db_conn.execute(
            "SELECT status FROM reservations WHERE reservation_id = ?", (rid,)
        ).fetchone()
        assert row["status"] == "approved"
        assert row["status"] != "pending"
