"""
Central SQLite repository layer.
"""

from __future__ import annotations

import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable

from config.settings import (
    PRICING_SEED,
    SPACE_LAYOUT,
    ReservationStatus,
    SpaceType,
)
from db import models as db_models
from utils.time_utils import now_to_local_iso

ReservationData = dict[str, Any]
ParkingSpaceData = dict[str, Any]


@dataclass(frozen=True)
class OperationResult:
    """Result of one deterministic reservation operation."""

    success: bool
    reservation_id: str
    message: str
    space_code: str | None = None


@dataclass(frozen=True)
class BulkOperationResult:
    """Result of a deterministic bulk operation."""

    action: str
    outcomes: list[OperationResult]

    @property
    def succeeded(self) -> int:
        return sum(outcome.success for outcome in self.outcomes)

    @property
    def skipped(self) -> int:
        return sum(not outcome.success for outcome in self.outcomes)


# =============================================================================
# Internal helpers
# =============================================================================
class ReservationConflictError(RuntimeError):
    """Raised when car already has an active reservation within requested time."""

def _reservation_reference(reservation_id: str) -> str:
    return reservation_id[:8].upper()


def _row_to_dict(row: sqlite3.Row | None) -> ReservationData | None:
    return dict(row) if row else None


def _normalize_values(
        values: Iterable[str] | str | None,
        *,
        uppercase: bool,
) -> list[str]:
    """Normalize comma-separated or iterable zone/level constraints."""
    if isinstance(values, str):
        source_values = values.split(",")
    else:
        source_values = values or []

    result: list[str] = []

    for value in source_values:
        normalized = value.strip()

        if uppercase:
            normalized = normalized.upper()

        if normalized and normalized not in result:
            result.append(normalized)

    return result


def _expire_pending_reservations_in_connection(
        conn: sqlite3.Connection,
        *,
        now_iso: str,
) -> int:
    """Expire outdated pending reservations in an existing transaction."""
    cursor = conn.execute(
        """
        UPDATE reservations
        SET status = ?,
            admin_comment = COALESCE(
                admin_comment,
                'Automatically expired — reservation time passed.'
            ),
            updated_at = ?
        WHERE status = ?
          AND start_datetime < ?
        """,
        (
            ReservationStatus.EXPIRED,
            now_iso,
            ReservationStatus.PENDING,
            now_iso,
        ),
    )

    return cursor.rowcount


def _get_reservation_in_connection(
        conn: sqlite3.Connection,
        reservation_id: str,
) -> ReservationData | None:
    """Load one reservation with assigned-space details."""
    row = conn.execute(
        """
        SELECT
            r.*,
            ps.space_code AS assigned_space_code,
            ps.zone AS assigned_zone,
            ps.level AS assigned_level
        FROM reservations r
        LEFT JOIN parking_spaces ps ON ps.space_id = r.space_id
        WHERE r.reservation_id = ?
        """,
        (reservation_id,),
    ).fetchone()

    return _row_to_dict(row)


def _get_owned_reservation_in_connection(
        conn: sqlite3.Connection,
        *,
        reservation_id: str,
        car_number: str,
) -> ReservationData | None:
    """
    Load one reservation only when its reference and vehicle plate match.

    Short references must be exactly eight hexadecimal characters and must
    resolve to exactly one reservation for the supplied vehicle plate.
    """
    reference = reservation_id.strip().lower()
    plate = car_number.strip().upper()

    if len(reference) == 36:
        try:
            normalized_reference = str(uuid.UUID(reference))
        except ValueError:
            return None

        rows = conn.execute(
            """
            SELECT
                r.*,
                ps.space_code AS assigned_space_code
            FROM reservations r
            LEFT JOIN parking_spaces ps ON ps.space_id = r.space_id
            WHERE LOWER(r.reservation_id) = ?
              AND UPPER(r.car_number) = ?
            """,
            (normalized_reference, plate),
        ).fetchall()

    elif re.fullmatch(r"[0-9a-f]{8}", reference):
        rows = conn.execute(
            """
            SELECT
                r.*,
                ps.space_code AS assigned_space_code
            FROM reservations r
            LEFT JOIN parking_spaces ps ON ps.space_id = r.space_id
            WHERE LOWER(r.reservation_id) LIKE ?
              AND UPPER(r.car_number) = ?
            LIMIT 2
            """,
            (f"{reference}%", plate),
        ).fetchall()

    else:
        return None

    return dict(rows[0]) if len(rows) == 1 else None


