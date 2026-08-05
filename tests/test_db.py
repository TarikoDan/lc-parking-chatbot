"""
Unit tests for database schema, seed data.
Uses an isolated in-memory SQLite database.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest

from config.settings import (
    PRICING_SEED,
    SPACE_LAYOUT,
    TOTAL_SPACES,
    CancellationPolicy,
    ReservationStatus,
    SpaceType,
)
from db import models as db_models
from db.repositories import (
    approve_reservation,
    bulk_approve_reservations,
    bulk_reject_reservations,
    cancel_owned_pending_reservation,
    count_available_spaces,
    create_pending_reservation,
    expire_pending_reservations,
    get_owned_reservation,
    get_reservation,
    get_reservation_status_counts,
    list_prices,
    reject_reservation,
)
from db.seed import seed_all
from utils.time_utils import now_to_local_iso, parking_now


# =============================================================================
# Fixtures and helpers
# =============================================================================
@pytest.fixture(autouse=True)
def initialized_database(tmp_path, monkeypatch):
    """
    Create and seed one isolated SQLite database for every test.

    A temporary file is used instead of ':memory:' because repository methods
    intentionally open their own SQLite connections.
    """
    database_path = tmp_path / "parking_test.db"

    monkeypatch.setattr(
        db_models,
        "DB_PATH",
        str(database_path),
    )

    db_models.init_db()
    seed_all()

    yield database_path


def _local_now_naive() -> datetime:
    """Current LC Parking time without timezone metadata."""
    return parking_now().replace(tzinfo=None, microsecond=0)


def _iso(value: datetime) -> str:
    """Store local reservation datetimes in repository format."""
    return value.replace(microsecond=0).isoformat(timespec="seconds")


def _fetch_one(query: str, params: tuple = ()) -> dict | None:
    with db_models.get_connection() as conn:
        row = conn.execute(query, params).fetchone()

    return dict(row) if row else None


def _fetch_all(query: str, params: tuple = ()) -> list[dict]:
    with db_models.get_connection() as conn:
        rows = conn.execute(query, params).fetchall()

    return [dict(row) for row in rows]


def _insert_reservation(
        *,
        status: str = ReservationStatus.PENDING,
        space_type: str = SpaceType.STANDARD,
        space_id: int | None = None,
        car_number: str = "AA1234BB",
        start_datetime: datetime | None = None,
        end_datetime: datetime | None = None,
        reservation_id: str | None = None,
) -> str:
    """Insert a reservation directly for repository test setup."""
    reservation_id = reservation_id or str(uuid4())

    start = start_datetime or (
            _local_now_naive() + timedelta(days=2)
    )
    end = end_datetime or (
            start + timedelta(hours=2)
    )

    timestamp = now_to_local_iso()

    with db_models.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO reservations (
                reservation_id,
                first_name,
                last_name,
                car_number,
                space_type,
                space_id,
                start_datetime,
                end_datetime,
                status,
                created_at,
                updated_at,
                admin_comment
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
            """,
            (
                reservation_id,
                "Test",
                "Customer",
                car_number,
                space_type,
                space_id,
                _iso(start),
                _iso(end),
                status,
                timestamp,
                timestamp,
            ),
        )

    return reservation_id


def _space(space_type: str) -> dict:
    row = _fetch_one(
        """
        SELECT space_id, space_code, zone, level, space_type
        FROM parking_spaces
        WHERE space_type = ?
        ORDER BY level, zone, space_code
        LIMIT 1
        """,
        (space_type,),
    )

    assert row is not None
    return row


