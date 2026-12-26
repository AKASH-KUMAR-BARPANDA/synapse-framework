"""Comprehensive integration tests for Synapse v0.2.7 hardening, core fixes, and Rust Turbo parity."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import random
import re
import shutil
import socket
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from synapse import BaseApp
from synapse._accel import TURBO_ABI_VERSION, accel_status, get_turbo, has_turbo
from synapse.cli import main as cli_main
from synapse.config import (
    DEFAULT_CORS_ORIGIN_REGEX,
    DEFAULT_CORS_ORIGINS,
    DEFAULT_MAX_UPLOAD_BYTES,
)
from synapse.connectors import (
    GmailConnector,
    MCPConnector,
    WebFetchConnector,
    makeconnectors,
)
from synapse.connectors.web_fetch import _PinnedSSRFNetworkBackend, _validate_url_async
from synapse.database import InMemoryDB
from synapse.graph import NetworkXGraph, in_memory_graph
from synapse.inspector.template import render_inspector_html
from synapse.models import BaseModelProvider
from synapse.rag import DocumentChunker, HybridRAGEngine
from synapse.rag.hybrid_rag import _bm25_scores, _rrf_fuse, _tokenize_lexical
from synapse.resource import Resource
from synapse.storage import GraphExporter
from synapse.types import Document


def _has_turbo_wheel() -> bool:
    return importlib.util.find_spec("synapse_turbo") is not None


class _StubModel(BaseModelProvider):
    def __init__(self) -> None:
        super().__init__(model_name="stub-v027")

    async def chat_stream(self, messages, temperature=None):
        yield "ok"

    async def generate(self, prompt, temperature=None):
        return "ok"

    async def extract_triples(self, text):
        return []

    async def decide_tool_calls(self, user_message, candidate_tools, fallback_calls=None):
        return []


class _DeterministicEmbeddings:
    """Fast deterministic embeddings for offline parity & RAG tests."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        a = float(sum(ord(c) for c in text[:32]) % 97 + 1)
        b = float(len(text) % 53 + 1)
        c = float(sum(ord(c) for c in text[-16:]) % 41 + 1)
        return [a, b, c, 1.0]


def _make_minimal_pdf(text: str) -> bytes:
    """Builds a minimal valid single-page PDF 1.4 document with clean xref offsets."""
    safe_text = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 20 100 Td ({safe_text}) Tj ET".encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        b"4 0 obj << /Length "
        + str(len(stream)).encode("ascii")
        + b" >> stream\n"
        + stream
        + b"\nendstream\nendobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


# =====================================================================
# 1. Differential Parity: SYNAPSE_TURBO=0 vs SYNAPSE_TURBO=1
# =====================================================================


def test_accel_env_modes_and_missing_require(monkeypatch: pytest.MonkeyPatch) -> None:
    for disable_val in ("0", "false", "off", "no", "disabled"):
        monkeypatch.setenv("SYNAPSE_TURBO", disable_val)
        assert get_turbo() is None
        assert has_turbo() is False
        st = accel_status()
        assert st["backend"] == "python"
        assert st["enabled"] is False
        assert st["disabled_by_env"] is True
        assert st["abi_version"] == TURBO_ABI_VERSION

    if _has_turbo_wheel():
        monkeypatch.setenv("SYNAPSE_TURBO", "1")
        mod = get_turbo()
        assert mod is not None
        assert mod.TURBO_ABI_VERSION == TURBO_ABI_VERSION
        assert has_turbo() is True
        st = accel_status()
        assert st["backend"] == "rust"
        assert st["enabled"] is True

    # Require mode raises ImportError if turbo module cannot be loaded
    import synapse._accel as accel_mod

    monkeypatch.setenv("SYNAPSE_TURBO", "require")
    monkeypatch.setattr(
        accel_mod,
        "_load_turbo_module",
        lambda: (None, "mocked missing synapse_turbo"),
    )
    with pytest.raises(ImportError, match="synapse-turbo"):
        get_turbo()


def test_document_chunker_turbo_parity(monkeypatch: pytest.MonkeyPatch) -> None:
    if not _has_turbo_wheel():
        pytest.skip("synapse_turbo wheel is not installed")

    samples = [
        "Hello world. How are you? I am fine! Thanks a lot.",
        "   \t\n  first paragraph   \n\n  second paragraph with a long sentence exceeding limit here!  ",
        "🚀✨" * 25,
        "Café résumé naïve façade — em-dash and unicode: αβγδ 你好世界こんにちは",
        "no_spaces_" + ("x" * 120),
        "Line1\nLine2\nLine3\nLine4\nLine5\nLine6",
        "   \n\t   ",
    ]
    email_no_id_a = {
        "subject": "Weekly Sync",
        "from": "alice@example.com",
        "to": "team@example.com",
        "date": "2026-12-25",
        "body": "Agenda item 1. " * 25,
    }
    email_no_id_b = {
        "subject": "Weekly Sync",
        "from": "bob@example.com",
        "to": "team@example.com",
        "date": "2026-12-25",
        "body": "Agenda item 2. " * 25,
    }
    mcp_rec = {
        "title": "Design Spec",
        "author": "Alice",
        "body": "Protocol details for Synapse MCP tools. " * 15,
        "extra": {"b": 2, "a": 1},
    }

    for cs, co in ((30, 5), (280, 30), (50, 0), (50, 50)):
        chunker = DocumentChunker(chunk_size=cs, chunk_overlap=co)
        for idx, text in enumerate(samples):
            pid = None if idx % 2 == 0 else f"parent_{idx}"
            monkeypatch.setenv("SYNAPSE_TURBO", "0")
            py_chunks = [
                (d.page_content, d.metadata["chunk_index"], d.metadata["chunk_id"], d.metadata.get("parent_id"))
                for d in chunker.chunk_text(text, source="unit", parent_id=pid)
            ]
            monkeypatch.setenv("SYNAPSE_TURBO", "1")
            rs_chunks = [
                (d.page_content, d.metadata["chunk_index"], d.metadata["chunk_id"], d.metadata.get("parent_id"))
                for d in chunker.chunk_text(text, source="unit", parent_id=pid)
            ]
            assert py_chunks == rs_chunks

        monkeypatch.setenv("SYNAPSE_TURBO", "0")
        py_ea = chunker.chunk_email(email_no_id_a)
        py_eb = chunker.chunk_email(email_no_id_b)
        py_turn = chunker.chunk_chat_turn("Hi", "Hello there! " * 10, "sess-1", 3)
        py_mcp = chunker.chunk_mcp_record("notion", "search_pages", mcp_rec)

        monkeypatch.setenv("SYNAPSE_TURBO", "1")
        rs_ea = chunker.chunk_email(email_no_id_a)
        rs_eb = chunker.chunk_email(email_no_id_b)
        rs_turn = chunker.chunk_chat_turn("Hi", "Hello there! " * 10, "sess-1", 3)
        rs_mcp = chunker.chunk_mcp_record("notion", "search_pages", mcp_rec)

        assert [(d.page_content, d.metadata) for d in py_ea] == [
            (d.page_content, d.metadata) for d in rs_ea
        ]
        assert [(d.page_content, d.metadata) for d in py_eb] == [
            (d.page_content, d.metadata) for d in rs_eb
        ]
        # Distinct emails without 'id' must not collide on email_id or chunk_id
        assert py_ea[0].metadata["email_id"] != py_eb[0].metadata["email_id"]
        assert py_ea[0].metadata["chunk_id"] != py_eb[0].metadata["chunk_id"]
        assert [(d.page_content, d.metadata) for d in py_turn] == [
            (d.page_content, d.metadata) for d in rs_turn
        ]
        assert [(d.page_content, d.metadata) for d in py_mcp] == [
            (d.page_content, d.metadata) for d in rs_mcp
        ]


