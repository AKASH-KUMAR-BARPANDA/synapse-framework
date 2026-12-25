"""Qdrant vector database provider for Synapse."""

from __future__ import annotations

import logging
import uuid
import warnings
from typing import Any, Union

from synapse.database.base import BaseVectorDB
from synapse.embeddings import resolve_embedding
from synapse.types import Document

logger = logging.getLogger("synapse.database.qdrant")


def _to_float_list(vec: Any) -> list[float]:
    if hasattr(vec, "tolist"):
        return [float(x) for x in vec.tolist()]
    return [float(x) for x in vec]


class QdrantDB(BaseVectorDB):
    """Qdrant vector database adapter supporting local memory, disk, or remote cloud cluster."""

    def __init__(
        self,
        location: str | None = ":memory:",
        url: str | None = None,
        api_key: str | None = None,
        path: str | None = None,
        collection_name: str = "synapse_collection",
        embedding: Union[str, Any] | None = None,
        embedding_model: str | None = None,
        embedding_function: Any | None = None,
        allow_fallback: bool = False,
        **kwargs: Any,
    ) -> None:
        self.collection_name = collection_name
        self.url = url
        self.location = location
        self.api_key = api_key
        self.path = path
        self.client: Any = None
        self.store: Any = None
        self._models: Any = None
        self._fallback: Any = None

        try:
            from qdrant_client import QdrantClient, models

            self.embedding_function = resolve_embedding(
                embedding=embedding or embedding_function or embedding_model,
                **kwargs,
            )
            self._models = models
            if url is not None:
                self.client = QdrantClient(url=url, api_key=api_key)
            elif path is not None:
                self.client = QdrantClient(path=path)
            else:
                self.client = QdrantClient(location=location or ":memory:")
            self.store = self.client
        except ImportError as exc:
            if not allow_fallback or url is not None or path is not None:
                raise ImportError(
                    "qdrant-client is not installed. "
                    "Install it with: pip install 'synapse-framework[qdrant]'"
                ) from exc
            self.embedding_function = resolve_embedding(
                embedding=embedding or embedding_function or embedding_model,
                **kwargs,
            )
            warnings.warn(
                "qdrant-client is not installed; QdrantDB is falling back to ephemeral InMemoryDB. "
                "Install it with: pip install 'synapse-framework[qdrant]'",
                RuntimeWarning,
                stacklevel=2,
            )
            logger.warning("qdrant-client not installed; falling back to InMemoryDB.")
            from synapse.database.memory import InMemoryDB

            self._fallback = InMemoryDB(
                embedding=embedding,
                embedding_model=embedding_model,
                embedding_function=self.embedding_function,
            )

    def _ensure_collection(self, vector_size: int) -> None:
        """Creates the Qdrant collection if it does not already exist."""
        if not self.client.collection_exists(self.collection_name):
            self.client.create_collection(
                collection_name=self.collection_name,
                vectors_config=self._models.VectorParams(
                    size=vector_size,
                    distance=self._models.Distance.COSINE,
                ),
            )

    @staticmethod
    def _point_id_for_doc(doc: Document) -> str:
        chunk_id = doc.metadata.get("chunk_id")
        if chunk_id:
            return str(uuid.uuid5(uuid.NAMESPACE_OID, str(chunk_id)))
        return str(uuid.uuid4())

    def add_documents(
        self,
        documents: list[Document],
        embeddings: list[list[float]] | None = None,
    ) -> list[str]:
        """Upserts documents into Qdrant."""
        if not documents:
            return []

        if self._fallback is not None:
            return self._fallback.add_documents(documents, embeddings)

        texts = [doc.page_content for doc in documents]
        vecs = (
            embeddings
            if embeddings is not None
            else self.embedding_function.embed_documents(texts)
        )
        vec_list = [_to_float_list(v) for v in vecs]
        if not vec_list:
            return []

        self._ensure_collection(len(vec_list[0]))
        points: list[Any] = []
        ids: list[str] = []
        for doc, vec in zip(documents, vec_list):
            pid = self._point_id_for_doc(doc)
            ids.append(pid)
            points.append(
                self._models.PointStruct(
                    id=pid,
                    vector=vec,
                    payload={
                        "page_content": doc.page_content,
                        "metadata": dict(doc.metadata),
                    },
                )
            )

        self.client.upsert(collection_name=self.collection_name, points=points)
        return ids

    def _build_filter(self, filter_dict: dict[str, Any] | None) -> Any:
        if not filter_dict:
            return None
        conditions = [
            self._models.FieldCondition(
                key=f"metadata.{k}",
                match=self._models.MatchValue(value=v),
            )
            for k, v in filter_dict.items()
        ]
        return self._models.Filter(must=conditions)

    def similarity_search(
        self,
        query: str,
        k: int = 4,
        filter_dict: dict[str, Any] | None = None,
        query_embedding: list[float] | None = None,
    ) -> list[Document]:
        """Performs nearest-neighbor search in Qdrant."""
        if k <= 0:
            return []

        if self._fallback is not None:
            return self._fallback.similarity_search(
                query=query,
                k=k,
                filter_dict=filter_dict,
                query_embedding=query_embedding,
            )

        if not self.client.collection_exists(self.collection_name):
            return []

        q_vec_raw = (
            query_embedding
            if query_embedding is not None
            else self.embedding_function.embed_query(query)
        )
        q_vec = _to_float_list(q_vec_raw)
        q_filter = self._build_filter(filter_dict)
        res = self.client.query_points(
            collection_name=self.collection_name,
            query=q_vec,
            query_filter=q_filter,
            limit=k,
        )
        docs: list[Document] = []
        for pt in getattr(res, "points", []) or []:
            payload = pt.payload or {}
            docs.append(
                Document(
                    page_content=str(payload.get("page_content", "")),
                    metadata=dict(payload.get("metadata") or {}),
                )
            )
        return docs

    def delete(self, ids: list[str]) -> int:
        """Deletes points by ID (or deterministic chunk_id UUID5 mapping)."""
        if not ids:
            return 0
        if self._fallback is not None:
            return self._fallback.delete(ids)
        if self.client is None or not self.client.collection_exists(self.collection_name):
            return 0

        point_ids: list[str] = []
        for raw_id in ids:
            s = str(raw_id)
            try:
                uuid.UUID(s)
                point_ids.append(s)
            except ValueError:
                point_ids.append(str(uuid.uuid5(uuid.NAMESPACE_OID, s)))

        self.client.delete(
            collection_name=self.collection_name,
            points_selector=self._models.PointIdsList(points=point_ids),
        )
        return len(point_ids)

    def count(self) -> int:
        """Returns the number of points stored in the Qdrant collection."""
        if self._fallback is not None:
            return self._fallback.count()
        if self.client is None:
            return 0
        try:
            if not self.client.collection_exists(self.collection_name):
                return 0
            res = self.client.get_collection(self.collection_name)
            return int(
                getattr(res, "points_count", None)
                or getattr(res, "vectors_count", None)
                or getattr(res, "indexed_vectors_count", None)
                or 0
            )
        except Exception:
            return 0

    def clear(self) -> None:
        """Deletes the Qdrant collection so future writes start clean."""
        if self._fallback is not None:
            self._fallback.clear()
            return
        if self.client is None:
            return
        try:
            if self.client.collection_exists(self.collection_name):
                self.client.delete_collection(self.collection_name)
        except Exception:
            pass  # nosec B110

    def close(self) -> None:
        """Closes Qdrant client connections and releases local file locks."""
        if self._fallback is not None:
            self._fallback.close()
            return
        if self.client is not None:
            try:
                if hasattr(self.client, "close"):
                    self.client.close()
            except Exception:
                pass  # nosec B110
            self.client = None
            self.store = None


def qdrant(
    location: str | None = ":memory:",
    url: str | None = None,
    api_key: str | None = None,
    path: str | None = None,
    collection_name: str = "synapse_collection",
    embedding: Union[str, Any] | None = None,
    embedding_model: str | None = None,
    embedding_function: Any | None = None,
    allow_fallback: bool = False,
    **kwargs: Any,
) -> QdrantDB:
    """Factory helper to configure a Qdrant vector database instance."""
    return QdrantDB(
        location=location,
        url=url,
        api_key=api_key,
        path=path,
        collection_name=collection_name,
        embedding=embedding,
        embedding_model=embedding_model,
        embedding_function=embedding_function,
        allow_fallback=allow_fallback,
        **kwargs,
    )


__all__ = ["QdrantDB", "qdrant"]