def _find_available_spaces_in_connection(
        conn: sqlite3.Connection,
        *,
        reservation_id: str,
        space_type: str,
        start_datetime: str,
        end_datetime: str,
        preferred_zones: Iterable[str] | str | None = None,
        excluded_levels: Iterable[str] | str | None = None,
        limit: int | None = None,
) -> list[ParkingSpaceData]:
    """
    Find compatible spaces without overlapping assigned reservations.

    Pending requests with space_id=NULL do not reserve a concrete space.
    Pending/approved reservations with a concrete space assignment do.
    """
    preferred_zone_list = _normalize_values(
        preferred_zones,
        uppercase=True,
    )
    excluded_level_list = _normalize_values(
        excluded_levels,
        uppercase=False,
    )

    query = """
        SELECT
            ps.space_id,
            ps.space_code,
            ps.zone,
            ps.level,
            ps.space_type
        FROM parking_spaces ps
        WHERE ps.space_type = ?
          AND NOT EXISTS (
              SELECT 1
              FROM reservations r
              WHERE r.space_id = ps.space_id
                AND r.reservation_id != ?
                AND r.status IN (?, ?)
                AND r.start_datetime < ?
                AND r.end_datetime > ?
          )
    """

    params: list[Any] = [
        space_type,
        reservation_id,
        ReservationStatus.PENDING,
        ReservationStatus.APPROVED,
        end_datetime,
        start_datetime,
    ]

    if excluded_level_list:
        placeholders = ", ".join("?" for _ in excluded_level_list)
        query += f" AND ps.level NOT IN ({placeholders})"
        params.extend(excluded_level_list)

    if preferred_zone_list:
        order_parts = [
            f"WHEN ? THEN {index}"
            for index in range(len(preferred_zone_list))
        ]

        query += f"""
            ORDER BY
                CASE ps.zone
                    {' '.join(order_parts)}
                    ELSE {len(preferred_zone_list)}
                END,
                ps.level ASC,
                ps.zone ASC,
                ps.space_code ASC
        """
        params.extend(preferred_zone_list)
    else:
        query += """
            ORDER BY
                ps.level ASC,
                ps.zone ASC,
                ps.space_code ASC
        """

    if limit is not None:
        query += " LIMIT ?"
        params.append(limit)

    rows = conn.execute(query, params).fetchall()
    return [dict(row) for row in rows]


def _find_reservation_conflict_in_connection(
        conn: sqlite3.Connection,
        *,
        car_number: str,
        start_datetime: str,
        end_datetime: str,
) -> ReservationData | None:
    """
    Return an active reservation that overlaps the requested time window
    for the same vehicle plate.
    A vehicle should not have more than one pending or approved parking
    reservation at overlapping times.
    """
    row = conn.execute(
        """
        SELECT reservation_id, status, start_datetime, end_datetime
        FROM reservations
        WHERE UPPER(car_number) = ?
          AND status IN (?, ?)
          AND start_datetime < ?
          AND end_datetime > ?
        ORDER BY created_at ASC
        LIMIT 1
        """,
        (
            car_number.strip().upper(),
            ReservationStatus.PENDING,
            ReservationStatus.APPROVED,
            end_datetime,
            start_datetime,
        ),
    ).fetchone()

    return _row_to_dict(row)


