"""PostgreSQL PGVector database provider for Synapse."""

from __future__ import annotations

import importlib.util
import logging
import warnings
from typing import Any, Union

from synapse.database.base import BaseVectorDB
from synapse.embeddings import resolve_embedding
from synapse.types import Document

logger = logging.getLogger("synapse.database.pgvector")


def _to_float_list(vec: Any) -> list[float]:
    if hasattr(vec, "tolist"):
        return [float(x) for x in vec.tolist()]
    return [float(x) for x in vec]


class PGVectorDB(BaseVectorDB):
    """PostgreSQL pgvector database adapter for enterprise deployments."""

    def __init__(
        self,
        connection_string: str,
        collection_name: str = "synapse_embeddings",
        embedding: Union[str, Any] | None = None,
        embedding_model: str | None = None,
        embedding_function: Any | None = None,
        allow_fallback: bool = False,
        **kwargs: Any,
    ) -> None:
        self.connection_string = connection_string
        self.table_name = kwargs.get("table_name") or collection_name
        self.collection_name = collection_name
        self.store: Any = None
        self._fallback: Any = None

        if (
            not allow_fallback
            and importlib.util.find_spec("langchain_postgres") is None
            and importlib.util.find_spec("langchain_community") is None
        ):
            raise ImportError(
                "PostgreSQL PGVector dependencies are missing. "
                "Install 'langchain-postgres' (or 'langchain-community' + 'pgvector' + 'sqlalchemy')."
            )

        self.embedding_function = resolve_embedding(
            embedding=embedding or embedding_function or embedding_model,
            **kwargs,
        )

        try:
            self.store = self._init_pgvector_store(connection_string, collection_name)
        except ImportError as err:
            if not allow_fallback:
                raise ImportError(
                    "PostgreSQL PGVector dependencies are missing. "
                    "Install 'langchain-postgres' (or 'langchain-community' + 'pgvector' + 'sqlalchemy')."
                ) from err
            warnings.warn(
                f"PGVector unavailable ({err}); falling back to ephemeral InMemoryDB.",
                RuntimeWarning,
                stacklevel=2,
            )
            logger.warning("PGVector unavailable (%s); falling back to InMemoryDB.", err)
            from synapse.database.memory import InMemoryDB

            self._fallback = InMemoryDB(
                embedding=embedding,
                embedding_model=embedding_model,
                embedding_function=self.embedding_function,
            )
        except Exception as err:
            if not allow_fallback:
                raise
            warnings.warn(
                f"PGVector connection failed ({err}); falling back to ephemeral InMemoryDB.",
                RuntimeWarning,
                stacklevel=2,
            )
            logger.warning("PGVector connection failed (%s); falling back to InMemoryDB.", err)
            from synapse.database.memory import InMemoryDB

            self._fallback = InMemoryDB(
                embedding=embedding,
                embedding_model=embedding_model,
                embedding_function=self.embedding_function,
            )

    def _init_pgvector_store(self, connection_string: str, collection_name: str) -> Any:
        try:
            from langchain_postgres import PGVector  # type: ignore[import-not-found]

            return PGVector(
                embeddings=self.embedding_function,
                collection_name=collection_name,
                connection=connection_string,
            )
        except ImportError:
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", category=DeprecationWarning)
                from langchain_community.vectorstores import PGVector as CommunityPGVector

            return CommunityPGVector(
                connection_string=connection_string,
                collection_name=collection_name,
                embedding_function=self.embedding_function,
            )

    def add_documents(
        self,
        documents: list[Document],
        embeddings: list[list[float]] | None = None,
    ) -> list[str]:
        """Upserts documents into PGVector, honoring precomputed `embeddings` when provided."""
        if not documents:
            return []
        if self._fallback is not None:
            return self._fallback.add_documents(documents, embeddings)

        if embeddings is not None and hasattr(self.store, "add_embeddings"):
            texts = [d.page_content for d in documents]
            metadatas = [dict(d.metadata or {}) for d in documents]
            vecs = [_to_float_list(v) for v in embeddings]
            ids = [
                str(d.metadata["chunk_id"])
                for d in documents
                if d.metadata.get("chunk_id") is not None
            ]
            if len(ids) == len(documents):
                return self.store.add_embeddings(
                    texts=texts,
                    embeddings=vecs,
                    metadatas=metadatas,
                    ids=ids,
                )
            return self.store.add_embeddings(
                texts=texts,
                embeddings=vecs,
                metadatas=metadatas,
            )

        return self.store.add_documents(documents)

    def similarity_search(
        self,
        query: str,
        k: int = 4,
        filter_dict: dict[str, Any] | None = None,
        query_embedding: list[float] | None = None,
    ) -> list[Document]:
        """Performs nearest-neighbor search in PGVector, honoring `query_embedding`."""
        if k <= 0:
            return []
        if self._fallback is not None:
            return self._fallback.similarity_search(
                query=query,
                k=k,
                filter_dict=filter_dict,
                query_embedding=query_embedding,
            )

        if query_embedding is not None and hasattr(self.store, "similarity_search_by_vector"):
            vec = _to_float_list(query_embedding)
            if filter_dict:
                return self.store.similarity_search_by_vector(vec, k=k, filter=filter_dict)
            return self.store.similarity_search_by_vector(vec, k=k)

        if filter_dict:
            return self.store.similarity_search(query=query, k=k, filter=filter_dict)
        return self.store.similarity_search(query=query, k=k)

    def delete(self, ids: list[str]) -> int:
        """Deletes documents by ID if supported by the underlying PGVector store."""
        if not ids:
            return 0
        if self._fallback is not None:
            return self._fallback.delete(ids)
        if self.store is not None and hasattr(self.store, "delete"):
            str_ids = [str(i) for i in ids]
            self.store.delete(ids=str_ids)
            return len(str_ids)
        return 0

    def count(self) -> int:
        """Returns the number of documents in the PGVector collection."""
        if self._fallback is not None:
            return self._fallback.count()
        if self.store is None:
            return 0
        try:
            from sqlalchemy import func, select

            if hasattr(self.store, "_make_sync_session"):
                with self.store._make_sync_session() as session:
                    col = self.store.get_collection(session)
                    if col is None:
                        return 0
                    stmt = select(func.count(self.store.EmbeddingStore.id)).where(
                        self.store.EmbeddingStore.collection_id == col.uuid
                    )
                    return int(session.scalar(stmt) or 0)
        except Exception:
            return 0
        return 0

    def clear(self) -> None:
        """Deletes all vectors in the PGVector collection."""
        if self._fallback is not None:
            self._fallback.clear()
            return
        if self.store is not None:
            try:
                if hasattr(self.store, "delete_collection"):
                    self.store.delete_collection()
            except Exception:
                pass  # nosec B110

    def close(self) -> None:
        """Disposes underlying SQLAlchemy engine/connections when present."""
        if self._fallback is not None:
            self._fallback.close()
            return
        if self.store is None:
            return
        for attr in ("_engine", "engine"):
            eng = getattr(self.store, attr, None)
            if eng is not None and hasattr(eng, "dispose"):
                try:
                    eng.dispose()
                except Exception:
                    pass  # nosec B110


def pgvector(
    connection_string: str,
    collection_name: str = "synapse_embeddings",
    embedding: Union[str, Any] | None = None,
    embedding_model: str | None = None,
    embedding_function: Any | None = None,
    allow_fallback: bool = False,
    **kwargs: Any,
) -> PGVectorDB:
    """Factory helper to configure a PostgreSQL PGVector database instance."""
    return PGVectorDB(
        connection_string=connection_string,
        collection_name=collection_name,
        embedding=embedding,
        embedding_model=embedding_model,
        embedding_function=embedding_function,
        allow_fallback=allow_fallback,
        **kwargs,
    )


__all__ = ["PGVectorDB", "pgvector"]
