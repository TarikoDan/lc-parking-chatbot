"""
LC Parking — User Chat Interface.

Features:
- Tokens streaming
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

load_dotenv()

from langchain_core.messages import HumanMessage, AIMessage
from agents.rag_agent import build_chat_model, stream_chat

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="LC Parking — Chat",
    page_icon="🅿️",
    layout="centered",
)

# ---------------------------------------------------------------------------
# Session state initialisation
# ---------------------------------------------------------------------------
if "session_id" not in st.session_state:
    st.session_state.session_id = str(uuid.uuid4())

if "messages" not in st.session_state:
    st.session_state.messages = []  # list[BaseMessage]

if "chat_model" not in st.session_state:
    with st.spinner("Loading chatbot..."):
        st.session_state.chat_model = build_chat_model()


# ---------------------------------------------------------------------------
# Cached model — build once per app session
# ---------------------------------------------------------------------------
@st.cache_resource
def get_chat_model():
    return build_chat_model()


chat_model = get_chat_model()

# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------
col1, col2 = st.columns([6, 1])
with col1:
    st.title("🅿️ LC Parking Assistant")
    st.caption("Ask me about parking, prices, availability, or reservations.")
with col2:
    if st.button("🔄 New", help="Start a new conversation"):
        st.session_state.messages = []
        st.session_state.session_id = str(uuid.uuid4())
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
    if isinstance(msg, HumanMessage):
        with st.chat_message("user"):
            st.markdown(msg.content)
    elif isinstance(msg, AIMessage) and msg.content:
        with st.chat_message("assistant", avatar="🅿️"):
            st.markdown(msg.content)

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
    with st.chat_message("user"):
        st.markdown(user_input)

    with st.chat_message("assistant", avatar="🅿️"):
        response_placeholder = st.empty()
        full_response = ""

        gen = stream_chat(
            user_message=user_input,
            history=st.session_state.messages,
            chat_model=chat_model,
        )

        try:
            while True:
                token = next(gen)
                full_response += token
                response_placeholder.markdown(full_response + "▌")
        except StopIteration as e:
            st.session_state.messages = e.value

        response_placeholder.markdown(full_response)
