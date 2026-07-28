"""
Debug script: prints current parking availability and reservations.

Usage:
    python scripts/show_parking_info.py
    python scripts/show_parking_info.py --reservations   # show all reservations
    python scripts/show_parking_info.py --status pending  # filter by status
"""

import sys
import os
import argparse
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv
load_dotenv()

from db.models import get_connection
from config.settings import SpaceType, ReservationStatus


def show_availability() -> None:
    print("\n📊 Current Availability")
    print("─" * 55)

    with get_connection() as conn:
        rows = conn.execute(
            "SELECT zone, level, space_type, total_spaces, "
            "reserved_count, available_count "
            "FROM availability_summary "
            "ORDER BY level, zone"
        ).fetchall()

    if not rows:
        print("  No spaces found. Run scripts/init_sql_db.py first.")
        return

    print(f"  {'Zone':<6} {'Level':<8} {'Type':<18} {'Total':>6} "
          f"{'Reserved':>9} {'Available':>10}")
    print("  " + "─" * 53)

    for row in rows:
        level = "Ground" if row["level"] == "0" else f"Level {row['level']}"
        label = SpaceType.LABELS.get(row["space_type"], row["space_type"])
        print(
            f"  {row['zone']:<6} {level:<8} {label:<18} "
            f"{row['total_spaces']:>6} {row['reserved_count']:>9} "
            f"{row['available_count']:>10}"
        )


def show_pricing() -> None:
    print("\n💰 Current Pricing")
    print("─" * 55)

    with get_connection() as conn:
        rows = conn.execute(
            "SELECT space_type, hourly_rate, daily_rate, "
            "ev_kwh_rate, currency FROM pricing ORDER BY hourly_rate"
        ).fetchall()

    for row in rows:
        label    = SpaceType.LABELS.get(row["space_type"], row["space_type"])
        ev_extra = (f" + {row['ev_kwh_rate']} {row['currency']}/kWh"
                    if row["ev_kwh_rate"] else "")
        print(
            f"  {label:<20} {row['hourly_rate']:>6.1f} {row['currency']}/hr  "
            f"{row['daily_rate']:>6.1f} {row['currency']}/day{ev_extra}"
        )


def show_reservations(status_filter: str = "all") -> None:
    print(f"\n📋 Reservations"
          f"{'' if status_filter == 'all' else f' (status: {status_filter})'}")

    with get_connection() as conn:
        query  = "SELECT * FROM reservations WHERE 1=1"
        params = []

        if status_filter != "all":
            query  += " AND status = ?"
            params.append(status_filter)

        query += " ORDER BY created_at DESC"
        rows   = conn.execute(query, params).fetchall()

    if not rows:
        print("  No reservations found.")
        return

    status_emoji = {
        "pending":   "⏳",
        "approved":  "✅",
        "rejected":  "❌",
        "cancelled": "🚫",
        "completed": "🏁",
    }

    # Column widths — adjust if your data is wider
    W_ID     = 10   # [B1DFCDD9]
    W_NAME   = 22   # First Last
    W_PLATE  = 12   # car number
    W_TYPE   = 18   # space type label
    W_TIME   = 26   # 24 Jul 2026 10:00–17:00
    W_STATUS = 10   # PENDING

    # Header
    header = (
        f"  {'ID':<{W_ID}} "
        f"{'Name':<{W_NAME}} "
        f"{'Plate':<{W_PLATE}} "
        f"{'Type':<{W_TYPE}} "
        f"{'Time':<{W_TIME}} "
        f"{'Status':<{W_STATUS}}"
    )
    print("─" * len(header))
    print(header)
    print("─" * len(header))

    for row in rows:
        start = datetime.fromisoformat(row["start_datetime"])
        end   = datetime.fromisoformat(row["end_datetime"])
        label = SpaceType.LABELS.get(row["space_type"], row["space_type"])
        emoji = status_emoji.get(row["status"], "  ")

        rid    = f"[{row['reservation_id'][:8].upper()}]"
        name   = f"{row['first_name']} {row['last_name']}"
        plate  = row["car_number"]
        time   = f"{start.strftime('%d %b %Y %H:%M')}–{end.strftime('%H:%M')}"
        status = row["status"].upper()

        print(
            f"  {emoji} {rid:<{W_ID}} "
            f"{name:<{W_NAME}} "
            f"{plate:<{W_PLATE}} "
            f"{label:<{W_TYPE}} "
            f"{time:<{W_TIME}} "
            f"{status:<{W_STATUS}}"
        )

        if row["admin_comment"]:
            print(f"  {'':>{W_ID + 4}}Note: {row['admin_comment']}")

    print("─" * len(header))
    print(f"  Total: {len(rows)} reservation(s)")

def show_summary() -> None:
    with get_connection() as conn:
        counts = {
            s: conn.execute(
                "SELECT COUNT(*) FROM reservations WHERE status = ?", (s,)
            ).fetchone()[0]
            for s in ReservationStatus.ALL
        }
        total_spaces = conn.execute(
            "SELECT COUNT(*) FROM parking_spaces WHERE is_active = 1"
        ).fetchone()[0]

    print("\n📈 Summary")
    print("─" * 55)
    print(f"  Total active spaces : {total_spaces}")
    print(f"  Reservations        : ", end="")
    parts = [f"{s}: {counts[s]}" for s in ReservationStatus.ALL if counts[s] > 0]
    print(" | ".join(parts) if parts else "none")


def main() -> None:
    parser = argparse.ArgumentParser(description="Show parking info")
    parser.add_argument(
        "--reservations", action="store_true",
        help="Show reservations table",
    )
    parser.add_argument(
        "--status", type=str, default=None,
        choices=["all"] + ReservationStatus.ALL,
        help="Filter reservations by status (also enables reservations table)",
    )
    args = parser.parse_args()

    print("=" * 55)
    print("  LC Parking — Current Status")
    print("=" * 55)

    show_summary()
    show_availability()
    show_pricing()

    if args.reservations or args.status is not None:
        show_reservations(status_filter=args.status or "all")

    print()


if __name__ == "__main__":
    main()