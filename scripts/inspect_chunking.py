"""
Debug script: loads PDFs, splits into chunks, and prints them
for manual inspection — WITHOUT touching ChromaDB or making API calls.

Useful for:
  - Verifying chunk quality before ingesting
  - Tuning RAG_CHUNK_SIZE and RAG_CHUNK_OVERLAP
  - Checking that metadata (source, page) is correctly attached

Usage:
    python scripts/inspect_chunking.py
    python scripts/inspect_chunking.py --max 20        # show first 20 chunks
    python scripts/inspect_chunking.py --source "HANDBOOK"  # filter by filename
"""

import sys
import os
import argparse

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv
load_dotenv()

from rag.ingest import load_pdfs, split_documents, DOCS_DIR, CHUNK_SIZE, CHUNK_OVERLAP


def inspect(max_chunks: int = 999, source_filter: str = "") -> None:
    print("=" * 65)
    print("  LC Parking — Chunk Inspector (no API calls)")
    print("=" * 65)
    print(f"  Source dir  : {DOCS_DIR}")
    print(f"  Chunk size  : {CHUNK_SIZE} | Overlap: {CHUNK_OVERLAP}")
    print()

    docs   = load_pdfs(DOCS_DIR)
    chunks = split_documents(docs)

    # Optional filter by source filename
    if source_filter:
        chunks = [c for c in chunks if source_filter.upper() in
                  c.metadata.get("source", "").upper()]
        print(f"   Filter '{source_filter}' → {len(chunks)} matching chunks\n")

    display = chunks[:max_chunks]

    print(f"{'─' * 65}")
    for i, chunk in enumerate(display):
        src  = chunk.metadata.get("source", "unknown")
        page = chunk.metadata.get("page", "?")
        text = chunk.page_content.strip()

        print(f"\n[Chunk {i+1:03d}] Source: {src} | Page: {page} | "
              f"Length: {len(text)} chars")
        print(f"{'─' * 65}")
        print(text)

    print(f"\n{'═' * 65}")
    print(f"  Displayed {len(display)} of {len(chunks)} total chunks")

    if len(chunks) > max_chunks:
        print(f"  Tip: use --max {len(chunks)} to see all chunks")

    # Stats summary
    lengths = [len(c.page_content) for c in chunks]
    avg_len = sum(lengths) // len(lengths) if lengths else 0
    print(f"\n  Chunk stats:")
    print(f"    Min length : {min(lengths)} chars")
    print(f"    Max length : {max(lengths)} chars")
    print(f"    Avg length : {avg_len} chars")

    # Warn about tiny chunks — usually a sign of poor PDF text extraction
    tiny = [c for c in chunks if len(c.page_content.strip()) < 50]
    if tiny:
        print(f"\n  ⚠️  {len(tiny)} chunks are <50 chars — may be headers/footers.")
        print(f"     Consider filtering or adjusting chunk_size.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Inspect RAG chunks")
    parser.add_argument("--max",    type=int, default=999,
                        help="Maximum number of chunks to display")
    parser.add_argument("--source", type=str, default="",
                        help="Filter chunks by source filename (case-insensitive)")
    args = parser.parse_args()

    inspect(max_chunks=args.max, source_filter=args.source)