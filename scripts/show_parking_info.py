"""
Debug script: prints parking capacity, pricing, and reservations.

Usage:
    python scripts/show_parking_info.py
    python scripts/show_parking_info.py --reservations
    python scripts/show_parking_info.py --status pending
"""

import argparse
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv

load_dotenv()

from config.settings import ReservationStatus, SpaceType
from db.repositories import (
    get_current_space_summary,
    get_reservation_status_counts,
    list_prices,
    list_reservations,
)
from utils.time_utils import parking_now_text


def show_availability() -> None:
    print("\n📊 Current Availability")
    print("─" * 70)

    rows = get_current_space_summary()

    if not rows:
        print("  No spaces found. Run scripts/init_sql_db.py first.")
        return

    print(
        f"  {'Zone':<6} {'Level':<8} {'Type':<18} "
        f"{'Total':>6} {'Occupied':>9} {'Available':>10}"
    )
    print("  " + "─" * 68)

    for row in rows:
        level = (
            "Ground"
            if row["level"] == "0"
            else f"Level {row['level']}"
        )

        print(
            f"  {row['zone']:<6} "
            f"{level:<8} "
            f"{SpaceType.label(row['space_type']):<18} "
            f"{row['total_spaces']:>6} "
            f"{row['occupied_count']:>9} "
            f"{row['available_count']:>10}"
        )


def show_pricing() -> None:
    print("\n💰 Current Pricing")
    print("─" * 55)

    for row in list_prices():
        ev_extra = (
            f" + {row['ev_kwh_rate']} {row['currency']}/kWh"
            if row["ev_kwh_rate"]
            else ""
        )

        print(
            f"  {SpaceType.label(row['space_type']):<20} "
            f"{row['hourly_rate']:>6.1f} {row['currency']}/hr  "
            f"{row['daily_rate']:>6.1f} {row['currency']}/day"
            f"{ev_extra}"
        )


def show_reservations(status_filter: str = "all") -> None:
    title = "\n📋 Reservations"

    if status_filter != "all":
        title += f" (status: {status_filter})"

    print(title)

    rows = list_reservations(
        status=None if status_filter == "all" else status_filter
    )

    if not rows:
        print("  No reservations found.")
        return

    width_id = 12
    width_name = 22
    width_plate = 12
    width_type = 18
    width_time = 26
    width_status = 10

    header = (
        f"  {'ID':<{width_id}} "
        f"{'Name':<{width_name}} "
        f"{'Plate':<{width_plate}} "
        f"{'Type':<{width_type}} "
        f"{'Date        Time':<{width_time}} "
        f"{'Status':<{width_status}}"
    )

    print("─" * len(header))
    print(header)
    print("─" * len(header))

    for row in rows:
        start = datetime.fromisoformat(row["start_datetime"])
        end = datetime.fromisoformat(row["end_datetime"])

        reservation_id = f"[{row['reservation_id'][:8].upper()}]"
        name = f"{row['first_name']} {row['last_name']}"
        time_text = (
            f"{start.strftime('%d %b %Y %H:%M')}–"
            f"{end.strftime('%H:%M')}"
        )

        print(
            f"{ReservationStatus.emoji(row['status'])} "
            f"{reservation_id:<{width_id}} "
            f"{name:<{width_name}} "
            f"{row['car_number']:<{width_plate}} "
            f"{SpaceType.label(row['space_type']):<{width_type}} "
            f"{time_text:<{width_time}} "
            f"{row['status'].upper():<{width_status}}"
        )

        if row["admin_comment"]:
            print(
                f"  {'':>{width_id + 4}}"
                f"Note: {row['admin_comment']}"
            )

    print("─" * len(header))
    print(f"  Total: {len(rows)} reservation(s)")


def show_summary() -> None:
    counts = get_reservation_status_counts()
    capacity_rows = get_current_space_summary()
    total_spaces = sum(
        row["total_spaces"]
        for row in capacity_rows
    )

    print("\n📈 Summary")
    print("─" * 55)
    print(f"  Total spaces : {total_spaces}")
    print("  Reservations: ", end="")

    parts = [
        f"{status}: {counts[status]}"
        for status in ReservationStatus.ALL
        if counts[status] > 0
    ]

    print(" | ".join(parts) if parts else "none")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Show LC Parking information"
    )

    parser.add_argument(
        "--reservations",
        action="store_true",
        help="Show reservation records.",
    )

    parser.add_argument(
        "--status",
        type=str,
        default=None,
        choices=["all", *ReservationStatus.ALL],
        help="Filter reservations by status.",
    )

    args = parser.parse_args()

    print("=" * 55)
    print("  LC Parking — Current Status")
    print("=" * 55)
    print(f"Current LC Parking time: {parking_now_text()}")

    show_summary()
    show_availability()
    show_pricing()

    if args.reservations or args.status is not None:
        show_reservations(
            status_filter=args.status or "all"
        )

    print()


if __name__ == "__main__":
    main()
