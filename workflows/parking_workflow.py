"""
Persistent LangGraph reservation workflow.

Graph structure:
    START
      ↓
    user_interaction_node
      ↓
    administrator_approval_node
      ↓
    data_recording_node
      ↓
    END

The customer node invokes the existing RAG agent.

When a reservation is created, the graph moves to the administrator approval
node and pauses with LangGraph interrupt(). The paused state is stored in the
LangGraph SQLite checkpoint database under the same thread_id stored in:
    reservations.reservation_id
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

from langchain_core.runnables import RunnableConfig, Runnable
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from config.settings import LANGGRAPH_CHECKPOINT_DB_PATH
from workflows.component_adapters import make_customer_runner, execute_admin_decision, record_approved_reservation
from workflows.identifiers import normalize_workflow_thread_id, WorkflowIdentifierError
from workflows.runtime_context import (
    WorkflowRuntimeError,
    reservation_workflow_runtime,
)
from workflows.state import (
    AdminDecision,
    ParkingWorkflowState, AdminDecisionAction,
)

CustomerInteractionRunner = Callable[
    [str, Sequence[dict[str, str]]],
    str,
]

AdminActionExecutor = Callable[
    [str, AdminDecision],
    Mapping[str, Any],
]

RecordingProcessor = Callable[
    [str],
    Mapping[str, Any],
]


def workflow_config(reservation_id: str) -> RunnableConfig:
    """
    Build LangGraph config for one reservation lifecycle.
    """
    return {
        "configurable": {
            "thread_id": normalize_workflow_thread_id(reservation_id),
        }
    }


def _reservation_id_from_config(
        config: RunnableConfig | None,
) -> str:
    """Read the active reservation ID from LangGraph configuration."""
    if config is None:
        raise WorkflowRuntimeError(
            "LangGraph workflow configuration is missing."
        )

    configurable = config.get("configurable", {})

    if not isinstance(configurable, Mapping):
        raise WorkflowRuntimeError("LangGraph workflow configuration is invalid.")

    try:
        return normalize_workflow_thread_id(configurable.get("thread_id"))
    except WorkflowIdentifierError as exc:
        raise WorkflowRuntimeError("Reservation workflow ID is missing.") from exc


def _as_clean_text(
        value: object,
        *,
        field_name: str,
        required: bool = False,
) -> str:
    """Normalize dashboard-supplied text values."""
    normalized = str(value or "").strip()

    if required and not normalized:
        raise ValueError(f"{field_name} is required.")

    return normalized


def _as_clean_string_list(
        value: object,
        *,
        field_name: str,
) -> list[str]:
    """Normalize dashboard-supplied List values."""
    if value is None:
        return []

    if not isinstance(value, list):
        raise ValueError(f"{field_name} must be a list.")

    normalized_values: list[str] = []
    for raw_item in value:
        item = str(raw_item).strip()
        if item and item not in normalized_values:
            normalized_values.append(item)

    return normalized_values


def _serialize_value(
        value: object,
) -> Any:
    """
    Convert values to SQLite-checkpoint-safe primitives.

    LangGraph persists workflow state in SQLite. Production dependencies should
    already return primitive values, dictionaries, and lists, but this helper
    keeps checkpoint state safe if an adapter returns Path or custom objects.
    """
    if value is None or isinstance(
            value,
            (str, int, float, bool),
    ):
        return value

    if isinstance(value, Path):
        return str(value)

    if isinstance(value, Mapping):
        return {
            str(key): _serialize_value(item)
            for key, item in value.items()
        }

    if isinstance(value, Sequence) and not isinstance(
            value,
            (str, bytes, bytearray),
    ):
        return [
            _serialize_value(item)
            for item in value
        ]

    return str(value)


def _serialize_mapping(
        value: Mapping[str, Any],
) -> dict[str, Any]:
    """Convert an adapter result into a checkpoint-safe dictionary."""
    return {
        str(key): _serialize_value(item)
        for key, item in value.items()
    }


def normalize_admin_decision(
        value: object,
) -> AdminDecision:
    """
    Validate and normalize the admin decision returned by interrupt().
    """
    if not isinstance(value, Mapping):
        raise ValueError("Administrator decision must be an object.")

    action_text = _as_clean_text(
        value.get("action"),
        field_name="Administrator action",
        required=True,
    )

    try:
        action = AdminDecisionAction(action_text)
    except ValueError as exc:
        allowed_actions = (
            f"{AdminDecisionAction.APPROVE.value}, "
            f"{AdminDecisionAction.REJECT.value}"
        )
        raise ValueError(
            "Administrator action must be one of: "
            f"{allowed_actions}."
        ) from exc

    admin_comment = _as_clean_text(
        value.get("admin_comment"),
        field_name="Administrator comment",
    )

    decision: AdminDecision = {
        "action": action.value,
        "admin_comment": admin_comment,
    }

    if action == AdminDecisionAction.APPROVE:
        raw_space_code = value.get("space_code")

        if raw_space_code is not None:
            decision["space_code"] = _as_clean_text(
                raw_space_code,
                field_name="Parking space code",
                required=True,
            )

        else:
            decision["preferred_zones"] = _as_clean_string_list(
                value.get("preferred_zones"),
                field_name="Preferred zones",
            )

            decision["excluded_levels"] = _as_clean_string_list(
                value.get("excluded_levels"),
                field_name="Excluded levels",
            )

    elif action == AdminDecisionAction.REJECT:
        decision["admin_comment"] = _as_clean_text(
            value.get("admin_comment"),
            field_name="Rejection reason",
            required=True,
        )

    return decision


def _make_user_interaction_node(
        customer_runner: CustomerInteractionRunner,
):
    """
    Create the RAG/chatbot workflow node.

    The node activates the reservation runtime context around the customer RAG
    agent call. If the RAG agent invokes create_reservation, the SQL tool reads
    the active LangGraph thread ID from this context and stores it in SQLite.
    """

    def user_interaction_node(
            state: ParkingWorkflowState,
            config: RunnableConfig,
    ) -> dict[str, Any]:
        customer_message = _as_clean_text(
            state.get("customer_message"),
            field_name="Customer message",
            required=True,
        )

        customer_history = state.get(
            "customer_history",
            [],
        )

        if not isinstance(customer_history, list):
            return {
                "workflow_status": "customer_interaction_failed",
                "error_message": "Customer history must be a list.",
            }

        reservation_id = _reservation_id_from_config(config)

        try:
            with reservation_workflow_runtime(reservation_id) as runtime:
                customer_response = customer_runner(
                    customer_message,
                    customer_history,
                )

            updates: dict[str, Any] = {
                "customer_response": str(customer_response),
                "workflow_status": "customer_interaction_completed",
                "error_message": "",
            }

            if runtime.reservation_created:
                updates["reservation_id"] = runtime.reservation_id
                updates["workflow_status"] = "awaiting_admin_confirmation"

            return updates

        except Exception as exc:
            return {
                "workflow_status": "customer_interaction_failed",
                "error_message": f"Customer interaction failed: {exc}",
            }

    return user_interaction_node


def _make_administrator_approval_node(
        admin_action_executor: AdminActionExecutor,
):
    """
    Create the human-confirmation graph node.
    """

    def administrator_approval_node(
            state: ParkingWorkflowState,
    ) -> dict[str, Any]:
        reservation_id = _as_clean_text(
            state.get("reservation_id"),
            field_name="Reservation ID",
            required=True,
        )

        raw_decision = interrupt(
            {
                "type": "admin_confirmation_required",
                "reservation_id": reservation_id,
                "reservation_reference": (reservation_id[:8].upper()),
                "message": (
                    "Reservation is awaiting authenticated "
                    "administrator confirmation."
                ),
            }
        )

        try:
            decision = normalize_admin_decision(raw_decision)

            raw_result = admin_action_executor(
                reservation_id,
                decision,
            )

            approval_result = _serialize_mapping(raw_result)
            success = bool(approval_result.get("success", False))

            if (
                    decision["action"] == AdminDecisionAction.APPROVE.value
                    and success
            ):
                return {
                    "admin_decision": decision,
                    "approval_result": approval_result,
                    "workflow_status": "approved",
                    "error_message": "",
                }

            if (
                    decision["action"] == AdminDecisionAction.REJECT.value
                    and success
            ):
                return {
                    "admin_decision": decision,
                    "approval_result": approval_result,
                    "workflow_status": "rejected",
                    "error_message": "",
                }

            return {
                "admin_decision": decision,
                "approval_result": approval_result,
                "workflow_status": "approval_failed",
                "error_message": str(approval_result.get("message", "Administrator operation failed.", )),
            }

        except Exception as exc:
            return {
                "approval_result": {
                    "success": False,
                    "message": str(exc),
                },
                "workflow_status": "approval_failed",
                "error_message": "Administrator approval processing failed: " f"{exc}",
            }

    return administrator_approval_node


def _make_data_recording_node(
        recording_processor: RecordingProcessor,
):
    """
    Create the deterministic MCP data-recording graph node.

    This node is reachable only after a successful approval result.
    """

    def data_recording_node(
            state: ParkingWorkflowState,
    ) -> dict[str, Any]:
        reservation_id = _as_clean_text(
            state.get("reservation_id"),
            field_name="Reservation ID",
            required=True,
        )

        try:
            raw_result = recording_processor(
                reservation_id
            )

            recording_result = _serialize_mapping(
                raw_result
            )

            success = bool(
                recording_result.get("success", False)
            )

            return {
                "recording_result": recording_result,
                "workflow_status": (
                    "recording_completed"
                    if success
                    else "recording_failed"
                ),
                "error_message": (
                    ""
                    if success
                    else str(
                        recording_result.get(
                            "message",
                            "MCP approval record was not stored.",
                        )
                    )
                ),
            }

        except Exception as exc:
            return {
                "recording_result": {
                    "success": False,
                    "message": str(exc),
                },
                "workflow_status": "recording_failed",
                "error_message": (
                    "MCP data recording failed: "
                    f"{exc}"
                ),
            }

    return data_recording_node


def _route_after_user_interaction(
        state: ParkingWorkflowState,
) -> str:
    """Continue only when customer interaction created a reservation."""
    if (
            state.get("reservation_id")
            and state.get("workflow_status")
            == "awaiting_admin_confirmation"
    ):
        return "administrator_approval"

    return END


def _route_after_administrator_approval(
        state: ParkingWorkflowState,
) -> str:
    """Record only successfully approved reservations."""
    if state.get("workflow_status") == "approved":
        return "data_recording"

    return END


def build_workflow(
        *,
        customer_runner: CustomerInteractionRunner,
        admin_action_executor: AdminActionExecutor,
        recording_processor: RecordingProcessor,
        checkpointer: BaseCheckpointSaver,
):
    """
    Build the one LangGraph containing all required business nodes.

    The caller supplies adapters for the existing RAG, SQL/HITL, and MCP
    components. This keeps orchestration independent from UI and test code.
    """
    workflow = StateGraph(ParkingWorkflowState)

    workflow.add_node(
        "user_interaction",
        _make_user_interaction_node(customer_runner),
    )

    workflow.add_node(
        "administrator_approval",
        _make_administrator_approval_node(admin_action_executor),
    )

    workflow.add_node(
        "data_recording",
        _make_data_recording_node(recording_processor),
    )

    workflow.add_edge(
        START,
        "user_interaction",
    )

    workflow.add_conditional_edges(
        "user_interaction",
        _route_after_user_interaction,
    )

    workflow.add_conditional_edges(
        "administrator_approval",
        _route_after_administrator_approval,
    )

    workflow.add_edge(
        "data_recording",
        END,
    )

    return workflow.compile(
        checkpointer=checkpointer,
    )


def build_parking_workflow(
        chat_model: Runnable[Any, Any],
) -> Any:
    """
    Build the production LangGraph workflow.

    The workflow uses the persistent SQLite checkpointer configured through:
        LANGGRAPH_CHECKPOINT_DB_PATH

    The caller provides the already initialized customer chat model. This keeps
    OpenAI model construction in the app/bootstrap layer and makes the graph
    straightforward to test with fake runners elsewhere.
    """
    return build_workflow(
        customer_runner=make_customer_runner(chat_model),
        admin_action_executor=execute_admin_decision,
        recording_processor=record_approved_reservation,
        checkpointer=get_persistent_checkpointer(),
    )


@lru_cache(maxsize=1)
def get_persistent_checkpointer() -> SqliteSaver:
    """
    Return the process-level SQLite LangGraph checkpointer.

    The connection remains open while the Streamlit process runs, allowing
    customer workflows to pause and resume after browser refreshes or later
    administrator decisions.
    """
    checkpoint_path = LANGGRAPH_CHECKPOINT_DB_PATH
    checkpoint_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    connection = sqlite3.connect(
        str(checkpoint_path),
        check_same_thread=False,
    )

    return SqliteSaver(connection)


def start_customer_workflow(
        workflow: Any,
        *,
        reservation_id: str,
        customer_message: str,
        customer_history: Sequence[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """
    Start or continue customer interaction for a workflow thread.
    """
    return workflow.invoke(
        {
            "customer_message": customer_message,
            "customer_history": list(
                customer_history or []
            ),
        },
        config=workflow_config(reservation_id),
    )


def resume_admin_workflow(
        workflow: Any,
        *,
        reservation_id: str,
        admin_decision: AdminDecision,
) -> dict[str, Any]:
    """ Resume one paused reservation workflow after authenticated admin action. """
    return workflow.invoke(
        Command(resume=admin_decision),
        config=workflow_config(reservation_id),
    )
