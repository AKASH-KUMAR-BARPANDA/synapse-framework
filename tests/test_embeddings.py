"""Test suite for pluggable embedding models in Synapse."""

from __future__ import annotations

import hashlib
import math
import os
import re
import tempfile
from pathlib import Path

import pytest
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings

from synapse import BaseApp
from synapse.database import chromadb, in_memory, qdrant
from synapse.embeddings import minilm, resolve_embedding
from synapse.embeddings.base import LazyFastEmbedEmbeddings
from synapse.models import OllamaModel
from synapse.resource import Resource
from synapse.storage import vectorStorage


class _DeterministicEmbeddings(Embeddings):
    """Fast deterministic 384-dim token-hashed embeddings for offline/uncached ONNX tests."""

    DIM = 384

    def _embed(self, text: str) -> list[float]:
        vec = [0.0] * self.DIM
        tokens = re.findall(r"[a-z0-9]+", text.lower()) or [text.lower()]
        for token in tokens:
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % self.DIM
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


def _is_fastembed_model_cached(onnx_repo_suffix: str) -> bool:
    """Returns True when a FastEmbed ONNX snapshot exists in local cache directories."""
    cache_roots: list[Path] = []
    env_cache = os.getenv("FASTEMBED_CACHE_PATH")
    if env_cache:
        cache_roots.append(Path(env_cache))
    cache_roots.append(Path(tempfile.gettempdir()) / "fastembed_cache")
    cache_roots.append(Path.home() / ".cache" / "fastembed")

    repo_dir_name = f"models--Qdrant--{onnx_repo_suffix}"
    for root in cache_roots:
        snapshots_dir = root / repo_dir_name / "snapshots"
        if snapshots_dir.is_dir() and any(snapshots_dir.rglob("*.onnx")):
            return True
    return False


@pytest.fixture(autouse=True)
def _mock_uncached_fastembed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Avoids multi-second/offline HuggingFace downloads when ONNX models aren't cached."""
    bge_cached = _is_fastembed_model_cached("bge-small-en-v1.5-onnx-Q")
    minilm_cached = _is_fastembed_model_cached("all-MiniLM-L6-v2-onnx")
    if bge_cached and minilm_cached:
        return

    original_get_inner = LazyFastEmbedEmbeddings._get_inner
    deterministic = _DeterministicEmbeddings()

    def _safe_get_inner(self: LazyFastEmbedEmbeddings) -> Embeddings:
        if self.model_name == "sentence-transformers/all-MiniLM-L6-v2" and not minilm_cached:
            return deterministic
        if self.model_name == "BAAI/bge-small-en-v1.5" and not bge_cached:
            return deterministic
        return original_get_inner(self)

    monkeypatch.setattr(LazyFastEmbedEmbeddings, "_get_inner", _safe_get_inner)


def test_embedding_resolution() -> None:
    """Tests default BGE FastEmbed, MiniLM alias/factory, and custom embedding passthrough."""
    emb_default = resolve_embedding()
    assert isinstance(emb_default, LazyFastEmbedEmbeddings)
    assert emb_default.model_name == "BAAI/bge-small-en-v1.5"
    vec_def = emb_default.embed_query("testing default embedding")
    assert len(vec_def) == 384

    emb_minilm = resolve_embedding("minilm")
    assert isinstance(emb_minilm, LazyFastEmbedEmbeddings)
    assert emb_minilm.model_name == "sentence-transformers/all-MiniLM-L6-v2"
    vec_mini = emb_minilm.embed_query("testing minilm embedding")
    assert len(vec_mini) == 384

    emb_factory = minilm()
    assert isinstance(emb_factory, LazyFastEmbedEmbeddings)
    assert emb_factory.model_name == "sentence-transformers/all-MiniLM-L6-v2"
    vec_fac = emb_factory.embed_query("testing minilm factory")
    assert len(vec_fac) == 384

    class MockCustomEmbedding:
        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            return [[0.1, 0.2, 0.3] for _ in texts]

        def embed_query(self, text: str) -> list[float]:
            return [0.1, 0.2, 0.3]

    mock_emb = MockCustomEmbedding()
    resolved_mock = resolve_embedding(mock_emb)
    assert resolved_mock is mock_emb
    assert resolved_mock.embed_query("test") == [0.1, 0.2, 0.3]


def test_chroma_with_minilm(tmp_path: Path) -> None:
    """Tests ChromaDB vector storage with MiniLM embedding alias."""
    db_path = tmp_path / "chroma_minilm"
    db = chromadb(path=db_path, embedding="minilm")
    storage = vectorStorage(database=db)

    docs = [
        Document(page_content="Synapse supports pluggable MiniLM ONNX embeddings.", metadata={"source": "test"}),
        Document(page_content="Apples and bananas are nutritious fruits.", metadata={"source": "food"}),
    ]
    storage.add_documents(docs)
    assert storage.count() == 2

    results = storage.similarity_search("MiniLM embedding models", k=1)
    assert len(results) == 1
    assert "MiniLM" in results[0].page_content


def test_qdrant_with_minilm_and_fastembed() -> None:
    """Tests Qdrant in-memory storage with MiniLM and FastEmbed BGE embeddings."""
    q_mini = qdrant(location=":memory:", embedding="minilm")
    docs = [
        Document(page_content="Qdrant vector engine running with MiniLM.", metadata={"engine": "qdrant"}),
    ]
    q_mini.add_documents(docs)
    assert q_mini.count() == 1

    search_res = q_mini.similarity_search("Qdrant engine", k=1)
    assert len(search_res) == 1
    assert "Qdrant" in search_res[0].page_content

    q_bge = qdrant(location=":memory:", embedding="fastembed")
    q_bge.add_documents([Document(page_content="Qdrant with BGE embeddings.", metadata={})])
    assert q_bge.count() == 1


def test_in_memory_db_with_minilm() -> None:
    """Tests InMemoryDB with MiniLM embeddings."""
    mem_db = in_memory(embedding="minilm")
    mem_db.add_documents([
        Document(page_content="Ephemeral RAM storage running MiniLM vectors.", metadata={"id": "ram"}),
    ])
    assert mem_db.count() == 1

    matches = mem_db.similarity_search("RAM vectors", k=1)
    assert len(matches) == 1
    assert "MiniLM" in matches[0].page_content


def test_base_app_with_custom_embedding(tmp_path: Path) -> None:
    """Tests BaseApp integration with MiniLM vector storage."""
    storage = vectorStorage(database=in_memory(embedding="minilm"))

    app = BaseApp(
        title="MiniLM Intelligence",
        data_dir=tmp_path / "app_data",
        model=OllamaModel(),
        persistent_storage=storage,
    )

    res = Resource("minilm_resource")
    res.add("MiniLM produces compact 384-dimensional vectors with high performance.")
    app.add_resource(res)

    assert app.vector_store.count() == 1
    results = app.vector_store.similarity_search("compact vectors", k=1)
    assert len(results) == 1
    assert "384-dimensional" in results[0].page_content


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
