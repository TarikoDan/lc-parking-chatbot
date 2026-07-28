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

import uuid
from datetime import datetime, timezone

from langchain_core.tools import tool

from config.settings import SpaceType, ReservationStatus, CancellationPolicy
from db.models import get_connection


# =============================================================================
# PUBLIC TOOLS — No PII, safe to call without user context
# =============================================================================
@tool
def get_parking_prices() -> str:
    """
    Get current LC Parking prices for all space types.

    Returns pricing information including hourly rate, daily rate,
    and EV charging rate (kWh) where applicable.
    Currency is UAH.

    Use this tool when a user asks about parking costs or fees.
    """
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT space_type, hourly_rate, daily_rate, ev_kwh_rate, currency
            FROM   pricing
            ORDER  BY hourly_rate
            """
        ).fetchall()

    if not rows:
        return "Pricing information is currently unavailable. Please contact support."

    lines = ["**Current LC Parking Prices:**\n"]
    for row in rows:
        label = SpaceType.LABELS.get(row["space_type"], row["space_type"])
        ev_extra = (f" + {row['ev_kwh_rate']} {row['currency']}/kWh (charging)"
                    if row["ev_kwh_rate"] else "")
        lines.append(
            f"• {label}: {row['hourly_rate']} {row['currency']}/hour "
            f"(max {row['daily_rate']} {row['currency']}/day){ev_extra}"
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
    Check real-time parking space availability for a specific time period.

    Args:
        space_type:  One of 'standard', 'disabled_access', 'ev_charging'.
        date:        Date in YYYY-MM-DD format (e.g. '2026-07-20').
        start_time:  Start time in HH:MM format (e.g. '10:00').
        end_time:    End time in HH:MM format (e.g. '14:00').

    Returns:
        Number of available spaces for the requested type and period,
        or an error message if the input is invalid.

    Use this tool BEFORE collecting user details for a reservation.
    Check availability silently first — only proceed if spaces are available.
    """
    if space_type not in SpaceType.ALL:
        return (
            f"Invalid space type '{space_type}'. "
            f"Valid options: {', '.join(SpaceType.ALL)}"
        )

    try:
        start_dt = datetime.strptime(f"{date} {start_time}", "%Y-%m-%d %H:%M")
        end_dt = datetime.strptime(f"{date} {end_time}", "%Y-%m-%d %H:%M")
    except ValueError:
        return (
            "Invalid date or time format. "
            "Use YYYY-MM-DD for date and HH:MM for time."
        )

    if end_dt <= start_dt:
        return "End time must be after start time."

    start_iso = start_dt.isoformat()
    end_iso = end_dt.isoformat()

    with get_connection() as conn:
        total = conn.execute(
            """
            SELECT COUNT(*) FROM parking_spaces
            WHERE  space_type = ? AND is_active = 1
            """,
            (space_type,),
        ).fetchone()[0]

        reserved = conn.execute(
            """
            SELECT COUNT(DISTINCT space_id) FROM reservations
            WHERE  space_type     = ?
            AND    status         IN ('pending', 'approved')
            AND    space_id       IS NOT NULL
            AND    start_datetime < ?
            AND    end_datetime   > ?
            """,
            (space_type, end_iso, start_iso),
        ).fetchone()[0]

    available = total - reserved
    label = SpaceType.LABELS.get(space_type, space_type)

    if available <= 0:
        return (
            f"❌ No {label} spaces available on {date} "
            f"from {start_time} to {end_time}.\n"
            f"Please try a different time or space type."
        )

    return (
        f"✅ {available} {label} space(s) available on {date} "
        f"from {start_time} to {end_time}."
    )


