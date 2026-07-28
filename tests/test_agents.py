"""
Unit tests for SQL tools and agent logic.
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv

load_dotenv()


class TestSQLTools:

    def test_get_parking_prices_returns_string(self):
        from agents.tools.sql_tools import get_parking_prices
        result = get_parking_prices.invoke({})
        assert isinstance(result, str)
        assert len(result) > 0

    def test_get_parking_prices_contains_uah(self):
        from agents.tools.sql_tools import get_parking_prices
        result = get_parking_prices.invoke({})
        assert "UAH" in result

    def test_get_availability_invalid_space_type(self):
        from agents.tools.sql_tools import get_availability
        result = get_availability.invoke({
            "space_type": "invalid_type",
            "date": "2026-08-01",
            "start_time": "10:00",
            "end_time": "14:00",
        })
        assert "invalid" in result.lower() or "valid" in result.lower()

    def test_get_availability_end_before_start(self):
        from agents.tools.sql_tools import get_availability
        result = get_availability.invoke({
            "space_type": "standard",
            "date": "2026-08-01",
            "start_time": "14:00",
            "end_time": "10:00",
        })
        assert "end time" in result.lower() or "after" in result.lower()

    def test_get_availability_invalid_date_format(self):
        from agents.tools.sql_tools import get_availability
        result = get_availability.invoke({
            "space_type": "standard",
            "date": "01-08-2026",
            "start_time": "10:00",
            "end_time": "14:00",
        })
        assert "invalid" in result.lower() or "format" in result.lower()

    def test_get_availability_valid_returns_string(self):
        from agents.tools.sql_tools import get_availability
        result = get_availability.invoke({
            "space_type": "standard",
            "date": "2026-08-01",
            "start_time": "10:00",
            "end_time": "14:00",
        })
        assert isinstance(result, str)

    def test_create_reservation_past_date_rejected(self):
        from agents.tools.sql_tools import create_reservation
        result = create_reservation.invoke({
            "first_name": "Test",
            "last_name": "User",
            "car_number": "AA0000BB",
            "space_type": "standard",
            "date": "2020-01-01",
            "start_time": "10:00",
            "end_time": "12:00",
        })
        assert "past" in result.lower() or "cannot" in result.lower()

    def test_create_reservation_invalid_type_rejected(self):
        from agents.tools.sql_tools import create_reservation
        result = create_reservation.invoke({
            "first_name": "Test",
            "last_name": "User",
            "car_number": "AA0000BB",
            "space_type": "luxury",
            "date": "2026-08-01",
            "start_time": "10:00",
            "end_time": "12:00",
        })
        assert "invalid" in result.lower()

    def test_get_own_reservation_not_found(self):
        from agents.tools.sql_tools import get_own_reservation
        result = get_own_reservation.invoke({
            "reservation_id": "00000000-0000-4000-8000-000000000000",
            "car_number": "ZZ9999ZZ",
        })
        assert "not found" in result.lower()

    def test_cancel_reservation_not_found(self):
        from agents.tools.sql_tools import cancel_reservation
        result = cancel_reservation.invoke({
            "reservation_id": "00000000-0000-4000-8000-000000000000",
            "car_number": "ZZ9999ZZ",
        })
        assert "not found" in result.lower()
