"""
Unit tests for customer-facing SQL tools.

All repository and time dependencies are mocked. These tests do not require
an OpenAI key, an initialized SQLite database, or existing reservation data.
"""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from agents.tools import sql_tools
from workflows.runtime_context import reservation_workflow_runtime

PARKING_TZ = ZoneInfo("Europe/Kyiv")
FIXED_NOW = datetime(
    2030,
    1,
    1,
    9,
    0,
    tzinfo=PARKING_TZ,
)


class TestParkingPrices:
    def test_prices_are_formatted_with_currency(self):
        rows = [
            {
                "space_type": "standard",
                "hourly_rate": 40.0,
                "daily_rate": 400.0,
                "ev_kwh_rate": None,
                "currency": "UAH",
            },
            {
                "space_type": "ev_charging",
                "hourly_rate": 50.0,
                "daily_rate": 500.0,
                "ev_kwh_rate": 8.0,
                "currency": "UAH",
            },
        ]

        with patch.object(
                sql_tools,
                "list_prices",
                return_value=rows,
        ):
            result = sql_tools.get_parking_prices.invoke({})

        assert "Standard" in result
        assert "EV Charging" in result
        assert "UAH" in result
        assert "8.0 UAH/kWh" in result

    def test_empty_price_list_returns_safe_message(self):
        with patch.object(
                sql_tools,
                "list_prices",
                return_value=[],
        ):
            result = sql_tools.get_parking_prices.invoke({})

        assert "unavailable" in result.lower()
        assert "support" in result.lower()


class TestAvailability:
    def test_invalid_space_type_is_rejected(self):
        result = sql_tools.get_availability.invoke(
            {
                "space_type": "luxury",
                "date": "2030-01-02",
                "start_time": "10:00",
                "end_time": "12:00",
            }
        )

        assert "invalid" in result.lower()

    def test_invalid_time_range_is_rejected(self):
        result = sql_tools.get_availability.invoke(
            {
                "space_type": "standard",
                "date": "2030-01-02",
                "start_time": "12:00",
                "end_time": "10:00",
            }
        )

        assert "invalid" in result.lower()

    def test_past_availability_request_is_rejected(self):
        with patch.object(
                sql_tools,
                "parking_now",
                return_value=FIXED_NOW,
        ):
            result = sql_tools.get_availability.invoke(
                {
                    "space_type": "standard",
                    "date": "2029-12-31",
                    "start_time": "10:00",
                    "end_time": "12:00",
                }
            )

        assert "past" in result.lower()

    def test_available_space_count_is_returned(self):
        with (
            patch.object(
                sql_tools,
                "parking_now",
                return_value=FIXED_NOW,
            ),
            patch.object(
                sql_tools,
                "count_available_spaces",
                return_value=4,
            ) as count_spaces,
        ):
            result = sql_tools.get_availability.invoke(
                {
                    "space_type": "standard",
                    "date": "2030-01-02",
                    "start_time": "10:00",
                    "end_time": "12:00",
                }
            )

        assert "4 Standard space(s)" in result

        count_spaces.assert_called_once_with(
            space_type="standard",
            start_datetime="2030-01-02T10:00:00",
            end_datetime="2030-01-02T12:00:00",
        )

    def test_no_space_returns_negative_response(self):
        with (
            patch.object(
                sql_tools,
                "parking_now",
                return_value=FIXED_NOW,
            ),
            patch.object(
                sql_tools,
                "count_available_spaces",
                return_value=0,
            ),
        ):
            result = sql_tools.get_availability.invoke(
                {
                    "space_type": "ev_charging",
                    "date": "2030-01-02",
                    "start_time": "10:00",
                    "end_time": "12:00",
                }
            )

        assert "No EV Charging spaces" in result


