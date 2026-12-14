"""Tests for persistent MCPConnector, FilesystemConnector, WebFetchConnector, and MCPExporter."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from synapse.connectors import (
    FileSystemConnector,
    FilesystemConnector,
    MCPConnector,
    WebFetchConnector,
)
from synapse.connectors import mcp_wrapper
from synapse.export import MCPExporter


def _write_counter_mcp_server(script_path: Path) -> Path:
    """Writes a minimal stateful stdio MCP server script into tmp_path."""
    script_path.write_text(
        """from __future__ import annotations
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("stateful-counter")
_state = {"count": 0}


@mcp.tool()
def increment(step: int = 1) -> dict:
    \"\"\"Increment and return the persistent in-memory counter.\"\"\"
    _state["count"] += step
    return {"count": _state["count"]}


@mcp.tool()
def echo(message: str) -> str:
    \"\"\"Echoes a message back.\"\"\"
    return message


if __name__ == "__main__":
    mcp.run(transport="stdio")
""",
        encoding="utf-8",
    )
    return script_path


def test_mcp_connector_persistent_stdio_session_and_aclose(tmp_path: Path) -> None:
    """Verifies MCPConnector reuses one subprocess session per loop and closes cleanly."""
    server_script = _write_counter_mcp_server(tmp_path / "counter_server.py")
    conn = MCPConnector(
        name="counter",
        script_path=server_script,
        description="Stateful counter MCP server",
    )

    async def _run_in_single_loop() -> tuple[dict, dict, dict, list[dict]]:
        tools = await conn.list_tools()
        r1 = await conn.call_tool("increment", {"step": 1})
        r2 = await conn.call_tool("increment", {"step": 2})
        r3 = await conn.call_tool("increment", {"step": 5})
        assert len(conn._sessions) == 1
        await conn.aclose()
        assert len(conn._sessions) == 0
        return r1, r2, r3, tools

    r1, r2, r3, tools = asyncio.run(_run_in_single_loop())
    assert r1 == {"count": 1}
    assert r2 == {"count": 3}
    assert r3 == {"count": 8}
    tool_names = {t["name"] for t in tools}
    assert {"increment", "echo"} <= tool_names


def test_mcp_connector_recreates_session_across_separate_asyncio_loops(
    tmp_path: Path,
) -> None:
    """Ensures sessions bound to a closed loop are discarded on a new asyncio.run loop."""
    server_script = _write_counter_mcp_server(tmp_path / "counter_loop_server.py")
    conn = MCPConnector(name="counter_loops", script_path=server_script)

    # First event loop without explicit aclose()
    res_loop1 = asyncio.run(conn.call_tool("increment", {"step": 4}))
    assert res_loop1 == {"count": 4}

    # Second event loop must discard closed loop session and start a fresh one
    async def _second_loop() -> tuple[dict, dict]:
        first = await conn.call_tool("increment", {"step": 2})
        second = await conn.call_tool("increment", {"step": 3})
        await conn.aclose()
        return first, second

    first_l2, second_l2 = asyncio.run(_second_loop())
    assert first_l2 == {"count": 2}
    assert second_l2 == {"count": 5}
    assert len(conn._sessions) == 0


def test_mcp_connector_reconnects_when_session_drops(tmp_path: Path) -> None:
    """Verifies automatic reconnect if an active session fails with a connection error."""
    server_script = _write_counter_mcp_server(tmp_path / "counter_reconnect.py")
    conn = MCPConnector(name="reconnect_test", script_path=server_script)

    async def _run() -> tuple[dict, dict]:
        first = await conn.call_tool("increment", {"step": 10})
        assert first == {"count": 10}

        # Simulate subprocess crash/closure by stopping the underlying owner task
        loop = asyncio.get_running_loop()
        entry = conn._sessions[loop]
        entry.stop_event.set()
        await entry.task

        # Next call detects dead session and reconnects cleanly
        second = await conn.call_tool("increment", {"step": 1})
        await conn.aclose()
        return first, second

    first, second = asyncio.run(_run())
    assert first == {"count": 10}
    assert second == {"count": 1}


def test_mcp_connector_remote_transports_and_missing_deps() -> None:
    """Verifies transport validation and clear ImportError when SSE/HTTP transport is absent."""
    with pytest.raises(ValueError, match="Unsupported MCP transport"):
        MCPConnector(name="bad", transport="websocket")

    conn_sse = MCPConnector(
        name="remote_sse",
        url="https://example.com/sse",
        transport="sse",
    )
    conn_http = MCPConnector(
        name="remote_http",
        url="https://example.com/mcp",
        transport="streamable-http",
    )

    async def _check_missing() -> None:
        with patch.object(mcp_wrapper, "sse_client", None):
            with pytest.raises(ImportError, match="mcp\\.client\\.sse"):
                await conn_sse.call_tool("ping", {})

        with patch.object(mcp_wrapper, "streamable_http_client", None):
            with pytest.raises(ImportError, match="mcp\\.client\\.streamable_http"):
                await conn_http.call_tool("ping", {})

    asyncio.run(_check_missing())


def test_filesystem_connector_operations_and_sandbox(tmp_path: Path) -> None:
    """Verifies list_files, read_file, search_files, and path traversal/symlink blocking."""
    assert FileSystemConnector is FilesystemConnector

    workspace = tmp_path / "sandbox"
    workspace.mkdir()
    (workspace / "notes.txt").write_text(
        "Synapse MCP connector guide\nLine two details", encoding="utf-8"
    )
    sub = workspace / "docs"
    sub.mkdir()
    (sub / "readme.md").write_text("# Architecture\nSandboxed filesystem", encoding="utf-8")

    outside_file = tmp_path / "outside_secret.txt"
    outside_file.write_text("TOP SECRET", encoding="utf-8")

    conn = FilesystemConnector(root_dir=workspace)
    assert conn.is_authenticated() is True

    async def _run() -> None:
        schemas = await conn.list_tools()
        assert {s["name"] for s in schemas} == {
            "list_files",
            "read_file",
            "search_files",
        }

        listed = await conn.call_tool("list_files", {"subpath": ".", "pattern": "*"})
        names = {item["name"] for item in listed}
        assert {"notes.txt", "docs"} <= names

        read_res = await conn.call_tool(
            "read_file", {"path": "docs/readme.md", "max_chars": 12}
        )
        assert read_res["path"] == "docs/readme.md"
        assert read_res["content"] == "# Architectu"
        assert read_res["truncated"] is True

        search_res = await conn.call_tool(
            "search_files", {"query": "Sandboxed", "max_results": 5}
        )
        assert len(search_res) == 1
        assert search_res[0]["path"] == "docs/readme.md"

        # Path traversal rejection
        with pytest.raises(ValueError, match="escapes sandbox root"):
            await conn.call_tool("read_file", {"path": "../../etc/passwd"})

        with pytest.raises(ValueError, match="escapes sandbox root"):
            await conn.call_tool("read_file", {"path": "../outside_secret.txt"})

        with pytest.raises(ValueError, match="escapes sandbox root"):
            await conn.call_tool("list_files", {"subpath": ".."})

        with pytest.raises(ValueError, match="escapes sandbox root"):
            await conn.call_tool("read_file", {"path": str(outside_file)})

    asyncio.run(_run())

    # Symlink escape check (skip gracefully only if OS forbids symlinks)
    escape_link = workspace / "evil_link.txt"
    try:
        escape_link.symlink_to(outside_file)
    except OSError:
        escape_link = None

    if escape_link is not None:
        with pytest.raises(ValueError, match="escapes sandbox root"):
            conn.read_file("evil_link.txt")
        # list_files and search_files must also never expose outside symlink targets
        listed_after = conn.list_files()
        assert all(item["name"] != "evil_link.txt" for item in listed_after)
        searched_after = conn.search_files("TOP SECRET")
        assert searched_after == []


def test_web_fetch_connector_ssrf_and_html_extraction() -> None:
    """Verifies SSRF URL validation and clean HTML extraction via mocked httpx."""
    conn = WebFetchConnector()
    assert conn.is_authenticated() is True

    async def _run_ssrf_checks() -> None:
        blocked_urls = [
            "http://127.0.0.1:8000",
            "http://169.254.169.254/latest/meta-data",
            "file:///etc/passwd",
            "http://localhost:8080/admin",
            "http://10.0.0.5/internal",
            "http://192.168.1.1/",
            "http://[::1]:8000/",
        ]
        for bad_url in blocked_urls:
            with pytest.raises(ValueError):
                await conn.call_tool("fetch_url", {"url": bad_url})

    asyncio.run(_run_ssrf_checks())

    # allow_private=True should permit private IP validation
    assert (
        WebFetchConnector._validate_url("http://127.0.0.1:8000", allow_private=True)
        == "http://127.0.0.1:8000"
    )

    sample_html = """<!DOCTYPE html>
