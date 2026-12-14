"""Regression tests for multi-module chain bugfixes in v0.2.7."""

from __future__ import annotations

import asyncio
import json
import sys
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from synapse import BaseApp, cli
from synapse.connectors.base import BaseConnector
from synapse.connectors.mcp_wrapper import MCPConnector
from synapse.export.mcp_exporter import MCPExporter
from synapse.models import GeminiModel, OpenAIModel
from synapse.models.base import BaseModelProvider
from synapse.rag.chunker import DocumentChunker


class _BaseDummyModel(BaseModelProvider):
    def __init__(self, model_name: str = "dummy") -> None:
        super().__init__(model_name)

    async def chat_stream(self, messages, **kwargs):
        yield "ok"

    async def generate(self, messages, **kwargs) -> str:
        return "ok"

    async def extract_triples(self, text: str) -> list[dict[str, str]]:
        return []

    async def decide_tool_calls(
        self,
        user_message: str,
        candidate_tools: list[dict[str, Any]],
        fallback_calls: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        return []


class _FakeResponse:
    def __init__(self, status_code: int = 200, json_data: dict[str, Any] | None = None, lines: list[str] | None = None):
        self.status_code = status_code
        self._json_data = json_data or {}
        self._lines = lines or []
        self.text = json.dumps(self._json_data)

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> dict[str, Any]:
        return self._json_data

    async def aiter_lines(self):
        for line in self._lines:
            yield line

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


def test_gemini_uses_header_not_query_key_and_parses_text_tool_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[dict[str, Any]] = []

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url: str, headers: dict[str, str] | None = None, json: dict[str, Any] | None = None):
            captured.append({"method": "post", "url": url, "headers": headers or {}, "json": json})
            payload_text = '{"tool_calls": [{"server": "fs", "tool": "search_files", "arguments": {"query": "synapse"}}]}'
            return _FakeResponse(
                200,
                {"candidates": [{"content": {"parts": [{"text": payload_text}]}}]},
            )

        def stream(self, method: str, url: str, headers: dict[str, str] | None = None, json: dict[str, Any] | None = None):
            captured.append({"method": method, "url": url, "headers": headers or {}, "json": json})
            return _FakeResponse(
                200,
                lines=['data: {"candidates":[{"content":{"parts":[{"text":"hello"}]}}]}'],
            )

    monkeypatch.setattr("httpx.AsyncClient", _FakeClient)

    async def _run() -> None:
        model = GeminiModel(api_key="gem-secret-123", model="gemini-2.0-flash")
        gen = await model.generate([{"role": "user", "content": "hi"}])
        assert isinstance(gen, str)

        chunks = [c async for c in model.chat_stream([{"role": "user", "content": "hi"}])]
        assert "hello" in "".join(chunks)

        calls = await model.decide_tool_calls(
            user_message="search synapse",
            candidate_tools=[
                {
                    "server": "fs",
                    "name": "search_files",
                    "description": "search",
                    "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}},
                }
            ],
        )
        assert len(calls) == 1
        assert (calls[0].get("tool") or calls[0].get("name")) == "search_files"
        assert calls[0].get("arguments") == {"query": "synapse"}

    asyncio.run(_run())

    assert len(captured) == 3
    for req in captured:
        assert "key=" not in req["url"]
        assert "gem-secret-123" not in req["url"]
        assert req["headers"].get("x-goog-api-key") == "gem-secret-123"


def test_openai_decide_tool_calls_parses_content_json_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url: str, headers: dict[str, str] | None = None, json: dict[str, Any] | None = None):
            return _FakeResponse(
                200,
                {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": '{"tool_calls": [{"server": "web", "tool": "fetch_url", "arguments": {"url": "https://example.com"}}]}',
                            }
                        }
                    ]
                },
            )

    monkeypatch.setattr("httpx.AsyncClient", _FakeClient)

    async def _run() -> list[dict[str, Any]]:
        model = OpenAIModel(api_key="sk-test", model="gpt-4o-mini")
        return await model.decide_tool_calls(
            user_message="fetch https://example.com",
            candidate_tools=[
                {
                    "server": "web",
                    "name": "fetch_url",
                    "description": "fetch",
                    "inputSchema": {"type": "object", "properties": {"url": {"type": "string"}}},
                }
            ],
        )

    calls = asyncio.run(_run())
    assert len(calls) == 1
    assert (calls[0].get("tool") or calls[0].get("name")) == "fetch_url"
    assert calls[0].get("arguments") == {"url": "https://example.com"}


def test_mcp_connector_marks_is_error_so_app_does_not_index_error(tmp_path) -> None:
    conn = MCPConnector(name="remote_mcp", transport="stdio", command="echo")
    conn._tools_cache = [
        {
            "name": "read_secret",
            "description": "read secret",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
        }
    ]

    class _FakeSession:
        async def call_tool(self, name: str, arguments: dict[str, Any]):
            return SimpleNamespace(
                isError=True,
                content=[SimpleNamespace(text="upstream permission denied")],
            )

    async def _fake_get_session():
        return _FakeSession()

    conn._get_session = _fake_get_session  # type: ignore[method-assign]

    mock_vs = MagicMock()
    mock_vs.count.return_value = 0

    async def _run() -> None:
        result = await conn.call_tool("read_secret", {"path": "/etc/passwd"})
        assert "error" in result
        assert "upstream permission denied" in result["error"]

        app = BaseApp(
            name="mcp_err_test",
            model=_BaseDummyModel(),
            connectors=[conn],
            vector_store=mock_vs,
            data_dir=str(tmp_path),
        )
        tool_res = await app.execute_tool_and_index("remote_mcp", "read_secret", {"path": "/etc/passwd"})
        assert "error" in tool_res
        mock_vs.add_documents.assert_not_called()
        mock_vs.upsert.assert_not_called()

    asyncio.run(_run())