# =============================================================================
# TRANSACTIONAL TOOLS — Reservation management (scoped, no cross-user access)
# =============================================================================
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
    """
    Create a new parking reservation request.

    This tool should only be called AFTER:
      1. Availability has been confirmed (get_availability returned OK)
      2. All user details have been collected and confirmed by the user

    Args:
        first_name:  Customer's first name.
        last_name:   Customer's last name.
        car_number:  Vehicle registration plate (e.g. 'AA1234BB').
        space_type:  One of 'standard', 'disabled_access', 'ev_charging'.
        date:        Date in YYYY-MM-DD format.
        start_time:  Start time in HH:MM format.
        end_time:    End time in HH:MM format.

    Returns:
        Reservation ID (UUID) and confirmation message, or an error.
        Status will be 'pending' until admin approves.
    """
    if space_type not in SpaceType.ALL:
        return f"Invalid space type. Valid options: {', '.join(SpaceType.ALL)}"

    try:
        start_dt = datetime.strptime(f"{date} {start_time}", "%Y-%m-%d %H:%M")
        end_dt = datetime.strptime(f"{date} {end_time}", "%Y-%m-%d %H:%M")
    except ValueError:
        return (
            "Invalid date or time format. "
            "Use YYYY-MM-DD for date and HH:MM for time."
        )

    if end_dt <= start_dt:
        return "End time must be after start time."

    if start_dt < datetime.now():
        return "Cannot create a reservation in the past."

    reservation_id = str(uuid.uuid4())
    now_iso = datetime.now(timezone.utc).isoformat()
    start_iso = start_dt.isoformat()
    end_iso = end_dt.isoformat()

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO reservations (
                reservation_id, first_name, last_name, car_number,
                space_type, space_id, start_datetime, end_datetime,
                status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, NULL, ?, ?, 'pending', ?, ?)
            """,
            (
                reservation_id,
                first_name.strip(),
                last_name.strip(),
                car_number.strip().upper(),
                space_type,
                start_iso,
                end_iso,
                now_iso,
                now_iso,
            ),
        )
        conn.commit()

    short_id = reservation_id[:8].upper()

    return (
        f"✅ Reservation submitted successfully!\n\n"
        f"📋 **Your Reservation Reference:** {short_id}\n"
        f"   Full ID: {reservation_id}\n\n"
        f"   Name:    {first_name} {last_name}\n"
        f"   Plate:   {car_number.upper()}\n"
        f"   Type:    {SpaceType.LABELS.get(space_type, space_type)}\n"
        f"   Date:    {date}\n"
        f"   Time:    {start_time} – {end_time}\n"
        f"   Status:  ⏳ Pending admin approval\n\n"
        f"Save your reservation ID — you'll need it to check status or cancel.\n"
        f"You'll be notified once the administrator reviews your request."
    )


@tool
def get_own_reservation(reservation_id: str, car_number: str) -> str:
    """
    Retrieve the status and details of User's OWN reservation.

    Requires BOTH reservation_id AND car_number for identity verification.
    This tool cannot access any other user's reservation.

    Args:
        reservation_id: The full UUID or short 8-char reference received
                        when the reservation was created.
        car_number:     The vehicle registration plate used at booking.

    Returns:
        Reservation details and current status, or 'not found' if the
        combination doesn't match any reservation.
    """
    car_number_clean = car_number.strip().upper()

    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT  reservation_id, first_name, last_name, car_number,
                    space_type, space_id, start_datetime, end_datetime,
                    status, admin_comment, created_at
            FROM    reservations
            WHERE   (reservation_id = ? OR reservation_id LIKE ?)
            AND     UPPER(car_number) = ?
            """,
            (
                reservation_id,
                f"{reservation_id.lower()}%",  # support short ID prefix match
                car_number_clean,
            ),
        ).fetchone()

    if not row:
        return (
            "❌ Reservation not found.\n"
            "Please check your reservation ID and vehicle plate number.\n"
            "Contact support@lc-parking.com if you need help."
        )

    # Format status with emoji
    status_emoji = {
        "pending": "⏳ Pending approval",
        "approved": "✅ Approved",
        "rejected": "❌ Rejected",
        "cancelled": "🚫 Cancelled",
        "completed": "🏁 Completed",
    }.get(row["status"], row["status"])

    # Parse datetimes for display
    start = datetime.fromisoformat(row["start_datetime"])
    end = datetime.fromisoformat(row["end_datetime"])
    label = SpaceType.LABELS.get(row["space_type"], row["space_type"])

    result = (
        f"📋 **Reservation Details**\n\n"
        f"   ID:     {row['reservation_id'][:8].upper()}\n"
        f"   Name:   {row['first_name']} {row['last_name']}\n"
        f"   Plate:  {row['car_number']}\n"
        f"   Type:   {label}\n"
        f"   Date:   {start.strftime('%d %b %Y')}\n"
        f"   Time:   {start.strftime('%H:%M')} – {end.strftime('%H:%M')}\n"
        f"   Status: {status_emoji}\n"
    )

    if row["space_id"]:
        space_code = get_connection().execute(
            "SELECT space_code FROM parking_spaces WHERE space_id = ?",
            (row["space_id"],),
        ).fetchone()
        if space_code:
            result += f"   Space:  {space_code['space_code']}\n"

    if row["admin_comment"]:
        result += f"\n   Admin note: {row['admin_comment']}\n"

    return result


