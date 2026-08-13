"""
LangGraph workflow tests.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from config.settings import ReservationStatus, SpaceType
from db import models as db_models
from db.repositories import (
    create_pending_reservation,
    get_reservation,
)
from db.seed import seed_all
from utils.time_utils import parking_now
from workflows.component_adapters import execute_admin_decision
from workflows.parking_workflow import (
    build_workflow,
    workflow_config, build_parking_workflow, resume_admin_workflow,
)
from workflows.runtime_context import (
    get_active_reservation_id,
    register_created_reservation,
)


@pytest.fixture(autouse=True)
def initialized_database(tmp_path, monkeypatch):
    """Create one fresh business database per workflow test."""
    database_path = tmp_path / "parking_workflow_test.db"

    monkeypatch.setattr(
        db_models,
        "DB_PATH",
        str(database_path),
    )

    db_models.init_db()
    seed_all()

    yield database_path


def _future_interval() -> tuple[str, str]:
    """Return a valid two-hour reservation interval in the future."""
    start = parking_now().replace(
        tzinfo=None,
        microsecond=0,
    ) + timedelta(days=3)

    end = start + timedelta(hours=2)

    return (
        start.isoformat(timespec="seconds"),
        end.isoformat(timespec="seconds"),
    )


class FakeCustomerRunner:
    """
    Deterministic stand-in for the real RAG customer agent.

    It creates a reservation using the active LangGraph runtime context,
    matching how the real create_reservation SQL tool will behave.
    """

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(
            self,
            customer_message: str,
            customer_history: list[dict[str, str]],
    ) -> str:
        self.calls.append(customer_message)

        start_datetime, end_datetime = _future_interval()

        reservation_id = get_active_reservation_id()

        create_pending_reservation(
            reservation_id=reservation_id,
            first_name="Olena",
            last_name="Petrenko",
            car_number="AA1234BB",
            space_type=SpaceType.STANDARD,
            start_datetime=start_datetime,
            end_datetime=end_datetime,
        )

        register_created_reservation(reservation_id)

        return (
            "Your reservation request was created and is pending "
            "administrator approval."
        )


class FakeAdminActionExecutor:
    """Deterministic approval/rejection adapter for graph routing tests."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def __call__(
            self,
            reservation_id: str,
            decision: dict[str, Any],
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "reservation_id": reservation_id,
                "decision": decision,
            }
        )

        if decision["action"] == "reject":
            return {
                "success": True,
                "message": "Reservation rejected.",
                "reservation_id": None,
            }

        return {
            "success": True,
            "message": "Reservation approved.",
            "reservation_id": reservation_id,
        }


