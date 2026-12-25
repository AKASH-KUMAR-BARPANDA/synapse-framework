"""Abstract base interface for pluggable vector databases in Synapse."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from synapse.types import Document


class BaseVectorDB(ABC):
    """Abstract interface that all Synapse vector database backends must implement.

    Ensures seamless interchangeability between local ChromaDB, in-memory storage,
    Qdrant, pgvector, or remote hosted vector databases.
    """

    @abstractmethod
    def add_documents(
        self,
        documents: list[Document],
        embeddings: list[list[float]] | None = None,
    ) -> list[str]:
        """Upserts a list of Document objects into the vector database."""

    @abstractmethod
    def similarity_search(
        self,
        query: str,
        k: int = 4,
        filter_dict: dict[str, Any] | None = None,
        query_embedding: list[float] | None = None,
    ) -> list[Document]:
        """Performs semantic similarity search for a query string."""

    @abstractmethod
    def count(self) -> int:
        """Returns the total number of document chunks currently indexed."""

    @abstractmethod
    def clear(self) -> None:
        """Clears all records in the collection/index."""

    def delete(self, ids: list[str]) -> int:
        """Deletes document records by ID where supported by the backend."""
        return 0

    def close(self) -> None:
        """Releases any underlying client connections or file locks."""
        return


__all__ = ["BaseVectorDB"]