# =============================================================================
# Schema tests
# =============================================================================
class TestSchema:
    def test_all_required_tables_exist(self):
        rows = _fetch_all(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
            """
        )

        table_names = {row["name"] for row in rows}

        assert "parking_spaces" in table_names
        assert "pricing" in table_names
        assert "reservations" in table_names

    def test_invalid_space_type_is_rejected(self):
        with db_models.get_connection() as conn:
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO parking_spaces (
                        space_code,
                        zone,
                        level,
                        space_type
                    )
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        "0-X-01-x",
                        "X",
                        "0",
                        "invalid_type",
                    ),
                )

    def test_invalid_reservation_status_is_rejected(self):
        now = _local_now_naive()

        with db_models.get_connection() as conn:
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO reservations (
                        reservation_id,
                        first_name,
                        last_name,
                        car_number,
                        space_type,
                        space_id,
                        start_datetime,
                        end_datetime,
                        status,
                        created_at,
                        updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid4()),
                        "Test",
                        "Customer",
                        "AA1234BB",
                        SpaceType.STANDARD,
                        _iso(now + timedelta(days=1)),
                        _iso(now + timedelta(days=1, hours=2)),
                        "unknown_status",
                        _iso(now),
                        _iso(now),
                    ),
                )

    def test_reservation_end_must_be_after_start(self):
        now = _local_now_naive()

        with db_models.get_connection() as conn:
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO reservations (
                        reservation_id,
                        first_name,
                        last_name,
                        car_number,
                        space_type,
                        space_id,
                        start_datetime,
                        end_datetime,
                        status,
                        created_at,
                        updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid4()),
                        "Test",
                        "Customer",
                        "AA1234BB",
                        SpaceType.STANDARD,
                        _iso(now + timedelta(days=2)),
                        _iso(now + timedelta(days=1)),
                        ReservationStatus.PENDING,
                        _iso(now),
                        _iso(now),
                    ),
                )

    def test_nonexistent_space_foreign_key_is_rejected(self):
        now = _local_now_naive()

        with db_models.get_connection() as conn:
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO reservations (
                        reservation_id,
                        first_name,
                        last_name,
                        car_number,
                        space_type,
                        space_id,
                        start_datetime,
                        end_datetime,
                        status,
                        created_at,
                        updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid4()),
                        "Test",
                        "Customer",
                        "AA1234BB",
                        SpaceType.STANDARD,
                        999999,
                        _iso(now + timedelta(days=1)),
                        _iso(now + timedelta(days=1, hours=2)),
                        ReservationStatus.PENDING,
                        _iso(now),
                        _iso(now),
                    ),
                )


# =============================================================================
# Seed tests
# =============================================================================
class TestSeedData:
    def test_total_space_count_matches_configuration(self):
        row = _fetch_one(
            "SELECT COUNT(*) AS count FROM parking_spaces"
        )

        assert row is not None
        assert row["count"] == TOTAL_SPACES

    def test_space_counts_by_type_match_configuration(self):
        rows = _fetch_all(
            """
            SELECT space_type, COUNT(*) AS count
            FROM parking_spaces
            GROUP BY space_type
            """
        )

        counts = {
            row["space_type"]: row["count"]
            for row in rows
        }

        expected = {
            space_type: sum(
                zone.count
                for zone in SPACE_LAYOUT
                if zone.space_type == space_type
            )
            for space_type in SpaceType.ALL
        }

        assert counts == expected

    def test_pricing_rows_match_configuration(self):
        prices = list_prices()

        assert len(prices) == len(PRICING_SEED)

        actual_types = {
            row["space_type"]
            for row in prices
        }

        expected_types = {
            price.space_type
            for price in PRICING_SEED
        }

        assert actual_types == expected_types

    def test_daily_price_is_ten_times_hourly_price(self):
        prices = list_prices()

        for price in prices:
            assert price["daily_rate"] == pytest.approx(
                price["hourly_rate"] * 10
            )

    def test_space_codes_are_unique(self):
        row = _fetch_one(
            """
            SELECT
                COUNT(*) AS total_count,
                COUNT(DISTINCT space_code) AS unique_count
            FROM parking_spaces
            """
        )

        assert row is not None
        assert row["total_count"] == row["unique_count"]

    def test_seeding_is_idempotent(self):
        seed_all()

        space_count = _fetch_one(
            "SELECT COUNT(*) AS count FROM parking_spaces"
        )

        price_count = _fetch_one(
            "SELECT COUNT(*) AS count FROM pricing"
        )

        assert space_count is not None
        assert price_count is not None
        assert space_count["count"] == TOTAL_SPACES
        assert price_count["count"] == len(PRICING_SEED)


# =============================================================================
# Customer reservation tests
# =============================================================================
class TestCustomerReservations:
    def test_create_pending_reservation_normalizes_customer_data(self):
        start = _local_now_naive() + timedelta(days=3)
        end = start + timedelta(hours=2)

        reservation_id = create_pending_reservation(
            first_name="  Olena ",
            last_name=" Petrenko  ",
            car_number=" aa1234bb ",
            space_type=SpaceType.STANDARD,
            start_datetime=_iso(start),
            end_datetime=_iso(end),
        )

        UUID(reservation_id)

        reservation = get_reservation(reservation_id)

        assert reservation is not None
        assert reservation["first_name"] == "Olena"
        assert reservation["last_name"] == "Petrenko"
        assert reservation["car_number"] == "AA1234BB"
        assert reservation["status"] == ReservationStatus.PENDING
        assert reservation["space_id"] is None

        created_at = datetime.fromisoformat(
            reservation["created_at"]
        )

        assert created_at.tzinfo is None

    def test_customer_can_load_own_reservation_by_short_reference(self):
        reservation_id = _insert_reservation(
            car_number="AA1234BB",
        )

        reservation = get_owned_reservation(
            reservation_id=reservation_id[:8].upper(),
            car_number="aa1234bb",
        )

        assert reservation is not None
        assert reservation["reservation_id"] == reservation_id

    def test_customer_cannot_load_reservation_with_wrong_plate(self):
        reservation_id = _insert_reservation(
            car_number="AA1234BB",
        )

        reservation = get_owned_reservation(
            reservation_id=reservation_id,
            car_number="BB9999CC",
        )

        assert reservation is None

    def test_customer_reference_rejects_like_wildcards(self):
        _insert_reservation(car_number="AA1234BB")

        reservation = get_owned_reservation(
            reservation_id="%",
            car_number="AA1234BB",
        )

        assert reservation is None

    def test_cancellation_allowed_more_than_two_hours_before_start(self):
        now = parking_now().replace(microsecond=0)
        start = now.replace(tzinfo=None) + timedelta(hours=3)
        end = start + timedelta(hours=2)

        reservation_id = _insert_reservation(
            start_datetime=start,
            end_datetime=end,
        )

        result = cancel_owned_pending_reservation(
            reservation_id=reservation_id,
            car_number="AA1234BB",
            min_hours_before_start=(
                CancellationPolicy.MIN_HOURS_BEFORE_START
            ),
            now=now,
        )

        assert result.success is True

        reservation = get_reservation(reservation_id)

        assert reservation is not None
        assert reservation["status"] == ReservationStatus.CANCELLED

    def test_cancellation_blocked_at_two_hour_boundary(self):
        now = parking_now().replace(microsecond=0)
        start = now.replace(tzinfo=None) + timedelta(hours=2)
        end = start + timedelta(hours=2)

        reservation_id = _insert_reservation(
            start_datetime=start,
            end_datetime=end,
        )

        result = cancel_owned_pending_reservation(
            reservation_id=reservation_id,
            car_number="AA1234BB",
            min_hours_before_start=(
                CancellationPolicy.MIN_HOURS_BEFORE_START
            ),
            now=now,
        )

        assert result.success is False
        assert "more than 2 hours" in result.message

        reservation = get_reservation(reservation_id)

        assert reservation is not None
        assert reservation["status"] == ReservationStatus.PENDING


# =============================================================================
# Availability and expiry tests
# =============================================================================
class TestAvailabilityAndExpiry:
    def test_approved_reservation_blocks_overlapping_space(self):
        standard_space = _space(SpaceType.STANDARD)
        start = _local_now_naive() + timedelta(days=2)
        end = start + timedelta(hours=2)

        _insert_reservation(
            status=ReservationStatus.APPROVED,
            space_type=SpaceType.STANDARD,
            space_id=standard_space["space_id"],
            start_datetime=start,
            end_datetime=end,
        )

        total_standard_spaces = sum(
            zone.count
            for zone in SPACE_LAYOUT
            if zone.space_type == SpaceType.STANDARD
        )

        available = count_available_spaces(
            space_type=SpaceType.STANDARD,
            start_datetime=_iso(start),
            end_datetime=_iso(end),
        )

        assert available == total_standard_spaces - 1

    def test_adjacent_reservations_do_not_overlap(self):
        standard_space = _space(SpaceType.STANDARD)
        start = _local_now_naive() + timedelta(days=2)
        end = start + timedelta(hours=2)

        _insert_reservation(
            status=ReservationStatus.APPROVED,
            space_type=SpaceType.STANDARD,
            space_id=standard_space["space_id"],
            start_datetime=start,
            end_datetime=end,
        )

        total_standard_spaces = sum(
            zone.count
            for zone in SPACE_LAYOUT
            if zone.space_type == SpaceType.STANDARD
        )

        next_start = end
        next_end = next_start + timedelta(hours=2)

        available = count_available_spaces(
            space_type=SpaceType.STANDARD,
            start_datetime=_iso(next_start),
            end_datetime=_iso(next_end),
        )

        assert available == total_standard_spaces

    def test_expiry_changes_outdated_pending_to_expired(self):
        standard_space = _space(SpaceType.STANDARD)
        reference_now = _local_now_naive() + timedelta(hours=4)

        reservation_id = _insert_reservation(
            status=ReservationStatus.PENDING,
            space_type=SpaceType.STANDARD,
            space_id=standard_space["space_id"],
            start_datetime=reference_now - timedelta(hours=1),
            end_datetime=reference_now + timedelta(hours=1),
        )

        expired_count = expire_pending_reservations(
            now=reference_now
        )

        assert expired_count == 1

        reservation = get_reservation(reservation_id)

        assert reservation is not None
        assert reservation["status"] == ReservationStatus.EXPIRED
        assert "Automatically expired" in reservation["admin_comment"]


# =============================================================================
# Admin operation tests
# =============================================================================
class TestAdminOperations:
    def test_admin_can_approve_pending_reservation(self):
        standard_space = _space(SpaceType.STANDARD)
        start = _local_now_naive() + timedelta(days=2)
        end = start + timedelta(hours=2)

        reservation_id = _insert_reservation(
            start_datetime=start,
            end_datetime=end,
        )

        result = approve_reservation(
            reservation_id=reservation_id,
            space_code=standard_space["space_code"],
            admin_comment="Your reservation has been approved.",
        )

        assert result.success is True
        assert result.space_code == standard_space["space_code"]

        reservation = get_reservation(reservation_id)

        assert reservation is not None
        assert reservation["status"] == ReservationStatus.APPROVED
        assert reservation["assigned_space_code"] == (
            standard_space["space_code"]
        )
        assert reservation["admin_comment"] == (
            "Your reservation has been approved."
        )

    def test_admin_cannot_approve_same_reservation_twice(self):
        standard_space = _space(SpaceType.STANDARD)
        reservation_id = _insert_reservation()

        first_result = approve_reservation(
            reservation_id=reservation_id,
            space_code=standard_space["space_code"],
        )

        second_result = approve_reservation(
            reservation_id=reservation_id,
            space_code=standard_space["space_code"],
        )

        assert first_result.success is True
        assert second_result.success is False
        assert "not pending" in second_result.message

    def test_admin_cannot_assign_incompatible_space_type(self):
        ev_space = _space(SpaceType.EV_CHARGING)
        reservation_id = _insert_reservation(
            space_type=SpaceType.STANDARD,
        )

        result = approve_reservation(
            reservation_id=reservation_id,
            space_code=ev_space["space_code"],
        )

        assert result.success is False
        assert "requires Standard" in result.message

    def test_rejection_requires_customer_facing_reason(self):
        reservation_id = _insert_reservation()

        result = reject_reservation(
            reservation_id=reservation_id,
            admin_comment="   ",
        )

        assert result.success is False
        assert "reason is required" in result.message

        reservation = get_reservation(reservation_id)

        assert reservation is not None
        assert reservation["status"] == ReservationStatus.PENDING

    def test_admin_can_reject_pending_reservation(self):
        reservation_id = _insert_reservation()

        result = reject_reservation(
            reservation_id=reservation_id,
            admin_comment=(
                "We are unable to accommodate this requested time."
            ),
        )

        assert result.success is True

        reservation = get_reservation(reservation_id)

        assert reservation is not None
        assert reservation["status"] == ReservationStatus.REJECTED
        assert reservation["admin_comment"] == (
            "We are unable to accommodate this requested time."
        )

    def test_bulk_approval_never_assigns_same_space_twice(self):
        disabled_space_count = sum(
            zone.count
            for zone in SPACE_LAYOUT
            if zone.space_type == SpaceType.DISABLED_ACCESS
        )

        start = _local_now_naive() + timedelta(days=3)
        end = start + timedelta(hours=3)

        reservation_ids = [
            _insert_reservation(
                space_type=SpaceType.DISABLED_ACCESS,
                car_number=f"AA{i:04d}BB",
                start_datetime=start,
                end_datetime=end,
            )
            for i in range(disabled_space_count + 1)
        ]

        result = bulk_approve_reservations(
            reservation_ids=reservation_ids,
            admin_comment="Approved by LC Parking administration.",
        )

        assert result.succeeded == disabled_space_count
        assert result.skipped == 1

        placeholders = ", ".join("?" for _ in reservation_ids)

        rows = _fetch_all(
            f"""
            SELECT reservation_id, status, space_id
            FROM reservations
            WHERE reservation_id IN ({placeholders})
            """,
            tuple(reservation_ids),
        )

        approved = [
            row
            for row in rows
            if row["status"] == ReservationStatus.APPROVED
        ]

        assigned_space_ids = {
            row["space_id"]
            for row in approved
        }

        assert len(approved) == disabled_space_count
        assert len(assigned_space_ids) == disabled_space_count

    def test_bulk_rejection_rejects_pending_reservations(self):
        reservation_ids = [
            _insert_reservation(
                car_number="AA1111BB",
            ),
            _insert_reservation(
                car_number="AA2222BB",
            ),
        ]

        result = bulk_reject_reservations(
            reservation_ids=reservation_ids,
            admin_comment=(
                "The requested period is unavailable due to maintenance."
            ),
        )

        assert result.succeeded == 2
        assert result.skipped == 0

        rows = _fetch_all(
            """
            SELECT status, admin_comment
            FROM reservations
            WHERE reservation_id IN (?, ?)
            """,
            tuple(reservation_ids),
        )

        assert len(rows) == 2

        for row in rows:
            assert row["status"] == ReservationStatus.REJECTED
            assert "maintenance" in row["admin_comment"]

    def test_status_counts_include_all_known_statuses(self):
        _insert_reservation(status=ReservationStatus.PENDING)
        _insert_reservation(
            status=ReservationStatus.REJECTED,
            car_number="AA9999BB",
        )

        counts = get_reservation_status_counts()

        assert set(counts) == set(ReservationStatus.ALL)
        assert counts[ReservationStatus.PENDING] >= 1
        assert counts[ReservationStatus.REJECTED] >= 1