def test_in_memory_db_turbo_parity_ties_delete_and_edge_cases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not _has_turbo_wheel():
        pytest.skip("synapse_turbo wheel is not installed")

    db = InMemoryDB(embedding_function=_DeterministicEmbeddings())
    docs = [
        Document(page_content="alpha", metadata={"chunk_id": "a", "env": "prod"}),
        Document(page_content="beta", metadata={"chunk_id": "b", "env": "staging"}),
        Document(page_content="gamma", metadata={"chunk_id": "c", "env": "prod"}),
        Document(page_content="delta", metadata={"chunk_id": "d", "env": "prod"}),
        Document(page_content="zero", metadata={"chunk_id": "z", "env": "prod"}),
    ]
    vecs = [
        [1.0, 0.0, 0.0],
        [1.0, 0.0, 0.0],
        [0.7, 0.7, 0.0],
        [1.0, 0.0, 0.0],
        [0.0, 0.0, 0.0],
    ]
    db.add_documents(docs, embeddings=vecs)

    # k <= 0, zero query norm, ties, and filter_dict parity
    q_vec = [1.0, 0.0, 0.0]
    for k in (-2, 0, 1, 2, 4, 10):
        for flt in (None, {"env": "prod"}, {"env": "missing"}):
            monkeypatch.setenv("SYNAPSE_TURBO", "0")
            py_ids = [
                d.metadata["chunk_id"]
                for d in db.similarity_search("q", k=k, filter_dict=flt, query_embedding=q_vec)
            ]
            monkeypatch.setenv("SYNAPSE_TURBO", "1")
            rs_ids = [
                d.metadata["chunk_id"]
                for d in db.similarity_search("q", k=k, filter_dict=flt, query_embedding=q_vec)
            ]
            assert py_ids == rs_ids

    # Zero-norm query vector returns []
    for mode in ("0", "1"):
        monkeypatch.setenv("SYNAPSE_TURBO", mode)
        assert db.similarity_search("q", k=3, query_embedding=[0.0, 0.0, 0.0]) == []

    # Upsert keeps original insertion order on ties; delete + re-insert appends at end
    db.upsert([Document(page_content="alpha2", metadata={"chunk_id": "a", "env": "prod"})], embeddings=[[0.5, 0.5, 0.0]])
    assert db.delete(["b", "nonexistent"]) == 1
    assert db.count() == 4
    db.add_documents(
        [Document(page_content="beta2", metadata={"chunk_id": "b", "env": "prod"})],
        embeddings=[[1.0, 0.0, 0.0]],
    )
    monkeypatch.setenv("SYNAPSE_TURBO", "0")
    py_after = [
        d.metadata["chunk_id"]
        for d in db.similarity_search("q", k=5, filter_dict={"env": "prod"}, query_embedding=q_vec)
    ]
    monkeypatch.setenv("SYNAPSE_TURBO", "1")
    rs_after = [
        d.metadata["chunk_id"]
        for d in db.similarity_search("q", k=5, filter_dict={"env": "prod"}, query_embedding=q_vec)
    ]
    assert py_after == rs_after == ["d", "b", "c", "a", "z"]

    # Large N >= 1024 (Rayon parallel path) with ties and deletions
    db_big = InMemoryDB(embedding_function=_DeterministicEmbeddings())
    big_docs = [Document(page_content=f"big {i}", metadata={"chunk_id": f"m{i}"}) for i in range(1200)]
    big_vecs = [[1.0, 0.0, 0.0, 0.0] for _ in range(1200)]
    db_big.add_documents(big_docs, embeddings=big_vecs)
    assert db_big.delete(["m0", "m1", "m2"]) == 3
    monkeypatch.setenv("SYNAPSE_TURBO", "0")
    py_big = [
        d.metadata["chunk_id"]
        for d in db_big.similarity_search("q", k=6, query_embedding=[1.0, 0.0, 0.0, 0.0])
    ]
    monkeypatch.setenv("SYNAPSE_TURBO", "1")
    rs_big = [
        d.metadata["chunk_id"]
        for d in db_big.similarity_search("q", k=6, query_embedding=[1.0, 0.0, 0.0, 0.0])
    ]
    assert py_big == rs_big == ["m3", "m4", "m5", "m6", "m7", "m8"]

    # Deleting everything resets dimensions cleanly
    assert db_big.delete([f"m{i}" for i in range(3, 1200)]) == 1197
    assert db_big.count() == 0
    db_big.add_documents([Document(page_content="new", metadata={"chunk_id": "n1"})], embeddings=[[0.0, 1.0]])
    assert [d.metadata["chunk_id"] for d in db_big.similarity_search("q", k=1, query_embedding=[0.0, 1.0])] == ["n1"]

    # Mixed dimensions gracefully fall back to Python without crashing
    db_big.add_documents([Document(page_content="mixed", metadata={"chunk_id": "n2"})], embeddings=[[1.0, 0.0, 0.0]])
    assert db_big.count() == 2


