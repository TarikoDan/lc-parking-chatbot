"""
LC Parking Chatbot — Streamlit application entry point.

Run with:
    streamlit run app/main.py
"""

import streamlit as st

st.set_page_config(
    page_title="LC Parking Chatbot",
    page_icon="🅿️",
    layout="centered",
    initial_sidebar_state="auto",
)

st.title("🅿️ LC Parking")
st.markdown(
    "Welcome! Use the navigation on the left to open the **Chat** "
    "or the **Admin Dashboard**."
)