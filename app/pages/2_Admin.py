"""
LC Parking — Admin Dashboard.

- Password-gated access
- View all reservations with filtering
"""

import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

import streamlit as st
from dotenv import load_dotenv
from datetime import datetime

load_dotenv()

from db.models import get_connection
from config.settings import SpaceType, ReservationStatus

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="LC Parking — Admin",
    page_icon="🔐",
    layout="wide",
)

# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")

if not ADMIN_PASSWORD:
    st.error("ADMIN_PASSWORD is not set in .env — cannot open dashboard.")
    st.stop()

if "admin_authenticated" not in st.session_state:
    st.session_state.admin_authenticated = False

if not st.session_state.admin_authenticated:
    st.title("🔐 Admin Login")
    with st.form("login_form"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Login")

    if submitted:
        if username == ADMIN_USERNAME and password == ADMIN_PASSWORD:
            st.session_state.admin_authenticated = True
            st.rerun()
        else:
            st.error("Invalid credentials.")
    st.stop()

# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
col1, col2 = st.columns([8, 1])
with col1:
    st.title("🅿️ LC Parking — Admin Dashboard")
with col2:
    if st.button("Logout"):
        st.session_state.admin_authenticated = False
        st.rerun()

st.divider()

# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------
col_status, col_type, col_refresh = st.columns([3, 3, 1])

with col_status:
    status_filter = st.selectbox(
        "Filter by status",
        options=["all"] + ReservationStatus.ALL,
        index=1,   # default: "pending"
    )

with col_type:
    type_filter = st.selectbox(
        "Filter by space type",
        options=["all"] + SpaceType.ALL,
    )

with col_refresh:
    st.markdown("<br>", unsafe_allow_html=True)
    if st.button("🔄 Refresh"):
        st.rerun()

# ---------------------------------------------------------------------------
# Load reservations
# ---------------------------------------------------------------------------
with get_connection() as conn:
    query  = "SELECT * FROM reservations WHERE true"
    params = []

    if status_filter != "all":
        query  += " AND status = ?"
        params.append(status_filter)

    if type_filter != "all":
        query  += " AND space_type = ?"
        params.append(type_filter)

    query += " ORDER BY created_at DESC"
    rows   = conn.execute(query, params).fetchall()

# ---------------------------------------------------------------------------
# Summary metrics
# ---------------------------------------------------------------------------
with get_connection() as conn:
    counts = {
        s: conn.execute(
            "SELECT COUNT(*) FROM reservations WHERE status = ?", (s,)
        ).fetchone()[0]
        for s in ReservationStatus.ALL
    }

m1, m2, m3, m4, m5 = st.columns(5)
m1.metric("⏳ Pending",   counts["pending"])
m2.metric("✅ Approved",  counts["approved"])
m3.metric("❌ Rejected",  counts["rejected"])
m4.metric("🚫 Cancelled", counts["cancelled"])
m5.metric("🏁 Completed", counts["completed"])

st.divider()

# ---------------------------------------------------------------------------
# Reservations table + actions
# ---------------------------------------------------------------------------
if not rows:
    st.info("No reservations match the current filters.")
else:
    st.markdown(f"**{len(rows)} reservation(s) found**")

    for row in rows:
        start  = datetime.fromisoformat(row["start_datetime"])
        end    = datetime.fromisoformat(row["end_datetime"])
        label  = SpaceType.LABELS.get(row["space_type"], row["space_type"])

        status_emoji = {
            "pending":   "⏳",
            "approved":  "✅",
            "rejected":  "❌",
            "cancelled": "🚫",
            "completed": "🏁",
        }.get(row["status"], "")

        with st.expander(
            f"{status_emoji} {row['first_name']} {row['last_name']} — "
            f"{label} — {start.strftime('%d %b %Y %H:%M')}",
            expanded=(row["status"] == "pending"),
        ):
            st.markdown(f"**ID:** `{row['reservation_id'][:8].upper()}`")
            st.markdown(f"**Full ID:** `{row['reservation_id']}`")
            st.markdown(f"**Name:** {row['first_name']} {row['last_name']}")
            st.markdown(f"**Plate:** `{row['car_number']}`")
            st.markdown(f"**Type:** {label}")
            st.markdown(
                f"**Time:** {start.strftime('%d %b %Y')} "
                f"{start.strftime('%H:%M')} – {end.strftime('%H:%M')}"
            )
            st.markdown(f"**Status:** {status_emoji} {row['status'].capitalize()}")

            if row["space_id"]:
                st.markdown(f"**Assigned space:** `{row['space_id']}`")

            if row["admin_comment"]:
                st.markdown(f"**Admin note:** {row['admin_comment']}")

            if row["status"] == "pending":
                st.caption("⏳ Awaiting admin action — available in Stage 2.")