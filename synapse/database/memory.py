"""Pure in-memory vector database backend with optional Rust Turbo acceleration."""

from __future__ import annotations

import heapq
import logging
import math
import threading
import uuid
from typing import Any, Union

from synapse.database.base import BaseVectorDB
from synapse.embeddings import resolve_embedding
from synapse.types import Document

logger = logging.getLogger("synapse.database.memory")


def _get_turbo() -> Any | None:
    """Safely resolves the optional Rust accelerator module when available."""
    try:
        from synapse._accel import get_turbo

        return get_turbo()
    except ImportError:
        return None


def _to_float_list(vec: Any) -> list[float]:
    if hasattr(vec, "tolist"):
        return [float(x) for x in vec.tolist()]
    return [float(x) for x in vec]


class InMemoryDB(BaseVectorDB):
    """Pure in-memory vector database using cosine similarity in RAM."""

    def __init__(
        self,
        embedding: Union[str, Any] | None = None,
        embedding_model: str | None = None,
        embedding_function: Any | None = None,
        **kwargs: Any,
    ) -> None:
        """Initializes the in-memory vector database."""
        self.embedding_function = resolve_embedding(
            embedding=embedding or embedding_function or embedding_model,
            **kwargs,
        )
        # Store as dict {doc_id: (vec, doc, norm_vec)} for O(1) upserts and fast lookups
        self._entries: dict[str, tuple[list[float], Document, float]] = {}
        self._lock = threading.RLock()
        self._mutation_seq: int = 0
        self._vector_dim: int | None = None
        self._mixed_dims: bool = False
        self._turbo_index: Any | None = None
        self._turbo_synced_state: tuple[int, int, int] = (-1, -1, -1)
        self._id_to_slot: dict[str, int] = {}

    def _cosine_similarity(
        self, a: list[float], b: list[float], norm_a: float, norm_b: float
    ) -> float:
        """Calculates cosine similarity between two vector embeddings."""
        if norm_a == 0.0 or norm_b == 0.0:
            return 0.0
        dot = sum(x * y for x, y in zip(a, b))
        return dot / (norm_a * norm_b)

    def _ensure_turbo_synced(self, turbo: Any) -> bool:
        """Rebuilds or confirms TurboVectorIndex parity with `self._entries`."""
        if self._mixed_dims or not hasattr(turbo, "TurboVectorIndex"):
            return False

        expected_state = (id(turbo), len(self._entries), self._mutation_seq)
        if self._turbo_index is not None and self._turbo_synced_state == expected_state:
            return True

        if not self._entries:
            self._turbo_index = turbo.TurboVectorIndex(None)
            self._id_to_slot = {}
            self._vector_dim = None
            self._turbo_synced_state = expected_state
            return True

        dims = {len(vec) for vec, _, _ in self._entries.values()}
        if len(dims) > 1:
            self._mixed_dims = True
            self._turbo_index = None
            self._id_to_slot = {}
            return False

        dim = next(iter(dims))
        self._vector_dim = dim
        idx = turbo.TurboVectorIndex(dim)
        ids = list(self._entries.keys())
        vecs = [self._entries[did][0] for did in ids]
        slots = idx.upsert_batch(ids, vecs)
        self._id_to_slot = dict(zip(ids, slots))
        self._turbo_index = idx
        self._turbo_synced_state = expected_state
        return True

    def add_documents(
        self,
        documents: list[Document],
        embeddings: list[list[float]] | None = None,
    ) -> list[str]:
        """Upserts documents into memory with O(1) dict operations."""
        if not documents:
            return []

        texts = [doc.page_content for doc in documents]
        vecs_raw = (
            embeddings
            if embeddings is not None
            else self.embedding_function.embed_documents(texts)
        )
        assigned_ids: list[str] = []
        vec_lists: list[list[float]] = []

        with self._lock:
            for doc, raw_vec in zip(documents, vecs_raw):
                vec = _to_float_list(raw_vec)
                doc_id = str(
                    doc.metadata.get("chunk_id")
                    or getattr(doc, "id", None)
                    or uuid.uuid4()
                )
                vec_norm = math.sqrt(sum(y * y for y in vec))
                if self._vector_dim is None:
                    self._vector_dim = len(vec)
                elif len(vec) != self._vector_dim:
                    self._mixed_dims = True

                self._entries[doc_id] = (vec, doc, vec_norm)
                assigned_ids.append(doc_id)
                vec_lists.append(vec)

            self._mutation_seq += 1

            turbo = _get_turbo()
            if (
                turbo is not None
                and not self._mixed_dims
                and self._turbo_index is not None
                and self._turbo_synced_state[0] == id(turbo)
                and self._turbo_synced_state[1] + len(assigned_ids) >= len(self._entries)
            ):
                try:
                    slots = self._turbo_index.upsert_batch(assigned_ids, vec_lists)
                    for did, slot in zip(assigned_ids, slots):
                        self._id_to_slot[did] = int(slot)
                    self._turbo_synced_state = (
                        id(turbo),
                        len(self._entries),
                        self._mutation_seq,
                    )
                except Exception:
                    self._turbo_index = None

        return assigned_ids

    def upsert(
        self,
        documents: list[Document],
        embeddings: list[list[float]] | None = None,
    ) -> list[str]:
        """Alias for `add_documents` with deterministic chunk_id upsert semantics."""
        return self.add_documents(documents=documents, embeddings=embeddings)

    def delete(self, ids: list[str]) -> int:
        """Deletes stored documents matching any of `ids`, returning removed count."""
        if not ids:
            return 0
        removed_ids: list[str] = []
        with self._lock:
            for raw_id in ids:
                did = str(raw_id)
                if did in self._entries:
                    self._entries.pop(did, None)
                    self._id_to_slot.pop(did, None)
                    removed_ids.append(did)
            if removed_ids:
                self._mutation_seq += 1
                if not self._entries:
                    self._vector_dim = None
                    self._mixed_dims = False
                if self._turbo_index is not None:
                    try:
                        self._turbo_index.delete(removed_ids)
                        self._turbo_synced_state = (
                            self._turbo_synced_state[0],
                            len(self._entries),
                            self._mutation_seq,
                        )
                    except Exception:
                        self._turbo_index = None
        return len(removed_ids)

    def similarity_search(
        self,
        query: str,
        k: int = 4,
        filter_dict: dict[str, Any] | None = None,
        query_embedding: list[float] | None = None,
    ) -> list[Document]:
        """Performs nearest-neighbor search in RAM using cosine similarity and min-heap."""
        if k <= 0:
            return []

        with self._lock:
            if not self._entries:
                return []

            q_vec_raw = (
                query_embedding
                if query_embedding is not None
                else self.embedding_function.embed_query(query)
            )
            q_vec = _to_float_list(q_vec_raw)
            q_norm = math.sqrt(sum(x * x for x in q_vec))
            if q_norm == 0.0:
                return []

            turbo = _get_turbo()
            if (
                turbo is not None
                and not self._mixed_dims
                and self._ensure_turbo_synced(turbo)
                and (self._vector_dim is None or len(q_vec) == self._vector_dim)
            ):
                try:
                    allowed_slots: list[int] | None = None
                    if filter_dict:
                        allowed_slots = [
                            self._id_to_slot[did]
                            for did, (_, doc, _) in self._entries.items()
                            if all(doc.metadata.get(kf) == vf for kf, vf in filter_dict.items())
                            and did in self._id_to_slot
                        ]
                        if not allowed_slots:
                            return []

                    hits = self._turbo_index.search(q_vec, int(k), allowed_slots)
                    return [
                        self._entries[did][1]
                        for did, _score in hits
                        if did in self._entries
                    ]
                except Exception as exc:
                    logger.debug("TurboVectorIndex search fallback to pure Python: %s", exc)

            scored: list[tuple[float, Document]] = []
            for vec, doc, vec_norm in self._entries.values():
                if filter_dict:
                    match = all(
                        doc.metadata.get(kf) == vf for kf, vf in filter_dict.items()
                    )
                    if not match:
                        continue

                score = self._cosine_similarity(q_vec, vec, q_norm, vec_norm)
                scored.append((score, doc))

            if not scored:
                return []

            top_matches = heapq.nlargest(k, scored, key=lambda x: x[0])
            return [doc for _, doc in top_matches]

    def count(self) -> int:
        """Returns the number of documents stored in RAM."""
        with self._lock:
            return len(self._entries)

    def clear(self) -> None:
        """Clears all in-memory entries."""
        with self._lock:
            self._entries.clear()
            self._id_to_slot.clear()
            self._vector_dim = None
            self._mixed_dims = False
            self._mutation_seq += 1
            if self._turbo_index is not None:
                try:
                    self._turbo_index.clear()
                except Exception:
                    self._turbo_index = None


def in_memory(
    embedding: Union[str, Any] | None = None,
    embedding_model: str | None = None,
    embedding_function: Any | None = None,
    **kwargs: Any,
) -> InMemoryDB:
    """Factory helper creating an ephemeral in-memory vector database."""
    return InMemoryDB(
        embedding=embedding,
        embedding_model=embedding_model,
        embedding_function=embedding_function,
        **kwargs,
    )


__all__ = ["InMemoryDB", "in_memory"]