def _approve_reservation_in_connection(
        conn: sqlite3.Connection,
        *,
        reservation_id: str,
        space_code: str,
        admin_comment: str,
        now_iso: str,
) -> OperationResult:
    """Approve one reservation inside an existing transaction."""
    reservation = _get_reservation_in_connection(conn, reservation_id)

    if not reservation:
        return OperationResult(
            success=False,
            reservation_id=reservation_id,
            message=(
                f"Reservation {_reservation_reference(reservation_id)} "
                "was not found."
            ),
        )

    if reservation["status"] != ReservationStatus.PENDING:
        return OperationResult(
            success=False,
            reservation_id=reservation_id,
            message=(
                f"Reservation {_reservation_reference(reservation_id)} is "
                f"'{reservation['status']}', not pending."
            ),
        )

    space = conn.execute(
        """
        SELECT space_id, space_code, space_type
        FROM parking_spaces
        WHERE space_code = ?
        """,
        (space_code,),
    ).fetchone()

    if not space:
        return OperationResult(
            success=False,
            reservation_id=reservation_id,
            message=f"Space '{space_code}' was not found.",
        )

    if space["space_type"] != reservation["space_type"]:
        return OperationResult(
            success=False,
            reservation_id=reservation_id,
            message=(
                f"Space '{space_code}' is "
                f"{SpaceType.label(space['space_type'])}, but reservation "
                f"{_reservation_reference(reservation_id)} requires "
                f"{SpaceType.label(reservation['space_type'])}."
            ),
        )

    available_spaces = _find_available_spaces_in_connection(
        conn,
        reservation_id=reservation_id,
        space_type=reservation["space_type"],
        start_datetime=reservation["start_datetime"],
        end_datetime=reservation["end_datetime"],
    )

    available_space_ids = {
        candidate["space_id"]
        for candidate in available_spaces
    }

    if space["space_id"] not in available_space_ids:
        return OperationResult(
            success=False,
            reservation_id=reservation_id,
            message=(
                f"Space '{space_code}' is no longer available for "
                f"reservation {_reservation_reference(reservation_id)}."
            ),
        )

    conn.execute(
        """
        UPDATE reservations
        SET status = ?,
            space_id = ?,
            admin_comment = ?,
            updated_at = ?
        WHERE reservation_id = ?
        """,
        (
            ReservationStatus.APPROVED,
            space["space_id"],
            admin_comment.strip() or None,
            now_iso,
            reservation_id,
        ),
    )

    return OperationResult(
        success=True,
        reservation_id=reservation_id,
        space_code=space["space_code"],
        message=(
            f"Reservation {_reservation_reference(reservation_id)} "
            f"approved and assigned to {space['space_code']}."
        ),
    )


# =============================================================================
# Seed persistence
# =============================================================================
def seed_spaces(conn: sqlite3.Connection) -> int:
    """Insert configured parking spaces. The caller owns the transaction."""
    inserted = 0

    for zone in SPACE_LAYOUT:
        for number in range(1, zone.count + 1):
            space_code = (
                f"{zone.level}-{zone.zone}-{number:02d}-{zone.type_char}"
            )

            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO parking_spaces (
                    space_code,
                    zone,
                    level,
                    space_type
                )
                VALUES (?, ?, ?, ?)
                """,
                (
                    space_code,
                    zone.zone,
                    zone.level,
                    zone.space_type,
                ),
            )
            inserted += cursor.rowcount

    return inserted


def seed_pricing(conn: sqlite3.Connection) -> int:
    """Insert configured pricing. The caller owns the transaction."""
    inserted = 0
    now_iso = now_to_local_iso()

    for price in PRICING_SEED:
        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO pricing (
                space_type,
                hourly_rate,
                daily_rate,
                ev_kwh_rate,
                currency,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                price.space_type,
                price.hourly_rate,
                price.daily_rate,
                price.ev_kwh_rate,
                price.currency,
                now_iso,
            ),
        )
        inserted += cursor.rowcount

    return inserted


# =============================================================================
# Customer-facing operations
# =============================================================================
def list_prices() -> list[dict[str, Any]]:
    """Return configured parking prices."""
    with db_models.get_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                space_type,
                hourly_rate,
                daily_rate,
                ev_kwh_rate,
                currency
            FROM pricing
            ORDER BY hourly_rate
            """
        ).fetchall()

    return [dict(row) for row in rows]


