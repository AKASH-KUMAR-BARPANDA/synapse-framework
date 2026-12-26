"""Tests for native tool calling, multi-step agent loop, session memory, and API security."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from synapse import BaseApp
from synapse.config import DEFAULT_CORS_ORIGIN_REGEX, DEFAULT_CORS_ORIGINS
from synapse.connectors import makeconnectors
from synapse.models import BaseModelProvider, GeminiModel, OllamaModel, OpenAIModel


def _parse_sse_events(raw_body: str) -> list[tuple[str, dict[str, Any]]]:
    """Parses Server-Sent Events into a list of (event_name, json_data) tuples."""
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw_body.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        data_payload: dict[str, Any] = {}
        for line in block.splitlines():
            if line.startswith("event: "):
                event_name = line[7:].strip()
            elif line.startswith("data: "):
                data_payload = json.loads(line[6:].strip())
        if event_name:
            events.append((event_name, data_payload))
    return events


class _ChainedAgentModel(BaseModelProvider):
    """Fake model that simulates multi-step tool chaining and captures chat messages."""

    def __init__(self) -> None:
        super().__init__(model_name="agent-test-model")
        self.decide_prompts: list[str] = []
        self.chat_histories: list[list[dict[str, str]]] = []

    async def chat_stream(self, messages, temperature=None):
        self.chat_histories.append(list(messages))
        yield "Hello "
        yield "world!"

    async def generate(self, prompt, temperature=None):
        return "ok"

    async def extract_triples(self, text):
        return []

    async def decide_tool_calls(self, user_message, candidate_tools, fallback_calls=None):
        self.decide_prompts.append(user_message)
        step_num = len(self.decide_prompts)
        if step_num == 1:
            return [{"server": "crm", "tool": "get_user", "arguments": {"name": "Alice"}}]
        if step_num == 2:
            assert "u-42" in user_message
            return [{"server": "crm", "tool": "get_orders", "arguments": {"user_id": "u-42"}}]
        return []


class _RepeatingToolModel(BaseModelProvider):
    """Fake model that always returns the exact same tool call to verify deduplication."""

    def __init__(self) -> None:
        super().__init__(model_name="repeating-model")
        self.decide_count = 0

    async def chat_stream(self, messages, temperature=None):
        yield "done"

    async def generate(self, prompt, temperature=None):
        return "done"

    async def extract_triples(self, text):
        return []

    async def decide_tool_calls(self, user_message, candidate_tools, fallback_calls=None):
        self.decide_count += 1
        return [{"server": "crm", "tool": "get_user", "arguments": {"name": "Alice"}}]


def test_openai_native_tool_calls_and_json_fallback() -> None:
    async def _run() -> None:
        model = OpenAIModel(api_key="test-openai-key", model="gpt-4o-mini")
        tools = [
            {
                "server": "gmail",
                "name": "search_emails",
                "description": "Search Gmail messages",
                "inputSchema": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
            }
        ]

        # 1. Native function calling succeeds
        native_resp = MagicMock()
        native_resp.status_code = 200
        native_resp.json.return_value = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "search_emails",
                                    "arguments": '{"query": "is:unread"}',
                                },
                            }
                        ],
                    }
                }
            ]
        }
        mock_post = AsyncMock(return_value=native_resp)
        with patch("synapse.models.openai.httpx.AsyncClient") as mock_client_cls:
            mock_client = mock_client_cls.return_value.__aenter__.return_value
            mock_client.post = mock_post
            result = await model.decide_tool_calls("Check unread emails", tools)

        assert result == [
            {"server": "gmail", "tool": "search_emails", "arguments": {"query": "is:unread"}}
        ]
        sent_payload = mock_post.call_args.kwargs["json"]
        assert sent_payload["tools"][0]["type"] == "function"
        assert sent_payload["tools"][0]["function"]["name"] == "search_emails"

        # 2. Native returns 200 with no tool_calls -> returns []
        no_call_resp = MagicMock()
        no_call_resp.status_code = 200
        no_call_resp.json.return_value = {
            "choices": [{"message": {"role": "assistant", "content": "No tool needed"}}]
        }
        with patch("synapse.models.openai.httpx.AsyncClient") as mock_client_cls:
            mock_client = mock_client_cls.return_value.__aenter__.return_value
            mock_client.post = AsyncMock(return_value=no_call_resp)
            assert await model.decide_tool_calls("Explain email policy", tools) == []

        # 3. Native returns HTTP 400 (unsupported) -> gracefully falls back to JSON prompt
        err_resp = MagicMock()
        err_resp.status_code = 400
        fallback_json = '{"tool_calls": [{"server": "gmail", "tool": "search_emails", "arguments": {"query": "inbox"}}]}'
        with patch("synapse.models.openai.httpx.AsyncClient") as mock_client_cls:
            mock_client = mock_client_cls.return_value.__aenter__.return_value
            mock_client.post = AsyncMock(return_value=err_resp)
            with patch.object(model, "generate", new=AsyncMock(return_value=fallback_json)):
                fb_result = await model.decide_tool_calls("Check inbox", tools)

        assert fb_result == [
            {"server": "gmail", "tool": "search_emails", "arguments": {"query": "inbox"}}
        ]

    asyncio.run(_run())


def test_gemini_native_function_call_and_json_fallback() -> None:
    async def _run() -> None:
        model = GeminiModel(api_key="test-gemini-key", model="gemini-2.5-flash")
        tools = [
            {
                "server": "notion",
                "name": "search_pages",
                "description": "Search Notion pages",
                "inputSchema": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
            }
        ]

        # 1. Native functionCall part succeeds
        native_resp = MagicMock()
        native_resp.status_code = 200
        native_resp.json.return_value = {
            "candidates": [
                {
                    "content": {
                        "role": "model",
                        "parts": [
                            {
                                "functionCall": {
                                    "name": "search_pages",
                                    "args": {"query": "Q4 roadmap"},
                                }
                            }
                        ],
                    }
                }
            ]
        }
        mock_post = AsyncMock(return_value=native_resp)
        with patch("synapse.models.gemini.httpx.AsyncClient") as mock_client_cls:
            mock_client = mock_client_cls.return_value.__aenter__.return_value
            mock_client.post = mock_post
            result = await model.decide_tool_calls("Find Q4 roadmap in Notion", tools)

        assert result == [
            {"server": "notion", "tool": "search_pages", "arguments": {"query": "Q4 roadmap"}}
        ]
        sent_payload = mock_post.call_args.kwargs["json"]
        assert "functionDeclarations" in sent_payload["tools"][0]
        assert sent_payload["tools"][0]["functionDeclarations"][0]["name"] == "search_pages"

        # 2. Native returns text-only part -> returns []
        text_resp = MagicMock()
        text_resp.status_code = 200
        text_resp.json.return_value = {
            "candidates": [{"content": {"role": "model", "parts": [{"text": "No tools needed."}]}}]
        }
        with patch("synapse.models.gemini.httpx.AsyncClient") as mock_client_cls:
            mock_client = mock_client_cls.return_value.__aenter__.return_value
            mock_client.post = AsyncMock(return_value=text_resp)
            assert await model.decide_tool_calls("General question", tools) == []

        # 3. Native fails with network error -> falls back to JSON prompt
        fallback_json = '{"tool_calls": [{"server": "notion", "tool": "search_pages", "arguments": {"query": "notes"}}]}'
        with patch("synapse.models.gemini.httpx.AsyncClient") as mock_client_cls:
            mock_client = mock_client_cls.return_value.__aenter__.return_value
            mock_client.post = AsyncMock(side_effect=httpx.ConnectError("offline"))
            with patch.object(model, "generate", new=AsyncMock(return_value=fallback_json)):
                fb_result = await model.decide_tool_calls("Search notes", tools)

        assert fb_result == [
            {"server": "notion", "tool": "search_pages", "arguments": {"query": "notes"}}
        ]

    asyncio.run(_run())


def test_shared_openai_tool_formatter_used_by_ollama() -> None:
    tools = [
        {
            "server": "crm",
            "name": "get_user",
            "description": "Lookup user",
            "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}}},
        }
    ]
    formatted = OllamaModel._format_openai_tools(tools)
    assert formatted == [
        {
            "type": "function",
            "function": {
                "name": "get_user",
                "description": "Lookup user",
                "parameters": {"type": "object", "properties": {"name": {"type": "string"}}},
            },
        }
    ]


def test_multistep_tool_chaining_deduplication_and_sse_sequence(tmp_path: Path) -> None:
    executions: list[tuple[str, dict[str, Any]]] = []

    def get_user(name: str = "") -> dict[str, Any]:
        """Fetch user profile."""
        executions.append(("get_user", {"name": name}))
        return {"id": "u-42", "name": name, "title": "Alice Profile"}

    def get_orders(user_id: str = "") -> list[dict[str, Any]]:
        """Fetch orders for a user ID."""
        executions.append(("get_orders", {"user_id": user_id}))
        return [{"id": "ord-1", "title": f"Order for {user_id}"}]

    crm = makeconnectors("crm", tools={"get_user": get_user, "get_orders": get_orders})
    agent_model = _ChainedAgentModel()
    app = BaseApp(
        model=agent_model,
        connectors=[crm],
        data_dir=tmp_path,
        max_tool_steps=3,
    )
    client = TestClient(app.fastapi_app)

    res = client.post(
        "/chat",
        json={"message": "Find Alice and her orders", "use_rag": False, "session_id": "sess-1"},
    )
    assert res.status_code == 200
    events = _parse_sse_events(res.text)
    event_names = [name for name, _ in events]

    assert event_names == [
        "tool_start",
        "tool_result",
        "tool_start",
        "tool_result",
        "context",
        "delta",
        "delta",
        "done",
    ]
    assert events[0][1] == {
        "step": 1,
        "server": "crm",
        "tool": "get_user",
        "arguments": {"name": "Alice"},
    }
    assert events[1][1] == {
        "step": 1,
        "server": "crm",
        "tool": "get_user",
        "items_fetched": 1,
        "error": None,
    }
    assert events[2][1] == {
        "step": 2,
        "server": "crm",
        "tool": "get_orders",
        "arguments": {"user_id": "u-42"},
    }
    assert events[3][1] == {
        "step": 2,
        "server": "crm",
        "tool": "get_orders",
        "items_fetched": 1,
        "error": None,
    }
    assert events[4][1]["tool_called"] == "get_user"
    assert len(events[4][1]["tool_calls"]) == 2
    assert events[5][1] == {"token": "Hello "}
    assert events[6][1] == {"token": "world!"}
    assert events[7][1]["session_id"] == "sess-1"
    assert isinstance(events[7][1]["latency_ms"], float)
    assert executions == [("get_user", {"name": "Alice"}), ("get_orders", {"user_id": "u-42"})]

    # Deduplication test: repeating model must execute get_user only once
    executions.clear()
    rep_model = _RepeatingToolModel()
    app_rep = BaseApp(model=rep_model, connectors=[crm], data_dir=tmp_path, max_tool_steps=3)
    client_rep = TestClient(app_rep.fastapi_app)
    res_rep = client_rep.post("/chat", json={"message": "Lookup Alice", "use_rag": False})
    assert res_rep.status_code == 200
    assert executions == [("get_user", {"name": "Alice"})]
    assert rep_model.decide_count == 2  # step 1 executed, step 2 deduplicated and stopped

    # use_tools=False skips tool routing completely
    executions.clear()
    res_no_tools = client.post(
        "/chat",
        json={"message": "Find Alice", "use_rag": False, "use_tools": False},
    )
    assert res_no_tools.status_code == 200
    assert executions == []
    no_tool_names = [n for n, _ in _parse_sse_events(res_no_tools.text)]
    assert "tool_start" not in no_tool_names
    assert "tool_result" not in no_tool_names


def test_session_memory_endpoints_and_sqlite_persistence(tmp_path: Path) -> None:
    model = _ChainedAgentModel()
    app1 = BaseApp(
        model=model,
        data_dir=tmp_path,
        session_memory=True,
    )
    client1 = TestClient(app1.fastapi_app)

    # Turn 1
    r1 = client1.post(
        "/chat",
        json={"message": "My name is Bob", "use_rag": False, "use_tools": False, "session_id": "s-42"},
    )
    assert r1.status_code == 200
    assert (tmp_path / "sessions.db").exists()

    # Turn 2 with empty history should automatically load Turn 1
    r2 = client1.post(
        "/chat",
        json={"message": "Who am I?", "history": [], "use_rag": False, "use_tools": False, "session_id": "s-42"},
    )
    assert r2.status_code == 200
    turn2_messages = model.chat_histories[-1]
    assert [m["role"] for m in turn2_messages] == ["system", "user", "assistant", "user"]
    assert turn2_messages[1]["content"] == "My name is Bob"
    assert turn2_messages[2]["content"] == "Hello world!"
    assert turn2_messages[3]["content"] == "Who am I?"

    # Inspect session endpoints
    list_res = client1.get("/sessions")
    assert list_res.status_code == 200
    assert list_res.json()["sessions"] == [{"session_id": "s-42", "message_count": 4}]

    get_res = client1.get("/sessions/s-42")
    assert get_res.status_code == 200
    assert len(get_res.json()["messages"]) == 4

    # New BaseApp instance reloads persisted SQLite sessions
    app2 = BaseApp(model=_ChainedAgentModel(), data_dir=tmp_path, session_memory=True)
    client2 = TestClient(app2.fastapi_app)
    assert len(client2.get("/sessions/s-42").json()["messages"]) == 4

    del_res = client2.delete("/sessions/s-42")
    assert del_res.status_code == 200
    assert del_res.json() == {"status": "deleted", "session_id": "s-42"}
    assert client2.get("/sessions/s-42").status_code == 404
    assert client2.delete("/sessions/s-42").status_code == 404


def test_api_key_auth_cors_connector_tools_and_aclose(tmp_path: Path) -> None:
    def ping(q: str = "ok") -> dict[str, str]:
        """Ping tool."""
        return {"pong": q}

    conn = makeconnectors("demo", tools={"ping": ping})
    conn.aclose = AsyncMock()

    app = BaseApp(
        model=_ChainedAgentModel(),
        connectors=[conn],
        data_dir=tmp_path,
        api_key="super-secret-key",
    )
    client = TestClient(app.fastapi_app)

    # Default CORS uses strict localhost/127.0.0.1 origins and disables allow_credentials
    cors_mw = [m for m in app.fastapi_app.user_middleware if m.cls is CORSMiddleware][0]
    assert cors_mw.kwargs["allow_origins"] == list(DEFAULT_CORS_ORIGINS)
    assert cors_mw.kwargs["allow_origin_regex"] == DEFAULT_CORS_ORIGIN_REGEX
    assert cors_mw.kwargs["allow_credentials"] is False

    # Explicit CORS origins enables allow_credentials
    app_explicit_cors = BaseApp(
        model=_ChainedAgentModel(),
        data_dir=tmp_path,
        cors_origins=["https://app.example.com"],
    )
    cors_explicit = [
        m for m in app_explicit_cors.fastapi_app.user_middleware if m.cls is CORSMiddleware
    ][0]
    assert cors_explicit.kwargs["allow_origins"] == ["https://app.example.com"]
    assert cors_explicit.kwargs["allow_credentials"] is True

    # /health remains public while /connectors/{name}/tools requires API key auth
    assert client.get("/health").status_code == 200
    assert client.get("/connectors/demo/tools").status_code == 401
    tools_res = client.get(
        "/connectors/demo/tools", headers={"X-API-Key": "super-secret-key"}
    )
    assert tools_res.status_code == 200
    assert tools_res.json()["connector"] == "demo"
    assert tools_res.json()["tools"][0]["name"] == "ping"
    assert (
        client.get(
            "/connectors/missing/tools", headers={"X-API-Key": "super-secret-key"}
        ).status_code
        == 404
    )

    # Protected routes return 401 when key missing or invalid
    assert client.post("/chat", json={"message": "hi"}).status_code == 401
    assert client.get("/sync/status").status_code == 401
    assert client.get("/auth/status").status_code == 401
    assert client.get("/sessions").status_code == 401
    assert client.get("/sessions", headers={"Authorization": "Bearer wrong"}).status_code == 401

    # Valid Bearer or X-API-Key grants 200
    assert (
        client.get("/sync/status", headers={"Authorization": "Bearer super-secret-key"}).status_code
        == 200
    )
    assert client.get("/auth/status", headers={"X-API-Key": "super-secret-key"}).status_code == 200
    assert client.get("/sessions", headers={"X-API-Key": "super-secret-key"}).status_code == 200
    assert (
        client.post(
            "/chat",
            json={"message": "hello", "use_rag": False, "use_tools": False},
            headers={"Authorization": "Bearer super-secret-key"},
        ).status_code
        == 200
    )

    # aclose() awaits conn.aclose()
    asyncio.run(app.aclose())
    conn.aclose.assert_awaited_once()
