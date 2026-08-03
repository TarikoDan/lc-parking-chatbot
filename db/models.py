"""
SQLite schema definitions and database initialization.
Run scripts/init_sql_db.py to apply.
"""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from dotenv import load_dotenv

load_dotenv()

DB_PATH = os.getenv("SQLITE_DB_PATH", "data/sqlite/parking.db")


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    """
    Yield a SQLite connection with foreign keys enabled.

    The connection is committed on success, rolled back on failure,
    and always closed.
    """
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.row_factory = sqlite3.Row

    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Create database tables and indexes when they do not exist."""
    database_directory = os.path.dirname(DB_PATH)

    if database_directory:
        os.makedirs(database_directory, exist_ok=True)

    with get_connection() as conn:
        cursor = conn.cursor()

        # TODO remove the old inaccurate summary view if it exists.
        cursor.execute("DROP VIEW IF EXISTS availability_summary")

        # ── Table: parking_spaces ──────────────────────────────────────────────
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS parking_spaces (
                space_id    INTEGER PRIMARY KEY AUTOINCREMENT,
                space_code  TEXT    NOT NULL UNIQUE,
                zone        TEXT    NOT NULL,
                level       TEXT    NOT NULL,
                space_type  TEXT    NOT NULL CHECK (
                                space_type IN ('standard', 'disabled_access', 'ev_charging')
                            )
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
                ev_kwh_rate   REAL             CHECK (ev_kwh_rate IS NULL OR ev_kwh_rate > 0),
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
                space_id        INTEGER REFERENCES parking_spaces(space_id)
                                        ON DELETE RESTRICT,
                start_datetime  TEXT    NOT NULL,
                end_datetime    TEXT    NOT NULL,
                status          TEXT    NOT NULL DEFAULT 'pending' CHECK (
                                    status IN (
                                        'pending', 'approved', 'rejected',
                                        'cancelled', 'completed', 'expired'
                                    )
                                ),
                created_at      TEXT    NOT NULL,
                updated_at      TEXT    NOT NULL,
                admin_comment   TEXT,
                CHECK (end_datetime > start_datetime)
            )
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
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_reservations_space_time
            ON reservations (space_id, status, start_datetime, end_datetime)
        """)

        print(f"✅ Database initialized at: {DB_PATH}")


def reset_db() -> None:
    """Drop all application tables and legacy views."""
    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute("DROP VIEW IF EXISTS availability_summary")
        cursor.execute("DROP TABLE IF EXISTS reservations")
        cursor.execute("DROP TABLE IF EXISTS pricing")
        cursor.execute("DROP TABLE IF EXISTS parking_spaces")


if __name__ == "__main__":
    init_db()
