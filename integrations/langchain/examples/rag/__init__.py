"""Modular RAG package for Bodhan AI x LangChain with Groq generation."""

from .citations import (
    CitationInfo,
    extract_and_validate_citations,
    format_context_with_citations,
    normalize_citation_markers,
    strip_citation_markers,
)
from .config import RAGConfig
from .embeddings import (
    DeterministicFakeEmbeddings,
    get_embedding_model,
)
from .generation import (
    build_grounded_messages,
    generate_grounded_answer,
    get_chat_model,
)
from .ingestion import ingest_documents
from .retrieval import get_retriever, retrieve_passages
from .vector_store import (
    StaleChunkCleanupError,
    close_vector_store,
    create_vector_store,
    delete_source_documents,
    generate_chunk_id,
    generate_qdrant_point_id,
    get_source_identity,
    get_vector_store,
    index_documents,
    normalize_metadata,
)

__all__ = [
    "RAGConfig",
    "ingest_documents",
    "get_embedding_model",
    "DeterministicFakeEmbeddings",
    "create_vector_store",
    "get_vector_store",
    "close_vector_store",
    "index_documents",
    "delete_source_documents",
    "generate_chunk_id",
    "generate_qdrant_point_id",
    "get_source_identity",
    "StaleChunkCleanupError",
    "normalize_metadata",
    "get_retriever",
    "retrieve_passages",
    "CitationInfo",
    "format_context_with_citations",
    "extract_and_validate_citations",
    "normalize_citation_markers",
    "strip_citation_markers",
    "get_chat_model",
    "build_grounded_messages",
    "generate_grounded_answer",
]
