"""
Database initialization script.

Usage:
    python scripts/init_sql_db.py
    python scripts/init_sql_db.py --reset
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv

load_dotenv()

from db.models import init_db, DB_PATH, reset_db
from db.repositories import get_current_space_summary
from db.seed import seed_all


def verify_db() -> None:
    """Print seeded capacity information."""
    rows = get_current_space_summary()

    print("\n🔍 Verification:")

    if not rows:
        print("   No parking spaces found.")
        return

    total_spaces = sum(row["total_spaces"] for row in rows)

    print(f"   parking_spaces rows : {total_spaces}")
    print("   Current physical capacity:")

    for row in rows:
        print(
            f"     Zone {row['zone']} | "
            f"Level {row['level']} | "
            f"{row['space_type']:15s} | "
            f"{row['total_spaces']} total spaces"
        )


def main() -> None:
    reset_flag = "--reset" in sys.argv

    print("=" * 55)
    print("  LC Parking Chatbot — Database Initialisation")
    print("=" * 55)
    print(f"  DB path: {DB_PATH}")
    print()

    if reset_flag:
        print("⚠️  Resetting database (all data will be lost)...")
        reset_db()
        print("✅ All tables dropped.")

    print("📦 Initializing schema...")
    init_db()

    print("\n🌱 Seeding data...")
    seed_all()

    verify_db()

    print("\n✅ Done. SQL Db initialized and populated.")


if __name__ == "__main__":
    main()
