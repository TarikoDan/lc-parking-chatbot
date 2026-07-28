"""
Debug script: run RAG queries directly without starting the Streamlit app.
No API cost for retrieval — only embedding the query uses OpenAI API.

Usage:
    python scripts/query_parking_knowledge.py
    python scripts/query_parking_knowledge.py --query "What are working hours?"
"""

import sys
import os
import argparse

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv
load_dotenv()

from rag.retriever import get_retriever, TOP_K

# Quick test queries if no --query arg provided
DEFAULT_QUERIES = [
    "What are the working hours?",
    "Where is LC Parking located?",
    "Can I cancel my reservation?",
    "What EV charging connectors are available?",
]


def run_query(query: str) -> None:
    print(f"\n{'═' * 65}")
    print(f"  Query: {query}")
    print(f"{'═' * 65}")

    retriever = get_retriever()
    docs      = retriever.invoke(query)

    if not docs:
        print("  ⚠️  No results found.")
        return

    print(f"  Retrieved {len(docs)} chunk(s) (TOP_K={TOP_K})\n")

    for i, doc in enumerate(docs, 1):
        source = doc.metadata.get("source", "unknown")
        page   = doc.metadata.get("page", "?")
        print(f"  [Chunk {i}] {source} | Page {page}")
        print(f"  {'-' * 60}")
        print(f"  {doc.page_content.strip()[:400]}...")
        print()


def main() -> None:
    parser = argparse.ArgumentParser(description="Debug RAG queries")
    parser.add_argument("--query", type=str, default="",
                        help="Single query to run (runs all defaults if omitted)")
    args = parser.parse_args()

    print("=" * 65)
    print("  LC Parking — RAG Query Debugger")
    print("=" * 65)

    queries = [args.query] if args.query else DEFAULT_QUERIES

    for q in queries:
        run_query(q)

    print(f"\n{'═' * 65}")
    print("  Done.")


if __name__ == "__main__":
    main()