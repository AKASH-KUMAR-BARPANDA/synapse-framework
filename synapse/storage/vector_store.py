"""Pluggable persistent and in-memory vector storage for Synapse."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from synapse.config import (
    DEFAULT_CHROMA_COLLECTION,
    DEFAULT_CHROMA_DIR,
)
from synapse.database.base import BaseVectorDB
from synapse.types import Document


class VectorStorage:
    """Universal vector storage container wrapping pluggable database backends."""

    def __init__(
        self,
        database: BaseVectorDB | None = None,
        persist_dir: str | Path | None = None,
        collection_name: str = DEFAULT_CHROMA_COLLECTION,
        embedding: str | Any | None = None,
        embedding_model: str | None = None,
        *,
        persist_directory: str | Path | None = None,
        **kwargs: Any,
    ) -> None:
        """Initializes the VectorStorage container."""
        if database is not None:
            self.database = database
        else:
            from synapse.database.chroma import ChromaDB

            target_path = persist_dir or persist_directory or DEFAULT_CHROMA_DIR
            self.database = ChromaDB(
                path=target_path,
                collection_name=collection_name,
                embedding=embedding,
                embedding_model=embedding_model,
                **kwargs,
            )

    def add_documents(
        self,
        documents: list[Document | str],
        metadatas: list[dict[str, Any]] | None = None,
    ) -> list[str]:
        """Upserts documents into the underlying database."""
        docs_to_add: list[Document] = []
        for i, item in enumerate(documents):
            if isinstance(item, Document):
                docs_to_add.append(item)
            elif hasattr(item, "page_content") and hasattr(item, "metadata"):
                docs_to_add.append(
                    Document(
                        page_content=str(item.page_content),
                        metadata=dict(item.metadata or {}),
                    )
                )
            else:
                meta = metadatas[i] if metadatas and i < len(metadatas) else {}
                docs_to_add.append(Document(page_content=str(item), metadata=meta))
        return self.database.add_documents(docs_to_add)

    def similarity_search(
        self,
        query: str,
        k: int = 4,
        filter_dict: dict[str, Any] | None = None,
        query_embedding: list[float] | None = None,
    ) -> list[Document]:
        """Performs nearest-neighbor semantic search."""
        return self.database.similarity_search(
            query=query,
            k=k,
            filter_dict=filter_dict,
            query_embedding=query_embedding,
        )

    def search(
        self,
        query: str,
        top_k: int = 4,
        filter_dict: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Convenience search helper returning dictionaries with page_content and metadata."""
        docs = self.similarity_search(query=query, k=top_k, filter_dict=filter_dict)
        return [
            {
                "page_content": d.page_content,
                "metadata": d.metadata,
                "source": d.metadata.get("source", ""),
                "score": getattr(d, "score", 0.0),
            }
            for d in docs
        ]

    def delete(self, ids: list[str]) -> int:
        """Deletes document chunks by ID if supported by the underlying backend."""
        if hasattr(self.database, "delete"):
            return int(self.database.delete(ids))
        return 0

    def count(self) -> int:
        """Returns the total number of document chunks currently indexed."""
        return self.database.count()

    def clear(self) -> None:
        """Clears all indexed records."""
        self.database.clear()

    def close(self) -> None:
        """Closes the underlying database client and releases locks."""
        if hasattr(self.database, "close"):
            self.database.close()


# Developer-friendly alias matching user specification
vectorStorage = VectorStorage

# Backwards-compatible aliases
LocalVectorStore = VectorStorage
LocalVectorStorage = VectorStorage

__all__ = [
    "LocalVectorStorage",
    "LocalVectorStore",
    "VectorStorage",
    "vectorStorage",
]