def count_available_spaces(
        *,
        space_type: str,
        start_datetime: str,
        end_datetime: str,
) -> int:
    """Return compatible available-space count for a requested interval."""
    expire_pending_reservations()

    with db_models.get_connection() as conn:
        spaces = _find_available_spaces_in_connection(
            conn,
            reservation_id="",
            space_type=space_type,
            start_datetime=start_datetime,
            end_datetime=end_datetime,
        )

    return len(spaces)


def create_pending_reservation(
        *,
        reservation_id: str,
        first_name: str,
        last_name: str,
        car_number: str,
        space_type: str,
        start_datetime: str,
        end_datetime: str,
) -> str:
    """Create a pending customer reservation request."""
    now_iso = now_to_local_iso()

    with db_models.get_connection() as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
            conflicting_reservation = (
                _find_reservation_conflict_in_connection(
                    conn,
                    car_number=car_number,
                    start_datetime=start_datetime,
                    end_datetime=end_datetime,
                )
            )
            if conflicting_reservation:
                raise ReservationConflictError("Vehicle " f"{car_number} already has an active reservation "
                                 f"overlapping the requested time.")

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
                    reservation_id,
                    first_name.strip(),
                    last_name.strip(),
                    car_number.strip().upper(),
                    space_type,
                    start_datetime,
                    end_datetime,
                    ReservationStatus.PENDING,
                    now_iso,
                    now_iso,
                ),
            )

            conn.commit()

        except Exception:
            conn.rollback()
            raise

    return reservation_id


def get_owned_reservation(
        *,
        reservation_id: str,
        car_number: str,
) -> ReservationData | None:
    """Retrieve a reservation only when its ID/reference and plate match."""
    expire_pending_reservations()

    with db_models.get_connection() as conn:
        return _get_owned_reservation_in_connection(
            conn,
            reservation_id=reservation_id,
            car_number=car_number,
        )


