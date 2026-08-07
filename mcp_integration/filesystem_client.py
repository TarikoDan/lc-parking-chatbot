"""
Restricted local filesystem MCP client.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Sequence

from config.settings import (
    MCP_APPROVAL_RECORDS_DIR,
    MCP_FILESYSTEM_SERVER_COMMAND,
    MCP_FILESYSTEM_SERVER_PACKAGE,
    MCP_FILESYSTEM_WRITE_TOOL,
)
from mcp_integration.approval_records import (
    ApprovalRecord,
    approval_record_path,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MCPFileWriteResult:
    """Result returned after attempting to write single MCP record."""
    reservation_id: str
    path: Path
    success: bool
    message: str


class ApprovalRecordWriter(Protocol):
    """Interface used by the production MCP client and test writers."""

    def write_records(
            self,
            records: Sequence[ApprovalRecord],
    ) -> list[MCPFileWriteResult]:
        """Write one or more approval records."""


class MCPFilesystemClient:
    """
    Write approved reservation records through a local filesystem MCP server.
    Security properties:
    - Local stdio transport only; no network port is opened.
    - MCP server receives only the approval-record directory as its root.
    - The application validates generated paths before every invocation.
    - Only the filesystem write tool is used.
    """

    def __init__(
            self,
            *,
            records_dir: Path = MCP_APPROVAL_RECORDS_DIR,
    ) -> None:
        self.records_dir = records_dir.resolve()

    def write_records(
            self,
            records: Sequence[ApprovalRecord],
    ) -> list[MCPFileWriteResult]:
        """Synchronously execute the local async MCP client workflow."""
        if not records:
            return []

        self.records_dir.mkdir(
            parents=True,
            exist_ok=True,
        )

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(
                self._write_records_async(records)
            )

        raise RuntimeError(
            "MCPFilesystemClient.write_records() cannot be called from an active "
            "async event loop. Use a worker thread or add an async adapter."
        )

    async def _write_records_async(
            self,
            records: Sequence[ApprovalRecord],
    ) -> list[MCPFileWriteResult]:
        """
        Start the MCP filesystem server over stdio and write records.
        """
        from langchain_mcp_adapters.client import (
            MultiServerMCPClient,
        )

        try:
            client = MultiServerMCPClient(
                {
                    "approval_files": {
                        "transport": "stdio",
                        "command": MCP_FILESYSTEM_SERVER_COMMAND,
                        "args": [
                            "--no-install",
                            MCP_FILESYSTEM_SERVER_PACKAGE,
                            str(self.records_dir),
                        ],
                    }
                }
            )

            tools = await client.get_tools()

        except Exception:
            logger.exception(
                "Unable to initialize the filesystem MCP server."
            )

            return [
                self._failure_result(record)
                for record in records
            ]

        write_tool = next(
            (
                tool
                for tool in tools
                if tool.name == MCP_FILESYSTEM_WRITE_TOOL
            ),
            None,
        )

        if write_tool is None:
            logger.error(
                "Filesystem MCP server did not expose '%s'. "
                "Available tools: %s",
                MCP_FILESYSTEM_WRITE_TOOL,
                [tool.name for tool in tools],
            )

            return [
                self._failure_result(
                    record,
                    message=(
                        "Filesystem MCP write tool is unavailable. "
                        "The reservation remains approved in transactional Db."
                    ),
                )
                for record in records
            ]

        results: list[MCPFileWriteResult] = []

        for record in records:
            try:
                self._validate_record_path(record)

                await write_tool.ainvoke(
                    {
                        "path": str(record.path),
                        "content": record.content,
                    }
                )

                self._verify_written_record(record)

                results.append(
                    MCPFileWriteResult(
                        reservation_id=record.reservation_id,
                        path=record.path,
                        success=True,
                        message=(
                            "Approval record stored through the "
                            "filesystem MCP server."
                        ),
                    )
                )

            except Exception:
                logger.exception(
                    "MCP write failed for reservation %s.",
                    record.reservation_id,
                )

                results.append(
                    self._failure_result(record)
                )

        return results

    def _validate_record_path(
            self,
            record: ApprovalRecord,
    ) -> None:
        """
        Ensure the record path is generated inside the only permitted root.
        """
        expected_path = approval_record_path(
            record.reservation_id,
            record.approval_time,
            records_dir=self.records_dir,
        )

        if record.path.resolve() != expected_path:
            raise ValueError(
                "Approval record path is outside the permitted MCP directory."
            )

        if record.path.parent.resolve() != self.records_dir:
            raise ValueError(
                "Approval record must be stored directly in the MCP root."
            )

    @staticmethod
    def _verify_written_record(
            record: ApprovalRecord,
    ) -> None:
        """
        Verify the MCP server created the expected content.
        """
        if not record.path.is_file():
            raise RuntimeError(
                "MCP write completed without creating the expected file."
            )

        actual_content = record.path.read_text(
            encoding="utf-8"
        )

        if actual_content != record.content:
            raise RuntimeError(
                "MCP record content does not match expected content."
            )

    @staticmethod
    def _failure_result(
            record: ApprovalRecord,
            *,
            message: str = (
                    "Approval record was not written through MCP. "
                    "The reservation remains approved in transactional Db."
            ),
    ) -> MCPFileWriteResult:
        return MCPFileWriteResult(
            reservation_id=record.reservation_id,
            path=record.path,
            success=False,
            message=message,
        )
