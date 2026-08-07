"""
MCP reservation-processing agent.
Deterministic post-approval processor.
"""

from __future__ import annotations

from collections.abc import Sequence

from mcp_integration.reservation_recording_service import (
    ReservationRecordingResult,
    ReservationRecordingService,
)


def process_approved_reservations(
        reservation_ids: Sequence[str],
        *,
        recording_service: ReservationRecordingService | None = None,
) -> list[ReservationRecordingResult]:
    """
    Process approved reservation IDs through the MCP service.
    """
    service = recording_service or ReservationRecordingService()

    return service.record_approved_reservations(reservation_ids)


def format_recording_results(
        results: Sequence[ReservationRecordingResult],
) -> str:
    """Format MCP processing outcomes for the authenticated admin dashboard."""
    if not results:
        return "No approved reservations required MCP recording."

    lines = []

    for result in results:
        prefix = "✅" if result.success else "⚠️"
        reference = result.reservation_id[:8].upper()

        lines.append(f"{prefix} MCP record {reference}: {result.message}")

    return "\n".join(lines)
