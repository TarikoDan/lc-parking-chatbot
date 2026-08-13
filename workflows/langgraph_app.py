"""
LangGraph Dev / Studio graph entry point.
The exported ``graph`` is the same production reservation workflow used by
the Streamlit Chat and Admin pages.
"""

from agents.rag_agent import build_chat_model
from workflows.parking_workflow import build_parking_workflow


chat_model = build_chat_model()

graph = build_parking_workflow(chat_model)