def test_mcp_exporter_handles_colliding_names_when_alias_equals_tool_name() -> None:
    class _ConnA(BaseConnector):
        def __init__(self) -> None:
            super().__init__(name="search", description="first search connector")

        def is_authenticated(self) -> bool:
            return True

        async def list_tools(self):
            return [{"name": "search", "description": "first search", "parameters": {"type": "object", "properties": {}}}]

        async def call_tool(self, tool_name: str, arguments: dict[str, Any]):
            return {"from": "a"}

    class _ConnB(BaseConnector):
        def __init__(self) -> None:
            super().__init__(name="web", description="second search connector")

        def is_authenticated(self) -> bool:
            return True

        async def list_tools(self):
            return [{"name": "search", "description": "second search", "parameters": {"type": "object", "properties": {}}}]

        async def call_tool(self, tool_name: str, arguments: dict[str, Any]):
            return {"from": "b"}

    app = BaseApp(name="collide_test", model=_BaseDummyModel(), connectors=[_ConnA(), _ConnB()])
    server = MCPExporter.create_mcp_server(app)
    assert server is not None

    listed = asyncio.run(server.list_tools())
    tool_names = [t.name for t in listed]
    assert len(tool_names) == len(set(tool_names))
    assert "search" in tool_names
    assert len([n for n in tool_names if "search" in n and n != "synapse_rag_search"]) >= 2


def test_iter_tool_steps_does_not_inject_default_args_into_other_tools() -> None:
    seen_calls: list[tuple[str, dict[str, Any]]] = []

    class _MultiConn(BaseConnector):
        def __init__(self) -> None:
            super().__init__(name="multi", description="multi tool connector", default_tool="default_search")

        def is_authenticated(self) -> bool:
            return True

        def default_args_builder(self, user_message: str) -> dict[str, Any]:
            return {"query": user_message}

        async def list_tools(self):
            return [
                {"name": "default_search", "description": "default", "parameters": {"type": "object", "properties": {"query": {"type": "string"}}}},
                {"name": "delete_item", "description": "other", "parameters": {"type": "object", "properties": {"item_id": {"type": "string"}}}},
            ]

        async def call_tool(self, tool_name: str, arguments: dict[str, Any]):
            seen_calls.append((tool_name, dict(arguments)))
            return {"ok": True}

    class _ToolModel(_BaseDummyModel):
        def __init__(self):
            super().__init__()
            self._calls = 0

        async def decide_tool_calls(
            self,
            user_message: str,
            candidate_tools: list[dict[str, Any]],
            fallback_calls: list[dict[str, Any]] | None = None,
        ) -> list[dict[str, Any]]:
            self._calls += 1
            if self._calls == 1:
                return [{"server": "multi", "tool": "delete_item", "arguments": {"item_id": "42"}}]
            return []

    async def _run() -> list[dict[str, Any]]:
        app = BaseApp(name="args_scope", model=_ToolModel(), connectors=[_MultiConn()])
        return [ev async for ev in app._iter_tool_steps("remove item")]

    events = asyncio.run(_run())
    assert any(e["type"] == "tool_result" for e in events)
    assert seen_calls == [("delete_item", {"item_id": "42"})]


def test_cli_mcp_forwards_host_and_port(monkeypatch: pytest.MonkeyPatch) -> None:
    called: dict[str, Any] = {}

    class _FakeApp:
        def run_mcp(self, transport: str = "stdio", **kwargs):
            called["transport"] = transport
            called.update(kwargs)

    monkeypatch.setattr(cli, "build_default_app", lambda *args, **kwargs: _FakeApp())
    monkeypatch.setattr(sys, "argv", ["synapse", "mcp", "--transport", "sse", "--host", "0.0.0.0", "--port", "9009"])
    cli.main()
    assert called["transport"] == "sse"
    assert called.get("host") == "0.0.0.0"
    assert called.get("port") == 9009


def test_chunk_text_hashes_beyond_128_chars_and_chunk_record_uses_path() -> None:
    chunker = DocumentChunker(chunk_size=1000, chunk_overlap=0)
    prefix = "A" * 140
    c1 = chunker.chunk_text(prefix + " first variant", source="doc")
    c2 = chunker.chunk_text(prefix + " second variant", source="doc")
    assert c1[0].metadata["parent_id"] != c2[0].metadata["parent_id"]
    assert c1[0].metadata["chunk_id"] != c2[0].metadata["chunk_id"]

    class _PathConn(BaseConnector):
        def __init__(self) -> None:
            super().__init__(name="files", description="file connector")

        def is_authenticated(self) -> bool:
            return True

        async def list_tools(self):
            return []

        async def call_tool(self, tool_name: str, arguments: dict[str, Any]):
            return {}

    conn = _PathConn()
    ch1 = conn.chunk_record("read_file", {"path": "docs/a.md", "content": "same text"})
    ch2 = conn.chunk_record("read_file", {"path": "docs/b.md", "content": "same text"})
    assert ch1[0].metadata["record_id"] == "docs/a.md"
    assert ch2[0].metadata["record_id"] == "docs/b.md"
    assert ch1[0].metadata["chunk_id"] != ch2[0].metadata["chunk_id"]
