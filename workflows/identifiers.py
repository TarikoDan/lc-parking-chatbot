"""
Shared identifiers used by the LangGraph workflow.
"""

from __future__ import annotations


class WorkflowIdentifierError(ValueError):
    """Raised when a workflow identifier is missing or invalid."""


def normalize_workflow_thread_id(
    value: object,
) -> str:
    """
    Validate and normalize an opaque LangGraph workflow thread ID.
    """
    if value is None:
        raise WorkflowIdentifierError("LangGraph workflow thread_id is required.")

    normalized = str(value).strip()

    if not normalized:
        raise WorkflowIdentifierError("LangGraph workflow thread_id must not be empty.")

    return normalized