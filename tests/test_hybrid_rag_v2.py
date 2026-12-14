"""Tests for Hybrid RAG 2.0: multi-hop graph BFS, BM25+RRF fusion, and Resource polish."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.documents import Document

from synapse.database.memory import InMemoryDB
from synapse.graph.base import BaseGraphStore
from synapse.graph.neo4j_store import Neo4jGraph
from synapse.graph.networkx_store import NetworkXGraph
from synapse.rag.hybrid_rag import HybridRAGEngine
from synapse.resource.resource import Resource
from synapse.storage.graph_store import PersistentGraphStore
from synapse.storage.vector_store import VectorStorage


class _CustomBaseGraph(BaseGraphStore):
    """Minimal custom BaseGraphStore implementation using BaseGraphStore.find_neighborhood."""

    def __init__(self) -> None:
        self._nodes: dict[str, dict[str, Any]] = {}
        self._edges: list[tuple[str, str, str]] = []

    def add_node_entity(
        self,
        name: str,
        entity_type: str = "Default",
        color: str | None = None,
        attributes: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self._nodes[name] = {"name": name, "type": entity_type, **(attributes or {})}

    def add_relation(
        self,
        source: str,
        relation: str,
        target: str,
        source_type: str = "Default",
        target_type: str = "Default",
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self.add_node_entity(source, entity_type=source_type)
        self.add_node_entity(target, entity_type=target_type)
        self._edges.append((source, relation, target))

    def find_relation_for(self, entity: str) -> list[str]:
        target_lower = entity.strip().lower()
        return [
            f"{s} -> {r} -> {t}"
            for s, r, t in self._edges
            if s.lower() == target_lower or t.lower() == target_lower
        ]

    def get_3d_payload(self) -> dict[str, Any]:
        return {"nodes": list(self._nodes.values()), "links": []}

    def get_stats(self) -> dict[str, Any]:
        return {"total_nodes": len(self._nodes), "total_edges": len(self._edges)}


class _AdversarialDenseEmbedding:
    """Deterministic embedding stub that ranks decoy docs higher than exact-ID docs."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return [1.0, 0.0, 0.0]

    @staticmethod
    def _embed(text: str) -> list[float]:
        if "ERR_409_CONFLICT" in text or "SYN-142" in text:
            # Orthogonal / low cosine similarity to query vector [1, 0, 0]
            return [0.05, 0.99, 0.0]
        if "decoy" in text.lower():
            # Artificially high dense similarity
            return [0.99, 0.01, 0.0]
        return [0.5, 0.5, 0.0]


def _seed_chain_graph(store: BaseGraphStore) -> None:
    store.add_relation("Alice", "DIRECTS", "CoreInfra")
    store.add_relation("CoreInfra", "OWNS", "AuthService")
    store.add_relation("AuthService", "USES", "RedisCache")
    store.add_relation("RedisCache", "DEPLOYED_IN", "US-East")


def test_find_neighborhood_multihop_across_graph_stores(tmp_path: Path) -> None:
    stores: list[BaseGraphStore] = [
        NetworkXGraph(),
        PersistentGraphStore(filepath=tmp_path / "graph.json"),
        _CustomBaseGraph(),
    ]

    for store in stores:
        _seed_chain_graph(store)

        hop1 = store.find_neighborhood("alice", max_hops=1)
        assert hop1 == ["Alice -> DIRECTS -> CoreInfra"]

        hop2 = store.find_neighborhood("alice", max_hops=2)
        assert "Alice -> DIRECTS -> CoreInfra" in hop2
        assert "CoreInfra -> OWNS -> AuthService" in hop2
        assert "AuthService -> USES -> RedisCache" not in hop2

        hop3 = store.find_neighborhood("Alice", max_hops=3)
        assert "Alice -> DIRECTS -> CoreInfra" in hop3
        assert "CoreInfra -> OWNS -> AuthService" in hop3
        assert "AuthService -> USES -> RedisCache" in hop3
        assert "RedisCache -> DEPLOYED_IN -> US-East" not in hop3

        capped = store.find_neighborhood("Alice", max_hops=4, max_facts=2)
        assert len(capped) == 2


