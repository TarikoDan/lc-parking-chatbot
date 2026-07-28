"""
LangChain tool wrapping the ChromaDB RAG retriever.

Security Layer:
  - This tool ONLY has access to the public knowledge base (PDFs).
  - It has ZERO access to the reservations table or any PII.
  - The LLM cannot use this tool to retrieve private user data.

Usage by agent:
  - General questions: location, working hours, rules, EV info, FAQ
  - Anything answerable from the PDF knowledge base
"""

from langchain_core.documents import Document
from langchain_core.tools import tool

from rag.retriever import get_retriever


@tool
def search_parking_knowledge(query: str) -> str:
    """
    Search the LC Parking knowledge base for general information.

    Use this tool to answer questions about:
    - Parking location and nearby landmarks
    - Working hours and facility schedule
    - Parking space types (standard, disabled access, EV charging)
    - Parking rules and prohibited behaviour
    - Reservation process steps and policy
    - Cancellation and modification rules
    - EV charging technical details
    - Contact information and FAQ

    Do NOT use this tool for:
    - Current prices (use get_parking_prices instead)
    - Real-time space availability (use get_availability instead)
    - Reservation creation or status (use dedicated reservation tools)

    Args:
        query: Natural language question about LC Parking.

    Returns:
        Relevant text excerpts from the parking knowledge base.
    """
    retriever = get_retriever()
    docs: list[Document] = retriever.invoke(query)

    if not docs:
        return (
            "I couldn't find relevant information in the knowledge base "
            "for your question. Please try rephrasing or contact LC Parking "
            "support at support@lc-parking.com."
        )

    # Format retrieved chunks into a clean context string
    # Source metadata is included for transparency (not shown to user, used by LLM)
    sections = []
    for i, doc in enumerate(docs, 1):
        source = doc.metadata.get("source", "unknown")
        page = doc.metadata.get("page", "?")
        sections.append(
            f"[Source {i}: {source}, page {page}]\n{doc.page_content.strip()}"
        )

    return "\n\n---\n\n".join(sections)
