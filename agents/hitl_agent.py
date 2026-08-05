"""
HITL (Human-in-the-Loop) Agent — Admin operations assistant.

Admin instruction
    -> inspect read-only tools
    -> prepare a structured proposal, if an explicit write action is requested
    -> dashboard displays Apply / Cancel
    -> deterministic SQL tool executes only after human confirmation

Called by: app/pages/2_Admin.py
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Literal, Sequence
from uuid import UUID

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from agents.prompts.prompt_guard import ADMIN_SYSTEM_PROMPT
from agents.tools.hitl_tools import (
    get_available_spaces_for_reservation,
    get_capacity_summary,
    get_pending_reservations,
    get_reservation_details,
)

load_dotenv()

MAX_AGENT_ITERATIONS = int(os.getenv("MAX_AGENT_ITERATIONS", "5"))

FINAL_CONFIRMATION_MESSAGE = "Awaiting your final confirmation in the dashboard."


# =============================================================================
# Structured action proposal
# =============================================================================
class BatchActionProposal(BaseModel):
    """
    A proposed admin action.
    """

    action: Literal["bulk_approve", "bulk_reject"]
    reservation_ids: list[str] = Field(
        min_length=1,
        description="Full UUIDs of the reservations affected by this action.",
    )
    preferred_zones: list[str] = Field(
        default_factory=list,
        description=(
            "Zone priority for approval, for example ['A', 'D']. "
            "Empty means no zone preference."
        ),
    )
    excluded_levels: list[str] = Field(
        default_factory=list,
        description=(
            "Levels that must not be assigned during approval, for example ['1']."
        ),
    )
    admin_comment: str = Field(
        default="",
        description=(
            "Customer-facing message stored with the reservation. "
            "Required for rejection."
        ),
    )

    @field_validator("reservation_ids")
    @classmethod
    def validate_reservation_ids(cls, values: list[str]) -> list[str]:
        """Ensure IDs are UUIDs and eliminate accidental duplicates."""
        unique_ids: list[str] = []

        for reservation_id in values:
            normalized = str(UUID(reservation_id))

            if normalized not in unique_ids:
                unique_ids.append(normalized)

        if not unique_ids:
            raise ValueError("At least one valid reservation ID is required.")

        return unique_ids

    @field_validator("preferred_zones")
    @classmethod
    def normalize_zones(cls, values: list[str]) -> list[str]:
        """Normalize zone names such as 'a' to 'A'."""
        return list(dict.fromkeys(zone.strip().upper() for zone in values if zone.strip()))

    @field_validator("excluded_levels")
    @classmethod
    def normalize_levels(cls, values: list[str]) -> list[str]:
        """Normalize level values and remove duplicates."""
        return list(dict.fromkeys(level.strip() for level in values if level.strip()))

    @model_validator(mode="after")
    def validate_rejection_reason(self) -> "BatchActionProposal":
        """Rejections always need a customer-visible reason."""
        if self.action == "bulk_reject" and not self.admin_comment.strip():
            raise ValueError(
                "A customer-facing admin_comment is required for bulk rejection."
            )

        return self

    @property
    def display_action(self) -> str:
        """Human-readable action label for dashboard confirmation UI."""
        if self.action == "bulk_approve":
            return "Approve reservations"

        return "Reject reservations"

    def tool_kwargs(self) -> dict[str, Any]:
        """Convert proposal data to deterministic write-tool arguments."""
        if self.action == "bulk_approve":
            return {
                "reservation_ids": self.reservation_ids,
                "preferred_zones": ",".join(self.preferred_zones),
                "excluded_levels": ",".join(self.excluded_levels),
                "admin_comment": self.admin_comment,
            }

        return {
            "reservation_ids": self.reservation_ids,
            "admin_comment": self.admin_comment,
        }


@dataclass
class AdminAssistantResult:
    """Final assistant text and an optional confirmation proposal."""

    content: str
    proposal: BatchActionProposal | None = None


# =============================================================================
# Non-writing planning tools
# =============================================================================
@tool
def propose_bulk_approval(
        reservation_ids: list[str],
        preferred_zones: list[str] | None = None,
        excluded_levels: list[str] | None = None,
        admin_comment: str = "",
) -> str:
    """
    Stage a bulk reservation approval proposal for explicit admin confirmation.

    This tool DOES NOT approve reservations or modify the database.

    Call it only after:
    1. The administrator explicitly requested approval or processing.
    2. You retrieved the relevant pending reservations.
    3. The requested date, scope, and assignment restrictions are clear.

    Args:
        reservation_ids:
            Full UUIDs of pending reservations to propose for approval.

        preferred_zones:
            Optional zone priority, for example ['A', 'D'].

        excluded_levels:
            Optional levels that must not be used, for example ['1'].

        admin_comment:
            Optional customer-facing note saved when approval is applied.
    """
    return "Bulk approval proposal staged for mandatory administrator confirmation."


@tool
def propose_bulk_rejection(
        reservation_ids: list[str],
        admin_comment: str,
) -> str:
    """
    Stage a bulk rejection proposal for explicit admin confirmation.

    This tool DOES NOT reject reservations or modify the database.

    Call it only after:
    1. The administrator explicitly requested rejection.
    2. You retrieved the relevant pending reservations.
    3. A clear customer-facing rejection reason has been provided.

    Args:
        reservation_ids:
            Full UUIDs of pending reservations to propose for rejection.

        admin_comment:
            Required customer-facing rejection reason.
    """
    return "Bulk rejection proposal staged for mandatory administrator confirmation."


# =============================================================================
# Tools available to the HITL LLM
# =============================================================================
HITL_READ_TOOLS: list[BaseTool] = [
    get_pending_reservations,
    get_capacity_summary,
    get_reservation_details,
    get_available_spaces_for_reservation,
]

HITL_PROPOSAL_TOOLS: list[BaseTool] = [
    propose_bulk_approval,
    propose_bulk_rejection,
]

HITL_TOOLS: list[BaseTool] = HITL_READ_TOOLS + HITL_PROPOSAL_TOOLS

HITL_READ_TOOLS_BY_NAME: dict[str, BaseTool] = {
    tool_.name: tool_
    for tool_ in HITL_READ_TOOLS
}


# =============================================================================
# Model construction
# =============================================================================
def build_hitl_model() -> Runnable[Any, AIMessage]:
    """
    Build the tool-enabled HITL planning model with read and proposal tools.
    No database-writing tools are bound to the LLM.
    """
    model = init_chat_model(
        f"openai:{os.getenv('OPENAI_CHAT_MODEL', 'gpt-5-nano')}",
        temperature=0,
    )

    return model.bind_tools(HITL_TOOLS)


# =============================================================================
# Tool execution and proposal capture
# =============================================================================
def _capture_proposal(
        tool_name: str,
        tool_args: dict[str, Any],
) -> BatchActionProposal:
    """
    Convert a proposal-tool call into a validated dashboard action proposal.
    """
    args = dict(tool_args)

    if tool_name == "propose_bulk_approval":
        return BatchActionProposal(
            action="bulk_approve",
            reservation_ids=args.get("reservation_ids", []),
            preferred_zones=args.get("preferred_zones") or [],
            excluded_levels=args.get("excluded_levels") or [],
            admin_comment=args.get("admin_comment", ""),
        )

    if tool_name == "propose_bulk_rejection":
        return BatchActionProposal(
            action="bulk_reject",
            reservation_ids=args.get("reservation_ids", []),
            admin_comment=args.get("admin_comment", ""),
        )

    raise ValueError(f"Unknown proposal tool: {tool_name}")


def _execute_tool_calls(
        ai_message: AIMessage,
        existing_proposal: BatchActionProposal | None,
) -> tuple[list[ToolMessage], BatchActionProposal | None]:
    """
    Execute read-only tool calls and capture proposal tool calls.

    Proposal tools are never invoked as ordinary tools. Their arguments are
    captured, validated, and returned to the dashboard as a pending proposal.
    """
    tool_messages: list[ToolMessage] = []
    proposal = existing_proposal

    proposal_tool_names = {
        propose_bulk_approval.name,
        propose_bulk_rejection.name,
    }

    for tool_call in ai_message.tool_calls:
        tool_name = tool_call["name"]
        tool_args = tool_call["args"]
        tool_call_id = tool_call["id"]

        if tool_name in proposal_tool_names:
            if proposal is not None:
                content = (
                    "A proposal was already staged in this request. "
                    "Only one batch operation may be proposed at a time."
                )
            else:
                try:
                    proposal = _capture_proposal(tool_name, tool_args)
                    content = (
                        "Proposal captured successfully. "
                        "It has NOT been applied. "
                        "Tell the administrator it awaits final dashboard confirmation."
                    )
                except (ValidationError, ValueError) as exc:
                    content = f"Unable to stage proposal: {exc}"

            tool_messages.append(
                ToolMessage(
                    content=content,
                    tool_call_id=tool_call_id,
                )
            )
            continue

        tool_ = HITL_READ_TOOLS_BY_NAME.get(tool_name)

        if tool_ is None:
            content = f"Error: unavailable HITL tool '{tool_name}'."
        else:
            try:
                content = str(tool_.invoke(tool_args))
            except Exception as exc:
                content = f"Error executing {tool_name}: {exc}"

        tool_messages.append(
            ToolMessage(
                content=content,
                tool_call_id=tool_call_id,
            )
        )

    return tool_messages, proposal


# =============================================================================
# Public agent API
# =============================================================================
def run_admin_assistant(
        instruction: str,
        current_datetime: str,
        hitl_model: Runnable[Any, AIMessage],
        history: Sequence[BaseMessage] | None = None,
) -> tuple[AdminAssistantResult, list[BaseMessage]]:
    """
    Run one admin assistant turn.

    Args:
        instruction:
            The administrator's natural-language request.

        current_datetime:
            Current LC Parking local datetime, supplied by the dashboard.
            Example: '2026-08-14 10:35 EEST (Europe/Kyiv)'.

        hitl_model:
            Model created by build_hitl_model().

        history:
            Previous admin chat messages. Tool-intermediate messages are not
            persisted; only user and final assistant messages are retained.

    Returns:
        Tuple containing:
        1. AdminAssistantResult: final text and optional proposed batch action.
        2. Updated chat history for st.session_state.
    """
    system_prompt = ADMIN_SYSTEM_PROMPT.format(
        current_datetime=current_datetime,
    )

    prior_history = list(history or [])

    messages: list[BaseMessage] = [
        SystemMessage(content=system_prompt),
        *prior_history,
        HumanMessage(content=instruction),
    ]

    proposal: BatchActionProposal | None = None

    for _ in range(MAX_AGENT_ITERATIONS):
        ai_message: AIMessage = hitl_model.invoke(messages)

        if not ai_message.tool_calls:
            content = str(ai_message.content).strip()

            if proposal is not None:
                if FINAL_CONFIRMATION_MESSAGE not in content:
                    content = (
                        f"{content}\n\n{FINAL_CONFIRMATION_MESSAGE}"
                        if content
                        else FINAL_CONFIRMATION_MESSAGE
                    )

            result = AdminAssistantResult(
                content=content,
                proposal=proposal,
            )

            updated_history = [
                *prior_history,
                HumanMessage(content=instruction),
                AIMessage(content=content),
            ]

            return result, updated_history

        tool_messages, proposal = _execute_tool_calls(
            ai_message=ai_message,
            existing_proposal=proposal,
        )

        messages.extend([ai_message, *tool_messages])

    fallback_content = (
        "I could not complete this request within the allowed processing steps. "
        "Please narrow the date, reservation type, or requested operation."
    )

    updated_history = [
        *prior_history,
        HumanMessage(content=instruction),
        AIMessage(content=fallback_content),
    ]

    return (
        AdminAssistantResult(
            content=fallback_content,
            proposal=None,
        ),
        updated_history,
    )
