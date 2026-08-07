"""
HITL agent tools — authenticated admin-only reservation management.

These tools are used ONLY by agents/hitl_agent.py.
They must never be exposed to the user-facing RAG agent.

Design:
- Read tools help the HITL agent understand pending workload and capacity.
- Single-reservation tools support manual actions.
- Batch tools perform deterministic assignment/update loops after the LLM
  interprets a human administrator's natural-language instruction.
- All approval paths re-check availability immediately before writing.
"""

from __future__ import annotations

from datetime import datetime

from langchain_core.tools import tool

from config.settings import ReservationStatus, SpaceType
from db.repositories import (
    BulkOperationResult,
    OperationResult,
    approve_reservation as approve_reservation_operation,
    bulk_approve_reservations as bulk_approve_reservations_operation,
    bulk_reject_reservations,
    get_available_spaces_for_reservation as load_available_spaces,
    get_capacity_summary as load_capacity_summary,
    get_reservation,
    list_pending_reservations as load_pending_reservations,
    reject_reservation as reject_reservation_operation,
)


def _reservation_reference(reservation_id: str) -> str:
    return reservation_id[:8].upper()


def _parse_sequence(value: str, *, uppercase: bool) -> list[str]:
    values = []

    for item in value.split(","):
        normalized = item.strip()

        if uppercase:
            normalized = normalized.upper()

        if normalized and normalized not in values:
            values.append(normalized)

    return values


def _format_operation_result(result: OperationResult) -> str:
    prefix = "✅" if result.success else "⚠️"
    return f"{prefix} {result.message}"


def _format_bulk_result(result: BulkOperationResult) -> str:
    action_label = (
        "approval"
        if result.action == "bulk_approve"
        else "rejection"
    )

    lines = [
        f"Bulk {action_label} complete: "
        f"{result.succeeded} succeeded, {result.skipped} skipped."
    ]

    for outcome in result.outcomes:
        prefix = "✅" if outcome.success else "⚠️"
        lines.append(f"{prefix} {outcome.message}")

    return "\n".join(lines)


def execute_single_approval(
        *,
        reservation_id: str,
        space_code: str,
        admin_comment: str = "",
) -> OperationResult:
    """
    Execute single deterministic transact Db approval.
    """
    return approve_reservation_operation(
        reservation_id=reservation_id,
        space_code=space_code,
        admin_comment=admin_comment,
    )


def execute_bulk_approval(
        *,
        reservation_ids: list[str],
        preferred_zones: str = "",
        excluded_levels: str = "",
        admin_comment: str = "",
) -> BulkOperationResult:
    """
    Execute deterministic transact Db bulk approval.
    """
    return bulk_approve_reservations_operation(
        reservation_ids=reservation_ids,
        preferred_zones=_parse_sequence(preferred_zones, uppercase=True, ),
        excluded_levels=_parse_sequence(excluded_levels, uppercase=False, ),
        admin_comment=admin_comment,
    )


@tool
def get_reservation_details(reservation_id: str) -> str:
    """Retrieve full authenticated-admin details of one reservation."""
    reservation = get_reservation(reservation_id)

    if not reservation:
        return f"Reservation {reservation_id} not found."

    start = datetime.fromisoformat(reservation["start_datetime"])
    end = datetime.fromisoformat(reservation["end_datetime"])
    duration_hours = (end - start).total_seconds() / 3600

    return (
        f"Reservation ID: {reservation['reservation_id']}\n"
        f"Reference: {_reservation_reference(reservation['reservation_id'])}\n"
        f"Customer: {reservation['first_name']} "
        f"{reservation['last_name']}\n"
        f"Vehicle plate: {reservation['car_number']}\n"
        f"Space type: {SpaceType.label(reservation['space_type'])}\n"
        f"Start: {start.strftime('%d %b %Y, %H:%M')}\n"
        f"End: {end.strftime('%d %b %Y, %H:%M')}\n"
        f"Duration: {duration_hours:g} hour(s)\n"
        f"Status: {ReservationStatus.display(reservation['status'])}\n"
        f"Assigned space: "
        f"{reservation['assigned_space_code'] or 'Not assigned'}\n"
        f"Admin note: {reservation['admin_comment'] or '—'}\n"
        f"Created: {reservation['created_at']}"
    )


