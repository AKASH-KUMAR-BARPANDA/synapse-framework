"""Regression tests for bug fixes, security hardening, and improvements."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient
from langchain_core.documents import Document

from synapse import BaseApp
from synapse.connectors import makeconnectors
from synapse.database import chromadb, qdrant
from synapse.export import MCPExporter
from synapse.graph.base import BaseGraphStore
from synapse.graph.neo4j_store import _sanitize_cypher_rel_type
from synapse.models import BaseModelProvider, GeminiModel, OllamaModel, OpenAIModel
from synapse.rag import HybridRAGEngine
from synapse.resource import Resource
from synapse.skills import Skill
from synapse.storage import GraphExporter, LocalVectorStorage, PersistentGraphStore


class _MockEmbeddings:
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[float(len(t) % 10 + 1), float(sum(ord(c) for c in t[:4]) % 10 + 1), 1.0] for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


class _FakeModel(BaseModelProvider):
    def __init__(self, decided_calls: list[dict] | None = None) -> None:
        super().__init__(model_name="fake-model")
        self._decided_calls = decided_calls

    async def chat_stream(self, messages, temperature=None):
        yield "ok"

    async def generate(self, prompt, temperature=None):
        return "ok"

    async def extract_triples(self, text):
        return []

    async def decide_tool_calls(self, user_message, candidate_tools, fallback_calls=None):
        return self._decided_calls if self._decided_calls is not None else (fallback_calls or [])


def test_resource_empty_and_long_strings_and_duplicates(tmp_path: Path, monkeypatch) -> None:
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("do not ingest", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    res = Resource("safe_res")
    res.add("")
    res.add("   ")
    assert len(res) == 0

    long_text = "A" * 2000
    res.add(long_text)
    assert len(res) == 1
    assert res.documents[0].page_content == long_text

    # Duplicate texts should produce unique chunk_ids and index cleanly into ChromaDB
    res.add("Duplicate line")
    res.add("Duplicate line")
    db = chromadb(path=tmp_path / "chroma", embedding=_MockEmbeddings())
    res.index_into(vector_store=db)
    assert db.count() >= 3


def test_persistent_graph_store_compatibility_and_case_insensitive(tmp_path: Path) -> None:
    graph_file = tmp_path / "pg.json"
    pg = PersistentGraphStore(filepath=graph_file)
    pg.add_relation("Alice", "KNOWS", "Bob")

    assert pg.find_relation_for("alice") == ["Alice -> KNOWS -> Bob"]

    res = Resource("docs")
    res.add("Architecture notes", title="Arch")
    res.index_into(graph_store=pg)
    assert "docs" in pg.graph
    assert graph_file.exists()


def test_local_vector_storage_persist_directory_alias(tmp_path: Path) -> None:
    target = tmp_path / "explicit_chroma"
    vs = LocalVectorStorage(persist_directory=str(target), embedding=_MockEmbeddings())
    vs.add_documents([Document(page_content="hello", metadata={"chunk_id": "id1"})])
    assert target.exists()
    assert vs.count() == 1


def test_qdrant_native_client_operations() -> None:
    db = qdrant(location=":memory:", embedding=_MockEmbeddings())
    assert db._fallback is None
    db.add_documents([
        Document(page_content="Qdrant native vector test", metadata={"source": "unit", "chunk_id": "q1"}),
    ])
    assert db.count() == 1
    hits = db.similarity_search("Qdrant", k=1, filter_dict={"source": "unit"})
    assert len(hits) == 1
    assert "Qdrant" in hits[0].page_content
    db.clear()
    assert db.count() == 0
    db.add_documents([Document(page_content="After clear", metadata={"chunk_id": "q2"})])
    assert db.count() == 1


def test_functional_connector_annotations_and_mcp_export() -> None:
    def compute(ticker: str, count: int = 2, ratio: float = 1.5, flag: bool = True) -> dict:
        """Compute quote."""
        return {"ticker": ticker, "count": count, "ratio": ratio, "flag": flag}

    conn = makeconnectors("finance", tools=[compute])
    schemas = asyncio.run(conn.list_tools())
    props = schemas[0]["inputSchema"]["properties"]
    assert props["ticker"]["type"] == "string"
    assert props["count"]["type"] == "integer"
    assert props["ratio"]["type"] == "number"
    assert props["flag"]["type"] == "boolean"
    assert schemas[0]["inputSchema"]["required"] == ["ticker"]

    exported = MCPExporter.to_tools_list(conn)
    assert exported[0]["inputSchema"]["properties"]["count"]["type"] == "integer"


def test_mcp_server_deduplicates_colliding_tool_names() -> None:
    def search_a(q: str) -> str:
        """Search A."""
        return q

    def search_b(q: str) -> str:
        """Search B."""
        return q

    app = BaseApp(
        connectors=[
            makeconnectors("alpha", tools={"search": search_a}),
            makeconnectors("beta", tools={"search": search_b}),
        ]
    )
    srv = MCPExporter.create_mcp_server(app)
    tool_names = set(srv._tool_manager._tools.keys())
    assert {"search", "alpha_search", "beta_search"}.issubset(tool_names)


def test_hybrid_rag_with_custom_base_graph_store() -> None:
    class CustomGraph(BaseGraphStore):
        def add_node_entity(self, name, entity_type="Default", color=None, attributes=None, **kwargs):
            pass

        def add_relation(self, source, relation, target, source_type="Default", target_type="Default", metadata=None, **kwargs):
            pass

        def find_relation_for(self, entity: str) -> list[str]:
            return ["Alice -> WORKS_AT -> Acme"] if entity.lower() == "alice" else []

        def get_3d_payload(self):
            return {"nodes": [], "links": []}

        def get_stats(self):
            return {"total_nodes": 1, "total_edges": 1}

    rag = HybridRAGEngine(vector_store=None, graph_store=CustomGraph())
    ctx = rag.retrieve_context("Where does Alice work?")
    assert "Alice -> WORKS_AT -> Acme" in ctx["graph_facts"]
    assert "Alice" in ctx["entities_detected"]


def test_neo4j_relation_sanitization() -> None:
    assert _sanitize_cypher_rel_type("works at-home!") == "WORKS_AT_HOME"
    assert _sanitize_cypher_rel_type("123_rel") == "REL_123_REL"
    assert _sanitize_cypher_rel_type("   ") == "RELATED_TO"


def test_model_decide_tool_calls_consistency() -> None:
    tools = [{"server": "gmail", "name": "search_emails", "description": "Search", "inputSchema": {"properties": {}}}]
    fallback = [{"server": "gmail", "tool": "search_emails", "arguments": {"query": "label:INBOX"}}]

    async def _run() -> None:
        oai = OpenAIModel(api_key="dummy")
        gem = GeminiModel(api_key="dummy")
        oll = OllamaModel()

        with patch.object(oai, "generate", new=AsyncMock(return_value='{"tool_calls": []}')):
            assert await oai.decide_tool_calls("email policy", tools, fallback_calls=fallback) == []
        with patch.object(gem, "generate", new=AsyncMock(return_value='{"tool_calls": []}')):
            assert await gem.decide_tool_calls("email policy", tools, fallback_calls=fallback) == []
        with patch.object(oll, "generate", new=AsyncMock(return_value='{"tool_calls": []}')):
            with patch("synapse.models.ollama.httpx.AsyncClient") as mock_client:
                mock_client.return_value.__aenter__.side_effect = RuntimeError("offline")
                assert await oll.decide_tool_calls("email policy", tools, fallback_calls=fallback) == []

        with patch.object(oll, "generate", new=AsyncMock(return_value="[Error: offline]")):
            with patch("synapse.models.ollama.httpx.AsyncClient") as mock_client:
                mock_client.return_value.__aenter__.side_effect = RuntimeError("offline")
                assert await oll.decide_tool_calls("check my email", tools, fallback_calls=fallback) == fallback

    asyncio.run(_run())


def test_security_preview_xss_and_sync_error_isolation(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "token.json").write_text('{"secret": "abc"}', encoding="utf-8")
    (data_dir / "graph_preview.html").write_text("<html>ok</html>", encoding="utf-8")

    def broken(required_arg: str) -> dict:
        """Broken tool."""
        return {"ok": required_arg}

    def healthy(query: str = "x") -> list[dict]:
        """Healthy tool."""
        return [{"id": "1", "title": "Note", "body": query}]

    app = BaseApp(
        model=_FakeModel(decided_calls=[]),
        connectors=[
            makeconnectors("broken", tools={"broken": broken}, default_tool="broken"),
            makeconnectors("docs", tools={"healthy": healthy}, default_tool="healthy"),
        ],
        vector_store=qdrant(location=":memory:", embedding=_MockEmbeddings()),
        data_dir=data_dir,
    )
    client = TestClient(app.fastapi_app)

    # Sensitive files in data_dir must NOT be exposed via /preview
    assert client.get("/preview/token.json").status_code == 403
    assert client.get("/preview/../../etc/passwd").status_code == 404
    assert client.get("/preview/graph_preview.html").status_code == 200

    # Tool errors must NOT be indexed into vector store
    res_broken = client.post("/sync/broken", json={"extract_graph": False})
    assert res_broken.status_code == 200
    assert app.vector_store.count() == 0

    # Health must report qdrant backend rather than hardcoding chroma_db
    health = client.get("/health").json()
    assert health["services"]["qdrant"] == "ready"
    assert "docs_connector" in health["services"]

    # GraphExporter HTML must escape </script>
    from synapse.graph import in_memory_graph

    g = in_memory_graph()
    g.add_relation("Bad</script><script>alert(1)</script>", "REL", "Target")
    html = GraphExporter.render_html(g)
    assert "</script><script>alert(1)" not in html

    # BaseApp.close() should work outside an active event loop
    app.close()


def test_skill_fallback_parser_without_pyyaml() -> None:
    import synapse.skills.skill as sk_mod

    md = "---\nname: fallback-skill\ntags: [alpha, beta, gamma]\n---\nBody."
    orig_yaml = sk_mod.yaml
    try:
        sk_mod.yaml = None
        sk = Skill.from_markdown(md)
        assert sk.name == "fallback-skill"
        assert sk.tags == ["alpha", "beta", "gamma"]
    finally:
        sk_mod.yaml = orig_yaml


def test_version_028_and_cross_module_wiring(tmp_path: Path) -> None:
    import importlib.metadata

    import synapse
    from synapse.database import in_memory
    from synapse.graph import networkx
    from synapse.inspector.template import render_inspector_html

    assert synapse.__version__ == "0.2.8"
    assert (
        synapse.__version__
        == BaseApp().version
        == importlib.metadata.version("synapse-framework")
        == "0.2.8"
    )

    class _TripleModel(_FakeModel):
        async def extract_triples(self, text: str):
            return [
                {
                    "source": "Synapse",
                    "relation": "HAS_VERSION",
                    "target": "0.2.8",
                    "source_type": "Project",
                    "target_type": "Topic",
                }
            ]

    vs = in_memory(embedding=_MockEmbeddings())
    gs = networkx(tmp_path / "graph.json")
    gs.add_relation("Alice", "DIRECTS", "CoreInfra")
    gs.add_relation("CoreInfra", "OWNS", "AuthService")

    app = BaseApp(
        model=_TripleModel(),
        vector_store=vs,
        graph_store=gs,
        data_dir=tmp_path,
        api_key="secret-123",
        max_hops=1,
        auto_extract_graph=True,
    )
    assert app.version == "0.2.8"

    # auto_extract_graph=True extracts triples on add_resource
    res = Resource("release_notes")
    res.add("Synapse 0.2.8 introduces multi-hop RAG.")
    app.add_resource(res)
    assert any("HAS_VERSION" in f for f in gs.find_relation_for("Synapse"))

    # Clearing vector store allows re-indexing the same Resource cleanly
    assert vs.count() >= 1
    vs.clear()
    assert vs.count() == 0
    assert res.index_into(vector_store=vs) >= 1
    assert vs.count() >= 1

    # max_hops=1 limits neighborhood traversal to 1 hop; /info requires API key when configured
    client = TestClient(app.fastapi_app)
    assert client.get("/info").status_code == 401
    info_res = client.get("/info", headers={"X-API-Key": "secret-123"})
    assert info_res.status_code == 200
    info = info_res.json()
    assert info["version"] == "0.2.8"
    assert info["auth_required"] is True
    chat_res = client.post(
        "/chat",
        headers={"X-API-Key": "secret-123"},
        json={"message": "What does Alice direct?", "use_rag": True, "use_tools": False},
    )
    assert chat_res.status_code == 200
    assert "Alice -> DIRECTS -> CoreInfra" in chat_res.text
    assert "CoreInfra -> OWNS -> AuthService" not in chat_res.text

    # Invalid Gmail credentials upload returns 400 rather than 500
    from synapse.connectors import GmailConnector

    app_gmail = BaseApp(
        model=_FakeModel(),
        connectors=[GmailConnector(credentials_path=tmp_path / "creds.json", token_path=tmp_path / "tok.json")],
        data_dir=tmp_path,
        api_key="secret-123",
    )
    gmail_client = TestClient(app_gmail.fastapi_app)
    bad_up = gmail_client.post(
        "/auth/gmail/upload-credentials",
        headers={"X-API-Key": "secret-123"},
        files={"file": ("credentials.json", b"not valid json", "application/json")},
    )
    assert bad_up.status_code == 400

    # MCPServer inherits version from app
    mcp_srv = app.to_mcp_server()
    assert mcp_srv.version == "0.2.8"

    # Inspector HTML includes API key support
    insp_html = render_inspector_html()
    assert "apiFetch" in insp_html
    assert "btn-api-key" in insp_html