def cancel_owned_pending_reservation(
        *,
        reservation_id: str,
        car_number: str,
        min_hours_before_start: int,
        now: datetime | None = None,
) -> OperationResult:
    """Cancel a customer's own pending reservation when policy permits."""
    now_iso = now_to_local_iso(now)
    now_local = datetime.fromisoformat(now_iso)

    with db_models.get_connection() as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")

            _expire_pending_reservations_in_connection(
                conn,
                now_iso=now_iso,
            )

            reservation = _get_owned_reservation_in_connection(
                conn,
                reservation_id=reservation_id,
                car_number=car_number,
            )

            if not reservation:
                result = OperationResult(
                    success=False,
                    reservation_id=reservation_id,
                    message="Reservation not found.",
                )

            elif reservation["status"] == ReservationStatus.APPROVED:
                result = OperationResult(
                    success=False,
                    reservation_id=reservation["reservation_id"],
                    message=(
                        "This reservation has already been approved and "
                        "requires administrator-assisted cancellation."
                    ),
                )

            elif reservation["status"] != ReservationStatus.PENDING:
                result = OperationResult(
                    success=False,
                    reservation_id=reservation["reservation_id"],
                    message=(
                        f"This reservation is already "
                        f"'{reservation['status']}' and cannot be cancelled."
                    ),
                )

            else:
                start_datetime = datetime.fromisoformat(
                    reservation["start_datetime"]
                )
                hours_until_start = (
                                            start_datetime - now_local
                                    ).total_seconds() / 3600

                if hours_until_start <= min_hours_before_start:
                    result = OperationResult(
                        success=False,
                        reservation_id=reservation["reservation_id"],
                        message=(
                            f"Cancellation is allowed only more than "
                            f"{min_hours_before_start} hours before "
                            "start time."
                        ),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE reservations
                        SET status = ?,
                            updated_at = ?
                        WHERE reservation_id = ?
                        """,
                        (
                            ReservationStatus.CANCELLED,
                            now_iso,
                            reservation["reservation_id"],
                        ),
                    )

                    result = OperationResult(
                        success=True,
                        reservation_id=reservation["reservation_id"],
                        message="Reservation cancelled successfully.",
                    )

            conn.commit()

        except Exception:
            conn.rollback()
            raise

    return result


# =============================================================================
# Admin read operations
# =============================================================================
def expire_pending_reservations(now: datetime | None = None) -> int:
    """Expire pending reservations whose start time has passed."""
    now_iso = now_to_local_iso(now)

    with db_models.get_connection() as conn:
        return _expire_pending_reservations_in_connection(
            conn,
            now_iso=now_iso,
        )


def get_reservation(reservation_id: str) -> ReservationData | None:
    """Retrieve one reservation with assigned-space details."""
    expire_pending_reservations()

    with db_models.get_connection() as conn:
        return _get_reservation_in_connection(conn, reservation_id)


def list_reservations(
        *,
        status: str | None = None,
        space_type: str | None = None,
) -> list[ReservationData]:
    """List reservations for the authenticated admin UI."""
    expire_pending_reservations()

    query = """
        SELECT
            r.*,
            ps.space_code AS assigned_space_code,
            ps.zone AS assigned_zone,
            ps.level AS assigned_level
        FROM reservations r
        LEFT JOIN parking_spaces ps ON ps.space_id = r.space_id
        WHERE true
    """
    params: list[Any] = []

    if status:
        query += " AND r.status = ?"
        params.append(status)

    if space_type:
        query += " AND r.space_type = ?"
        params.append(space_type)

    query += " ORDER BY r.start_datetime ASC, r.created_at ASC"

    with db_models.get_connection() as conn:
        rows = conn.execute(query, params).fetchall()

    return [dict(row) for row in rows]


def list_pending_reservations(
        *,
        reservation_date: str = "",
        space_type: str = "",
) -> tuple[int, list[ReservationData]]:
    """Return expired count and pending reservations matching filters."""
    expired_count = expire_pending_reservations()

    query = """
        SELECT
            r.*,
            ps.space_code AS assigned_space_code
        FROM reservations r
        LEFT JOIN parking_spaces ps ON ps.space_id = r.space_id
        WHERE r.status = ?
    """
    params: list[Any] = [ReservationStatus.PENDING]

    if reservation_date:
        query += " AND substr(r.start_datetime, 1, 10) = ?"
        params.append(reservation_date)

    if space_type:
        query += " AND r.space_type = ?"
        params.append(space_type)

    query += " ORDER BY r.start_datetime ASC, r.created_at ASC"

    with db_models.get_connection() as conn:
        rows = conn.execute(query, params).fetchall()

    return expired_count, [dict(row) for row in rows]


def get_available_spaces_for_reservation(
        reservation_id: str,
        *,
        preferred_zones: Iterable[str] | str | None = None,
        excluded_levels: Iterable[str] | str | None = None,
) -> list[ParkingSpaceData] | None:
    """
    Return compatible spaces for one reservation.

    Returns None when reservation does not exist.
    Returns [] when no compatible physical space is currently free.
    """
    expire_pending_reservations()

    with db_models.get_connection() as conn:
        reservation = _get_reservation_in_connection(conn, reservation_id)

        if not reservation:
            return None

        return _find_available_spaces_in_connection(
            conn,
            reservation_id=reservation_id,
            space_type=reservation["space_type"],
            start_datetime=reservation["start_datetime"],
            end_datetime=reservation["end_datetime"],
            preferred_zones=preferred_zones,
            excluded_levels=excluded_levels,
        )


def get_reservation_status_counts() -> dict[str, int]:
    """Return a count for every known reservation status."""
    expire_pending_reservations()

    counts = {
        status: 0
        for status in ReservationStatus.ALL
    }

    with db_models.get_connection() as conn:
        rows = conn.execute(
            """
            SELECT status, COUNT(*) AS count
            FROM reservations
            GROUP BY status
            """
        ).fetchall()

    for row in rows:
        counts[row["status"]] = row["count"]

    return counts


def get_capacity_summary(reservation_date: str = "") -> dict[str, Any]:
    """Return admin workload and physical-capacity data."""
    expired_count = expire_pending_reservations()

    if reservation_date:
        date_clause = " AND substr(start_datetime, 1, 10) = ?"
        params: list[Any] = [reservation_date]
        scope = f"for {reservation_date}"
    else:
        date_clause = " AND start_datetime >= ?"
        params = [now_to_local_iso()]
        scope = "for future reservations"

    with db_models.get_connection() as conn:
        physical_rows = conn.execute(
            """
            SELECT space_type, COUNT(*) AS count
            FROM parking_spaces
            GROUP BY space_type
            """
        ).fetchall()

        workload_rows = conn.execute(
            f"""
            SELECT space_type, status, COUNT(*) AS count
            FROM reservations
            WHERE status IN (?, ?)
            {date_clause}
            GROUP BY space_type, status
            """,
            [
                ReservationStatus.PENDING,
                ReservationStatus.APPROVED,
                *params,
            ],
        ).fetchall()

    capacity = {
        row["space_type"]: row["count"]
        for row in physical_rows
    }

    workload = {
        space_type: {
            ReservationStatus.PENDING: 0,
            ReservationStatus.APPROVED: 0,
        }
        for space_type in SpaceType.ALL
    }

    for row in workload_rows:
        workload[row["space_type"]][row["status"]] = row["count"]

    return {
        "scope": scope,
        "expired_count": expired_count,
        "capacity": capacity,
        "workload": workload,
    }


def get_current_space_summary() -> list[dict[str, Any]]:
    """Return physical occupancy and availability at the current moment."""
    now_iso = now_to_local_iso()
    expire_pending_reservations()

    with db_models.get_connection() as conn:
        rows = conn.execute(
            """
            WITH occupied_spaces AS (
                SELECT DISTINCT space_id
                FROM reservations
                WHERE space_id IS NOT NULL
                  AND status IN (?, ?)
                  AND start_datetime <= ?
                  AND end_datetime > ?
            )
            SELECT
                ps.zone,
                ps.level,
                ps.space_type,
                COUNT(ps.space_id) AS total_spaces,
                SUM(
                    CASE
                        WHEN occupied_spaces.space_id IS NOT NULL THEN 1
                        ELSE 0
                    END
                ) AS occupied_count,
                COUNT(ps.space_id) - SUM(
                    CASE
                        WHEN occupied_spaces.space_id IS NOT NULL THEN 1
                        ELSE 0
                    END
                ) AS available_count
            FROM parking_spaces ps
            LEFT JOIN occupied_spaces
                ON occupied_spaces.space_id = ps.space_id
            GROUP BY ps.zone, ps.level, ps.space_type
            ORDER BY ps.level, ps.zone, ps.space_type
            """,
            (
                ReservationStatus.PENDING,
                ReservationStatus.APPROVED,
                now_iso,
                now_iso,
            ),
        ).fetchall()

    return [dict(row) for row in rows]


# =============================================================================
# Deterministic admin write operations
# =============================================================================
def approve_reservation(
        *,
        reservation_id: str,
        space_code: str,
        admin_comment: str = "",
) -> OperationResult:
    """Approve one pending reservation and assign a compatible space."""
    now_iso = now_to_local_iso()

    with db_models.get_connection() as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")

            _expire_pending_reservations_in_connection(
                conn,
                now_iso=now_iso,
            )

            result = _approve_reservation_in_connection(
                conn,
                reservation_id=reservation_id,
                space_code=space_code,
                admin_comment=admin_comment,
                now_iso=now_iso,
            )

            conn.commit()

        except Exception:
            conn.rollback()
            raise

    return result


def reject_reservation(
        *,
        reservation_id: str,
        admin_comment: str,
) -> OperationResult:
    """Reject one pending reservation with a customer-facing reason."""
    reason = admin_comment.strip()
    now_iso = now_to_local_iso()

    with db_models.get_connection() as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")

            _expire_pending_reservations_in_connection(
                conn,
                now_iso=now_iso,
            )

            reservation = _get_reservation_in_connection(
                conn,
                reservation_id,
            )

            if not reservation:
                result = OperationResult(
                    success=False,
                    reservation_id=reservation_id,
                    message=(
                        f"Reservation {_reservation_reference(reservation_id)} "
                        "was not found."
                    ),
                )

            elif reservation["status"] != ReservationStatus.PENDING:
                result = OperationResult(
                    success=False,
                    reservation_id=reservation_id,
                    message=(
                        f"Cannot reject "
                        f"{_reservation_reference(reservation_id)}: status is "
                        f"'{reservation['status']}', not pending."
                    ),
                )

            elif not reason:
                result = OperationResult(
                    success=False,
                    reservation_id=reservation_id,
                    message=(
                        "A customer-facing rejection reason is required."
                    ),
                )

            else:
                conn.execute(
                    """
                    UPDATE reservations
                    SET status = ?,
                        admin_comment = ?,
                        updated_at = ?
                    WHERE reservation_id = ?
                    """,
                    (
                        ReservationStatus.REJECTED,
                        reason,
                        now_iso,
                        reservation_id,
                    ),
                )

                result = OperationResult(
                    success=True,
                    reservation_id=reservation_id,
                    message=(
                        f"Reservation "
                        f"{_reservation_reference(reservation_id)} rejected."
                    ),
                )

            conn.commit()

        except Exception:
            conn.rollback()
            raise

    return result


def approve_reservation_with_auto_assignment(
        *,
        reservation_id: str,
        preferred_zones: Iterable[str] | str | None = None,
        excluded_levels: Iterable[str] | str | None = None,
        admin_comment: str = "",
) -> OperationResult:
    """
    Approve one pending reservation using deterministic automatic allocation.
    """
    now_iso = now_to_local_iso()

    with db_models.get_connection() as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")

            _expire_pending_reservations_in_connection(conn, now_iso=now_iso, )

            reservation = _get_reservation_in_connection(conn, reservation_id, )

            referenceId = _reservation_reference(reservation_id)
            if not reservation:
                result = OperationResult(
                    success=False,
                    reservation_id=reservation_id,
                    message=f"Reservation {referenceId} was not found.",
                )

            elif reservation["status"] != ReservationStatus.PENDING:
                result = OperationResult(
                    success=False,
                    reservation_id=reservation_id,
                    message=f"Reservation {referenceId} is '{reservation['status']}'.", )

            else:
                spaces = _find_available_spaces_in_connection(
                    conn,
                    reservation_id=reservation_id,
                    space_type=reservation["space_type"],
                    start_datetime=reservation["start_datetime"],
                    end_datetime=reservation["end_datetime"],
                    preferred_zones=preferred_zones,
                    excluded_levels=excluded_levels,
                    limit=1,
                )

                if not spaces:
                    result = OperationResult(
                        success=False,
                        reservation_id=reservation_id,
                        message=(
                            "No compatible parking space is currently "
                            "available for reservation "
                            f"{referenceId}."
                        ),
                    )

                else:
                    result = _approve_reservation_in_connection(
                        conn,
                        reservation_id=reservation_id,
                        space_code=spaces[0]["space_code"],
                        admin_comment=admin_comment,
                        now_iso=now_iso,
                    )

            conn.commit()

        except Exception:
            conn.rollback()
            raise

    return result


# TODO: Consider replacing this fn
def bulk_approve_reservations(
        *,
        reservation_ids: list[str],
        preferred_zones: Iterable[str] | str | None = None,
        excluded_levels: Iterable[str] | str | None = None,
        admin_comment: str = "",
) -> BulkOperationResult:
    """Approve multiple pending reservations deterministically."""
    unique_ids = list(dict.fromkeys(reservation_ids))
    now_iso = now_to_local_iso()
    outcomes: list[OperationResult] = []

    with db_models.get_connection() as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")

            _expire_pending_reservations_in_connection(
                conn,
                now_iso=now_iso,
            )

            for reservation_id in unique_ids:
                reservation = _get_reservation_in_connection(
                    conn,
                    reservation_id,
                )

                if not reservation:
                    outcomes.append(
                        OperationResult(
                            success=False,
                            reservation_id=reservation_id,
                            message=(
                                f"Reservation "
                                f"{_reservation_reference(reservation_id)} "
                                "was not found."
                            ),
                        )
                    )
                    continue

                if reservation["status"] != ReservationStatus.PENDING:
                    outcomes.append(
                        OperationResult(
                            success=False,
                            reservation_id=reservation_id,
                            message=(
                                f"Reservation "
                                f"{_reservation_reference(reservation_id)} "
                                f"skipped: status is "
                                f"'{reservation['status']}'."
                            ),
                        )
                    )
                    continue

                spaces = _find_available_spaces_in_connection(
                    conn,
                    reservation_id=reservation_id,
                    space_type=reservation["space_type"],
                    start_datetime=reservation["start_datetime"],
                    end_datetime=reservation["end_datetime"],
                    preferred_zones=preferred_zones,
                    excluded_levels=excluded_levels,
                    limit=1,
                )

                if not spaces:
                    outcomes.append(
                        OperationResult(
                            success=False,
                            reservation_id=reservation_id,
                            message=(
                                f"Reservation "
                                f"{_reservation_reference(reservation_id)} "
                                "skipped: no compatible space is available."
                            ),
                        )
                    )
                    continue

                outcomes.append(
                    _approve_reservation_in_connection(
                        conn,
                        reservation_id=reservation_id,
                        space_code=spaces[0]["space_code"],
                        admin_comment=admin_comment,
                        now_iso=now_iso,
                    )
                )

            conn.commit()

        except Exception:
            conn.rollback()
            raise

    return BulkOperationResult(
        action="bulk_approve",
        outcomes=outcomes,
    )


def bulk_reject_reservations(
        *,
        reservation_ids: list[str],
        admin_comment: str,
) -> BulkOperationResult:
    """Reject multiple existing pending reservations deterministically."""
    unique_ids = list(dict.fromkeys(reservation_ids))
    reason = admin_comment.strip()
    now_iso = now_to_local_iso()

    if not reason:
        return BulkOperationResult(
            action="bulk_reject",
            outcomes=[
                OperationResult(
                    success=False,
                    reservation_id=reservation_id,
                    message=(
                        "A customer-facing rejection reason is required."
                    ),
                )
                for reservation_id in unique_ids
            ],
        )

    outcomes: list[OperationResult] = []

    with db_models.get_connection() as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")

            _expire_pending_reservations_in_connection(
                conn,
                now_iso=now_iso,
            )

            for reservation_id in unique_ids:
                reservation = _get_reservation_in_connection(
                    conn,
                    reservation_id,
                )

                if not reservation:
                    outcomes.append(
                        OperationResult(
                            success=False,
                            reservation_id=reservation_id,
                            message=(
                                f"Reservation "
                                f"{_reservation_reference(reservation_id)} "
                                "was not found."
                            ),
                        )
                    )
                    continue

                if reservation["status"] != ReservationStatus.PENDING:
                    outcomes.append(
                        OperationResult(
                            success=False,
                            reservation_id=reservation_id,
                            message=(
                                f"Reservation "
                                f"{_reservation_reference(reservation_id)} "
                                f"skipped: status is "
                                f"'{reservation['status']}'."
                            ),
                        )
                    )
                    continue

                conn.execute(
                    """
                    UPDATE reservations
                    SET status = ?,
                        admin_comment = ?,
                        updated_at = ?
                    WHERE reservation_id = ?
                    """,
                    (
                        ReservationStatus.REJECTED,
                        reason,
                        now_iso,
                        reservation_id,
                    ),
                )

                outcomes.append(
                    OperationResult(
                        success=True,
                        reservation_id=reservation_id,
                        message=(
                            f"Reservation "
                            f"{_reservation_reference(reservation_id)} "
                            "rejected."
                        ),
                    )
                )

            conn.commit()

        except Exception:
            conn.rollback()
            raise

    return BulkOperationResult(
        action="bulk_reject",
        outcomes=outcomes,
    )
