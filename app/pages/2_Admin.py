"""
LC Parking — Admin Dashboard.

Integrates the HITL agent for reservation review and processing:
- Display reservation workload and current parking time.
- Auto-expire outdated pending reservations.
- Provide an admin HITL chat for operational instructions.
- Require explicit human confirmation before batch writes.
- Provide manual single-reservation fallback actions.

The HITL LLM may analyse data and stage proposals.
Only Admin dashboard confirmation invokes database-writing tools.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime

import streamlit as st
from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

load_dotenv()

from agents.hitl_agent import build_hitl_model, run_admin_assistant
from agents.mcp_agent import (
    format_recording_results,
    process_approved_reservations,
)
from agents.tools.hitl_tools import (
    bulk_reject_pending_reservations,
    execute_bulk_approval,
    execute_single_approval,
    reject_reservation,
)
from config.settings import ReservationStatus, SpaceType
from db.repositories import (
    expire_pending_reservations,
    get_available_spaces_for_reservation,
    get_reservation_status_counts,
    list_reservations,
)
from utils.time_utils import parking_now_text

st.set_page_config(
    page_title="LC Parking — Admin",
    page_icon="🔐",
    layout="wide",
)

ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")


def get_pending_count(status_counts: dict[str, int]) -> int:
    return status_counts.get(ReservationStatus.PENDING, 0)


def get_available_space_codes(reservation: dict[str, object]) -> list[str]:
    spaces = get_available_spaces_for_reservation(
        str(reservation["reservation_id"])
    )

    if not spaces:
        return []

    return [space["space_code"] for space in spaces]


def format_bulk_approval_result(result) -> str:
    """Format structured deterministic bulk-approval outcomes."""
    lines = [
        "Bulk approval complete: "
        f"{result.succeeded} succeeded, {result.skipped} skipped."
    ]

    for outcome in result.outcomes:
        prefix = "✅" if outcome.success else "⚠️"
        lines.append(f"{prefix} {outcome.message}")

    return "\n".join(lines)


def approval_flash_kind(
        *,
        approval_succeeded: bool,
        all_records_succeeded: bool,
) -> str:
    """Choose a dashboard message kind for SQL + MCP workflow outcomes."""
    if not approval_succeeded:
        return "error"

    if not all_records_succeeded:
        return "warning"

    return "success"


def load_reservations(
        status_filter: str,
        type_filter: str,
) -> list[dict[str, object]]:
    return list_reservations(
        status=None if status_filter == "all" else status_filter,
        space_type=None if type_filter == "all" else type_filter,
    )


def initialize_session_state() -> None:
    st.session_state.setdefault("admin_authenticated", False)
    st.session_state.setdefault("admin_messages", [])
    st.session_state.setdefault("pending_hitl_proposal", None)
    st.session_state.setdefault("admin_flash_message", None)


def show_flash_message() -> None:
    flash = st.session_state.get("admin_flash_message")

    if not flash:
        return

    if flash["kind"] == "success":
        st.success(flash["content"])
    elif flash["kind"] == "warning":
        st.warning(flash["content"])
    elif flash["kind"] == "error":
        st.error(flash["content"])
    else:
        st.info(flash["content"])

    st.session_state.admin_flash_message = None


@st.cache_resource
def get_hitl_model():
    return build_hitl_model()


initialize_session_state()

if not ADMIN_PASSWORD:
    st.error("ADMIN_PASSWORD is not configured in .env.")
    st.stop()

if not st.session_state.admin_authenticated:
    st.title("🔐 LC Parking Admin Login")

    with st.form("admin_login_form"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button(
            "Login",
            type="primary",
            use_container_width=True,
        )

    if submitted:
        if username == ADMIN_USERNAME and password == ADMIN_PASSWORD:
            st.session_state.admin_authenticated = True
            st.rerun()

        st.error("Invalid credentials.")

    st.stop()

expired_count = expire_pending_reservations()
status_counts = get_reservation_status_counts()
pending_count = get_pending_count(status_counts)
hitl_model = get_hitl_model()

title_column, logout_column = st.columns([8, 1])

with title_column:
    badge = f" · 🔔 {pending_count} pending" if pending_count else ""

    st.title(f"🅿️ LC Parking — Admin Dashboard{badge}")
    st.caption(
        f"Current LC Parking time: **{parking_now_text()}**"
    )

with logout_column:
    st.markdown("<br>", unsafe_allow_html=True)

    if st.button("Logout", use_container_width=True):
        st.session_state.admin_authenticated = False
        st.session_state.admin_messages = []
        st.session_state.pending_hitl_proposal = None
        st.rerun()

if expired_count:
    st.info(
        f"⌛ Automatically expired {expired_count} pending reservation(s) "
        "whose start time has already passed."
    )

show_flash_message()

st.divider()

metric_columns = st.columns(6)

for column, status in zip(metric_columns, ReservationStatus.ALL):
    with column:
        column.metric(
            ReservationStatus.display(status),
            status_counts.get(status, 0),
        )

st.divider()

st.subheader("🤖 HITL Operations Assistant")

st.caption(
    "Use natural-language instructions for workload analysis and batch "
    "operations. The assistant can prepare a proposal, but only you can "
    "apply it."
)

chat_container = st.container(height=460, border=True)

with chat_container:
    if not st.session_state.admin_messages:
        st.markdown(
            """
