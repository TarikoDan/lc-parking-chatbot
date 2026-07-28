"""
SQLite schema definitions and database initialization.
Run scripts/init_sql_db.py to apply.
"""

import sqlite3
import os
from dotenv import load_dotenv

load_dotenv()

DB_PATH = os.getenv("SQLITE_DB_PATH", "data/sqlite/parking.db")


def get_connection() -> sqlite3.Connection:
    """
    Returns a SQLite connection with foreign key enforcement enabled.
    Use as a context manager:
        with get_connection() as conn:
            ...
    """
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """
    Creates all tables and views if they do not already exist.
    Safe to call multiple times (idempotent).
    """
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)

    with get_connection() as conn:
        cursor = conn.cursor()

        # ── Table: parking_spaces ──────────────────────────────────────────────
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS parking_spaces (
                space_id    INTEGER PRIMARY KEY AUTOINCREMENT,
                space_code  TEXT    NOT NULL UNIQUE,
                zone        TEXT    NOT NULL,
                level       TEXT    NOT NULL,
                space_type  TEXT    NOT NULL CHECK (
                                space_type IN ('standard', 'disabled_access', 'ev_charging')
                            ),
                is_active   INTEGER NOT NULL DEFAULT 1
                                    CHECK (is_active IN (0, 1))
            )
        """)

        # ── Table: pricing ────────────────────────────────────────────────────
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS pricing (
                price_id      INTEGER PRIMARY KEY AUTOINCREMENT,
                space_type    TEXT    NOT NULL UNIQUE CHECK (
                                  space_type IN ('standard', 'disabled_access', 'ev_charging')
                              ),
                hourly_rate   REAL    NOT NULL CHECK (hourly_rate > 0),
                daily_rate    REAL    NOT NULL CHECK (daily_rate > 0),
                ev_kwh_rate   REAL             CHECK (
                                  ev_kwh_rate IS NULL OR ev_kwh_rate > 0
                              ),
                currency      TEXT    NOT NULL DEFAULT 'UAH',
                updated_at    TEXT    NOT NULL,
                CHECK (daily_rate = ROUND(hourly_rate * 10, 2))
            )
        """)

        # ── Table: reservations ───────────────────────────────────────────────
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS reservations (
                reservation_id  TEXT    PRIMARY KEY,
                first_name      TEXT    NOT NULL,
                last_name       TEXT    NOT NULL,
                car_number      TEXT    NOT NULL,
                space_type      TEXT    NOT NULL CHECK (
                                    space_type IN ('standard', 'disabled_access', 'ev_charging')
                                ),
                space_id        INTEGER          REFERENCES parking_spaces(space_id)
                                                 ON DELETE RESTRICT,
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
                admin_comment   TEXT,
                CHECK (end_datetime > start_datetime)
            )
        """)

        # ── View: availability_summary ────────────────────────────────────────
        # Availability is computed, never stored — prevents stale data.
        cursor.execute("DROP VIEW IF EXISTS availability_summary")
        cursor.execute("""
            CREATE VIEW availability_summary AS
            SELECT
                ps.zone,
                ps.level,
                ps.space_type,
                COUNT(ps.space_id)                              AS total_spaces,
                COUNT(r.reservation_id)                         AS reserved_count,
                COUNT(ps.space_id) - COUNT(r.reservation_id)   AS available_count
            FROM parking_spaces ps
            LEFT JOIN reservations r
                ON  ps.space_id = r.space_id
                AND r.status    IN ('pending', 'approved')
            WHERE ps.is_active = 1
            GROUP BY ps.zone, ps.level, ps.space_type
        """)

        # ── Indexes for performance ────────────────────────────────────────────
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_reservations_status
            ON reservations (status)
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_reservations_car_number
            ON reservations (car_number)
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_reservations_datetime
            ON reservations (start_datetime, end_datetime)
        """)

        conn.commit()
        print(f"✅ Database initialized at: {DB_PATH}")


if __name__ == "__main__":
    init_db()