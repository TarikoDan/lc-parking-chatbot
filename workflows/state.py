"""
LangGraph workflow state definitions.
One LangGraph thread represents one reservation lifecycle:
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, NotRequired, TypedDict


class AdminDecisionAction(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class AdminDecision(TypedDict):
    """
    The workflow takes the reservation ID from its persisted LangGraph state, preventing a resume
    request from targeting another reservation.
    """

    action: str
    admin_comment: str
    space_code: NotRequired[str]

    # Used for deterministic automatic allocation when space_code is omitted.
    # These are supplied by an existing confirmed HITL bulk proposal.
    preferred_zones: NotRequired[list[str]]
    excluded_levels: NotRequired[list[str]]


class ParkingWorkflowState(TypedDict, total=False):
    """
    Persistent state for one reservation workflow thread.
    """

    customer_message: str
    customer_history: list[dict[str, str]]
    customer_response: str

    reservation_id: str
    workflow_status: str

    admin_decision: AdminDecision
    approval_result: dict[str, Any]
    recording_result: dict[str, Any]

    error_message: str