def test_persistent_graph_store_reload_preserves_multihop(tmp_path: Path) -> None:
    graph_file = tmp_path / "persistent_graph.json"
    store = PersistentGraphStore(filepath=graph_file)
    _seed_chain_graph(store)

    reloaded = PersistentGraphStore(filepath=graph_file)
    facts = reloaded.find_neighborhood("alice", max_hops=2)
    assert "Alice -> DIRECTS -> CoreInfra" in facts
    assert "CoreInfra -> OWNS -> AuthService" in facts


def test_neo4j_fallback_neighborhood_without_driver(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    real_import = builtins.__import__

    def fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "neo4j":
            raise ImportError("neo4j not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    graph = Neo4jGraph()
    _seed_chain_graph(graph)
    facts = graph.find_neighborhood("Alice", max_hops=2)
    assert "Alice -> DIRECTS -> CoreInfra" in facts
    assert "CoreInfra -> OWNS -> AuthService" in facts


def test_hybrid_rag_retrieves_two_hop_triples(tmp_path: Path) -> None:
    graph = PersistentGraphStore(filepath=tmp_path / "rag_graph.json")
    graph.add_relation("Alice", "DIRECTS", "CoreInfra")
    graph.add_relation("CoreInfra", "OWNS", "AuthService")
    graph.add_relation("AuthService", "USES", "RedisCache")

    engine = HybridRAGEngine(vector_store=None, graph_store=graph)

    result_2hop = engine.retrieve_context("What does Alice oversee?", max_hops=2)
    assert "Alice" in result_2hop["entities_detected"]
    assert "Alice -> DIRECTS -> CoreInfra" in result_2hop["graph_facts"]
    assert "CoreInfra -> OWNS -> AuthService" in result_2hop["graph_facts"]
    assert "AuthService -> USES -> RedisCache" not in result_2hop["graph_facts"]
    assert "CoreInfra -> OWNS -> AuthService" in result_2hop["formatted_context"]

    result_1hop = engine.retrieve_context("What does Alice oversee?", max_hops=1)
    assert result_1hop["graph_facts"] == ["Alice -> DIRECTS -> CoreInfra"]


def test_bm25_rrf_boosts_exact_identifier_in_in_memory_db() -> None:
    emb = _AdversarialDenseEmbedding()
    db = InMemoryDB(embedding_function=emb)
    storage = VectorStorage(database=db)

    docs = [
        Document(
            page_content=f"Decoy service overview note #{i} about general system health.",
            metadata={"chunk_id": f"decoy_{i}", "env": "prod"},
        )
        for i in range(12)
    ]
    target_doc = Document(
        page_content="Incident postmortem: gateway failed with ERR_409_CONFLICT on token refresh.",
        metadata={"chunk_id": "incident_409", "env": "prod"},
    )
    filtered_out_doc = Document(
        page_content="Staging log: ERR_409_CONFLICT reproduced in staging.",
        metadata={"chunk_id": "staging_409", "env": "staging"},
    )
    storage.add_documents([*docs, target_doc, filtered_out_doc])

    engine = HybridRAGEngine(vector_store=storage)
    result = engine.retrieve_context(
        "Why did ERR_409_CONFLICT happen?",
        k=3,
        filter_dict={"env": "prod"},
    )

    returned_docs = result["vector_documents"]
    assert len(returned_docs) == 3
    assert returned_docs[0].metadata["chunk_id"] == "incident_409"
    assert all(doc.metadata["env"] == "prod" for doc in returned_docs)


def test_resource_strict_path_validation(tmp_path: Path) -> None:
    strict_res = Resource("docs", strict=True)
    with pytest.raises(FileNotFoundError):
        strict_res.add(str(tmp_path / "missing_guide.md"))

    with pytest.raises(FileNotFoundError):
        strict_res.add("./nonexistent_dir/notes")

    with pytest.raises(FileNotFoundError):
        strict_res.add("/nonexistent/absolute/path")

    # Plain raw text without path indicators is still allowed in strict mode
    strict_res.add("Architecture uses BM25 and RRF fusion.")
    assert len(strict_res) == 1

    # Per-call strict override on non-strict Resource
    lenient_res = Resource("lenient")
    lenient_res.add("missing.md")
    assert len(lenient_res) == 1
    with pytest.raises(FileNotFoundError):
        lenient_res.add("missing_again.txt", strict=True)


def test_resource_csv_and_json_ingestion(tmp_path: Path) -> None:
    csv_path = tmp_path / "services.csv"
    csv_path.write_text(
        "service,owner,tier\nAuthService,CoreInfra,critical\nBillingAPI,Payments,high\n",
        encoding="utf-8",
    )
    json_path = tmp_path / "config.json"
    json_path.write_text('{"service":"AuthService","retries":3}', encoding="utf-8")

    res = Resource("structured_data", strict=True)
    res.add(str(csv_path), str(json_path))
    assert len(res) == 2

    csv_content = res.documents[0].page_content
    assert "Row 1: service: AuthService | owner: CoreInfra | tier: critical" in csv_content
    assert "Row 2: service: BillingAPI | owner: Payments | tier: high" in csv_content

    json_content = res.documents[1].page_content
    assert json_content == json.dumps({"service": "AuthService", "retries": 3}, indent=2)


def test_resource_incremental_indexing_and_graph_extraction(tmp_path: Path) -> None:
    emb = _AdversarialDenseEmbedding()
    db_primary = InMemoryDB(embedding_function=emb)
    db_secondary = InMemoryDB(embedding_function=emb)
    graph = PersistentGraphStore(filepath=tmp_path / "res_graph.json")

    class _SyncModel:
        def __init__(self) -> None:
            self.calls = 0

        def extract_triples(self, text: str) -> list[dict[str, str]]:
            self.calls += 1
            if "Alice" in text:
                return [
                    {
                        "source": "Alice",
                        "relation": "MAINTAINS",
                        "target": "AuthService",
                        "source_type": "Person",
                        "target_type": "Service",
                    }
                ]
            return []

    class _AsyncModel:
        def __init__(self) -> None:
            self.calls = 0

        async def extract_triples(self, text: str) -> list[dict[str, str]]:
            self.calls += 1
            if "Bob" in text:
                return [
                    {
                        "source": "Bob",
                        "relation": "DEPLOYED",
                        "target": "RedisCache",
                        "source_type": "Person",
                        "target_type": "Cache",
                    }
                ]
            return []

    sync_model = _SyncModel()
    res = Resource("ops_notes")
    res.add("Alice maintains AuthService for login.")

    first_count = res.index_into(
        vector_store=db_primary,
        graph_store=graph,
        extract_graph=True,
        model=sync_model,
    )
    assert first_count == 1
    assert db_primary.count() == 1
    assert len(res._indexed_hashes) == 1
    assert sync_model.calls == 1
    assert "Alice -> MAINTAINS -> AuthService" in graph.find_relation_for("Alice")

    # Re-indexing without new content skips already-indexed chunks for same stores
    repeat_count = res.index_into(
        vector_store=db_primary,
        graph_store=graph,
        extract_graph=True,
        model=sync_model,
    )
    assert repeat_count == 0
    assert db_primary.count() == 1
    assert sync_model.calls == 1

    # Adding a new document only indexes the new chunk incrementally
    async_model = _AsyncModel()
    res.add("Bob deployed RedisCache in production.")
    delta_count = res.index_into(
        vector_store=db_primary,
        graph_store=graph,
        extract_graph=True,
        model=async_model,
    )
    assert delta_count == 1
    assert db_primary.count() == 2
    assert len(res._indexed_hashes) == 2
    assert async_model.calls == 1
    assert "Bob -> DEPLOYED -> RedisCache" in graph.find_relation_for("Bob")

    # Indexing into a different store indexes all chunks into that store
    other_store_count = res.index_into(vector_store=db_secondary)
    assert other_store_count == 2
    assert db_secondary.count() == 2