def test_hybrid_rag_bm25_rrf_turbo_parity(monkeypatch: pytest.MonkeyPatch) -> None:
    if not _has_turbo_wheel():
        pytest.skip("synapse_turbo wheel is not installed")

    for txt in (
        "ERR_409_CONFLICT foo-bar foo__bar @alice a@b.com HTTP/2 v0.2.7",
        "Café résumé 123-456_789 --- ___",
        "",
    ):
        monkeypatch.setenv("SYNAPSE_TURBO", "0")
        py_toks = _tokenize_lexical(txt)
        monkeypatch.setenv("SYNAPSE_TURBO", "1")
        rs_toks = _tokenize_lexical(txt)
        assert py_toks == rs_toks

    corpus = [
        Document(page_content="General overview of service telemetry.", metadata={"chunk_id": "d0", "env": "prod"}),
        Document(page_content="Gateway failed with ERR_409_CONFLICT on token refresh.", metadata={"chunk_id": "d1", "env": "prod"}),
        Document(page_content="Gateway failed with ERR_409_CONFLICT on token refresh.", metadata={"chunk_id": "d2", "env": "prod"}),
        Document(page_content="Staging ERR_409_CONFLICT note.", metadata={"chunk_id": "d3", "env": "staging"}),
    ]
    dense_vecs = [
        [1.0, 0.0, 0.0],
        [0.05, 0.99, 0.0],
        [0.05, 0.99, 0.0],
        [1.0, 0.0, 0.0],
    ]
    db = InMemoryDB(embedding_function=_DeterministicEmbeddings())
    db.add_documents(corpus, embeddings=dense_vecs)
    engine = HybridRAGEngine(vector_store=db)

    monkeypatch.setenv("SYNAPSE_TURBO", "0")
    py_bm25 = _bm25_scores("ERR_409_CONFLICT gateway", corpus)
    py_fuse = [d.metadata["chunk_id"] for d in _rrf_fuse("ERR_409_CONFLICT gateway", corpus[:1], corpus, k=3)]
    monkeypatch.setenv("SYNAPSE_TURBO", "1")
    rs_bm25 = _bm25_scores("ERR_409_CONFLICT gateway", corpus)
    rs_fuse = [d.metadata["chunk_id"] for d in _rrf_fuse("ERR_409_CONFLICT gateway", corpus[:1], corpus, k=3)]
    assert py_bm25 == pytest.approx(rs_bm25)
    assert py_fuse == rs_fuse

    for k in (0, 1, 2, 4):
        for flt in (None, {"env": "prod"}):
            monkeypatch.setenv("SYNAPSE_TURBO", "0")
            py_ctx = [
                d.metadata["chunk_id"]
                for d in engine.retrieve_context("ERR_409_CONFLICT gateway", k=k, filter_dict=flt)[
                    "vector_documents"
                ]
            ]
            monkeypatch.setenv("SYNAPSE_TURBO", "1")
            rs_ctx = [
                d.metadata["chunk_id"]
                for d in engine.retrieve_context("ERR_409_CONFLICT gateway", k=k, filter_dict=flt)[
                    "vector_documents"
                ]
            ]
            assert py_ctx == rs_ctx

    # Verify BM25 cache invalidates properly on delete() and clear()
    db.delete(["d1"])
    for mode in ("0", "1"):
        monkeypatch.setenv("SYNAPSE_TURBO", mode)
        ids_after_del = [
            d.metadata["chunk_id"]
            for d in engine.retrieve_context("ERR_409_CONFLICT", k=3, filter_dict={"env": "prod"})[
                "vector_documents"
            ]
        ]
        assert "d1" not in ids_after_del
        assert ids_after_del[0] == "d2"

    db.clear()
    for mode in ("0", "1"):
        monkeypatch.setenv("SYNAPSE_TURBO", mode)
        assert engine.retrieve_context("ERR_409_CONFLICT", k=3)["vector_documents"] == []


