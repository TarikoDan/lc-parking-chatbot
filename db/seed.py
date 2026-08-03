"""
Seeds the database using values defined in config/settings.py.
Safe to call multiple times — uses INSERT OR IGNORE.
"""

from config.settings import PRICING_SEED, SPACE_LAYOUT
from db.models import get_connection
from db.repositories import seed_pricing, seed_spaces


def seed_all() -> None:
    """Seed configured parking spaces and pricing rows."""
    with get_connection() as conn:
        spaces_added  = seed_spaces(conn)
        pricing_added = seed_pricing(conn)

    print(f"✅ Seeding complete:")
    print(f"   Parking spaces : {spaces_added} new rows inserted "
          f"(total defined: {sum(z.count for z in SPACE_LAYOUT)})")
    print(f"   Pricing rows   : {pricing_added} new rows inserted")
    print()
    print("   Space breakdown:")
    for z in SPACE_LAYOUT:
        print(f"   Zone {z.zone} (Level {z.level}) — "
              f"{z.space_type:15s} — {z.count} spaces")
    print()
    print("   Pricing:")
    for p in PRICING_SEED:
        ev_info = f" + {p.ev_kwh_rate} UAH/kWh" if p.ev_kwh_rate else ""
        print(f"   {p.space_type:15s} : "
              f"{p.hourly_rate} UAH/hr | "
              f"{p.daily_rate} UAH/day{ev_info}")