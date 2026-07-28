"""
Seeds the database using values defined in config/settings.py.
Safe to call multiple times — uses INSERT OR IGNORE.
"""

from datetime import datetime, timezone
from db.models import get_connection
from config.settings import SPACE_LAYOUT, PRICING_SEED


def seed_spaces(conn) -> int:
    cursor = conn.cursor()
    inserted = 0

    for zone in SPACE_LAYOUT:
        for i in range(1, zone.count + 1):
            space_code = f"{zone.level}-{zone.zone}-{i:02d}-{zone.type_char}"
            cursor.execute(
                """
                INSERT OR IGNORE INTO parking_spaces
                    (space_code, zone, level, space_type, is_active)
                VALUES (?, ?, ?, ?, 1)
                """,
                (space_code, zone.zone, zone.level, zone.space_type),
            )
            inserted += cursor.rowcount

    conn.commit()
    return inserted


def seed_pricing(conn) -> int:
    cursor = conn.cursor()
    inserted = 0
    now = datetime.now(timezone.utc).isoformat()

    for p in PRICING_SEED:
        cursor.execute(
            """
            INSERT OR IGNORE INTO pricing
                (space_type, hourly_rate, daily_rate, ev_kwh_rate, currency, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (p.space_type, p.hourly_rate, p.daily_rate, p.ev_kwh_rate, p.currency, now),
        )
        inserted += cursor.rowcount

    conn.commit()
    return inserted


def seed_all() -> None:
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