def test_networkx_graph_turbo_parity_parallel_edges_and_atomic_io(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not _has_turbo_wheel():
        pytest.skip("synapse_turbo wheel is not installed")

    graph_path = tmp_path / "kg.json"
    g = NetworkXGraph(filepath=graph_path)
    g.add_node_entity("Alice", entity_type="Person", color="#818cf8", auto_save=False)
    g.add_relation("Alice", "DIRECTS", "CoreInfra", source_type="Default", target_type="Project", auto_save=False)
    g.add_relation("CoreInfra", "OWNS", "AuthService", target_type="Tool", auto_save=False)
    g.add_relation("AuthService", "USES", "RedisCache", target_type="Database", auto_save=False)
    g.add_relation("RedisCache", "DEPLOYED_IN", "US-East", auto_save=False)
    g.save()

    # Non-Default node type/color must not be clobbered by subsequent Default relation calls
    assert g.graph.nodes["Alice"]["type"] == "Person"
    assert g.graph.nodes["Alice"]["color"] == "#818cf8"

    for mode_pair in ("0", "1"):
        monkeypatch.setenv("SYNAPSE_TURBO", mode_pair)
        assert g.find_neighborhood("alice", max_hops=0, max_facts=10) == []
        assert g.find_neighborhood("alice", max_hops=2, max_facts=0) == []

    monkeypatch.setenv("SYNAPSE_TURBO", "0")
    py_match = g.match_entities("What does alice oversee in CoreInfra?")
    py_rel = g.find_relation_for("alice")
    py_h1 = g.find_neighborhood("alice", max_hops=1, max_facts=20)
    py_h2 = g.find_neighborhood("alice", max_hops=2, max_facts=20)
    py_h3 = g.find_neighborhood("alice", max_hops=3, max_facts=20)
    py_cap = g.find_neighborhood("alice", max_hops=4, max_facts=2)

    monkeypatch.setenv("SYNAPSE_TURBO", "1")
    rs_match = g.match_entities("What does alice oversee in CoreInfra?")
    rs_rel = g.find_relation_for("alice")
    rs_h1 = g.find_neighborhood("alice", max_hops=1, max_facts=20)
    rs_h2 = g.find_neighborhood("alice", max_hops=2, max_facts=20)
    rs_h3 = g.find_neighborhood("alice", max_hops=3, max_facts=20)
    rs_cap = g.find_neighborhood("alice", max_hops=4, max_facts=2)

    assert py_match == rs_match
    assert py_rel == rs_rel
    assert py_h1 == rs_h1
    assert py_h2 == rs_h2
    assert py_h3 == rs_h3
    assert py_cap == rs_cap

    # Parallel edges on DiGraph preserve both relations & 2-tuple list(g.graph.edges)
    g.add_relation("Alice", "ADVISES", "CoreInfra")
    assert g._has_multi_relations is True
    assert all(len(edge) == 2 for edge in list(g.graph.edges))
    for mode in ("0", "1"):
        monkeypatch.setenv("SYNAPSE_TURBO", mode)
        rels = g.find_relation_for("Alice")
        assert "Alice -> DIRECTS -> CoreInfra" in rels
        assert "Alice -> ADVISES -> CoreInfra" in rels
        hood = g.find_neighborhood("Alice", max_hops=1, max_facts=10)
        assert "Alice -> DIRECTS -> CoreInfra" in hood
        assert "Alice -> ADVISES -> CoreInfra" in hood

    payload = g.get_3d_payload()
    alice_links = [lnk for lnk in payload["links"] if lnk["source"] == "Alice" and lnk["target"] == "CoreInfra"]
    assert {lnk["relation"] for lnk in alice_links} == {"DIRECTS", "ADVISES"}

    # Atomic save leaves no .tmp artifacts and reload restores parallel edges
    assert not list(tmp_path.glob("*.tmp"))
    reloaded = NetworkXGraph(filepath=graph_path)
    assert "Alice -> DIRECTS -> CoreInfra" in reloaded.find_relation_for("Alice")
    assert "Alice -> ADVISES -> CoreInfra" in reloaded.find_relation_for("Alice")

    # Legacy JSON with "edges" key instead of "links" loads cleanly
    legacy_path = tmp_path / "legacy_graph.json"
    raw = json.loads(graph_path.read_text(encoding="utf-8"))
    if "links" in raw:
        raw["edges"] = raw.pop("links")
    legacy_path.write_text(json.dumps(raw), encoding="utf-8")
    legacy_g = NetworkXGraph(filepath=legacy_path)
    assert legacy_g.count_nodes() == g.count_nodes()
    assert legacy_g.count_edges() == g.count_edges()

    # External direct mutation on g.graph invalidates TurboGraph cleanly
    monkeypatch.setenv("SYNAPSE_TURBO", "1")
    clean_g = NetworkXGraph()
    clean_g.add_relation("X", "LINKS", "Y")
    assert clean_g.find_neighborhood("X", max_hops=1) == ["X -> LINKS -> Y"]
    clean_g.graph.clear()
    assert clean_g.find_neighborhood("X", max_hops=1) == []

    # Exact ordered Hub/Z/A in_edges parity (incremental AND cold rebuild after load)
    hub_path = tmp_path / "hub_z_a.json"
    hub_g = NetworkXGraph(filepath=hub_path)
    hub_g.add_relation("Hub", "OUT", "A")
    hub_g.add_relation("Z", "IN", "Hub")
    hub_g.add_relation("A", "IN", "Hub")

    # Force cold lazy rebuild on hub_g as well by resetting its turbo cache
    expected_in_mem_rel = ["Hub -> OUT -> A", "Z -> IN -> Hub", "A -> IN -> Hub"]
    expected_in_mem_hood = ["Hub -> OUT -> A", "Z -> IN -> Hub"]
    reloaded_hub = NetworkXGraph(filepath=hub_path)

    for label, candidate in (("in_mem", hub_g), ("reloaded", reloaded_hub)):
        monkeypatch.setenv("SYNAPSE_TURBO", "0")
        py_rel_h = candidate.find_relation_for("Hub")
        py_hood_h = candidate.find_neighborhood("Hub", max_hops=1, max_facts=2)
        monkeypatch.setenv("SYNAPSE_TURBO", "1")
        candidate._invalidate_turbo()
        rs_rel_h = candidate.find_relation_for("Hub")
        rs_hood_h = candidate.find_neighborhood("Hub", max_hops=1, max_facts=2)
        assert py_rel_h == rs_rel_h
        assert py_hood_h == rs_hood_h
        if label == "in_mem":
            assert py_rel_h == expected_in_mem_rel
            assert py_hood_h == expected_in_mem_hood

    # Explicit nx.MultiDiGraph parity under SYNAPSE_TURBO=0 and 1
    import networkx as nx

    mg_store = NetworkXGraph()
    mg = nx.MultiDiGraph()
    mg.add_node("Alice", type="Person", color="#818cf8")
    mg.add_node("Bob", type="Person", color="#818cf8")
    mg.add_edge("Alice", "Bob", relation="KNOWS")
    mg.add_edge("Alice", "Bob", relation="MENTORS")
    mg_store.graph = mg
    monkeypatch.setenv("SYNAPSE_TURBO", "0")
    py_mg_rel = mg_store.find_relation_for("Alice")
    py_mg_hood = mg_store.find_neighborhood("Alice", max_hops=1)
    monkeypatch.setenv("SYNAPSE_TURBO", "1")
    rs_mg_rel = mg_store.find_relation_for("Alice")
    rs_mg_hood = mg_store.find_neighborhood("Alice", max_hops=1)
    assert py_mg_rel == rs_mg_rel == ["Alice -> KNOWS -> Bob", "Alice -> MENTORS -> Bob"]
    assert py_mg_hood == rs_mg_hood == ["Alice -> KNOWS -> Bob", "Alice -> MENTORS -> Bob"]


# =====================================================================
# 2. Security Hardening
# =====================================================================


def test_security_localhost_cors_and_all_route_auth(tmp_path: Path) -> None:
    def ping(q: str = "ok") -> dict[str, str]:
        """Ping tool."""
        return {"pong": q}

    conn = makeconnectors("demo", tools={"ping": ping}, default_tool="ping")
    app_default = BaseApp(
        model=_StubModel(),
        connectors=[conn],
        data_dir=tmp_path,
        api_key="top-secret-v027",
    )
    (tmp_path / "graph_preview.html").write_text("<html>ok</html>", encoding="utf-8")

    cors_mw = [m for m in app_default.fastapi_app.user_middleware if m.cls is CORSMiddleware][0]
    assert cors_mw.kwargs["allow_origins"] == list(DEFAULT_CORS_ORIGINS)
    assert cors_mw.kwargs["allow_origin_regex"] == DEFAULT_CORS_ORIGIN_REGEX
    assert cors_mw.kwargs["allow_credentials"] is False

    # Explicit wildcard disables allow_credentials
    app_wildcard = BaseApp(model=_StubModel(), data_dir=tmp_path, cors_origins=["*"])
    cors_wild = [m for m in app_wildcard.fastapi_app.user_middleware if m.cls is CORSMiddleware][0]
    assert cors_wild.kwargs["allow_origins"] == ["*"]
    assert cors_wild.kwargs["allow_credentials"] is False

    client = TestClient(app_default.fastapi_app)

    # CORS preflight: localhost allowed, evil origin rejected
    ok_preflight = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert ok_preflight.headers.get("access-control-allow-origin") == "http://localhost:5173"
    bad_preflight = client.options(
        "/health",
        headers={
            "Origin": "https://evil.attacker.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert "access-control-allow-origin" not in bad_preflight.headers

    # Public routes remain accessible
    assert client.get("/").status_code == 200
    assert client.get("/inspector").status_code == 200
    assert client.get("/health").status_code == 200

    # All data routes require valid API key
    protected_requests: list[tuple[str, str, dict[str, Any] | None]] = [
        ("GET", "/info", None),
        ("POST", "/chat", {"message": "hi", "use_rag": False, "use_tools": False}),
        ("GET", "/sessions", None),
        ("GET", "/sessions/missing", None),
        ("DELETE", "/sessions/missing", None),
        ("GET", "/connectors", None),
        ("GET", "/connectors/demo/tools", None),
        ("GET", "/sync/servers", None),
        ("GET", "/sync/status", None),
        ("POST", "/sync/demo", {"extract_graph": False}),
        ("GET", "/auth/status", None),
        ("POST", "/auth/gmail/login", None),
        ("POST", "/auth/gmail/disconnect", None),
        ("GET", "/graph/data", None),
        ("GET", "/graph/export", None),
        ("GET", "/mcp/export", None),
        ("GET", "/skills", None),
        ("GET", "/resources", None),
        ("GET", "/preview/graph_preview.html", None),
    ]
    for method, path, body in protected_requests:
        kwargs = {"json": body} if body is not None else {}
        unauth = client.request(method, path, **kwargs)
        assert unauth.status_code == 401, f"Expected 401 for unauthenticated {method} {path}"
        wrong = client.request(
            method, path, headers={"Authorization": "Bearer wrong-key"}, **kwargs
        )
        assert wrong.status_code == 401, f"Expected 401 for bad key on {method} {path}"

    # Verify authenticated access succeeds (or returns expected non-401 route status)
    auth_hdr = {"X-API-Key": "top-secret-v027"}
    bearer_hdr = {"Authorization": "Bearer top-secret-v027"}
    for path in (
        "/info",
        "/sessions",
        "/connectors",
        "/connectors/demo/tools",
        "/sync/servers",
        "/sync/status",
        "/auth/status",
        "/graph/data",
        "/graph/export",
        "/mcp/export",
        "/skills",
        "/resources",
        "/preview/graph_preview.html",
    ):
        assert client.get(path, headers=auth_hdr).status_code == 200
        assert client.get(path, headers=bearer_hdr).status_code == 200

    assert client.post("/auth/gmail/upload-credentials").status_code == 401


def test_security_preview_sandbox_headers_and_upload_413(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "evil.html").write_text("<script>alert(1)</script>", encoding="utf-8")
    (data_dir / "page.htm").write_text("<h1>hi</h1>", encoding="utf-8")
    (data_dir / "icon.svg").write_text("<svg></svg>", encoding="utf-8")
    (data_dir / "bundle.js").write_text("console.log(1);", encoding="utf-8")
    (data_dir / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (data_dir / "secret.json").write_text('{"k":"v"}', encoding="utf-8")

    app = BaseApp(
        model=_StubModel(),
        connectors=[
            GmailConnector(
                credentials_path=data_dir / "credentials.json",
                token_path=data_dir / "token.json",
            )
        ],
        data_dir=data_dir,
        api_key="upload-secret",
    )
    client = TestClient(app.fastapi_app)
    hdr = {"X-API-Key": "upload-secret"}

    for fname in ("evil.html", "page.htm", "icon.svg", "bundle.js"):
        res = client.get(f"/preview/{fname}", headers=hdr)
        assert res.status_code == 200
        assert res.headers.get("content-security-policy") == "sandbox; default-src 'none'"
        assert res.headers.get("x-content-type-options") == "nosniff"
        disp = res.headers.get("content-disposition", "")
        assert disp.startswith("attachment;")
        assert fname in disp

    png_res = client.get("/preview/pic.png", headers=hdr)
    assert png_res.status_code == 200
    assert png_res.headers.get("x-content-type-options") == "nosniff"
    assert "attachment" not in png_res.headers.get("content-disposition", "")

    assert client.get("/preview/secret.json", headers=hdr).status_code == 403
    assert client.get("/preview/../outside.html", headers=hdr).status_code == 404

    # Oversized Gmail credentials upload (> 256 KiB) must return HTTP 413
    oversized = b'{"installed": "' + (b"x" * (DEFAULT_MAX_UPLOAD_BYTES + 128)) + b'"}'
    up_res = client.post(
        "/auth/gmail/upload-credentials",
        headers=hdr,
        files={"file": ("credentials.json", oversized, "application/json")},
    )
    assert up_res.status_code == 413


def test_security_webfetch_ssrf_dns_fail_ip_pinning_and_max_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        loop = asyncio.get_running_loop()

        # 1. DNS failure fails closed
        async def _dns_fail(*_args: Any, **_kwargs: Any) -> list[Any]:
            raise OSError("Temporary failure in name resolution")

        monkeypatch.setattr(loop, "getaddrinfo", _dns_fail)
        with pytest.raises(ValueError, match="DNS resolution failed"):
            await _validate_url_async("https://nonexistent.invalid/doc", fail_on_dns_error=True)

        # 2. Private/metadata/mapped IPv6 addresses rejected
        for bad_ip in ("127.0.0.1", "10.0.0.5", "169.254.169.254", "::1", "::ffff:127.0.0.1"):
            async def _dns_private(*_args: Any, _ip: str = bad_ip, **_kwargs: Any) -> list[Any]:
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (_ip, 443))]

            monkeypatch.setattr(loop, "getaddrinfo", _dns_private)
            with pytest.raises(ValueError, match="restricted IP"):
                await _validate_url_async("https://rebind.example/secret", fail_on_dns_error=True)

        # 3. Valid public IP pins (hostname, port) -> IP
        async def _dns_public(*_args: Any, **_kwargs: Any) -> list[Any]:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

        monkeypatch.setattr(loop, "getaddrinfo", _dns_public)
        cleaned, pinned = await _validate_url_async(
            "https://example.com/path", fail_on_dns_error=True
        )
        assert cleaned == "https://example.com/path"
        assert pinned == {("example.com", 443): "93.184.216.34"}

        # 4. _PinnedSSRFNetworkBackend dials pinned IP directly (ignoring later DNS changes)
        backend = _PinnedSSRFNetworkBackend(pinned_ips=dict(pinned), allow_private=False)
        captured_hosts: list[tuple[str, int]] = []

        class _FakeInner:
            async def connect_tcp(self, host: str, port: int, **_kwargs: Any) -> str:
                captured_hosts.append((host, port))
                return "stream"

            async def sleep(self, _seconds: float) -> None:
                return None

        backend._inner = _FakeInner()
        stream = await backend.connect_tcp("example.com", 443)
        assert stream == "stream"
        assert captured_hosts == [("93.184.216.34", 443)]

        bad_backend = _PinnedSSRFNetworkBackend(
            pinned_ips={("evil.example", 80): "127.0.0.1"}, allow_private=False
        )
        with pytest.raises(ValueError, match="restricted pinned IP"):
            await bad_backend.connect_tcp("evil.example", 80)

        with pytest.raises(ValueError, match="Unix domain sockets"):
            await backend.connect_unix_socket("/var/run/docker.sock")

        # 5. Streaming max_bytes cap truncates large payloads cleanly
        wf = WebFetchConnector(max_bytes=1024)

        class _FakeStreamResp:
            status_code = 200
            url = "https://example.com/big"
            headers = {"content-type": "text/plain"}
            encoding = "utf-8"

            def raise_for_status(self) -> None:
                return None

            async def aiter_bytes(self):
                yield b"A" * 800
                yield b"B" * 800

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args: Any):
                return False

        class _FakeClient:
            def __init__(self, **_kwargs: Any) -> None:
                pass

            def stream(self, _method: str, _url: str):
                return _FakeStreamResp()

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args: Any):
                return False

        with patch("synapse.connectors.web_fetch.httpx.AsyncClient", _FakeClient):
            fetched = await wf.fetch_url("https://example.com/big", max_chars=5000)
        assert fetched["truncated"] is True
        assert fetched["total_chars"] == 1024
        assert fetched["content"] == ("A" * 800) + ("B" * 224)

    asyncio.run(_run())


