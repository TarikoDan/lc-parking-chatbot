"""
Shared time helpers.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from config.settings import PARKING_TIMEZONE


def parking_now() -> datetime:
    """Return the current aware datetime in LC Parking's timezone."""
    return datetime.now(ZoneInfo(PARKING_TIMEZONE))


def parking_now_text() -> str:
    """Return a human-readable current LC Parking datetime."""
    return parking_now().strftime("%Y-%m-%d %H:%M %Z")


def now_to_local_iso(now: datetime | None = None) -> str:
    """
    Return an offset-free ISO datetime in LC Parking local time.

    Reservation datetimes are stored as local LC Parking datetimes without
    timezone offsets, therefore all repository comparisons use this format.
    """
    current = now or parking_now()

    if current.tzinfo is not None:
        current = current.astimezone(ZoneInfo(PARKING_TIMEZONE))

    return current.replace(tzinfo=None).isoformat(timespec="seconds")


def parse_interval(
        *,
        date: str,
        start_time: str,
        end_time: str,
) -> tuple[datetime, datetime] | None:
    """Parse a local reservation interval."""
    try:
        start_datetime = datetime.strptime(
            f"{date} {start_time}",
            "%Y-%m-%d %H:%M",
        )
        end_datetime = datetime.strptime(
            f"{date} {end_time}",
            "%Y-%m-%d %H:%M",
        )
    except ValueError:
        return None

    if end_datetime <= start_datetime:
        return None

    return start_datetime, end_datetime
