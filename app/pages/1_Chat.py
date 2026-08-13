"""
LC Parking — User Chat Interface.

Features:
- Persistent LangGraph reservation workflows
- Persistent conversation history per browser session
- New conversation button
- Suggested starter questions
"""
from __future__ import annotations

import os
import sys
import uuid

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

import streamlit as st
from dotenv import load_dotenv
from typing import Any

load_dotenv()

from agents.rag_agent import build_chat_model
from workflows.parking_workflow import build_parking_workflow, start_customer_workflow

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="LC Parking — Chat",
    page_icon="🅿️",
    layout="centered",
)


# =============================================================================
# Cached production workflow
# =============================================================================
@st.cache_resource
def get_parking_workflow() -> Any:
    """
    Build the customer chat model and persistent workflow at once.
    The workflow uses the SQLite LangGraph checkpointer configured in:
        LANGGRAPH_CHECKPOINT_DB_PATH
    """
    chat_model = build_chat_model()
    return build_parking_workflow(chat_model)


workflow = get_parking_workflow()


# =============================================================================
# Helpers
# =============================================================================
def _append_message(
        role: str,
        content: str,
) -> None:
    """Store one visible customer/assistant message in browser session state."""
    st.session_state.messages.append({
        "role": role,
        "content": content,
    })


def _workflow_response(
        result: dict[str, Any],
) -> str:
    """Extract a safe customer-visible response from workflow output."""
    response = str(result.get("customer_response", "")).strip()

    if response:
        return response

    error_message = str(result.get("error_message", "")).strip()

    if error_message:
        return "I'm sorry, but I could not process your request. Please try again."

    return "I'm sorry, but I could not generate a response. Please try again."


def _reservation_was_created(
        result: dict[str, Any],
) -> bool:
    """Return True only when the graph paused for administrator review."""
    return bool(
        result.get("reservation_id")
        and result.get("workflow_status") == "awaiting_admin_confirmation"
    )


def _new_reservation_id() -> str:
    """
    Generate an ID for the next possible reservation workflow.
    It becomes a database reservation_id only if the customer submits a
    reservation. LangGraph uses this same value as its thread_id.
    """
    return str(uuid.uuid4())


def _start_new_conversation() -> None:
    """Clear visible chat history and begin with a fresh workflow thread."""
    st.session_state.messages = []
    st.session_state.active_reservation_id = _new_reservation_id()


# =============================================================================
# Browser session state
# =============================================================================
if "messages" not in st.session_state:
    st.session_state.messages = []

if "active_reservation_id" not in st.session_state:
    st.session_state.active_reservation_id = (
        _new_reservation_id()
    )


# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------
col1, col2 = st.columns([6, 1])
with col1:
    st.title("🅿️ LC Parking Assistant")
    st.caption("Ask about parking, prices, availability, or make a reservation.")
with col2:
    if st.button("🔄 New", help="Start a new conversation"):
        _start_new_conversation()
        st.rerun()

st.divider()

# ---------------------------------------------------------------------------
# Suggested starter questions (shown only on empty conversation)
# ---------------------------------------------------------------------------
STARTERS = [
    "Where is LC Parking located?",
    "What are the working hours?",
    "How much does standard parking cost?",
    "I'd like to make a reservation.",
]

if not st.session_state.messages:
    st.markdown("**💬 Quick questions:**")
    cols = st.columns(2)
    for i, question in enumerate(STARTERS):
        with cols[i % 2]:
            if st.button(question, key=f"starter_{i}", use_container_width=True):
                st.session_state.pending_input = question
                st.rerun()

# ---------------------------------------------------------------------------
# Render conversation history
# ---------------------------------------------------------------------------
for msg in st.session_state.messages:
    role = msg["role"]
    content = msg["content"]

    if role == "user":
        with st.chat_message("user"):
            st.markdown(content)

    elif role == "assistant":
        with st.chat_message("assistant", avatar="🅿️", ):
            st.markdown(content)

# ---------------------------------------------------------------------------
# Chat input — handles both typed input and starter button clicks
# ---------------------------------------------------------------------------
user_input: str | None = st.chat_input("Type your message here...")

if "pending_input" in st.session_state:
    user_input = st.session_state.pop("pending_input")

# ---------------------------------------------------------------------------
# Process user message
# ---------------------------------------------------------------------------
if user_input:
    visible_history = list(st.session_state.messages)

    with st.chat_message("user"):
        st.markdown(user_input)

    _append_message("user", user_input, )

    with st.chat_message("assistant", avatar="🅿️", ):
        response_placeholder = st.empty()
        with st.spinner("Thinking..."):
            try:
                result = start_customer_workflow(
                    workflow,
                    reservation_id=st.session_state.active_reservation_id,
                    customer_message=user_input,
                    customer_history=visible_history,
                )
                response = _workflow_response(result)

            except Exception:
                response = ("I'm sorry, but I could not process your request. "
                            "Please try again.")
                result = {}

        response_placeholder.markdown(response)

    _append_message("assistant", response, )

    if _reservation_was_created(result):
        reservation_id = str(result["reservation_id"])

        st.success(
            "Your reservation request has been sent for administrator review. "
            f"Reference: {reservation_id[:8].upper()}"
        )

        # Keep visible chat history, but rotate to a fresh thread so the
        # customer can create another independent reservation if needed.
        st.session_state.active_reservation_id = _new_reservation_id()
