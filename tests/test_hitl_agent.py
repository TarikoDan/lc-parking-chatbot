"""
Unit tests for the HITL admin agent.

These tests do not require OpenAI credentials or a real database.
They verify that the LLM can inspect data and stage proposals, but cannot
directly execute database-writing approval or rejection operations.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest
from pydantic import ValidationError

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from agents import hitl_agent


def _tool_message(
    name: str,
    args: dict,
    tool_call_id: str = "call_test",
) -> AIMessage:
    """Create an AI message containing one LangChain-compatible tool call."""
    return AIMessage(
        content="",
        tool_calls=[
            {
                "name": name,
                "args": args,
                "id": tool_call_id,
                "type": "tool_call",
            }
        ],
    )


class SequenceModel:
    """
    Small deterministic model fake.

    Each invoke() call returns the next configured AIMessage.
    """

    def __init__(self, responses: list[AIMessage]):
        self.responses = responses
        self.calls: list[list] = []

    def invoke(self, messages):
        self.calls.append(list(messages))

        response_index = min(
            len(self.calls) - 1,
            len(self.responses) - 1,
        )

        return self.responses[response_index]


class FakeChatModel:
    """Fake raw chat model used to verify tool binding."""

    def __init__(self):
        self.bound_tools = None

    def bind_tools(self, tools):
        self.bound_tools = tools
        return self


# =============================================================================
# BatchActionProposal validation
# =============================================================================
class TestBatchActionProposal:
    def test_approval_normalizes_ids_zones_and_levels(self):
        reservation_id = str(uuid4())

        proposal = hitl_agent.BatchActionProposal(
            action="bulk_approve",
            reservation_ids=[
                reservation_id.upper(),
                reservation_id,
            ],
            preferred_zones=[" c ", "A", "C"],
            excluded_levels=[" 1 ", "1"],
            admin_comment="Approved by LC Parking.",
        )

        assert proposal.reservation_ids == [reservation_id]
        assert proposal.preferred_zones == ["C", "A"]
        assert proposal.excluded_levels == ["1"]

    def test_invalid_reservation_id_is_rejected(self):
        with pytest.raises(ValidationError):
            hitl_agent.BatchActionProposal(
                action="bulk_approve",
                reservation_ids=["not-a-valid-uuid"],
            )

    def test_bulk_rejection_requires_customer_facing_reason(self):
        with pytest.raises(ValidationError, match="admin_comment"):
            hitl_agent.BatchActionProposal(
                action="bulk_reject",
                reservation_ids=[str(uuid4())],
                admin_comment="   ",
            )

    def test_bulk_rejection_tool_arguments(self):
        reservation_id = str(uuid4())

        proposal = hitl_agent.BatchActionProposal(
            action="bulk_reject",
            reservation_ids=[reservation_id],
            admin_comment="Parking will open later on this date.",
        )

        assert proposal.display_action == "Reject reservations"

        assert proposal.tool_kwargs() == {
            "reservation_ids": [reservation_id],
            "admin_comment": (
                "Parking will open later on this date."
            ),
        }

    def test_bulk_approval_tool_arguments(self):
        reservation_id = str(uuid4())

        proposal = hitl_agent.BatchActionProposal(
            action="bulk_approve",
            reservation_ids=[reservation_id],
            preferred_zones=["C", "A"],
            excluded_levels=["1"],
            admin_comment="Approved by LC Parking.",
        )

        assert proposal.display_action == "Approve reservations"

        assert proposal.tool_kwargs() == {
            "reservation_ids": [reservation_id],
            "preferred_zones": "C,A",
            "excluded_levels": "1",
            "admin_comment": "Approved by LC Parking.",
        }


# =============================================================================
# Tool exposure and model binding
# =============================================================================
class TestHitlToolSafety:
    def test_hitl_tools_include_only_read_and_proposal_tools(self):
        tool_names = {
            tool.name
            for tool in hitl_agent.HITL_TOOLS
        }

        assert tool_names == {
            "get_pending_reservations",
            "get_capacity_summary",
            "get_reservation_details",
            "get_available_spaces_for_reservation",
            "propose_bulk_approval",
            "propose_bulk_rejection",
        }

    def test_direct_database_writing_tools_are_not_exposed_to_llm(self):
        tool_names = {
            tool.name
            for tool in hitl_agent.HITL_TOOLS
        }

        forbidden_tools = {
            "approve_reservation",
            "reject_reservation",
            "bulk_approve_pending_reservations",
            "bulk_reject_pending_reservations",
            "write_file",
        }

        assert tool_names.isdisjoint(forbidden_tools)

    def test_build_hitl_model_binds_only_hitl_tools(
        self,
        monkeypatch,
    ):
        fake_model = FakeChatModel()

        monkeypatch.setattr(
            hitl_agent,
            "init_chat_model",
            lambda *args, **kwargs: fake_model,
        )

        result = hitl_agent.build_hitl_model()

        assert result is fake_model

        bound_names = {
            tool.name
            for tool in fake_model.bound_tools
        }

        expected_names = {
            tool.name
            for tool in hitl_agent.HITL_TOOLS
        }

        assert bound_names == expected_names

    def test_uses_shared_max_agent_iterations_environment_setting(self):
        expected = int(
            os.getenv("MAX_AGENT_ITERATIONS", "5")
        )

        assert hitl_agent.MAX_AGENT_ITERATIONS == expected


# =============================================================================
# Proposal capture
# =============================================================================
class TestProposalCapture:
    def test_approval_proposal_is_captured_without_execution(
        self,
        monkeypatch,
    ):
        reservation_id = str(uuid4())

        def unexpected_invoke(*args, **kwargs):
            raise AssertionError(
                "Proposal tools must never be invoked directly."
            )

        monkeypatch.setattr(
            type(hitl_agent.propose_bulk_approval),
            "invoke",
            unexpected_invoke,
        )

        tool_messages, proposal = hitl_agent._execute_tool_calls(
            ai_message=_tool_message(
                name="propose_bulk_approval",
                args={
                    "reservation_ids": [reservation_id],
                    "preferred_zones": ["c"],
                    "excluded_levels": ["1"],
                    "admin_comment": "Approved by LC Parking.",
                },
            ),
            existing_proposal=None,
        )

        assert len(tool_messages) == 1
        assert "has NOT been applied" in tool_messages[0].content

        assert proposal is not None
        assert proposal.action == "bulk_approve"
        assert proposal.reservation_ids == [reservation_id]
        assert proposal.preferred_zones == ["C"]
        assert proposal.excluded_levels == ["1"]

    def test_invalid_rejection_proposal_is_not_staged(self):
        reservation_id = str(uuid4())

        tool_messages, proposal = hitl_agent._execute_tool_calls(
            ai_message=_tool_message(
                name="propose_bulk_rejection",
                args={
                    "reservation_ids": [reservation_id],
                    "admin_comment": "   ",
                },
            ),
            existing_proposal=None,
        )

        assert proposal is None
        assert len(tool_messages) == 1
        assert "Unable to stage proposal" in tool_messages[0].content

    def test_second_proposal_is_not_allowed_in_same_request(self):
        first_id = str(uuid4())
        second_id = str(uuid4())

        existing_proposal = hitl_agent.BatchActionProposal(
            action="bulk_approve",
            reservation_ids=[first_id],
        )

        tool_messages, proposal = hitl_agent._execute_tool_calls(
            ai_message=_tool_message(
                name="propose_bulk_rejection",
                args={
                    "reservation_ids": [second_id],
                    "admin_comment": "Parking is unavailable.",
                },
            ),
            existing_proposal=existing_proposal,
        )

        assert proposal == existing_proposal
        assert "Only one batch operation" in tool_messages[0].content


# =============================================================================
# Agent execution loop
# =============================================================================
class TestRunAdminAssistant:
    def test_admin_prompt_is_sent_with_current_datetime(self):
        model = SequenceModel(
            [
                AIMessage(
                    content="There are 3 pending reservations today.",
                )
            ]
        )

        result, history = hitl_agent.run_admin_assistant(
            instruction="Show pending reservations for today.",
            current_datetime=(
                "2026-08-14 10:35 EEST (Europe/Kyiv)"
            ),
            hitl_model=model,
        )

        assert result.proposal is None
        assert result.content == (
            "There are 3 pending reservations today."
        )

        first_request = model.calls[0]

        assert isinstance(first_request[0], SystemMessage)
        assert (
            "2026-08-14 10:35 EEST (Europe/Kyiv)"
            in first_request[0].content
        )

        assert isinstance(history[0], HumanMessage)
        assert history[0].content == (
            "Show pending reservations for today."
        )

        assert isinstance(history[1], AIMessage)
        assert history[1].content == result.content

    def test_agent_stages_proposal_but_does_not_apply_it(self):
        reservation_id = str(uuid4())

        model = SequenceModel(
            [
                _tool_message(
                    name="propose_bulk_approval",
                    args={
                        "reservation_ids": [reservation_id],
                        "preferred_zones": ["C"],
                        "excluded_levels": [],
                        "admin_comment": "Approved by LC Parking.",
                    },
                ),
                AIMessage(
                    content="I prepared the approval proposal.",
                ),
            ]
        )

        result, history = hitl_agent.run_admin_assistant(
            instruction=(
                "Approve all pending EV reservations tomorrow "
                "and prefer Zone C."
            ),
            current_datetime=(
                "2026-08-14 10:35 EEST (Europe/Kyiv)"
            ),
            hitl_model=model,
        )

        assert result.proposal is not None
        assert result.proposal.action == "bulk_approve"
        assert result.proposal.reservation_ids == [reservation_id]

        assert (
            hitl_agent.FINAL_CONFIRMATION_MESSAGE
            in result.content
        )

        assert len(history) == 2
        assert isinstance(history[0], HumanMessage)
        assert isinstance(history[1], AIMessage)

    def test_unknown_tool_is_handled_without_crashing(self):
        model = SequenceModel(
            [
                _tool_message(
                    name="unknown_tool",
                    args={},
                ),
                AIMessage(
                    content="That tool is unavailable.",
                ),
            ]
        )

        result, _ = hitl_agent.run_admin_assistant(
            instruction="Do something unsupported.",
            current_datetime="2026-08-14 10:35 EEST",
            hitl_model=model,
        )

        assert result.proposal is None
        assert result.content == "That tool is unavailable."

    def test_iteration_limit_returns_safe_fallback(
        self,
        monkeypatch,
    ):
        monkeypatch.setattr(
            hitl_agent,
            "MAX_AGENT_ITERATIONS",
            2,
        )

        reservation_id = str(uuid4())

        repeated_tool_call = _tool_message(
            name="propose_bulk_approval",
            args={
                "reservation_ids": [reservation_id],
                "preferred_zones": [],
                "excluded_levels": [],
                "admin_comment": "",
            },
        )

        model = SequenceModel(
            [
                repeated_tool_call,
                repeated_tool_call,
            ]
        )

        result, history = hitl_agent.run_admin_assistant(
            instruction="Keep trying forever.",
            current_datetime="2026-08-14 10:35 EEST",
            hitl_model=model,
        )

        assert result.proposal is None
        assert "allowed processing steps" in result.content
        assert len(model.calls) == 2

        assert len(history) == 2
        assert isinstance(history[0], HumanMessage)
        assert isinstance(history[1], AIMessage)