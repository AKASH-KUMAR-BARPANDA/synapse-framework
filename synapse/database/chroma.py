"""ChromaDB vector database provider for Synapse."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from synapse.config import (
    DEFAULT_CHROMA_COLLECTION,
    DEFAULT_CHROMA_DIR,
)
from synapse.database.base import BaseVectorDB
from synapse.embeddings import resolve_embedding
from synapse.types import Document


def _to_float_list(vec: Any) -> list[float]:
    if hasattr(vec, "tolist"):
        return [float(x) for x in vec.tolist()]
    return [float(x) for x in vec]


class ChromaDB(BaseVectorDB):
    """ChromaDB vector database adapter supporting local disk, in-memory, or remote HTTP."""

    def __init__(
        self,
        path: str | Path | None = None,
        host: str | None = None,
        port: int | None = None,
        ssl: bool = False,
        headers: dict[str, str] | None = None,
        in_memory: bool = False,
        collection_name: str = DEFAULT_CHROMA_COLLECTION,
        embedding: str | Any | None = None,
        embedding_model: str | None = None,
        embedding_function: Any | None = None,
        **kwargs: Any,
    ) -> None:
        try:
            import chromadb as native_chromadb
        except ImportError as exc:
            raise ImportError(
                "chromadb is required for ChromaDB vector storage. "
                "Install it with: pip install 'synapse-framework[chromadb]'"
            ) from exc

        self.collection_name = collection_name
        self.embedding_function = resolve_embedding(
            embedding=embedding or embedding_function or embedding_model,
            **kwargs,
        )

        if host is not None:
            self.client = native_chromadb.HttpClient(
                host=host,
                port=port or 8000,
                ssl=ssl,
                headers=headers,
            )
        elif in_memory or path == ":memory:":
            self.client = native_chromadb.EphemeralClient()
        else:
            resolved_path = Path(path or DEFAULT_CHROMA_DIR).resolve()
            resolved_path.mkdir(parents=True, exist_ok=True)
            self.client = native_chromadb.PersistentClient(path=str(resolved_path))

        self.store: Any | None = None
        self._init_store()

    def _init_store(self) -> None:
        try:
            from langchain_chroma import Chroma  # type: ignore[import-not-found]

            self.store = Chroma(
                client=self.client,
                collection_name=self.collection_name,
                embedding_function=self.embedding_function,
            )
            self._collection = self.store._collection
        except ImportError:
            self.store = None
            self._collection = self.client.get_or_create_collection(name=self.collection_name)

    def _get_collection(self) -> Any:
        if getattr(self, "store", None) is not None and hasattr(self.store, "_collection"):
            return self.store._collection
        if getattr(self, "_collection", None) is None:
            self._collection = self.client.get_or_create_collection(name=self.collection_name)
        return self._collection

    def add_documents(
        self,
        documents: list[Document],
        embeddings: list[list[float]] | None = None,
    ) -> list[str]:
        """Upserts documents into ChromaDB, deduplicating any docs providing `chunk_id`."""
        if not documents:
            return []

        deduped: dict[str, tuple[Document, list[float] | None]] = {}
        for idx, doc in enumerate(documents):
            raw_cid = doc.metadata.get("chunk_id")
            cid = str(raw_cid) if raw_cid is not None and str(raw_cid) else str(uuid.uuid4())
            emb = (
                _to_float_list(embeddings[idx])
                if embeddings is not None and idx < len(embeddings)
                else None
            )
            deduped[cid] = (doc, emb)

        ids = list(deduped.keys())
        docs_to_insert = [pair[0] for pair in deduped.values()]
        has_all_vecs = embeddings is not None and all(p[1] is not None for p in deduped.values())

        if has_all_vecs:
            vecs_to_insert = [pair[1] for pair in deduped.values() if pair[1] is not None]
            self._get_collection().upsert(
                ids=ids,
                embeddings=vecs_to_insert,
                documents=[d.page_content for d in docs_to_insert],
                metadatas=[d.metadata or None for d in docs_to_insert],
            )
            return ids

        if self.store is not None:
            return self.store.add_documents(documents=docs_to_insert, ids=ids)

        vecs_computed = [
            _to_float_list(v)
            for v in self.embedding_function.embed_documents([d.page_content for d in docs_to_insert])
        ]
        self._get_collection().upsert(
            ids=ids,
            embeddings=vecs_computed,
            documents=[d.page_content for d in docs_to_insert],
            metadatas=[d.metadata or None for d in docs_to_insert],
        )
        return ids

    def similarity_search(
        self,
        query: str,
        k: int = 4,
        filter_dict: dict[str, Any] | None = None,
        query_embedding: list[float] | None = None,
    ) -> list[Document]:
        """Performs semantic search in ChromaDB, honoring `query_embedding` when supplied."""
        if k <= 0:
            return []

        if query_embedding is None and self.store is not None:
            return self.store.similarity_search(query=query, k=k, filter=filter_dict)

        total = self.count()
        if total == 0:
            return []

        q_vec = (
            _to_float_list(query_embedding)
            if query_embedding is not None
            else _to_float_list(self.embedding_function.embed_query(query))
        )
        col = self._get_collection()
        res = col.query(
            query_embeddings=[q_vec],
            n_results=min(int(k), total),
            where=filter_dict or None,
            include=["documents", "metadatas"],
        )
        raw_docs = (res.get("documents") or [[]])[0]
        raw_metas = (res.get("metadatas") or [[]])[0]
        docs: list[Document] = []
        for idx, text in enumerate(raw_docs):
            meta = raw_metas[idx] if idx < len(raw_metas) and isinstance(raw_metas[idx], dict) else {}
            docs.append(Document(page_content=str(text or ""), metadata=dict(meta)))
        return docs

    def delete(self, ids: list[str]) -> int:
        """Deletes document records from the ChromaDB collection by ID."""
        if not ids:
            return 0
        str_ids = [str(i) for i in ids]
        self._get_collection().delete(ids=str_ids)
        return len(str_ids)

    def count(self) -> int:
        """Returns total document count in the collection."""
        try:
            col = self.client.get_collection(self.collection_name)
            return int(col.count())
        except Exception:
            return 0

    def clear(self) -> None:
        """Deletes and recreates the collection."""
        try:
            self.client.delete_collection(self.collection_name)
        except Exception:
            pass  # nosec B110
        self._collection = None
        self._init_store()

    def close(self) -> None:
        """Stops any underlying Chroma client system resources when supported."""
        client = getattr(self, "client", None)
        if client is None:
            return
        try:
            if hasattr(client, "close") and callable(client.close):
                client.close()
            elif hasattr(client, "_system") and hasattr(client._system, "stop"):
                client._system.stop()
        except Exception:
            pass  # nosec B110


def chromadb(
    path: str | Path | None = None,
    host: str | None = None,
    port: int | None = None,
    ssl: bool = False,
    headers: dict[str, str] | None = None,
    in_memory: bool = False,
    collection_name: str = DEFAULT_CHROMA_COLLECTION,
    embedding: str | Any | None = None,
    embedding_model: str | None = None,
    embedding_function: Any | None = None,
    **kwargs: Any,
) -> ChromaDB:
    """Factory helper to configure a ChromaDB vector database instance."""
    return ChromaDB(
        path=path,
        host=host,
        port=port,
        ssl=ssl,
        headers=headers,
        in_memory=in_memory,
        collection_name=collection_name,
        embedding=embedding,
        embedding_model=embedding_model,
        embedding_function=embedding_function,
        **kwargs,
    )


__all__ = ["ChromaDB", "chromadb"]