def test_security_mcp_stdio_sanitized_env_allowlist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-super-secret")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-super-secret")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-super-secret")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp-super-secret")

    conn = MCPConnector(
        name="safe_stdio",
        command=sys.executable,
        args=["-c", "pass"],
        env={"MCP_EXPLICIT_VAR": "allowed"},
        transport="stdio",
    )
    assert conn.server_params is not None
    child_env = conn.server_params.env or {}
    for secret_key in ("OPENAI_API_KEY", "GEMINI_API_KEY", "AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN"):
        assert secret_key not in child_env
    assert child_env.get("MCP_EXPLICIT_VAR") == "allowed"
    if "PATH" in os.environ:
        assert child_env.get("PATH") == os.environ["PATH"]


def test_security_graph_exporter_sri_escaping_and_js_syntax() -> None:
    g = in_memory_graph()
    g.add_relation("Evil</script><script>alert(1)</script>&\u2028", "LINKS", "Safe>Node")
    html_out = GraphExporter.render_html(g)

    assert "</script><script>" not in html_out
    assert r"\u003c/script\u003e\u003cscript\u003ealert(1)\u003c/script\u003e\u0026" in html_out
    assert html_out.count('integrity="sha384-') == 3
    assert html_out.count('crossorigin="anonymous"') == 3
    assert "init2DFallback" in html_out

    insp_html = render_inspector_html("Ollama (qwen2.5:0.5b)")
    node_bin = (
        Path(sys.executable).parent.parent
        / "lib"
        / f"python{sys.version_info.major}.{sys.version_info.minor}"
        / "site-packages"
        / "playwright"
        / "driver"
        / "node"
    )
    if not node_bin.exists():
        found_node = shutil.which("node")
        node_bin = Path(found_node) if found_node else Path("")

    if node_bin and node_bin.exists():
        for name, rendered in (("graph_exporter", html_out), ("inspector", insp_html)):
            scripts = re.findall(r"<script>(.*?)</script>", rendered, re.S)
            assert scripts, f"No inline script found for {name}"
            for s in scripts:
                res = subprocess.run(
                    [str(node_bin), "--check", "-"],
                    input=s,
                    capture_output=True,
                    text=True,
                )
                assert res.returncode == 0, f"{name} JS syntax error: {res.stderr}"

        # Verify formatInlineMarkdown placeholder collision fix & XSS link stripping
        insp_script = re.findall(r"<script>(.*?)</script>", insp_html, re.S)[0]
        start_idx = insp_script.index("function escapeHtml")
        end_idx = insp_script.index("function renderSafeMarkdown")
        probe_js = (
            "const window = { location: { origin: 'http://127.0.0.1:8000' } };\n"
            + insp_script[start_idx:end_idx]
            + "\nconst out = formatInlineMarkdown('Use `$1` and `@@CODE0@@` and PH_0 with **bold** and [ok](https://example.com) and [bad](javascript:alert(1))');\n"
            + "if (!out.includes('<code class=\"inline-code\">$1</code>') || !out.includes('@@CODE0@@') || !out.includes('PH_0') || !out.includes('<strong>bold</strong>') || !out.includes('href=\"https://example.com\"') || out.includes('javascript:')) process.exit(1);\n"
        )
        probe_res = subprocess.run(
            [str(node_bin), "-e", probe_js],
            capture_output=True,
            text=True,
        )
        assert probe_res.returncode == 0, probe_res.stderr


