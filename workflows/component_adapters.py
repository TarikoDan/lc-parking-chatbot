"""
Production adapters between the LangGraph workflow and existing
LC Parking application components.

The LangGraph workflow uses simple deterministic contracts:

    customer_runner(message, history) -> response text
    admin_action_executor(reservation_id, decision) -> result dictionary
    recording_processor(reservation_id) -> result dictionary

This module adapts those contracts to:

    agents.rag_agent
    db.repositories
    agents.mcp_agent
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, is_dataclass
from typing import Any

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
)
from langchain_core.runnables import Runnable

from agents.mcp_agent import process_approved_reservations
from agents.rag_agent import stream_chat
from config.settings import ReservationStatus
from db.repositories import (
    approve_reservation,
    approve_reservation_with_auto_assignment,
    get_reservation,
    reject_reservation,
)
from workflows.state import (
    AdminDecision,
    AdminDecisionAction,
)


def _clean_text(
        value: object,
) -> str:
    """Convert an external value to normalized display text."""
    return str(value or "").strip()


def customer_history_to_messages(
        customer_history: Sequence[dict[str, str]],
) -> list[BaseMessage]:
    """
    Convert persisted workflow/UI chat history into LangChain messages.

    Supported history roles:
    - ``user`` / ``human`` -> HumanMessage
    - ``assistant`` / ``ai`` -> AIMessage
    - ``system`` -> SystemMessage
    """
    messages: list[BaseMessage] = []

    for item in customer_history:
        if not isinstance(item, Mapping):
            raise ValueError("Customer history entries must be objects.")

        role = _clean_text(item.get("role")).lower()
        content = _clean_text(item.get("content"))

        if not role:
            raise ValueError("Customer history entry role is required.")

        if role in {"user", "human"}:
            messages.append(HumanMessage(content=content))

        elif role in {"assistant", "ai"}:
            messages.append(AIMessage(content=content))

        elif role == "system":
            messages.append(SystemMessage(content=content))

        else:
            raise ValueError(f"Unsupported customer history role: {role}.")

    return messages


def _consume_chat_stream(
        stream,
) -> str:
    """
    Consume the existing streaming RAG generator and return complete text.
    """
    parts: list[str] = []

    while True:
        try:
            token = next(stream)

        except StopIteration:
            break

        parts.append(str(token))

    return "".join(parts).strip()


def make_customer_runner(
        chat_model: Runnable,
):
    """
    Build the LangGraph customer-node adapter around the existing RAG agent.
    """

    def customer_runner(
            customer_message: str,
            customer_history: Sequence[dict[str, str]],
    ) -> str:
        history_messages = customer_history_to_messages(
            customer_history
        )

        response_stream = stream_chat(
            user_message=customer_message,
            history=history_messages,
            chat_model=chat_model,
        )

        response_text = _consume_chat_stream(response_stream)

        if response_text:
            return response_text

        return (
            "I'm sorry, but I could not generate a response. "
            "Please try again."
        )

    return customer_runner


def _operation_result_to_dict(
        result: object,
        *,
        reservation_id: str,
) -> dict[str, Any]:
    """
    Convert a repository result object into checkpoint-safe workflow data.
    """
    if is_dataclass(result):
        payload = asdict(result)

    elif isinstance(result, Mapping):
        payload = {
            str(key): value
            for key, value in result.items()
        }

    else:
        payload = {
            "message": str(result),
        }

    payload["reservation_id"] = reservation_id
    payload["success"] = bool(payload.get("success", False, ))
    payload["message"] = (_clean_text(payload.get("message"))
                          or (
                              "Administrator operation completed."
                              if payload["success"]
                              else "Administrator operation failed."
                          ))

    return payload


def _reservation_is_approved(
        reservation_id: str,
) -> bool:
    """Confirm final approval using the business database as source of truth."""
    reservation = get_reservation(reservation_id)

    return bool(reservation and reservation["status"] == ReservationStatus.APPROVED)


def execute_admin_decision(
        reservation_id: str,
        decision: AdminDecision,
) -> dict[str, Any]:
    """
    Execute single deterministic administrator decision.
    """
    action = decision["action"]
    admin_comment = _clean_text(decision.get("admin_comment"))

    if action == AdminDecisionAction.APPROVE.value:
        space_code = decision.get("space_code")

        if space_code:
            result = approve_reservation(
                reservation_id=reservation_id,
                space_code=space_code,
                admin_comment=admin_comment,
            )

        else:
            result = approve_reservation_with_auto_assignment(
                reservation_id=reservation_id,
                preferred_zones=decision.get("preferred_zones", [],),
                excluded_levels=decision.get("excluded_levels", [],),
                admin_comment=admin_comment,
            )

        return _operation_result_to_dict(result, reservation_id=reservation_id,)

    if action == AdminDecisionAction.REJECT.value:
        result = reject_reservation(reservation_id=reservation_id, admin_comment=admin_comment,)

        return _operation_result_to_dict(result, reservation_id=reservation_id,)

    return {
        "success": False,
        "reservation_id": reservation_id,
        "message": f"Unsupported administrator action: {action}.",
    }


def _recording_result_to_dict(
        result: object,
        *,
        reservation_id: str,
) -> dict[str, Any]:
    """
    Convert Stage 3 ReservationRecordingResult into graph-state data.

    ``ReservationRecordingResult`` is a dataclass, but this function remains
    defensive so a future MCP implementation can return a mapping instead.
    """
    if is_dataclass(result):
        payload = asdict(result)

    elif isinstance(result, Mapping):
        payload = {
            str(key): value
            for key, value in result.items()
        }

    else:
        payload = {"message": str(result), }

    payload["reservation_id"] = str(payload.get("reservation_id") or reservation_id)

    payload["success"] = bool(payload.get("success", False, ))

    payload["message"] = (_clean_text(payload.get("message"))
                          or (
                              "MCP approval record stored."
                              if payload["success"]
                              else "MCP approval record was not stored."
                          ))

    return payload


def record_approved_reservation(
        reservation_id: str,
) -> dict[str, Any]:
    """
    Store one approved reservation through the MCP processing agent.
    """
    results = process_approved_reservations([reservation_id])

    if not results:
        return {
            "success": False,
            "reservation_id": reservation_id,
            "message": "MCP processor returned no recording result.",
        }

    if len(results) != 1:
        return {
            "success": False,
            "reservation_id": reservation_id,
            "message": (
                "MCP processor returned an unexpected number of "
                f"results: {len(results)}."
            ),
        }

    return _recording_result_to_dict(
        results[0],
        reservation_id=reservation_id,
    )
