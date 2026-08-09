"""
Show approved reservations that have missing or duplicate MCP files.
This script is diagnostic only. It does not write, repair, or modify data.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")), )

from dotenv import load_dotenv

load_dotenv()

from config.settings import ReservationStatus
from db.repositories import list_reservations
from mcp_integration.approval_records import (
    find_existing_record_files,
)


def main() -> None:
    approved_reservations = list_reservations(
        status=ReservationStatus.APPROVED,
    )

    if not approved_reservations:
        print("No approved reservations found.")
        return

    missing: list[dict] = []
    duplicate: list[tuple[dict, list]] = []

    for reservation in approved_reservations:
        reservation_id = str(reservation["reservation_id"])

        files = find_existing_record_files(reservation_id)

        if not files:
            missing.append(reservation)

        elif len(files) > 1:
            duplicate.append((reservation, files))

    print(f"Approved reservations: {len(approved_reservations)}")
    print(f"Missing MCP approval files: {len(missing)}")
    print(f"Reservations with duplicate MCP files: {len(duplicate)}")

    if missing:
        print("\nMissing approval records:")
        for reservation in missing:
            print(
                f"- Id: {reservation['reservation_id']} | "
                f"- Status: {reservation['status']} | "
                f"- Approved: {reservation['updated_at']} | "
                f"Customer: {reservation['first_name']} "
                f"{reservation['last_name']} | "
                f"Plate: {reservation['car_number']}"
            )

    if duplicate:
        print("\nDuplicate approval records:")
        for reservation, files in duplicate:
            print(f"- Id {reservation['reservation_id']}")
            for path in files:
                print(f"  - {path}")

    if not missing and not duplicate:
        print(
            "✅ Every approved reservation has exactly one "
            "corresponding MCP approval record."
        )


if __name__ == "__main__":
    main()
