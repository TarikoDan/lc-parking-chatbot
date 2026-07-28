"""
Populates ChromaDB with LC Parking knowledge base (PDF files).

Usage:
    python scripts/ingest_parking_knowledge.py          # ingest (skip if exists)
    python scripts/ingest_parking_knowledge.py --reset  # wipe collection + re-ingest

When to run --reset:
  - After updating PDF content
  - After changing RAG_CHUNK_SIZE or RAG_CHUNK_OVERLAP in .env
  - After renaming PDF files
"""

import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv
load_dotenv()

from rag.ingest import ingest

if __name__ == "__main__":
    reset = "--reset" in sys.argv
    if reset:
        print("⚠️  --reset flag: existing collection will be wiped.\n")
    ingest(reset=reset)