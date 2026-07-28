"""
Unit tests for RAG ingestion and retrieval pipeline.
"""

import pytest
import sys
import os
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv
load_dotenv()

from langchain_core.documents import Document


class TestChunkSplitting:

    def test_splitter_produces_chunks(self):
        from langchain_text_splitters import RecursiveCharacterTextSplitter
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=100, chunk_overlap=10
        )
        text = "Word " * 100  # 500 chars
        chunks = splitter.split_text(text)
        assert len(chunks) > 1

    def test_chunk_size_respected(self):
        from langchain_text_splitters import RecursiveCharacterTextSplitter
        chunk_size = 100
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=chunk_size, chunk_overlap=0
        )
        text = "A" * 500
        chunks = splitter.split_text(text)
        for chunk in chunks:
            assert len(chunk) <= chunk_size + 10  # small tolerance

    def test_overlap_produces_shared_content(self):
        from langchain_text_splitters import RecursiveCharacterTextSplitter
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=50, chunk_overlap=20
        )
        text = "word " * 40
        chunks = splitter.split_text(text)
        assert len(chunks) >= 2
        # overlap means end of chunk[0] appears in start of chunk[1]
        if len(chunks) >= 2:
            overlap_content = chunks[0][-20:]
            assert any(word in chunks[1] for word in overlap_content.split()[:2])

    def test_document_metadata_preserved(self):
        from langchain_text_splitters import RecursiveCharacterTextSplitter
        splitter = RecursiveCharacterTextSplitter(chunk_size=100, chunk_overlap=0)
        doc = Document(
            page_content="Test content " * 20,
            metadata={"source": "test.pdf", "page": 1}
        )
        chunks = splitter.split_documents([doc])
        for chunk in chunks:
            assert chunk.metadata["source"] == "test.pdf"
            assert chunk.metadata["page"] == 1


class TestRetrieverMocked:

    def test_retriever_uses_mmr_search(self):
        mock_store = MagicMock()
        mock_retriever = MagicMock()
        mock_store.as_retriever.return_value = mock_retriever

        with patch("rag.ingest.get_vector_store", return_value=mock_store):
            from rag import retriever as ret_module
            import importlib
            importlib.reload(ret_module)
            ret_module.get_retriever()

        mock_store.as_retriever.assert_called_once()
        call_kwargs = mock_store.as_retriever.call_args[1]
        assert call_kwargs.get("search_type") == "mmr"

    def test_retriever_top_k_from_env(self):
        with patch.dict(os.environ, {"RAG_TOP_K": "3"}):
            mock_store = MagicMock()
            mock_store.as_retriever.return_value = MagicMock()

            with patch("rag.ingest.get_vector_store", return_value=mock_store):
                from rag import retriever as ret_module
                import importlib
                importlib.reload(ret_module)
                assert ret_module.TOP_K == 3

    def test_missing_collection_raises_error(self):
        mock_client = MagicMock()
        mock_client.list_collections.return_value = []

        with patch("rag.ingest.get_chroma_client", return_value=mock_client):
            from rag.ingest import get_vector_store
            with pytest.raises(RuntimeError, match="not found"):
                get_vector_store()


class TestRAGToolMocked:

    def test_rag_tool_formats_results(self):
        mock_doc = Document(
            page_content="LC Parking is at 14 Uhorska Street.",
            metadata={"source": "handbook.pdf", "page": 1}
        )

        with patch("agents.tools.rag_tool.get_retriever") as mock_get:
            mock_retriever = MagicMock()
            mock_retriever.invoke.return_value = [mock_doc]
            mock_get.return_value = mock_retriever

            from agents.tools.rag_tool import search_parking_knowledge
            result = search_parking_knowledge.invoke(
                {"query": "Where is LC Parking?"}
            )

        assert isinstance(result, str)
        assert "Uhorska" in result

    def test_rag_tool_empty_results_fallback(self):
        with patch("agents.tools.rag_tool.get_retriever") as mock_get:
            mock_retriever = MagicMock()
            mock_retriever.invoke.return_value = []
            mock_get.return_value = mock_retriever

            from agents.tools.rag_tool import search_parking_knowledge
            result = search_parking_knowledge.invoke(
                {"query": "completely unrelated nonsense"}
            )

        assert isinstance(result, str)
        assert len(result) > 0

    def test_rag_tool_includes_source_metadata(self):
        mock_doc = Document(
            page_content="Some parking content.",
            metadata={"source": "LC PARKING CUSTOMER HANDBOOK.pdf", "page": 3}
        )

        with patch("agents.tools.rag_tool.get_retriever") as mock_get:
            mock_retriever = MagicMock()
            mock_retriever.invoke.return_value = [mock_doc]
            mock_get.return_value = mock_retriever

            from agents.tools.rag_tool import search_parking_knowledge
            result = search_parking_knowledge.invoke({"query": "parking rules"})

        assert "HANDBOOK" in result or "handbook" in result.lower()