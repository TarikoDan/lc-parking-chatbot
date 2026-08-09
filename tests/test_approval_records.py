"""
Unit tests for approval-record formatting, validation, and path safety.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from uuid import uuid4

import pytest

from config.settings import ReservationStatus
from mcp_integration.approval_records import (
    approval_record_filename,
    approval_record_path,
    build_approval_record,
    normalize_reservation_id,
)


def approved_reservation(
        reservation_id: str,
) -> dict[str, str]:
    """Return valid approved-reservation data for record-format tests."""
    return {
        "reservation_id": reservation_id,
        "first_name": "Olena",
        "last_name": "Petrenko",
        "car_number": "AA1234BB",
        "start_datetime": "2030-08-14T10:00:00",
        "end_datetime": "2030-08-14T12:00:00",
        "updated_at": "2030-08-10T14:32:00",
        "status": ReservationStatus.APPROVED,
    }


class TestApprovalRecordFormatting:
    def test_record_uses_required_content_and_timestamped_filename(
            self,
            tmp_path: Path,
    ):
        reservation_id = str(uuid4())

        record = build_approval_record(
            approved_reservation(reservation_id),
            records_dir=tmp_path,
        )

        assert record.path == (
                tmp_path
                / f"2030-08-10_14-32-00_{reservation_id}.txt"
        )

        assert record.content == (
            "Olena Petrenko | AA1234BB | "
            "2030-08-14 10:00–12:00 | "
            "2030-08-10 14:32:00"
        )

    def test_filename_is_chronologically_sortable_and_uses_uuid(
            self,
    ):
        reservation_id = str(uuid4())
        approval_time = datetime(
            2030,
            8,
            10,
            14,
            32,
            5,
        )

        filename = approval_record_filename(
            reservation_id,
            approval_time,
        )

        assert filename == f"2030-08-10_14-32-05_{reservation_id}.txt"

    def test_path_uses_canonical_lowercase_uuid(
            self,
            tmp_path: Path,
    ):
        uppercase_id = str(uuid4()).upper()
        approval_time = datetime(
            2030,
            8,
            10,
            14,
            32,
            0,
        )

        path = approval_record_path(
            uppercase_id,
            approval_time,
            records_dir=tmp_path,
        )

        assert path.name == (
            f"2030-08-10_14-32-00_{uppercase_id.lower()}.txt"
        )

    def test_invalid_reservation_id_is_rejected(self):
        with pytest.raises(
                ValueError,
                match="valid UUID",
        ):
            normalize_reservation_id("not-a-uuid")

    def test_non_approved_reservation_is_rejected(
            self,
            tmp_path: Path,
    ):
        reservation = approved_reservation(str(uuid4()))
        reservation["status"] = ReservationStatus.PENDING

        with pytest.raises(
                ValueError,
                match="Only approved",
        ):
            build_approval_record(reservation, records_dir=tmp_path,)

    def test_customer_fields_cannot_inject_lines_or_columns(
            self,
            tmp_path: Path,
    ):
        reservation = approved_reservation(str(uuid4()))
        reservation["first_name"] = "Olena\nAdmin"
        reservation["last_name"] = "Petrenko | Fake"
        reservation["car_number"] = "AA1234BB\nEXTRA"

        record = build_approval_record(reservation, records_dir=tmp_path,)

        assert "\n" not in record.content
        assert record.content.count("|") == 3
        assert "Olena Admin" in record.content
        assert "Petrenko / Fake" in record.content
        assert "AA1234BB EXTRA" in record.content
