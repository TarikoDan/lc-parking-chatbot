"""
RAG retriever wrapper around ChromaDB vector store.

Design decisions:
  - Returns a LangChain retriever interface (not raw Chroma)
  - Configurable top_k via .env (RAG_TOP_K)
  - MMR search (Maximal Marginal Relevance):
      → reduces redundant chunks in results
      → better coverage when question spans multiple sections
"""

import os

from dotenv import load_dotenv
from langchain_core.vectorstores import VectorStoreRetriever

from rag.ingest import get_vector_store

load_dotenv()

TOP_K = int(os.getenv("RAG_TOP_K", "4"))


def get_retriever() -> VectorStoreRetriever:
    """
    Returns a configured retriever from the existing ChromaDB collection.

    Search type: MMR
      - fetch_k: candidate pool size before MMR re-ranking
      - k: final number of chunks returned to LLM
      - lambda_mult: 0.75 = slight diversity bias (1.0 = pure similarity)

    Raises:
        RuntimeError: if ChromaDB collection doesn't exist yet.
                      Run scripts/ingest_parking_knowledge.py first.
    """
    vector_store = get_vector_store()

    return vector_store.as_retriever(
        search_type="mmr",
        search_kwargs={
            "k": TOP_K,
            "fetch_k": TOP_K * 3,  # fetch 3x candidates, re-rank to k
            "lambda_mult": 0.75,
        },
    )
