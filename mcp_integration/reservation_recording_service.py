"""
Reservation recording service.
    - receives reservation IDs after successful administrator approval;
    - validates the reservation state through transactional DB;
    - delegates file storage to the restricted MCP filesystem client.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from config.settings import MCP_APPROVAL_RECORDS_DIR
from db.repositories import get_reservation
from mcp_integration.approval_records import (
    ApprovalRecord,
    build_approval_record,
    find_existing_record_files,
    normalize_reservation_id,
)
from mcp_integration.filesystem_client import (
    ApprovalRecordWriter,
    MCPFileWriteResult,
    MCPFilesystemClient,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReservationRecordingResult:
    """Outcome of MCP processing for single reservation."""
    reservation_id: str
    success: bool
    message: str
    path: Path | None = None
    already_recorded: bool = False


class ReservationRecordingService:
    """
    Process approved reservations through the MCP filesystem integration.
    """

    def __init__(
            self,
            *,
            records_dir: Path = MCP_APPROVAL_RECORDS_DIR,
            writer: ApprovalRecordWriter | None = None,
    ) -> None:
        self.records_dir = records_dir.resolve()
        self.writer = writer or MCPFilesystemClient(
            records_dir=self.records_dir,
        )

    def record_approved_reservation(
            self,
            reservation_id: str,
    ) -> ReservationRecordingResult:
        """Record single approved reservation."""
        results = self.record_approved_reservations([reservation_id])

        return results[0]

    def record_approved_reservations(
            self,
            reservation_ids: Sequence[str],
    ) -> list[ReservationRecordingResult]:
        """
        Record bulk successful approvals.

        Behaviour for each reservation ID:
        - Invalid ID: returns failure result.
        - Unknown ID: returns failure result.
        - Non-approved reservation: returns failure result.
        - Exactly one existing matching record: verify content and return.
        - More than one matching file: report integrity failure.
        - No existing file: write it through MCP.
        """
        unique_ids: list[str] = []
        results: list[ReservationRecordingResult] = []

        for raw_id in reservation_ids:
            try:
                reservation_id = normalize_reservation_id(raw_id)
            except ValueError:
                results.append(
                    ReservationRecordingResult(
                        reservation_id=str(raw_id),
                        success=False,
                        message=(
                            "MCP recording skipped because the reservation "
                            "ID is invalid."
                        ),
                    )
                )
                continue

            if reservation_id not in unique_ids:
                unique_ids.append(reservation_id)

        records_to_write: list[ApprovalRecord] = []

        for reservation_id in unique_ids:
            result, record = self._prepare_record(reservation_id)

            if result is not None:
                results.append(result)
                continue

            assert record is not None
            records_to_write.append(record)

        if not records_to_write:
            return results

        write_results = self._write_records(records_to_write)

        for record in records_to_write:
            write_result = write_results.get(record.reservation_id)

            if not write_result:
                results.append(
                    ReservationRecordingResult(
                        reservation_id=record.reservation_id,
                        success=False,
                        path=record.path,
                        message=(
                            "MCP recording returned no result. "
                            "The reservation remains approved in Db."
                        ),
                    )
                )
                continue

            results.append(
                self._from_write_result(write_result)
            )

        return results

    def _prepare_record(
            self,
            reservation_id: str,
    ) -> tuple[
        ReservationRecordingResult | None,
        ApprovalRecord | None,
    ]:
        """Load, validate, and prepare one reservation record."""
        try:
            reservation = get_reservation(reservation_id)

            if not reservation:
                return (
                    ReservationRecordingResult(
                        reservation_id=reservation_id,
                        success=False,
                        message=(
                            "MCP recording skipped because the reservation "
                            "was not found."
                        ),
                    ),
                    None,
                )

            record = build_approval_record(
                reservation,
                records_dir=self.records_dir,
            )

        except ValueError as exc:
            return (
                ReservationRecordingResult(
                    reservation_id=reservation_id,
                    success=False,
                    message="MCP recording skipped: " f"{exc}",
                ),
                None,
            )

        except Exception:
            logger.exception(
                "Unable to prepare approval record for %s.",
                reservation_id,
            )

            return (
                ReservationRecordingResult(
                    reservation_id=reservation_id,
                    success=False,
                    message=(
                        "Unable to prepare the MCP approval record. "
                        "The reservation remains approved in Db."
                    ),
                ),
                None,
            )

        existing_files = find_existing_record_files(
            reservation_id,
            records_dir=self.records_dir,
        )

        if len(existing_files) > 1:
            return (
                ReservationRecordingResult(
                    reservation_id=reservation_id,
                    success=False,
                    message=(
                        "MCP record integrity warning: more than one "
                        "approval file exists for this reservation."
                    ),
                ),
                None,
            )

        if len(existing_files) == 1:
            existing_path = existing_files[0]

            try:
                actual_content = existing_path.read_text(
                    encoding="utf-8"
                )
            except OSError:
                return (
                    ReservationRecordingResult(
                        reservation_id=reservation_id,
                        success=False,
                        path=existing_path,
                        message=(
                            "MCP record exists but could not be read for "
                            "verification."
                        ),
                    ),
                    None,
                )

            if actual_content != record.content:
                return (
                    ReservationRecordingResult(
                        reservation_id=reservation_id,
                        success=False,
                        path=existing_path,
                        message=(
                            "MCP record integrity warning: existing file "
                            "content does not match the approved reservation."
                        ),
                    ),
                    None,
                )

            return (
                ReservationRecordingResult(
                    reservation_id=reservation_id,
                    success=True,
                    path=existing_path,
                    already_recorded=True,
                    message=(
                        "Approval record already exists and was verified."
                    ),
                ),
                None,
            )

        return None, record

    def _write_records(
            self,
            records: Sequence[ApprovalRecord],
    ) -> dict[str, MCPFileWriteResult]:
        """Write records through MCP and index results by reservation ID."""
        try:
            write_results = self.writer.write_records(records)
        except Exception:
            logger.exception("Unexpected MCP writer failure.")
            write_results = []

        return {
            result.reservation_id: result
            for result in write_results
        }

    @staticmethod
    def _from_write_result(
            result: MCPFileWriteResult,
    ) -> ReservationRecordingResult:
        return ReservationRecordingResult(
            reservation_id=result.reservation_id,
            success=result.success,
            path=result.path,
            message=result.message,
        )