# =====================================================================
# 3. Core Fixes
# =====================================================================


def test_core_synapse_init_and_skills_directory_load(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proj_dir = tmp_path / "starter_app"
    assert cli_main(["init", str(proj_dir)]) == 0
    assert (proj_dir / "skills" / "assistant_skill.md").exists()
    assert (proj_dir / "docs" / "readme.md").exists()

    monkeypatch.chdir(proj_dir)
    app = BaseApp(
        name="InitVerify",
        model=_StubModel(),
        data_dir=proj_dir / "data",
        skills="skills",
        resources="docs",
        vector_store=InMemoryDB(embedding_function=_DeterministicEmbeddings()),
        graph_store=in_memory_graph(),
    )
    skill_names = [s.name for s in app.list_skills()]
    assert "assistant_skill" in skill_names
    assert app.vector_store is not None
    assert app.vector_store.count() >= 1
    assert len(app.list_resources()) == 1


def test_core_resource_pdf_discovery_missing_hint_and_unique_names(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import builtins

    # 1. Missing pypdf raises clear ImportError pointing to synapse-framework[pdf]
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "guide.md").write_text("# Guide\nMarkdown content.", encoding="utf-8")
    pdf_file = docs_dir / "manual.pdf"
    pdf_file.write_bytes(_make_minimal_pdf("Hello Synapse PDF"))

    real_import = builtins.__import__

    def _block_pypdf(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "pypdf" or name.startswith("pypdf."):
            raise ImportError("No module named 'pypdf'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_pypdf)
    with pytest.raises(ImportError, match=r"synapse-framework\[pdf\]"):
        Resource("blocked_pdf").add(pdf_file)
    monkeypatch.setattr(builtins, "__import__", real_import)

    # 2. With pypdf installed, directory ingestion discovers .pdf alongside .md
    if importlib.util.find_spec("pypdf") is not None:
        res_dir = Resource("mixed_docs")
        res_dir.add(docs_dir)
        file_types = {d.metadata.get("file_type") for d in res_dir.documents}
        assert {"md", "pdf"}.issubset(file_types)
        pdf_docs = [d for d in res_dir.documents if d.metadata.get("file_type") == "pdf"]
        assert "Hello Synapse PDF" in pdf_docs[0].page_content

    # 3. BaseApp.add_resource derives collision-free unique names
    sub_a = tmp_path / "a"
    sub_b = tmp_path / "b"
    sub_a.mkdir()
    sub_b.mkdir()
    (sub_a / "notes.md").write_text("Alpha notes", encoding="utf-8")
    (sub_b / "notes.md").write_text("Beta notes", encoding="utf-8")

    app = BaseApp(model=_StubModel(), data_dir=tmp_path / "app_data")
    app.add_resource("First inline text snippet")
    app.add_resource("Second inline text snippet")
    app.add_resource(sub_a / "notes.md")
    app.add_resource(sub_b / "notes.md")
    app.add_resource({"content": "Dict payload"})

    names = [r.name for r in app.list_resources()]
    assert len(names) == 5
    assert len(set(names)) == 5
    assert "notes" in names
    assert "notes_2" in names


def test_core_session_memory_false_no_sqlite_file(tmp_path: Path) -> None:
    app = BaseApp(model=_StubModel(), data_dir=tmp_path, session_memory=False)
    assert app._session_db_path is None
    assert not (tmp_path / "sessions.db").exists()

    client = TestClient(app.fastapi_app)
    res = client.post(
        "/chat",
        json={"message": "hello", "session_id": "ephemeral-1", "use_rag": False, "use_tools": False},
    )
    assert res.status_code == 200
    assert not (tmp_path / "sessions.db").exists()
    assert len(app.get_session("ephemeral-1")) == 2


def test_core_baseapp_tools_cache_webfetch_sync_mapping_and_aclose(tmp_path: Path) -> None:
    # 1. BaseApp.tools exposes _tools_cache on MCPConnector
    mcp_conn = MCPConnector(name="cached_mcp", command=sys.executable, args=["-c", "pass"])
    mcp_conn._tools_cache = [
        {"name": "query_issues", "description": "Search issues", "inputSchema": {"type": "object"}}
    ]
    mcp_conn.aclose = AsyncMock()  # type: ignore[method-assign]

    # 2. WebFetchConnector sync mapping maps query -> url without max_results
    wf = WebFetchConnector()
    captured_calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_call_tool(tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        captured_calls.append((tool_name, dict(arguments or {})))
        return {"url": (arguments or {}).get("url", ""), "title": "Docs", "content": "Synced page body"}

    wf.call_tool = _fake_call_tool  # type: ignore[method-assign]

    # 3. Verify BaseApp.aclose() closes model, connectors, vector_store/db/client, graph_store/driver
    model = _StubModel()
    model.close = AsyncMock()
    db = InMemoryDB(embedding_function=_DeterministicEmbeddings())
    db.client = MagicMock()
    db.client.close = MagicMock()
    db.close = MagicMock()
    gs = in_memory_graph()
    gs.driver = MagicMock()
    gs.driver.close = MagicMock()
    gs.close = MagicMock()

    app = BaseApp(
        model=model,
        connectors=[mcp_conn, wf],
        vector_store=db,
        graph_store=gs,
        data_dir=tmp_path,
    )
    tool_names = [t.get("name") for t in app.tools]
    assert "query_issues" in tool_names
    assert "fetch_url" in tool_names

    client = TestClient(app.fastapi_app)
    sync_res = client.post(
        "/sync/web_fetch",
        json={"query": "https://example.com/docs", "max_results": 5, "extract_graph": False},
    )
    assert sync_res.status_code == 200
    assert captured_calls == [("fetch_url", {"url": "https://example.com/docs"})]
    assert app.vector_store is not None
    assert app.vector_store.count() >= 1

    asyncio.run(app.aclose())
    model.close.assert_awaited_once()
    mcp_conn.aclose.assert_awaited_once()
    db.close.assert_called()
    db.client.close.assert_called_once()
    gs.close.assert_called_once()
    gs.driver.close.assert_called_once()


# =====================================================================
# 4. Live Performance Benchmark: SYNAPSE_TURBO=0 vs SYNAPSE_TURBO=1
# =====================================================================


def _median_ms(fn: Any, warmup: int = 1, iters: int = 5) -> tuple[float, Any]:
    last: Any = None
    for _ in range(warmup):
        last = fn()
    samples: list[float] = []
    for _ in range(iters):
        t0 = time.perf_counter()
        last = fn()
        samples.append((time.perf_counter() - t0) * 1000.0)
    return statistics.median(samples), last


def test_turbo_live_benchmark_parity_and_speedup(monkeypatch: pytest.MonkeyPatch) -> None:
    if not _has_turbo_wheel():
        pytest.skip("synapse_turbo wheel is not installed")

    rng = random.Random(2026)

    class _BenchEmb:
        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            return [[0.0] * 384 for _ in texts]

        def embed_query(self, _text: str) -> list[float]:
            return [1.0] + [0.0] * 383

    # 1. Vector search (10k x 384d)
    vecs = [[rng.gauss(0.0, 1.0) for _ in range(384)] for _ in range(10000)]
    q_vec = [rng.gauss(0.0, 1.0) for _ in range(384)]
    vec_docs = [Document(page_content=f"v{i}", metadata={"chunk_id": f"v_{i}"}) for i in range(10000)]
    db = InMemoryDB(embedding_function=_BenchEmb())
    db.add_documents(vec_docs, embeddings=vecs)

    monkeypatch.setenv("SYNAPSE_TURBO", "0")
    t_vec_py, vec_py = _median_ms(
        lambda: db.similarity_search("q", k=5, query_embedding=q_vec), warmup=1, iters=3
    )
    monkeypatch.setenv("SYNAPSE_TURBO", "1")
    db.similarity_search("q", k=5, query_embedding=q_vec)  # warm sync
    t_vec_rs, vec_rs = _median_ms(
        lambda: db.similarity_search("q", k=5, query_embedding=q_vec), warmup=1, iters=10
    )
    assert [d.metadata["chunk_id"] for d in vec_py] == [d.metadata["chunk_id"] for d in vec_rs]
    vec_speedup = t_vec_py / max(t_vec_rs, 1e-6)
    assert vec_speedup >= 5.0

    # 2. Chunking (500 docs)
    base_txt = (
        "Synapse v0.2.7 combines Hybrid BM25 + dense vector similarity search with multi-hop "
        "Knowledge Graph BFS and MCP tool routing. "
    ) * 6
    raw_docs = [f"Document #{i}: {base_txt}" for i in range(500)]
    chunker = DocumentChunker(chunk_size=280, chunk_overlap=30)

    monkeypatch.setenv("SYNAPSE_TURBO", "0")
    t_chk_py, chk_py = _median_ms(
        lambda: [chunker.chunk_text(t, source="bench", parent_id=f"p{i}") for i, t in enumerate(raw_docs)],
        warmup=1,
        iters=3,
    )
    monkeypatch.setenv("SYNAPSE_TURBO", "1")
    t_chk_rs, chk_rs = _median_ms(
        lambda: [chunker.chunk_text(t, source="bench", parent_id=f"p{i}") for i, t in enumerate(raw_docs)],
        warmup=1,
        iters=5,
    )
    assert [[c.page_content for c in x] for x in chk_py] == [
        [c.page_content for c in x] for x in chk_rs
    ]
    tc = chunker._get_turbo_chunker(get_turbo())
    assert tc is not None
    batch_items = [(t, "bench", f"p{i}") for i, t in enumerate(raw_docs)]
    t_chk_batch, _ = _median_ms(lambda: tc.chunk_batch(batch_items), warmup=1, iters=10)
    assert (t_chk_py / max(t_chk_batch, 1e-6)) >= 2.0

    # 3. BM25 + RRF (5k chunks)
    bm25_docs = [
        Document(
            page_content=f"Service node_{i} handles telemetry latency_p99 cache_miss auth."
            + (" ERR_409_CONFLICT gateway timeout recovery." if i == 4321 else ""),
            metadata={"chunk_id": f"c_{i}"},
        )
        for i in range(5000)
    ]
    dense_subset = bm25_docs[:15]
    monkeypatch.setenv("SYNAPSE_TURBO", "0")
    t_bm25_py, rrf_py = _median_ms(
        lambda: _rrf_fuse("ERR_409_CONFLICT gateway timeout", dense_subset, bm25_docs, k=5),
        warmup=1,
        iters=3,
    )
    monkeypatch.setenv("SYNAPSE_TURBO", "1")
    t_bm25_rs, rrf_rs = _median_ms(
        lambda: _rrf_fuse("ERR_409_CONFLICT gateway timeout", dense_subset, bm25_docs, k=5),
        warmup=1,
        iters=10,
    )
    assert [d.metadata["chunk_id"] for d in rrf_py] == [d.metadata["chunk_id"] for d in rrf_rs]
    assert rrf_rs[0].metadata["chunk_id"] == "c_4321"
    assert (t_bm25_py / max(t_bm25_rs, 1e-6)) >= 3.0

    # 4. Graph BFS (5k nodes / 20k edges, 3-hop cap=50 & 4-hop cap=2000)
    g = NetworkXGraph()
    rels = []
    for i in range(5000):
        for j in range(1, 5):
            tgt = (i * 7 + j * 13) % 5000
            if tgt != i:
                rels.append((f"Node_{i}", f"REL_{j}", f"Node_{tgt}"))
    g.add_relations(rels[:20000])

    monkeypatch.setenv("SYNAPSE_TURBO", "0")
    t_bfs3_py, bfs3_py = _median_ms(
        lambda: g.find_neighborhood("Node_0", max_hops=3, max_facts=50), warmup=1, iters=5
    )
    t_bfs4_py, bfs4_py = _median_ms(
        lambda: g.find_neighborhood("Node_0", max_hops=4, max_facts=2000), warmup=1, iters=5
    )
    monkeypatch.setenv("SYNAPSE_TURBO", "1")
    g.find_neighborhood("Node_0", max_hops=1, max_facts=1)  # warm sync
    t_bfs3_rs, bfs3_rs = _median_ms(
        lambda: g.find_neighborhood("Node_0", max_hops=3, max_facts=50), warmup=1, iters=10
    )
    t_bfs4_rs, bfs4_rs = _median_ms(
        lambda: g.find_neighborhood("Node_0", max_hops=4, max_facts=2000), warmup=1, iters=10
    )
    assert bfs3_py == bfs3_rs
    assert bfs4_py == bfs4_rs
    assert t_bfs4_rs < t_bfs4_py

    # Verify ordered 3-hop max_facts=50 parity across 25 seeds
    for seed in range(0, 5000, 200):
        monkeypatch.setenv("SYNAPSE_TURBO", "0")
        s_py = g.find_neighborhood(f"Node_{seed}", max_hops=3, max_facts=50)
        monkeypatch.setenv("SYNAPSE_TURBO", "1")
        s_rs = g.find_neighborhood(f"Node_{seed}", max_hops=3, max_facts=50)
        assert s_py == s_rs

    tg = g._turbo_graph
    assert tg is not None
    t_bfs3_direct, _ = _median_ms(
        lambda: tg.find_neighborhood("Node_0", max_hops=3, max_facts=50), warmup=1, iters=20
    )
    t_bfs4_direct, _ = _median_ms(
        lambda: tg.find_neighborhood("Node_0", max_hops=4, max_facts=2000), warmup=1, iters=10
    )

    print(
        f"\n[BENCH] Vector10kx384d: {t_vec_py:.2f}ms->{t_vec_rs:.2f}ms ({vec_speedup:.1f}x) | "
        f"Chunk500: {t_chk_py:.2f}ms->wrap:{t_chk_rs:.2f}ms/batch:{t_chk_batch:.2f}ms | "
        f"BM25+RRF5k: {t_bm25_py:.2f}ms->{t_bm25_rs:.2f}ms ({t_bm25_py/t_bm25_rs:.1f}x) | "
        f"GraphBFS3hop50(direct): {t_bfs3_py:.3f}ms->{t_bfs3_direct:.3f}ms ({t_bfs3_py/t_bfs3_direct:.1f}x) | "
        f"GraphBFS4hop2k(wrap/direct): {t_bfs4_py:.2f}ms->{t_bfs4_rs:.2f}ms/{t_bfs4_direct:.2f}ms"
    )