@tool
def get_pending_reservations(
        date: str = "",
        space_type: str = "",
) -> str:
    """List pending reservations for authenticated admin review."""
    if date:
        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            return "Invalid date. Use YYYY-MM-DD."

    if space_type and space_type not in SpaceType.ALL:
        return (
            f"Unknown space type '{space_type}'. Use one of: "
            f"{', '.join(SpaceType.ALL)}."
        )

    expired_count, reservations = load_pending_reservations(
        reservation_date=date,
        space_type=space_type,
    )

    lines: list[str] = []

    if expired_count:
        lines.append(
            f"Auto-expired {expired_count} outdated pending reservation(s)."
        )

    if not reservations:
        lines.append("No matching pending reservations.")
        return "\n".join(lines)

    lines.append(
        f"Found {len(reservations)} pending reservation(s):"
    )

    for reservation in reservations:
        start = datetime.fromisoformat(reservation["start_datetime"])
        end = datetime.fromisoformat(reservation["end_datetime"])

        lines.append(
            f"- ID: {reservation['reservation_id']} | "
            f"Ref: {_reservation_reference(reservation['reservation_id'])} | "
            f"Customer: {reservation['first_name']} "
            f"{reservation['last_name']} | "
            f"Plate: {reservation['car_number']} | "
            f"Type: {SpaceType.label(reservation['space_type'])} | "
            f"{start.strftime('%Y-%m-%d %H:%M')}–"
            f"{end.strftime('%H:%M')}"
        )

    return "\n".join(lines)


@tool
def get_available_spaces_for_reservation(reservation_id: str) -> str:
    """Find compatible currently available spaces for one reservation."""
    spaces = load_available_spaces(reservation_id)

    if spaces is None:
        return f"Reservation {reservation_id} not found."

    if not spaces:
        return "No compatible physical spaces are available."

    lines = [f"Available compatible spaces ({len(spaces)} total):"]

    lines.extend(
        f"- {space['space_code']} "
        f"(Zone {space['zone']}, Level {space['level']})"
        for space in spaces
    )

    return "\n".join(lines)


@tool
def get_capacity_summary(date: str = "") -> str:
    """Summarize future or date-specific parking workload and capacity."""
    if date:
        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            return "Invalid date. Use YYYY-MM-DD."

    summary = load_capacity_summary(date)
    lines = [f"Capacity/workload summary {summary['scope']}:"]

    for space_type in SpaceType.ALL:
        workload = summary["workload"][space_type]

        lines.append(
            f"- {SpaceType.label(space_type)}: "
            f"{summary['capacity'].get(space_type, 0)} spaces | "
            f"{workload[ReservationStatus.PENDING]} pending | "
            f"{workload[ReservationStatus.APPROVED]} approved"
        )

    if summary["expired_count"]:
        lines.append(
            f"- Auto-expired during this check: "
            f"{summary['expired_count']}"
        )

    lines.append(
        "Note: this is workload data, not hour-by-hour availability."
    )

    return "\n".join(lines)


@tool
def approve_reservation(
        reservation_id: str,
        space_code: str,
        admin_comment: str = "",
) -> str:
    """Approve one pending reservation and assign a compatible space."""
    result = execute_single_approval(
        reservation_id=reservation_id,
        space_code=space_code,
        admin_comment=admin_comment,
    )

    return _format_operation_result(result)


@tool
def reject_reservation(
        reservation_id: str,
        admin_comment: str = "",
) -> str:
    """Reject one pending reservation with a customer-facing reason."""
    result = reject_reservation_operation(
        reservation_id=reservation_id,
        admin_comment=admin_comment,
    )

    return _format_operation_result(result)


@tool
def bulk_approve_pending_reservations(
        reservation_ids: list[str],
        preferred_zones: str = "",
        excluded_levels: str = "",
        admin_comment: str = "",
) -> str:
    """Approve multiple pending reservations after admin confirmation."""
    if not reservation_ids:
        return "No reservation IDs were provided; nothing was approved."

    result = execute_bulk_approval(
        reservation_ids=reservation_ids,
        preferred_zones=preferred_zones,
        excluded_levels=excluded_levels,
        admin_comment=admin_comment,
    )

    return _format_bulk_result(result)


@tool
def bulk_reject_pending_reservations(
        reservation_ids: list[str],
        admin_comment: str,
) -> str:
    """Reject multiple pending reservations after admin confirmation."""
    if not reservation_ids:
        return "No reservation IDs were provided; nothing was rejected."

    result = bulk_reject_reservations(
        reservation_ids=reservation_ids,
        admin_comment=admin_comment,
    )

    return _format_bulk_result(result)