class FakeRecordingProcessor:
    """In-memory stand-in for the Stage 3 MCP processing agent."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(
            self,
            reservation_id: str,
    ) -> dict[str, Any]:
        self.calls.append(reservation_id)

        return {
            "reservation_id": reservation_id,
            "success": True,
            "message": "Fake MCP record stored.",
        }


def _build_test_workflow():
    customer_runner = FakeCustomerRunner()
    admin_executor = FakeAdminActionExecutor()
    recording_processor = FakeRecordingProcessor()

    workflow = build_workflow(
        customer_runner=customer_runner,
        admin_action_executor=admin_executor,
        recording_processor=recording_processor,
        checkpointer=MemorySaver(),
    )

    return (
        workflow,
        customer_runner,
        admin_executor,
        recording_processor,
    )


def _first_space_code(
        space_type: str,
) -> str:
    """Return one seeded parking-space code for integration testing."""
    with db_models.get_connection() as conn:
        row = conn.execute(
            """
            SELECT space_code
            FROM parking_spaces
            WHERE space_type = ?
            ORDER BY level, zone, space_code
            LIMIT 1
            """,
            (space_type,),
        ).fetchone()

    assert row is not None
    return str(row["space_code"])


class TestParkingWorkflow:
    def test_approval_runs_before_recording_node(
            self,
    ):
        """
        Verify orchestration with real deterministic SQL approval.
        """
        customer_runner = FakeCustomerRunner()
        recording_processor = FakeRecordingProcessor()

        workflow = build_workflow(
            customer_runner=customer_runner,
            admin_action_executor=execute_admin_decision,
            recording_processor=recording_processor,
            checkpointer=MemorySaver(),
        )

        config = workflow_config(str(uuid4()))
        initial_result = workflow.invoke(
            {
                "customer_message": "Please reserve a Standard space.",
                "customer_history": [],
            },
            config=config,
        )
        assert "__interrupt__" in initial_result

        paused_state = workflow.get_state(config)
        reservation_id = paused_state.values["reservation_id"]
        reservation_before = get_reservation(reservation_id)
        assert reservation_before is not None
        assert reservation_before["status"] == ReservationStatus.PENDING
        standard_space_code = _first_space_code(SpaceType.STANDARD)
        final_result = workflow.invoke(
            Command(
                resume={
                    "action": "approve",
                    "space_code": standard_space_code,
                    "admin_comment": "Approved through the workflow.",
                }
            ),
            config=config,
        )
        assert final_result["workflow_status"] == "recording_completed"

        reservation_after = get_reservation(reservation_id)
        assert reservation_after is not None
        assert reservation_after["status"] == ReservationStatus.APPROVED
        assert reservation_after["assigned_space_code"] == standard_space_code
        assert reservation_after["admin_comment"] == "Approved through the workflow."
        assert recording_processor.calls == [reservation_id]
        assert final_result["recording_result"]["success"] is True
        assert final_result["recording_result"]["reservation_id"] == reservation_id


    def test_approval_flow_pauses_then_records_after_resume(
            self,
    ):
        (
            workflow,
            customer_runner,
            admin_executor,
            recording_processor,
        ) = _build_test_workflow()

        config = workflow_config(str(uuid4()))

        initial_result = workflow.invoke(
            {
                "customer_message": (
                    "Reserve a Standard space tomorrow."
                ),
                "customer_history": [],
            },
            config=config,
        )

        assert "__interrupt__" in initial_result
        assert len(customer_runner.calls) == 1

        paused_state = workflow.get_state(config)

        reservation_id = paused_state.values["reservation_id"]

        assert paused_state.values["workflow_status"] == "awaiting_admin_confirmation"

        reservation = get_reservation(reservation_id)

        assert reservation is not None
        assert reservation["status"] == ReservationStatus.PENDING

        final_result = workflow.invoke(
            Command(
                resume={
                    "action": "approve",
                    "space_code": "0-A-01-s",
                    "admin_comment": "Approved by administrator.",
                }
            ),
            config=config,
        )

        assert final_result["workflow_status"] == (
            "recording_completed"
        )

        assert len(admin_executor.calls) == 1
        assert admin_executor.calls[0]["reservation_id"] == reservation_id
        assert recording_processor.calls == [reservation_id]
        assert final_result["reservation_id"] == reservation_id
        assert final_result["recording_result"]["success"] is True

    def test_rejection_resumes_workflow_without_mcp_recording(
            self,
    ):
        (
            workflow,
            _customer_runner,
            admin_executor,
            recording_processor,
        ) = _build_test_workflow()

        config = workflow_config(str(uuid4()))

        workflow.invoke(
            {
                "customer_message": "Reserve a space.",
                "customer_history": [],
            },
            config=config,
        )

        paused_state = workflow.get_state(config)
        reservation_id = paused_state.values["reservation_id"]

        final_result = workflow.invoke(
            Command(
                resume={
                    "action": "reject",
                    "admin_comment": "The requested period is unavailable.",
                }
            ),
            config=config,
        )

        assert final_result["workflow_status"] == "rejected"
        assert final_result["reservation_id"] == reservation_id
        assert final_result["approval_result"]["success"] is True
        assert len(admin_executor.calls) == 1
        assert admin_executor.calls[0]["reservation_id"] == reservation_id
        assert "recording_result" not in final_result
        assert recording_processor.calls == []


class TestProductionWorkflowFactory:
    def test_production_workflow_compiles_with_real_adapters(
            self,
            monkeypatch,
    ):
        """ Verify all real adapter imports and graph wiring work. """
        monkeypatch.setattr(
            "workflows.parking_workflow.get_persistent_checkpointer",
            lambda: MemorySaver(),
        )

        class PlaceholderChatModel:
            """Only required because no customer node is invoked here."""

        workflow = build_parking_workflow(PlaceholderChatModel())

        assert workflow is not None
