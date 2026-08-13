"""
Configuration for business logic constants.

- Parking space layout (zones, types, counts)
- Pricing seed data
- Domain constants (space types, reservation statuses)

How to update:
  - To add a zone:  add an entry to SPACE_LAYOUT
  - To change prices: update PRICING_SEED
  - Then re-run:  python scripts/init_sql_db.py --reset
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# =============================================================================
# Domain Constants
# =============================================================================
PARKING_TIMEZONE = "Europe/Kyiv"

# =============================================================================
# MCP approval-record storage
# =============================================================================
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _resolve_project_path(value: str) -> Path:
    """Resolve an environment path relative to the project root."""
    path = Path(value).expanduser()

    if not path.is_absolute():
        path = PROJECT_ROOT / path

    return path.resolve()


MCP_APPROVAL_RECORDS_DIR = _resolve_project_path(
    os.getenv(
        "MCP_APPROVAL_RECORDS_DIR",
        "data/mcp_approval_records",
    )
)

MCP_FILESYSTEM_SERVER_COMMAND = "npx"
MCP_FILESYSTEM_SERVER_PACKAGE = "@modelcontextprotocol/server-filesystem"
MCP_FILESYSTEM_WRITE_TOOL = "write_file"

# =============================================================================
# LangGraph workflow persistence
# =============================================================================
LANGGRAPH_CHECKPOINT_DB_PATH = _resolve_project_path(
    os.getenv(
        "LANGGRAPH_CHECKPOINT_DB_PATH",
        "data/sqlite/langgraph_checkpoints.db",
    )
)


class SpaceType:
    STANDARD = "standard"
    DISABLED_ACCESS = "disabled_access"
    EV_CHARGING = "ev_charging"

    ALL = [STANDARD, DISABLED_ACCESS, EV_CHARGING]

    LABELS: dict[str, str] = {
        STANDARD: "Standard",
        DISABLED_ACCESS: "Disabled Access",
        EV_CHARGING: "EV Charging",
    }

    @classmethod
    def label(cls, space_type: str) -> str:
        return cls.LABELS.get(space_type, space_type)


class ReservationStatus:
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    EXPIRED = "expired"  # auto-set when start_datetime < now and status was pending

    ALL = [PENDING, APPROVED, REJECTED, CANCELLED, COMPLETED, EXPIRED]
    BLOCKING = [PENDING, APPROVED]  # count against availability
    TERMINAL = [REJECTED, CANCELLED, COMPLETED, EXPIRED]  # no further transitions

    EMOJI: dict[str, str] = {
        PENDING: "⏳",
        APPROVED: "✅",
        REJECTED: "❌",
        CANCELLED: "🚫",
        COMPLETED: "🏁",
        EXPIRED: "⌛",
    }

    @classmethod
    def emoji(cls, status: str) -> str:
        return cls.EMOJI.get(status, "")

    @classmethod
    def display(cls, status: str) -> str:
        return f"{cls.emoji(status)} {status.capitalize()}"


# =============================================================================
# Parking Space Layout
# =============================================================================
# To add a new zone: append an entry below and re-run init_sql_db.py --reset
@dataclass
class ZoneConfig:
    zone: str
    level: str  # "0" = Ground Floor, "1" = Level 1
    space_type: str  # must be one of SpaceType constants
    count: int
    type_char: str  # single char for space_code suffix


SPACE_LAYOUT: list[ZoneConfig] = [
    ZoneConfig(zone="A", level="0", space_type=SpaceType.STANDARD, count=50, type_char="s"),
    ZoneConfig(zone="B", level="0", space_type=SpaceType.DISABLED_ACCESS, count=10, type_char="d"),
    ZoneConfig(zone="C", level="0", space_type=SpaceType.EV_CHARGING, count=20, type_char="e"),
    ZoneConfig(zone="D", level="1", space_type=SpaceType.STANDARD, count=50, type_char="s"),
]

TOTAL_SPACES: int = sum(z.count for z in SPACE_LAYOUT)


# =============================================================================
# Pricing Seed Data
# =============================================================================
# Rule enforced by DB CHECK constraint: daily_rate = hourly_rate * 10
# To update prices:
#   1. Change values here
#   2. Run: python scripts/init_sql_db.py --reset
#      OR:  UPDATE pricing SET ... in SQLite directly (for live updates)
@dataclass
class PricingConfig:
    space_type: str
    hourly_rate: float
    ev_kwh_rate: float | None = None  # only for ev_charging
    currency: str = "UAH"

    @property
    def daily_rate(self) -> float:
        """Always derived from hourly_rate — matches DB CHECK constraint."""
        return round(self.hourly_rate * 10, 2)


PRICING_SEED: list[PricingConfig] = [
    PricingConfig(space_type="standard", hourly_rate=40.0),
    PricingConfig(space_type="disabled_access", hourly_rate=20.0),
    PricingConfig(space_type="ev_charging", hourly_rate=50.0, ev_kwh_rate=8.0),
]


# =============================================================================
# Cancellation Policy
# =============================================================================
class CancellationPolicy:
    # Minimum hours before start_datetime to allow cancellation
    MIN_HOURS_BEFORE_START: int = 2