**Examples**
- “Show all pending reservations for today.”
- “How busy are we tomorrow?”
- “Approve all pending EV reservations tomorrow and prefer Zone C.”
- “Approve all standard reservations today, but do not use Level 1.”
- “Reject all reservations before 08:30 tomorrow because we open late.”
            """
        )

    for message in st.session_state.admin_messages:
        role = "user" if isinstance(message, HumanMessage) else "assistant"

        with st.chat_message(role):
            st.markdown(str(message.content))

proposal = st.session_state.pending_hitl_proposal

if proposal:
    st.warning(
        "A batch action is waiting for your final confirmation. "
        "No reservation has been changed yet."
    )

    with st.container(border=True):
        st.markdown(f"### Proposed action: {proposal.display_action}")

        proposal_columns = st.columns(3)

        with proposal_columns[0]:
            st.metric(
                "Affected reservations",
                len(proposal.reservation_ids),
            )

        with proposal_columns[1]:
            if proposal.action == "bulk_approve":
                zones = ", ".join(proposal.preferred_zones) or "No preference"
                st.metric("Preferred zones", zones)
            else:
                st.metric("Operation", "Bulk rejection")

        with proposal_columns[2]:
            if proposal.action == "bulk_approve":
                levels = ", ".join(proposal.excluded_levels) or "None"
                st.metric("Excluded levels", levels)
            else:
                st.metric("Customer reason", "Provided")

        references = [
            reservation_id[:8].upper()
            for reservation_id in proposal.reservation_ids
        ]

        st.markdown(
            "**Reservation references:** "
            f"{', '.join(f'`{reference}`' for reference in references)}"
        )

        if proposal.admin_comment:
            st.markdown(
                f"**Customer-facing comment:** {proposal.admin_comment}"
            )

        apply_column, cancel_column = st.columns(2)

        with apply_column:
            if st.button(
                    "Apply proposed action",
                    type="primary",
                    use_container_width=True,
            ):
                try:
                    with st.spinner("Applying confirmed action..."):
                        if proposal.action == "bulk_approve":
                            approval_result = execute_bulk_approval(
                                **proposal.tool_kwargs()
                            )

                            successful_ids = [
                                outcome.reservation_id
                                for outcome in approval_result.outcomes
                                if outcome.success
                            ]

                            recording_results = process_approved_reservations(
                                successful_ids
                            )

                            result = "\n\n".join(
                                [
                                    format_bulk_approval_result(approval_result),
                                    format_recording_results(recording_results),
                                ]
                            )

                            all_records_succeeded = (
                                    0 < approval_result.succeeded == len(recording_results)
                                    and all(item.success for item in recording_results)
                            )

                            flash_kind = approval_flash_kind(
                                approval_succeeded=approval_result.succeeded > 0,
                                all_records_succeeded=all_records_succeeded,
                            )

                        else:
                            result = bulk_reject_pending_reservations.invoke(
                                proposal.tool_kwargs()
                            )
                            flash_kind = "warning"

                    st.session_state.admin_messages.append(
                        AIMessage(
                            content=(
                                "**Confirmed action result**\n\n"
                                f"{result}"
                            )
                        )
                    )

                    st.session_state.pending_hitl_proposal = None
                    st.session_state.admin_flash_message = {
                        "kind": flash_kind,
                        "content": str(result),
                    }
                    st.rerun()

                except Exception as exc:
                    st.error(
                        f"Unable to apply the proposed action: {exc}"
                    )

        with cancel_column:
            if st.button(
                    "Cancel proposal",
                    use_container_width=True,
            ):
                st.session_state.admin_messages.append(
                    AIMessage(
                        content=(
                            "The proposed action was cancelled by the "
                            "administrator. No reservation was changed."
                        )
                    )
                )
                st.session_state.pending_hitl_proposal = None
                st.rerun()

else:
    admin_instruction = st.chat_input(
        "Ask about reservations or request an operational action...",
        key="admin_hitl_input",
    )

    if admin_instruction:
        try:
            with st.spinner(
                    "HITL assistant is analysing the request..."
            ):
                result, updated_history = run_admin_assistant(
                    instruction=admin_instruction,
                    current_datetime=parking_now_text(),
                    hitl_model=hitl_model,
                    history=st.session_state.admin_messages,
                )

            st.session_state.admin_messages = updated_history

            if result.proposal:
                st.session_state.pending_hitl_proposal = result.proposal

            st.rerun()

        except Exception as exc:
            st.error(
                f"HITL assistant failed to process the request: {exc}"
            )

st.divider()

# Manual approval execution
# 1. Create a columns layout to align the header and the toggle switch
header_col, toggle_col = st.columns([3, 1])
with header_col:
    st.subheader("📋 Reservation Management")
with toggle_col:
    # Slightly pushes the toggle switch down to line up with the subheader
    st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
    show_management = st.toggle("Show Panel", value=True)

# 2. Only render the management content if the toggle is active
if show_management:
    filter_status_column, filter_type_column, refresh_column = st.columns(
        [3, 3, 1]
    )

    with filter_status_column:
        status_filter = st.selectbox(
            "Filter by status",
            options=["all", *ReservationStatus.ALL],
            index=1,
            format_func=lambda value: (
                "All statuses"
                if value == "all"
                else ReservationStatus.display(value)
            ),
        )

    with filter_type_column:
        type_filter = st.selectbox(
            "Filter by space type",
            options=["all", *SpaceType.ALL],
            format_func=lambda value: (
                "All types"
                if value == "all"
                else SpaceType.label(value)
            ),
        )

    with refresh_column:
        st.markdown("<br>", unsafe_allow_html=True)

        if st.button("🔄 Refresh", use_container_width=True):
            st.rerun()

    reservations = load_reservations(
        status_filter=status_filter,
        type_filter=type_filter,
    )

    if not reservations:
        st.info("No reservations match the current filters.")
    else:
        st.caption(f"{len(reservations)} reservation(s) found.")

        for row in reservations:
            start = datetime.fromisoformat(str(row["start_datetime"]))
            end = datetime.fromisoformat(str(row["end_datetime"]))

            title = (
                f"{ReservationStatus.emoji(str(row['status']))} "
                f"{row['first_name']} {row['last_name']} · "
                f"{SpaceType.label(str(row['space_type']))} · "
                f"{start.strftime('%d %b %Y, %H:%M')}–"
                f"{end.strftime('%H:%M')}"
            )

            with st.expander(title):
                details_column, actions_column = st.columns([3, 2])

                with details_column:
                    st.markdown("#### Reservation details")
                    st.markdown(
                        f"**Reference:** `{str(row['reservation_id'])[:8].upper()}`"
                    )
                    st.markdown(f"**Full ID:** `{row['reservation_id']}`")
                    st.markdown(
                        f"**Customer:** {row['first_name']} {row['last_name']}"
                    )
                    st.markdown(f"**Vehicle:** `{row['car_number']}`")
                    st.markdown(
                        f"**Type:** {SpaceType.label(str(row['space_type']))}"
                    )
                    st.markdown(
                        f"**Time:** {start.strftime('%d %b %Y, %H:%M')} – "
                        f"{end.strftime('%d %b %Y, %H:%M')}"
                    )
                    st.markdown(
                        f"**Status:** "
                        f"{ReservationStatus.display(str(row['status']))}"
                    )
                    st.markdown(
                        "**Assigned space:** "
                        f"`{row['assigned_space_code'] or 'Not assigned'}`"
                    )

                    if row["admin_comment"]:
                        st.markdown(f"**Admin note:** {row['admin_comment']}")

                with actions_column:
                    reservation_id = str(row["reservation_id"])

                    if row["status"] == ReservationStatus.PENDING:
                        st.markdown("#### Manual action")

                        available_spaces = get_available_space_codes(row)

                        if available_spaces:
                            selected_space = st.selectbox(
                                "Assign parking space",
                                options=available_spaces,
                                key=f"manual_space_{reservation_id}",
                            )
                        else:
                            selected_space = None
                            st.warning(
                                "No compatible physical space is available "
                                "for this time window."
                            )

                        comment = st.text_input(
                            "Customer-facing comment",
                            key=f"manual_comment_{reservation_id}",
                            placeholder=(
                                "Optional for approval; required for rejection"
                            ),
                        )

                        approve_column, reject_column = st.columns(2)

                        with approve_column:
                            if st.button(
                                    "✅ Approve",
                                    key=f"manual_approve_{reservation_id}",
                                    type="primary",
                                    disabled=selected_space is None,
                                    use_container_width=True,
                            ):
                                approval_result = execute_single_approval(
                                    reservation_id=reservation_id,
                                    space_code=selected_space,
                                    admin_comment=comment,
                                )

                                recording_results = []

                                if approval_result.success:
                                    recording_results = process_approved_reservations(
                                        [approval_result.reservation_id]
                                    )

                                sql_prefix = ("✅" if approval_result.success else "⚠️")

                                result = "\n\n".join(
                                    [
                                        f"{sql_prefix} {approval_result.message}",
                                        format_recording_results(recording_results),
                                    ]
                                )

                                all_records_succeeded = (
                                        approval_result.success
                                        and len(recording_results) == 1
                                        and recording_results[0].success
                                )

                                st.session_state.admin_flash_message = {
                                    "kind": approval_flash_kind(
                                        approval_succeeded=approval_result.success,
                                        all_records_succeeded=all_records_succeeded,
                                    ),
                                    "content": result,
                                }

                                st.rerun()

                        with reject_column:
                            if st.button(
                                    "❌ Reject",
                                    key=f"manual_reject_{reservation_id}",
                                    use_container_width=True,
                            ):
                                if not comment.strip():
                                    st.error(
                                        "A customer-facing rejection reason "
                                        "is required."
                                    )
                                else:
                                    result = reject_reservation.invoke(
                                        {
                                            "reservation_id": reservation_id,
                                            "admin_comment": comment,
                                        }
                                    )

                                    st.session_state.admin_flash_message = {
                                        "kind": "warning",
                                        "content": str(result),
                                    }
                                    st.rerun()

                    elif row["status"] == ReservationStatus.EXPIRED:
                        st.info(
                            "This request expired automatically because its start "
                            "time passed before approval."
                        )

                    else:
                        st.caption(
                            "No manual action is available for this reservation status."
                        )
