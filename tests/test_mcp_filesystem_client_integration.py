"""
MCP filesystem integration test.
Requires:
    npm install --save-exact @modelcontextprotocol/server-filesystem
"""

from __future__ import annotations

import shutil
from pathlib import Path
from uuid import uuid4

import pytest

from config.settings import ReservationStatus
from mcp_integration.approval_records import (
    build_approval_record,
)
from mcp_integration.filesystem_client import (
    MCPFilesystemClient,
)


def _server_is_available() -> bool:
    """Return True only when local npx and the locked server package exist."""
    project_root = Path(__file__).resolve().parents[1]

    package_json = (
            project_root
            / "node_modules"
            / "@modelcontextprotocol"
            / "server-filesystem"
            / "package.json"
    )

    return bool(
        shutil.which("npx")
        and package_json.is_file()
    )


@pytest.mark.mcp_integration
@pytest.mark.skipif(
    not _server_is_available(),
    reason=(
            "The local filesystem MCP server is unavailable. Run: "
            "npm install --save-exact @modelcontextprotocol/server-filesystem"
    ),
)
def test_filesystem_mcp_server_writes_approval_record(
        tmp_path: Path,
):
    reservation_id = str(uuid4())

    reservation = {
        "reservation_id": reservation_id,
        "first_name": "Olena",
        "last_name": "Petrenko",
        "car_number": "AA1234BB",
        "start_datetime": "2030-08-14T10:00:00",
        "end_datetime": "2030-08-14T12:00:00",
        "updated_at": "2030-08-10T14:32:00",
        "status": ReservationStatus.APPROVED,
    }

    record = build_approval_record(
        reservation,
        records_dir=tmp_path,
    )

    client = MCPFilesystemClient(
        records_dir=tmp_path,
    )

    results = client.write_records([record])

    assert len(results) == 1
    assert results[0].success is True
    assert results[0].path == record.path

    assert record.path.name == (
        f"2030-08-10_14-32-00_{reservation_id}.txt"
    )

    assert record.path.is_file()

    assert record.path.read_text(
        encoding="utf-8"
    ) == (
               "Olena Petrenko | AA1234BB | "
               "2030-08-14 10:00–12:00 | "
               "2030-08-10 14:32:00"
           )
