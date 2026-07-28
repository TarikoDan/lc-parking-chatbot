"""
One-time setup script.
Run this before starting the application.

Usage:
    python scripts/init_sql_db.py            # init + seed
    python scripts/init_sql_db.py --reset    # DROP all data, re-init, re-seed
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv

load_dotenv()

from db.models import init_db, get_connection, DB_PATH
from db.seed import seed_all


def reset_db() -> None:
    """
    Drops all tables and views, when schema changes require a clean slate.
    """
    print("⚠️  Resetting database (all data will be lost)...")
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DROP VIEW  IF EXISTS availability_summary")
        cursor.execute("DROP TABLE IF EXISTS reservations")
        cursor.execute("DROP TABLE IF EXISTS pricing")
        cursor.execute("DROP TABLE IF EXISTS parking_spaces")
        conn.commit()
    print("✅ All tables dropped.")


def verify_db() -> None:
    with get_connection() as conn:
        cursor = conn.cursor()

        space_count = cursor.execute(
            "SELECT COUNT(*) FROM parking_spaces"
        ).fetchone()[0]

        pricing_count = cursor.execute(
            "SELECT COUNT(*) FROM pricing"
        ).fetchone()[0]

        availability = cursor.execute(
            "SELECT zone, space_type, total_spaces FROM availability_summary"
        ).fetchall()

    print("\n🔍 Verification:")
    print(f"   parking_spaces rows : {space_count}")
    print(f"   pricing rows        : {pricing_count}")
    print(f"   availability_summary:")
    for row in availability:
        print(f"     Zone {row['zone']} | {row['space_type']:15s} | "
              f"{row['total_spaces']} total spaces")


def main() -> None:
    reset_flag = "--reset" in sys.argv

    print("=" * 55)
    print("  LC Parking Chatbot — Database Initialisation")
    print("=" * 55)
    print(f"  DB path: {DB_PATH}")
    print()

    if reset_flag:
        reset_db()

    print("📦 Initializing schema...")
    init_db()

    print("\n🌱 Seeding data...")
    seed_all()

    verify_db()

    print("\n✅ Done. SQL Db initialized and populated.")


if __name__ == "__main__":
    main()
