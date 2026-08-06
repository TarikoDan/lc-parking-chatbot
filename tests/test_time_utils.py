"""
Tests for shared time helpers.
"""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from config.settings import PARKING_TIMEZONE
from utils.time_utils import now_to_local_iso, parse_interval


def test_now_to_local_iso_converts_aware_utc_to_parking_timezone():
    utc_time = datetime(
        2030,
        6,
        1,
        9,
        30,
        45,
        tzinfo=timezone.utc,
    )

    expected = (
        utc_time
        .astimezone(ZoneInfo(PARKING_TIMEZONE))
        .replace(tzinfo=None)
        .isoformat(timespec="seconds")
    )

    assert now_to_local_iso(utc_time) == expected


def test_now_to_local_iso_keeps_naive_local_time_offset_free():
    local_time = datetime(
        2030,
        1,
        15,
        10,
        20,
        30,
    )

    assert now_to_local_iso(local_time) == "2030-01-15T10:20:30"


class TestParseInterval:
    def test_valid_same_day_interval_returns_naive_datetimes(self):
        result = parse_interval(
            date="2030-08-14",
            start_time="09:30",
            end_time="12:45",
        )

        assert result is not None

        start_datetime, end_datetime = result

        assert start_datetime == datetime(2030, 8, 14, 9, 30)
        assert end_datetime == datetime(2030, 8, 14, 12, 45)

        assert start_datetime.tzinfo is None
        assert end_datetime.tzinfo is None

    def test_valid_interval_preserves_date_for_both_values(self):
        result = parse_interval(
            date="2031-01-02",
            start_time="00:00",
            end_time="23:59",
        )

        assert result == (
            datetime(2031, 1, 2, 0, 0),
            datetime(2031, 1, 2, 23, 59),
        )

    @pytest.mark.parametrize(
        ("date", "start_time", "end_time"),
        [
            ("2030-08-14", "10:00", "10:00"),
            ("2030-08-14", "12:00", "10:00"),
            ("2030-08-14", "23:59", "00:00"),
        ],
    )
    def test_end_time_must_be_after_start_time(
            self,
            date: str,
            start_time: str,
            end_time: str,
    ):
        result = parse_interval(
            date=date,
            start_time=start_time,
            end_time=end_time,
        )

        assert result is None

    @pytest.mark.parametrize(
        ("date", "start_time", "end_time"),
        [
            ("not-a-date", "10:00", "12:00"),
            ("14-08-2030", "10:00", "12:00"),
            ("2030/08/14", "10:00", "12:00"),
            ("2030-13-14", "10:00", "12:00"),
            ("2030-08-32", "10:00", "12:00"),
            ("2030-02-29", "10:00", "12:00"),  # 2030 is not leap year
            ("2030-08-14", "25:00", "12:00"),
            ("2030-08-14", "10:60", "12:00"),
            ("2030-08-14", "morning", "12:00"),
            ("2030-08-14", "10:00", "evening"),
            ("", "10:00", "12:00"),
            ("2030-08-14", "", "12:00"),
            ("2030-08-14", "10:00", ""),
        ],
    )
    def test_invalid_date_or_time_returns_none(
            self,
            date: str,
            start_time: str,
            end_time: str,
    ):
        result = parse_interval(
            date=date,
            start_time=start_time,
            end_time=end_time,
        )

        assert result is None

    def test_valid_leap_day_is_accepted(self):
        result = parse_interval(
            date="2032-02-29",
            start_time="08:00",
            end_time="09:00",
        )

        assert result == (
            datetime(2032, 2, 29, 8, 0),
            datetime(2032, 2, 29, 9, 0),
        )

    def test_non_leap_year_february_29_is_rejected(self):
        result = parse_interval(
            date="2031-02-29",
            start_time="08:00",
            end_time="09:00",
        )

        assert result is None

    def test_interval_does_not_allow_overnight_booking_with_one_date(self):
        """
        The current customer tool contract has one date argument.

        An overnight booking must therefore be rejected rather than silently
        interpreting the end time as the following day.
        """
        result = parse_interval(
            date="2030-08-14",
            start_time="22:00",
            end_time="02:00",
        )

        assert result is None
