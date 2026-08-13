"""
Scoped SQL tools exposed to the LangChain agent.

Security Layer — Architectural Isolation:
  - NO tool exposes all reservations or allows cross-user data access.
  - Reservation queries ALWAYS require reservation_id + car_number (dual-key).
  - The LLM has no tool to query reservations by name, date, or broadly.
  - Pricing and availability queries contain ZERO PII.

Tool inventory:
  get_parking_prices()                            → public, no PII
  get_availability(space_type, date, start, end)  → public, no PII
  create_reservation(...)                         → write, returns UUID only
  get_own_reservation(reservation_id, car_number) → scoped read
  cancel_reservation(reservation_id, car_number)  → scoped write
"""

from __future__ import annotations

from datetime import datetime

from langchain_core.tools import tool

from config.settings import CancellationPolicy, ReservationStatus, SpaceType
from db.repositories import (
    cancel_owned_pending_reservation,
    count_available_spaces,
    create_pending_reservation,
    get_owned_reservation,
    list_prices,
    ReservationConflictError,
)
from utils.time_utils import parking_now, parse_interval
from workflows.runtime_context import (
    ReservationAlreadyCreatedError,
    WorkflowRuntimeError,
    get_active_reservation_id,
    register_created_reservation,
)


@tool
def get_parking_prices() -> str:
    """Get current LC Parking prices for all parking-space types."""
    rows = list_prices()

    if not rows:
        return (
            "Pricing information is currently unavailable. "
            "Please contact LC Parking support."
        )

    lines = ["**Current LC Parking Prices:**\n"]

    for row in rows:
        label = SpaceType.label(row["space_type"])
        ev_extra = (
            f" + {row['ev_kwh_rate']} {row['currency']}/kWh (charging)"
            if row["ev_kwh_rate"]
            else ""
        )

        lines.append(
            f"• {label}: {row['hourly_rate']} {row['currency']}/hour "
            f"(max {row['daily_rate']} {row['currency']}/day)"
            f"{ev_extra}"
        )

    return "\n".join(lines)


@tool
def get_availability(
        space_type: str,
        date: str,
        start_time: str,
        end_time: str,
) -> str:
    """
    Check compatible physical-space availability for a requested time window.
    """
    if space_type not in SpaceType.ALL:
        return (
            f"Invalid space type '{space_type}'. Valid options: "
            f"{', '.join(SpaceType.ALL)}"
        )

    interval = parse_interval(
        date=date,
        start_time=start_time,
        end_time=end_time,
    )

    if not interval:
        return (
            "Invalid date or time range. Use YYYY-MM-DD and HH:MM, "
            "with an end time after the start time."
        )

    start_datetime, end_datetime = interval
    current_local_time = parking_now().replace(tzinfo=None)

    if start_datetime < current_local_time:
        return (
            "Cannot check parking availability for a time in the past. "
            "Please choose a future date and time."
        )

    available = count_available_spaces(
        space_type=space_type,
        start_datetime=start_datetime.isoformat(timespec="seconds"),
        end_datetime=end_datetime.isoformat(timespec="seconds"),
    )

    label = SpaceType.label(space_type)

    if available <= 0:
        return (
            f"❌ No {label} spaces are available on {date} from "
            f"{start_time} to {end_time}.\n"
            "Please try another time or parking type."
        )

    return (
        f"✅ {available} {label} space(s) are available on {date} "
        f"from {start_time} to {end_time}."
    )