class TestReservationCreation:
    def test_past_reservation_is_rejected(self):
        with patch.object(
                sql_tools,
                "parking_now",
                return_value=FIXED_NOW,
        ):
            result = sql_tools.create_reservation.invoke(
                {
                    "first_name": "Test",
                    "last_name": "User",
                    "car_number": "AA0000BB",
                    "space_type": "standard",
                    "date": "2029-12-31",
                    "start_time": "10:00",
                    "end_time": "12:00",
                }
            )

        assert "past" in result.lower()

    def test_invalid_space_type_is_rejected(self):
        result = sql_tools.create_reservation.invoke(
            {
                "first_name": "Test",
                "last_name": "User",
                "car_number": "AA0000BB",
                "space_type": "luxury",
                "date": "2030-01-02",
                "start_time": "10:00",
                "end_time": "12:00",
            }
        )

        assert "invalid" in result.lower()

    def test_missing_customer_data_is_rejected(self):
        result = sql_tools.create_reservation.invoke(
            {
                "first_name": " ",
                "last_name": "User",
                "car_number": "AA0000BB",
                "space_type": "standard",
                "date": "2030-01-02",
                "start_time": "10:00",
                "end_time": "12:00",
            }
        )

        assert "required" in result.lower()

    def test_no_capacity_prevents_database_write(self):
        with (
            patch.object(
                sql_tools,
                "parking_now",
                return_value=FIXED_NOW,
            ),
            patch.object(
                sql_tools,
                "count_available_spaces",
                return_value=0,
            ),
            patch.object(
                sql_tools,
                "create_pending_reservation",
            ) as create_pending,
        ):
            result = sql_tools.create_reservation.invoke(
                {
                    "first_name": "Olena",
                    "last_name": "Petrenko",
                    "car_number": "AA1234BB",
                    "space_type": "standard",
                    "date": "2030-01-02",
                    "start_time": "10:00",
                    "end_time": "12:00",
                }
            )

        assert "not submitted" in result.lower()
        create_pending.assert_not_called()

    def test_available_capacity_creates_pending_reservation(self):
        reservation_id = str(uuid4())

        with (
            patch.object(
                sql_tools,
                "parking_now",
                return_value=FIXED_NOW,
            ),
            patch.object(
                sql_tools,
                "count_available_spaces",
                return_value=3,
            ),
            patch.object(
                sql_tools,
                "create_pending_reservation",
            ) as create_pending,
            reservation_workflow_runtime(reservation_id),
        ):
            result = sql_tools.create_reservation.invoke(
                {
                    "first_name": "  Olena ",
                    "last_name": " Petrenko  ",
                    "car_number": " aa1234bb ",
                    "space_type": "standard",
                    "date": "2030-01-02",
                    "start_time": "10:00",
                    "end_time": "12:00",
                }
            )

        assert "submitted successfully" in result.lower()
        assert reservation_id[:8].upper() in result
        assert "OLENA" not in result
        assert "AA1234BB" in result

        create_pending.assert_called_once_with(
            reservation_id=reservation_id,
            first_name="Olena",
            last_name="Petrenko",
            car_number="AA1234BB",
            space_type="standard",
            start_datetime="2030-01-02T10:00:00",
            end_datetime="2030-01-02T12:00:00",
        )

class TestOwnedReservationTools:
    def test_unknown_reservation_does_not_reveal_details(self):
        with patch.object(
                sql_tools,
                "get_owned_reservation",
                return_value=None,
        ):
            result = sql_tools.get_own_reservation.invoke(
                {
                    "reservation_id": (
                        "00000000-0000-4000-8000-000000000000"
                    ),
                    "car_number": "ZZ9999ZZ",
                }
            )

        assert "not found" in result.lower()
        assert "ZZ9999ZZ" not in result

    def test_owned_reservation_is_formatted(self):
        reservation_id = str(uuid4())

        reservation = {
            "reservation_id": reservation_id,
            "first_name": "Olena",
            "last_name": "Petrenko",
            "car_number": "AA1234BB",
            "space_type": "standard",
            "start_datetime": "2030-01-02T10:00:00",
            "end_datetime": "2030-01-02T12:00:00",
            "status": "approved",
            "assigned_space_code": "0-A-01-s",
            "admin_comment": "Approved by LC Parking.",
        }

        with patch.object(
                sql_tools,
                "get_owned_reservation",
                return_value=reservation,
        ):
            result = sql_tools.get_own_reservation.invoke(
                {
                    "reservation_id": reservation_id,
                    "car_number": "AA1234BB",
                }
            )

        assert reservation_id[:8].upper() in result
        assert "AA1234BB" in result
        assert "0-A-01-s" in result
        assert "Approved" in result

    def test_unsuccessful_cancellation_returns_repository_message(self):
        result_object = SimpleNamespace(
            success=False,
            message=(
                "Cancellation is allowed only more than "
                "2 hours before the reservation."
            ),
        )

        with patch.object(
                sql_tools,
                "cancel_owned_pending_reservation",
                return_value=result_object,
        ):
            result = sql_tools.cancel_reservation.invoke(
                {
                    "reservation_id": str(uuid4()),
                    "car_number": "AA1234BB",
                }
            )

        assert result.startswith("❌")
        assert "2 hours" in result

    def test_successful_cancellation_returns_short_reference(self):
        reservation_id = str(uuid4())

        result_object = SimpleNamespace(
            success=True,
            reservation_id=reservation_id,
        )

        with patch.object(
                sql_tools,
                "cancel_owned_pending_reservation",
                return_value=result_object,
        ):
            result = sql_tools.cancel_reservation.invoke(
                {
                    "reservation_id": reservation_id,
                    "car_number": "AA1234BB",
                }
            )

        assert "cancelled successfully" in result.lower()
        assert reservation_id[:8].upper() in result