@tool
def cancel_reservation(reservation_id: str, car_number: str) -> str:
    """
    Cancel User's OWN pending reservation.

    Cancellation rules (per LC Parking policy):
      - Only reservations with status 'pending' can be cancelled via chat.
      - Approved reservations must be cancelled by the administrator.
      - Cancellation is only allowed MORE THAN 2 hours before start time.
      - Both reservation_id AND car_number are required for verification.

    Args:
        reservation_id: Full UUID or 8-char short reference.
        car_number:     Vehicle registration plate used at booking.

    Returns:
        Confirmation of cancellation or explanation of why it was rejected.
    """
    car_number_clean = car_number.strip().upper()

    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT  reservation_id, status, start_datetime, first_name
            FROM    reservations
            WHERE   (reservation_id = ? OR reservation_id LIKE ?)
            AND     UPPER(car_number) = ?
            """,
            (
                reservation_id,
                f"{reservation_id.lower()}%",
                car_number_clean,
            ),
        ).fetchone()

        if not row:
            return (
                "❌ Reservation not found.\n"
                "Please check your reservation ID and vehicle plate number."
            )

        # Check terminal statuses
        if row["status"] in ReservationStatus.TERMINAL:
            return (
                f"❌ This reservation is already '{row['status']}' "
                f"and cannot be cancelled."
            )

        # Approved reservations need admin cancellation
        if row["status"] == ReservationStatus.APPROVED:
            return (
                "❌ This reservation has already been approved by the administrator.\n"
                "To cancel an approved reservation, please contact LC Parking support:\n"
                "📧 support@lc-parking.com | 📞 0 800 200 PARK HELP"
            )

        # Check 2-hour cancellation window
        start_dt = datetime.fromisoformat(row["start_datetime"])
        now = datetime.now()
        hours_until = (start_dt - now).total_seconds() / 3600
        min_hours = CancellationPolicy.MIN_HOURS_BEFORE_START

        if hours_until <= min_hours:
            return (
                f"❌ Cancellation not allowed.\n"
                f"Reservations can only be cancelled more than "
                f"{min_hours} hours before the start time.\n"
                f"Your reservation starts at {start_dt.strftime('%d %b %Y %H:%M')}.\n"
                f"Please contact support for late cancellations."
            )

        # All checks passed — cancel it
        now_iso = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """
            UPDATE reservations
            SET    status     = 'cancelled',
                   updated_at = ?
            WHERE  reservation_id = ?
            """,
            (now_iso, row["reservation_id"]),
        )
        conn.commit()

    return (
        f"✅ Reservation cancelled successfully.\n\n"
        f"   ID: {row['reservation_id'][:8].upper()}\n"
        f"   Name: {row['first_name']}\n"
        f"   The space has been released.\n\n"
        f"We hope to serve you again at LC Parking!"
    )