@tool
def create_reservation(
        first_name: str,
        last_name: str,
        car_number: str,
        space_type: str,
        date: str,
        start_time: str,
        end_time: str,
) -> str:
    """Create a new pending parking reservation request."""
    if space_type not in SpaceType.ALL:
        return (
            f"Invalid space type. Valid options: "
            f"{', '.join(SpaceType.ALL)}"
        )

    first_name = first_name.strip()
    last_name = last_name.strip()
    car_number = car_number.strip().upper()

    if not first_name or not last_name or not car_number:
        return (
            "First name, last name, and vehicle plate number are required."
        )

    interval = parse_interval(
        date=date,
        start_time=start_time,
        end_time=end_time,
    )

    if not interval:
        return (
            "Invalid date or time range. Use YYYY-MM-DD and HH:MM, "
            "with an end time after the start time."
        )

    start_datetime, end_datetime = interval
    current_local_time = parking_now().replace(tzinfo=None)

    if start_datetime < current_local_time:
        return "Cannot create a reservation in the past."

    available = count_available_spaces(
        space_type=space_type,
        start_datetime=start_datetime.isoformat(timespec="seconds"),
        end_datetime=end_datetime.isoformat(timespec="seconds"),
    )

    if available <= 0:
        return (
            f"❌ No {SpaceType.label(space_type)} spaces are available "
            f"on {date} from {start_time} to {end_time}.\n"
            "Your reservation was not submitted. Please try another time "
            "or parking type."
        )

    try:
        reservation_id = get_active_reservation_id()
        create_pending_reservation(
            reservation_id=reservation_id,
            first_name=first_name,
            last_name=last_name,
            car_number=car_number,
            space_type=space_type,
            start_datetime=start_datetime.isoformat(timespec="seconds"),
            end_datetime=end_datetime.isoformat(timespec="seconds"),
        )
        register_created_reservation(reservation_id)
        short_id = reservation_id[:8].upper()

    except ReservationAlreadyCreatedError:
        return (
            "A reservation request has already been submitted and is awaiting "
            "administrator approval. Please continue with the next reservation "
            "in a new message."
        )

    except ReservationConflictError:
        return (
            f"❌ Vehicle {car_number} already has a pending or approved "
            "reservation that overlaps the requested time.\n\n"
            "Please do not submit the same vehicle twice. If you intended "
            "to reserve parking for another vehicle, use that vehicle's "
            "driver name and plate details."
        )

    except WorkflowRuntimeError:
        return (
            "Unable to submit the reservation right now. "
            "Please try again."
        )

    except ValueError as exc:
        return f"Unable to create the reservation: {exc}"

    return (
        "✅ Reservation submitted successfully!\n\n"
        f"📋 **Your Reservation Reference:** {short_id}\n"
        f"   Full ID: {reservation_id}\n\n"
        f"   Name:    {first_name} {last_name}\n"
        f"   Plate:   {car_number}\n"
        f"   Type:    {SpaceType.label(space_type)}\n"
        f"   Date:    {date}\n"
        f"   Time:    {start_time} – {end_time}\n"
        "   Status:  ⏳ Pending admin approval\n\n"
        "Save your reservation ID. You can later check its status or "
        "request cancellation using the reservation ID and vehicle plate."
    )


@tool
def get_own_reservation(reservation_id: str, car_number: str) -> str:
    """
    Retrieve a customer's own reservation.

    Both reservation ID/reference and vehicle plate are required.
    """
    reservation = get_owned_reservation(
        reservation_id=reservation_id,
        car_number=car_number,
    )

    if not reservation:
        return (
            "❌ Reservation not found.\n"
            "Please check your reservation ID and vehicle plate number.\n"
            "Contact support@lc-parking.com if you need help."
        )

    start = datetime.fromisoformat(reservation["start_datetime"])
    end = datetime.fromisoformat(reservation["end_datetime"])

    result = (
        "📋 **Reservation Details**\n\n"
        f"   ID:     {reservation['reservation_id'][:8].upper()}\n"
        f"   Name:   {reservation['first_name']} "
        f"{reservation['last_name']}\n"
        f"   Plate:  {reservation['car_number']}\n"
        f"   Type:   {SpaceType.label(reservation['space_type'])}\n"
        f"   Date:   {start.strftime('%d %b %Y')}\n"
        f"   Time:   {start.strftime('%H:%M')} – "
        f"{end.strftime('%H:%M')}\n"
        f"   Status: {ReservationStatus.display(reservation['status'])}\n"
    )

    if reservation["assigned_space_code"]:
        result += (
            f"   Space:  {reservation['assigned_space_code']}\n"
        )

    if reservation["admin_comment"]:
        result += f"\n   Admin note: {reservation['admin_comment']}\n"

    return result


@tool
def cancel_reservation(reservation_id: str, car_number: str) -> str:
    """
    Cancel a customer's own pending reservation.

    Cancellation is allowed only more than the configured minimum number
    of hours before the requested parking start time.
    """
    result = cancel_owned_pending_reservation(
        reservation_id=reservation_id,
        car_number=car_number,
        min_hours_before_start=(
            CancellationPolicy.MIN_HOURS_BEFORE_START
        ),
    )

    if not result.success:
        return f"❌ {result.message}"

    return (
        "✅ Reservation cancelled successfully.\n\n"
        f"   ID: {result.reservation_id[:8].upper()}\n"
        "   The space has been released.\n\n"
        "We hope to serve you again at LC Parking!"
    )