<html>
  <head>
    <title>Synapse   Docs</title>
    <style>body { color: red; }</style>
    <script>console.log("secret_js_token");</script>
  </head>
  <body>
    <h1>Welcome to Synapse</h1>
    <p>Modular <strong>MCP</strong> &amp; RAG framework.</p>
  </body>
</html>
"""

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://example.com/redirect-ssrf":
            return httpx.Response(
                302,
                headers={"location": "http://127.0.0.1:8000/secret"},
                request=request,
            )
        return httpx.Response(
            200,
            text=sample_html,
            headers={"content-type": "text/html; charset=utf-8"},
            request=request,
        )

    transport = httpx.MockTransport(_mock_handler)
    real_async_client = httpx.AsyncClient

    def _patched_client(*args, **kwargs):
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    async def _run_mocked_fetch() -> None:
        with patch("synapse.connectors.web_fetch.httpx.AsyncClient", side_effect=_patched_client):
            result = await conn.call_tool(
                "fetch_url", {"url": "https://example.com/guide", "max_chars": 500}
            )
            assert result["title"] == "Synapse Docs"
            assert result["status_code"] == 200
            assert "Welcome to Synapse" in result["content"]
            assert "Modular MCP & RAG framework." in result["content"]
            assert "secret_js_token" not in result["content"]
            assert "color: red" not in result["content"]

            # Redirects targeting loopback must also be blocked
            with pytest.raises(ValueError, match="restricted IP"):
                await conn.call_tool(
                    "fetch_url", {"url": "https://example.com/redirect-ssrf"}
                )

    asyncio.run(_run_mocked_fetch())


def test_mcp_exporter_preserves_mcp_connector_schemas_and_proxies_server(
    tmp_path: Path,
) -> None:
    """Verifies MCPExporter preserves cached/static MCPConnector schemas and proxies calls."""
    cached_schema = {
        "type": "object",
        "properties": {
            "repo": {"type": "string", "description": "Repository name"},
            "limit": {"type": "integer", "default": 5},
        },
        "required": ["repo"],
    }
    conn = MCPConnector(
        name="github_mcp",
        script_path=tmp_path / "dummy.py",
        static_tools=[
            {
                "server": "github_mcp",
                "name": "list_issues",
                "description": "List issues for a repository.",
                "inputSchema": cached_schema,
            }
        ],
    )
    conn.call_tool = AsyncMock(  # type: ignore[method-assign]
        return_value=[{"id": 42, "title": "Fix MCP schema export"}]
    )

    exported = MCPExporter.to_tools_list([conn])
    assert len(exported) == 1
    assert exported[0]["name"] == "github_mcp_list_issues"
    assert exported[0]["inputSchema"] == cached_schema
    assert "query" not in exported[0]["inputSchema"]["properties"]

    # Also verify create_mcp_server proxies cached tools with real parameters and no collisions
    conn_dup = MCPConnector(
        name="backup_mcp",
        script_path=tmp_path / "dummy2.py",
        static_tools=[
            {
                "server": "backup_mcp",
                "name": "list_issues",
                "description": "Backup issue lister.",
                "inputSchema": cached_schema,
            }
        ],
    )
    fs_conn = FilesystemConnector(root_dir=tmp_path)
    wf_conn = WebFetchConnector()

    server = MCPExporter.create_mcp_server([conn, conn_dup, fs_conn, wf_conn])
    registered = server._tool_manager._tools
    assert "list_issues" in registered
    assert "backup_mcp_list_issues" in registered
    assert "list_files" in registered
    assert "fetch_url" in registered

    issue_params = registered["list_issues"].parameters
    assert "repo" in issue_params["properties"]
    assert "repo" in issue_params.get("required", [])
    assert "query" not in issue_params["properties"]

    async def _invoke_proxy() -> None:
        res = await server.call_tool("list_issues", {"repo": "synapse/core", "limit": 3})
        assert not res.is_error
        payload = json.loads(res.content[0].text)
        assert payload == [{"id": 42, "title": "Fix MCP schema export"}]

    asyncio.run(_invoke_proxy())
    conn.call_tool.assert_awaited_once_with(
        "list_issues", {"repo": "synapse/core", "limit": 3}
    )
