"""
PDF ingestion pipeline: PDF files → text chunks → ChromaDB embeddings.
"""

import glob
import os
import re
from pathlib import Path

import chromadb
from chromadb.config import Settings
from dotenv import load_dotenv
from langchain_chroma import Chroma
from langchain_community.document_loaders import PyPDFLoader
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from rag.embeddings import get_embeddings

load_dotenv()

DOCS_DIR = os.getenv("DOCS_DIR", "data/parking_knowledge")
CHROMA_PERSIST = os.getenv("CHROMA_PERSIST_DIR", "data/vector_store")
COLLECTION_NAME = os.getenv("CHROMA_COLLECTION_NAME", "lc_parking_docs")
CHUNK_SIZE = int(os.getenv("RAG_CHUNK_SIZE", "500"))
CHUNK_OVERLAP = int(os.getenv("RAG_CHUNK_OVERLAP", "75"))


def load_pdfs(docs_dir: str) -> list[Document]:
    """
    Loads all PDF files from docs_dir.
    Returns a flat list of Document objects (one per page).
    Each Document carries metadata: source filename + page number.
    """
    pdf_paths = glob.glob(os.path.join(docs_dir, "*.pdf"))

    if not pdf_paths:
        raise FileNotFoundError(
            f"No PDF files found in '{docs_dir}'.\n"
            f"Place your PDFs there and re-run."
        )

    all_docs: list[Document] = []

    for pdf_path in sorted(pdf_paths):
        filename = Path(pdf_path).name
        print(f"   📄 Loading: {filename}")

        loader = PyPDFLoader(pdf_path)
        pages = loader.load()

        for page in pages:
            page.metadata["source"] = filename
            page.metadata["doc_type"] = "parking_knowledge_base"
            page.metadata["page"] = page.metadata.get("page", 0) + 1
            page.page_content = normalize_extracted_pdf_text(page.page_content)

        all_docs.extend(pages)
        print(f"      └─ {len(pages)} pages loaded")

    print(f"\n   Total pages loaded: {len(all_docs)}")
    return all_docs


def split_documents(docs: list[Document]) -> list[Document]:
    """
    Splits pages into overlapping chunks for retrieval.
    """
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=CHUNK_SIZE,
        chunk_overlap=CHUNK_OVERLAP,
        separators=["\n\n", "\n", ". ", " ", ""],
        length_function=len,
    )

    chunks = splitter.split_documents(docs)
    print(f"   Total chunks created: {len(chunks)}")
    print(f"   Chunk size: {CHUNK_SIZE} | Overlap: {CHUNK_OVERLAP}")
    return chunks


def get_chroma_client() -> chromadb.PersistentClient:
    """Returns a configured ChromaDB persistent client."""
    os.makedirs(CHROMA_PERSIST, exist_ok=True)
    return chromadb.PersistentClient(
        path=CHROMA_PERSIST,
        settings=Settings(anonymized_telemetry=False),
    )


def ingest(reset: bool = False) -> Chroma:
    """
    Full ingestion pipeline: PDF → chunks → ChromaDB.

    Args:
        reset: If True, deletes existing collection before ingesting.
               Use when PDFs have been updated.

    Returns:
        Configured Chroma vector store instance.
    """
    print("=" * 55)
    print("  LC Parking — RAG Ingestion Pipeline")
    print("=" * 55)
    print(f"  Source dir  : {DOCS_DIR}")
    print(f"  Vector store: {CHROMA_PERSIST}")
    print(f"  Collection  : {COLLECTION_NAME}")
    print()

    print("📂 Step 1: Loading PDFs...")
    docs = load_pdfs(DOCS_DIR)

    print("\n✂️  Step 2: Splitting into chunks...")
    chunks = split_documents(docs)

    print("\n🔢 Step 3: Embedding and storing in ChromaDB...")
    chroma_client = get_chroma_client()
    embeddings = get_embeddings()

    if reset:
        try:
            chroma_client.delete_collection(COLLECTION_NAME)
            print(f"   🗑️  Existing collection '{COLLECTION_NAME}' deleted.")
        except Exception:
            pass

    vector_store = Chroma(
        client=chroma_client,
        collection_name=COLLECTION_NAME,
        embedding_function=embeddings,
    )

    # Add in batches — avoids API rate limit issues with large PDFs
    batch_size = 50
    total = len(chunks)

    for i in range(0, total, batch_size):
        batch = chunks[i: i + batch_size]
        vector_store.add_documents(batch)
        progress = min(i + batch_size, total)
        print(f"   Embedded {progress}/{total} chunks...", end="\r")

    print(f"\n   ✅ {total} chunks stored in ChromaDB.")

    # Verify
    collection = chroma_client.get_collection(COLLECTION_NAME)
    stored = collection.count()
    print(f"   Collection '{COLLECTION_NAME}': {stored} vectors confirmed.")

    print("\n✅ Ingestion complete!")

    return vector_store


def get_vector_store() -> Chroma:
    """
    Returns a Chroma vector store connected to the existing collection.
    Used by RAG retriever — does NOT re-ingest.

    Raises:
        RuntimeError: If collection doesn't exist (ingest not run yet).
    """
    chroma_client = get_chroma_client()
    embeddings = get_embeddings()

    existing = [c.name for c in chroma_client.list_collections()]
    if COLLECTION_NAME not in existing:
        raise RuntimeError(
            f"Collection '{COLLECTION_NAME}' not found in ChromaDB.\n"
            f"Run: python scripts/ingest_general_docs.py"
        )

    return Chroma(
        client=chroma_client,
        collection_name=COLLECTION_NAME,
        embedding_function=embeddings,
    )


def normalize_extracted_pdf_text(text: str) -> str:
    """
    Normalize text extracted from PDFs before chunking and embedding.
    This function intentionally flattens excessive whitespace into readable text.
    """

    if not text:
        return ""

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    normalized = normalized.replace("\x00", " ")
    normalized = re.sub(r"\s+", " ", normalized)

    return normalized.strip()
