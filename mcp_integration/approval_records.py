"""
Approval-record formatting and safe file-path helpers.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping
from uuid import UUID

from config.settings import (
    MCP_APPROVAL_RECORDS_DIR,
    ReservationStatus,
)


@dataclass(frozen=True)
class ApprovalRecord:
    """Validated content and deterministic path for one approved reservation."""
    reservation_id: str
    approval_time: datetime
    path: Path
    content: str


def normalize_reservation_id(value: object) -> str:
    """Return a canonical UUID string or raise ValueError."""
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "Reservation ID must be a valid UUID."
        ) from exc


def _safe_record_field(value: object, *, label: str) -> str:
    """
    Normalize one customer-derived field for a single-line pipe-delimited file.
    """
    if value is None:
        raise ValueError(
            f"{label} is required for an approval record."
        )

    normalized = " ".join(
        str(value).replace("|", "/").split()
    )

    if not normalized:
        raise ValueError(
            f"{label} is required for an approval record."
        )

    return normalized


def _parse_datetime(value: object, *, label: str) -> datetime:
    """Parse an offset-free local reservation datetime."""
    try:
        return datetime.fromisoformat(str(value))
    except ValueError as exc:
        raise ValueError(
            f"{label} must be a valid ISO datetime."
        ) from exc


def format_reservation_period(
        start_datetime: str,
        end_datetime: str,
) -> str:
    """Format a readable local reservation period."""
    start = _parse_datetime(
        start_datetime,
        label="Reservation start time",
    )
    end = _parse_datetime(
        end_datetime,
        label="Reservation end time",
    )

    return (
        f"{start.strftime('%Y-%m-%d %H:%M')}"
        f"–{end.strftime('%H:%M')}"
    )


def format_approval_time(approval_time: datetime) -> str:
    """Format the approval time displayed inside the text file."""
    return approval_time.strftime("%Y-%m-%d %H:%M:%S")


def approval_record_filename(
        reservation_id: str,
        approval_time: datetime,
) -> str:
    """
    Build a chronologically sortable record filename.

    Example:
        2026-08-10_14-32-00_<reservation_id>.txt
    """
    normalized_id = normalize_reservation_id(reservation_id)

    timestamp = approval_time.strftime(
        "%Y-%m-%d_%H-%M-%S"
    )

    return f"{timestamp}_{normalized_id}.txt"


def approval_record_path(
        reservation_id: str,
        approval_time: datetime,
        *,
        records_dir: Path = MCP_APPROVAL_RECORDS_DIR,
) -> Path:
    """Return the only valid output path for one approved reservation."""
    root = records_dir.resolve()

    return (root / approval_record_filename(reservation_id, approval_time, )).resolve()


def find_existing_record_files(
        reservation_id: str,
        *,
        records_dir: Path = MCP_APPROVAL_RECORDS_DIR,
) -> list[Path]:
    """
    Find existing record files for single reservation.
    """
    normalized_id = normalize_reservation_id(reservation_id)
    root = records_dir.resolve()

    if not root.is_dir():
        return []

    return sorted(
        path.resolve()
        for path in root.glob(f"*_{normalized_id}.txt")
        if path.is_file()
    )


def build_approval_record(
        reservation: Mapping[str, Any],
        *,
        records_dir: Path = MCP_APPROVAL_RECORDS_DIR,
) -> ApprovalRecord:
    """
    Build the record for single approved reservation.
    Required file content:
        Name | Car Number | Reservation Period | Approval Time
    """
    if reservation.get("status") != ReservationStatus.APPROVED:
        raise ValueError(
            "Only approved reservations may be recorded through MCP."
        )

    reservation_id = normalize_reservation_id(
        reservation.get("reservation_id")
    )

    first_name = _safe_record_field(
        reservation.get("first_name"),
        label="First name",
    )
    last_name = _safe_record_field(
        reservation.get("last_name"),
        label="Last name",
    )
    car_number = _safe_record_field(
        reservation.get("car_number"),
        label="Car number",
    )

    reservation_period = format_reservation_period(
        str(reservation.get("start_datetime", "")),
        str(reservation.get("end_datetime", "")),
    )

    approval_time = _parse_datetime(
        reservation.get("updated_at"),
        label="Approval time",
    )

    content = (
        f"{first_name} {last_name} | "
        f"{car_number} | "
        f"{reservation_period} | "
        f"{format_approval_time(approval_time)}"
    )

    return ApprovalRecord(
        reservation_id=reservation_id,
        approval_time=approval_time,
        path=approval_record_path(
            reservation_id,
            approval_time,
            records_dir=records_dir,
        ),
        content=content,
    )
