"""
Runtime context shared between the LangGraph nodes.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Iterator

from workflows.identifiers import (
    normalize_workflow_thread_id,
)


class WorkflowRuntimeError(RuntimeError):
    """Raised when reservation creation occurs outside workflow runtime."""


class ReservationAlreadyCreatedError(WorkflowRuntimeError):
    """
    Raised when a workflow attempts to create more than one reservation.

    One workflow thread owns exactly one reservation lifecycle. The Chat page
    creates a fresh reservation/workflow ID after successful creation.
    """


@dataclass
class ReservationWorkflowRuntime:
    """
    Runtime data for one reservation workflow.
    """

    reservation_id: str
    reservation_created: bool = False


_active_workflow_runtime: ContextVar[
    ReservationWorkflowRuntime | None
    ] = ContextVar(
    "active_reservation_workflow_runtime",
    default=None,
)


@contextmanager
def reservation_workflow_runtime(
        reservation_id: str,
) -> Iterator[ReservationWorkflowRuntime]:
    """
    Activate runtime context for one customer workflow invocation.
    """
    runtime = ReservationWorkflowRuntime(
        reservation_id=normalize_workflow_thread_id(reservation_id),
    )

    token = _active_workflow_runtime.set(runtime)

    try:
        yield runtime
    finally:
        _active_workflow_runtime.reset(token)


def get_active_reservation_id() -> str:
    """
    Return the reservation ID owned by the active workflow.
    """
    runtime = _active_workflow_runtime.get()

    if runtime is None:
        raise WorkflowRuntimeError(
            "Reservation creation requires an active reservation workflow."
        )

    if runtime.reservation_created:
        raise ReservationAlreadyCreatedError(
            "A reservation was already created in this workflow."
        )

    return runtime.reservation_id


def register_created_reservation(
        reservation_id: str,
) -> None:
    """
    Attach a successfully created reservation to the active workflow runtime.
    """
    runtime = _active_workflow_runtime.get()

    if runtime is None:
        raise WorkflowRuntimeError(
            "Cannot register a reservation without an active workflow."
        )

    normalized_reservation_id = str(reservation_id).strip()

    if not normalized_reservation_id:
        raise WorkflowRuntimeError(
            "Created reservation ID must not be empty."
        )

    if normalized_reservation_id != runtime.reservation_id:
        raise WorkflowRuntimeError(
            "The created reservation does not belong to the active workflow."
        )

    if runtime.reservation_created:
        raise ReservationAlreadyCreatedError(
            "A reservation was already created in this workflow."
        )

    runtime.reservation_created = True
