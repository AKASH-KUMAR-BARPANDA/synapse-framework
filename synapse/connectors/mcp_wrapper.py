"""Generic FastMCP / stdio / HTTP MCP connector wrapper for the Synapse framework."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import anyio
except ImportError:
    anyio = None  # type: ignore

try:
    import httpx
except ImportError:
    httpx = None  # type: ignore

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession = None  # type: ignore
    StdioServerParameters = None  # type: ignore
    stdio_client = None  # type: ignore

try:
    from mcp.client.sse import sse_client
except ImportError:
    sse_client = None  # type: ignore

try:
    from mcp.client.streamable_http import streamable_http_client
except ImportError:
    try:
        from mcp.client.streamable_http import (
            streamablehttp_client as streamable_http_client,  # type: ignore
        )
    except ImportError:
        streamable_http_client = None  # type: ignore

try:
    import mcp.shared.exceptions as _mcp_exceptions

    _MCP_ERROR_CLS: type[BaseException] | None = getattr(
        _mcp_exceptions, "MCPError", None
    ) or getattr(_mcp_exceptions, "McpError", None)
except ImportError:
    _MCP_ERROR_CLS = None

from synapse.connectors.base import BaseConnector

logger = logging.getLogger("synapse.connectors.mcp")

_SAFE_SUBPROCESS_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "TEMP",
    "TMP",
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "VIRTUAL_ENV",
    "CONDA_PREFIX",
    "UV_CACHE_DIR",
    "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "PYTHONPATH",
    "PYTHONIOENCODING",
    "PYTHONUTF8",
    "HF_HUB_DISABLE_PROGRESS_BARS",
    "TOKENIZERS_PARALLELISM",
)

_VALID_TRANSPORTS = {"stdio", "sse", "streamable-http"}


@dataclass
class _LoopSession:
    """Tracks a persistent ClientSession and its owning task for an event loop."""

    loop: asyncio.AbstractEventLoop
    stack: contextlib.AsyncExitStack
    session: Any
    stop_event: asyncio.Event
    task: asyncio.Task[None]


def _is_connection_error(exc: BaseException) -> bool:
    """Returns True if an exception indicates a dropped or closed MCP session."""
    if isinstance(exc, (ConnectionError, EOFError, OSError)):
        return True
    if anyio is not None and isinstance(
        exc, (anyio.ClosedResourceError, anyio.BrokenResourceError)
    ):
        return True
    if _MCP_ERROR_CLS is not None and isinstance(exc, _MCP_ERROR_CLS):
        err_obj = getattr(exc, "error", None)
        code = getattr(err_obj, "code", None)
        if code == -32000 or "connection closed" in str(exc).lower():
            return True
    if isinstance(exc, RuntimeError) and "closed" in str(exc).lower():
        return True
    sub_excs = getattr(exc, "exceptions", None)
    if isinstance(sub_excs, tuple):
        return any(_is_connection_error(sub) for sub in sub_excs)
    return False


class MCPConnector(BaseConnector):
    """Wraps an external FastMCP, stdio, SSE, or Streamable-HTTP MCP server.

    Maintains a persistent ``ClientSession`` per active asyncio event loop using
    ``contextlib.AsyncExitStack`` with an ``asyncio.Lock`` and automatic reconnect
    if the session drops or the event loop changes.

    Attributes:
        server_params: StdioServerParameters used to run stdio MCP subprocesses.
        url: Optional remote MCP endpoint URL for ``sse`` or ``streamable-http``.
        transport: Transport protocol (``"stdio"``, ``"sse"``, or ``"streamable-http"``).
    """

    def __init__(
        self,
        name: str,
        script_path: str | Path | None = None,
        command: str | None = None,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
        description: str = "",
        intent_regex: str | None = None,
        default_tool: str = "",
        is_ready_fn: Callable[[], bool] | None = None,
        static_tools: list[dict[str, Any]] | None = None,
        url: str | None = None,
        transport: str = "stdio",
        headers: dict[str, Any] | None = None,
    ) -> None:
        """Initializes the generic MCP connector.

        Args:
            name: Connector identifier.
            script_path: Path to a Python MCP server script.
            command: Executable command override (e.g. 'uvx', 'npx').
            args: CLI arguments when using an external command.
            env: Extra environment variables.
            description: Domain description.
            intent_regex: Regex for matching relevant user prompts.
            default_tool: Default tool name.
            is_ready_fn: Callable returning True when authentication is ready.
            static_tools: Pre-declared tool schemas.
            url: Endpoint URL for ``sse`` or ``streamable-http`` transports.
            transport: Transport type (``"stdio"``, ``"sse"``, or ``"streamable-http"``).
            headers: Optional HTTP headers for SSE / Streamable-HTTP transports.
        """
        super().__init__(
            name=name,
            description=description or f"{name} MCP connector",
            intent_regex=intent_regex,
            default_tool=default_tool,
        )
        normalized_transport = (transport or "stdio").strip().lower().replace("_", "-")
        if normalized_transport not in _VALID_TRANSPORTS:
            raise ValueError(
                f"Unsupported MCP transport '{transport}'. "
                f"Expected one of: {', '.join(sorted(_VALID_TRANSPORTS))}."
            )

        self.transport = normalized_transport
        self.url = url
        self.headers = dict(headers) if headers else None
        self.is_ready_fn = is_ready_fn or (lambda: True)
        self.static_tools = static_tools or []
        self._tools_cache: list[dict[str, Any]] | None = (
            static_tools if static_tools else None
        )
        self._sessions: dict[asyncio.AbstractEventLoop, _LoopSession] = {}
        self._locks: dict[asyncio.AbstractEventLoop, asyncio.Lock] = {}

        # Sanitized environment allowlist so host API keys/secrets are never leaked
        merged_env: dict[str, str] = {
            k: os.environ[k] for k in _SAFE_SUBPROCESS_ENV_KEYS if k in os.environ
        }
        if script_path:
            script_abs = Path(script_path).resolve()
            existing_pp = merged_env.get("PYTHONPATH", "")
            python_path = (
                f"{script_abs.parent}{os.pathsep}{existing_pp}"
                if existing_pp
                else str(script_abs.parent)
            )
            merged_env["PYTHONPATH"] = python_path
            exec_cmd = command or sys.executable
            exec_args = args if args is not None else [str(script_abs)]
        else:
            exec_cmd = command or sys.executable
            exec_args = args or []

        if env:
            merged_env.update(env)

        if self.transport == "stdio" and StdioServerParameters is not None:
            self.server_params = StdioServerParameters(
                command=exec_cmd,
                args=exec_args,
                env=merged_env,
            )
        else:
            self.server_params = None

    def is_authenticated(self) -> bool:
        """Checks if the wrapped MCP server is configured and ready."""
        try:
            return bool(self.is_ready_fn())
        except Exception:
            return False

    def _prune_closed_loops(self) -> None:
        """Discards session and lock entries whose event loops have already closed."""
        for lp in [k for k in self._sessions if k.is_closed()]:
            entry = self._sessions.pop(lp, None)
            if entry is not None:
                try:
                    entry.stop_event.set()
                except Exception:
                    pass  # nosec B110
        for lp in [k for k in self._locks if k.is_closed()]:
            self._locks.pop(lp, None)

    def _get_loop_lock(self, loop: asyncio.AbstractEventLoop) -> asyncio.Lock:
        """Returns the asyncio.Lock bound to the given event loop."""
        self._prune_closed_loops()
        lock = self._locks.get(loop)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[loop] = lock
        return lock

    async def _enter_transport(
        self, stack: contextlib.AsyncExitStack
    ) -> tuple[Any, Any]:
        """Opens the configured MCP client transport inside the given AsyncExitStack."""
        if self.transport == "stdio":
            if self.server_params is None or stdio_client is None:
                raise RuntimeError(
                    f"Cannot connect to '{self.name}': MCP stdio client libraries are not "
                    "installed or server_params is missing."
                )
            streams = await stack.enter_async_context(stdio_client(self.server_params))
            return streams[0], streams[1]

        if self.transport == "sse":
            if sse_client is None:
                raise ImportError(
                    "mcp.client.sse is required for transport='sse'. "
                    "Install an MCP version providing SSE client support."
                )
            if not self.url:
                raise RuntimeError(
                    f"Cannot connect to '{self.name}': 'url' is required for transport='sse'."
                )
            sse_kwargs: dict[str, Any] = {}
            if self.headers:
                sse_kwargs["headers"] = self.headers
            streams = await stack.enter_async_context(
                sse_client(self.url, **sse_kwargs)
            )
            return streams[0], streams[1]

        if self.transport == "streamable-http":
            if streamable_http_client is None:
                raise ImportError(
                    "mcp.client.streamable_http is required for transport='streamable-http'. "
                    "Install an MCP version providing Streamable-HTTP client support."
                )
            if not self.url:
                raise RuntimeError(
                    f"Cannot connect to '{self.name}': 'url' is required for "
                    "transport='streamable-http'."
                )
            if self.headers:
                if httpx is None:
                    raise ImportError(
                        "httpx is required to pass custom headers with streamable-http."
                    )
                client = await stack.enter_async_context(
                    httpx.AsyncClient(headers=self.headers)
                )
                streams = await stack.enter_async_context(
                    streamable_http_client(self.url, http_client=client)
                )
            else:
                streams = await stack.enter_async_context(
                    streamable_http_client(self.url)
                )
            return streams[0], streams[1]

        raise ValueError(f"Unsupported MCP transport: {self.transport}")

    @staticmethod
    async def _close_entry(entry: _LoopSession) -> None:
        """Signals an owner task to exit its AsyncExitStack and awaits shutdown."""
        entry.stop_event.set()
        if not entry.task.done():
            await asyncio.gather(entry.task, return_exceptions=True)
        else:
            try:
                entry.task.exception()
            except (asyncio.CancelledError, asyncio.InvalidStateError):
                pass

    async def _open_session(self, loop: asyncio.AbstractEventLoop) -> _LoopSession:
        """Spawns a task-scoped AsyncExitStack owner that keeps ClientSession alive."""
        if ClientSession is None:
            raise RuntimeError(
                f"Cannot connect to '{self.name}': MCP ClientSession is not installed."
            )

        stop_event = asyncio.Event()
        ready: asyncio.Future[_LoopSession] = loop.create_future()
        stack = contextlib.AsyncExitStack()

        async def _owner() -> None:
            try:
                async with stack:
                    read_stream, write_stream = await self._enter_transport(stack)
                    session = await stack.enter_async_context(
                        ClientSession(read_stream, write_stream)
                    )
                    await session.initialize()
                    current_task = asyncio.current_task()
                    assert current_task is not None  # nosec B101
                    entry = _LoopSession(
                        loop=loop,
                        stack=stack,
                        session=session,
                        stop_event=stop_event,
                        task=current_task,
                    )
                    if not ready.done():
                        ready.set_result(entry)
                    await stop_event.wait()
            except BaseException as exc:
                if not ready.done():
                    ready.set_exception(exc)

        task = loop.create_task(_owner())
        try:
            return await ready
        except BaseException:
            stop_event.set()
            if not task.done():
                await asyncio.gather(task, return_exceptions=True)
            raise

    async def _get_session(self) -> Any:
        """Returns a live ClientSession for the running event loop, creating one if needed."""
        loop = asyncio.get_running_loop()
        lock = self._get_loop_lock(loop)
        async with lock:
            self._prune_closed_loops()
            entry = self._sessions.get(loop)
            if entry is not None:
                if not entry.task.done() and entry.session is not None:
                    return entry.session
                self._sessions.pop(loop, None)
                await self._close_entry(entry)

            new_entry = await self._open_session(loop)
            self._sessions[loop] = new_entry
            return new_entry.session

    async def _invalidate_session(self, bad_session: Any) -> None:
        """Tears down the cached session for the current loop if it matches bad_session."""
        loop = asyncio.get_running_loop()
        lock = self._get_loop_lock(loop)
        async with lock:
            entry = self._sessions.get(loop)
            if entry is not None and entry.session is bad_session:
                self._sessions.pop(loop, None)
                if self._tools_cache is not self.static_tools:
                    self._tools_cache = None
                await self._close_entry(entry)

    async def _execute_with_reconnect(
        self, operation: Callable[[Any], Awaitable[Any]]
    ) -> Any:
        """Runs an async operation against the persistent session, reconnecting once on drop."""
        session = await self._get_session()
        try:
            return await operation(session)
        except Exception as exc:
            if not _is_connection_error(exc):
                raise
            await self._invalidate_session(session)
            fresh_session = await self._get_session()
            return await operation(fresh_session)

    async def aclose(self) -> None:
        """Closes all active persistent MCP client sessions cleanly."""
        try:
            current_loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None

        entries = list(self._sessions.items())
        self._sessions.clear()
        self._prune_closed_loops()

        for lp, entry in entries:
            if lp.is_closed():
                try:
                    entry.stop_event.set()
                except Exception:
                    pass  # nosec B110
                continue
            if current_loop is not None and lp is current_loop:
                await self._close_entry(entry)
            elif lp.is_running():
                try:
                    lp.call_soon_threadsafe(entry.stop_event.set)
                except RuntimeError:
                    pass
            else:
                try:
                    entry.stop_event.set()
                except Exception:
                    pass  # nosec B110

    async def __aenter__(self) -> MCPConnector:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.aclose()

    def invalidate_tools_cache(self) -> None:
        """Clears cached discovered tool schemas so the next list_tools() re-queries."""
        self._tools_cache = self.static_tools if self.static_tools else None

    async def refresh_tools(self) -> list[dict[str, Any]]:
        """Invalidates the tool schema cache and discovers tools fresh from the server."""
        self._tools_cache = None
        return await self.list_tools(force_refresh=True)

    async def list_tools(self, force_refresh: bool = False) -> list[dict[str, Any]]:
        """Discovers tools exposed by the MCP server."""
        if not force_refresh and self._tools_cache:
            return self._tools_cache

        if ClientSession is None:
            return self.static_tools
        if self.transport == "stdio" and (
            self.server_params is None or stdio_client is None
        ):
            return self.static_tools

        try:
            tools_result = await self._execute_with_reconnect(
                lambda session: session.list_tools()
            )
            discovered = [
                {
                    "server": self.name,
                    "name": tool.name,
                    "description": tool.description,
                    "inputSchema": getattr(
                        tool,
                        "inputSchema",
                        getattr(tool, "input_schema", {}),
                    ),
                }
                for tool in tools_result.tools
            ]
            self._tools_cache = discovered
            return discovered
        except ImportError:
            raise
        except Exception as exc:
            logger.warning("Failed to list tools from MCP server '%s': %s", self.name, exc)
            return self.static_tools

    @staticmethod
    def _extract_content_item(content: Any) -> Any:
        """Normalizes MCP tool response items (text, image, resource) to JSON-safe structures."""
        c_type = getattr(content, "type", None)
        if c_type == "image" or (hasattr(content, "data") and hasattr(content, "mimeType")):
            return {
                "type": "image",
                "mime_type": getattr(content, "mimeType", "") or "",
                "data": getattr(content, "data", "") or "",
            }
        if hasattr(content, "resource"):
            res = content.resource
            res_dict: dict[str, Any] = {
                "type": "resource",
                "uri": str(getattr(res, "uri", "") or ""),
                "mime_type": getattr(res, "mimeType", None),
            }
            if hasattr(res, "text") and getattr(res, "text", None) is not None:
                res_dict["text"] = res.text
            elif hasattr(res, "blob") and getattr(res, "blob", None) is not None:
                res_dict["blob"] = res.blob
            return res_dict
        if hasattr(content, "text"):
            try:
                return json.loads(content.text)
            except (json.JSONDecodeError, TypeError):
                return content.text
        if hasattr(content, "model_dump"):
            return content.model_dump(mode="json")
        if isinstance(content, (dict, list, str, int, float, bool)) or content is None:
            return content
        return str(content)

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> Any:
        """Invokes a tool on the persistent MCP server session."""
        args = arguments or {}
        result = await self._execute_with_reconnect(
            lambda session: session.call_tool(name=tool_name, arguments=args)
        )

        extracted_data: list[Any] = [
            self._extract_content_item(content)
            for content in (getattr(result, "content", None) or [])
        ]

        if getattr(result, "isError", False):
            err_detail = (
                extracted_data[0]
                if len(extracted_data) == 1
                else extracted_data or f"MCP tool '{tool_name}' returned an error."
            )
            if isinstance(err_detail, dict) and "error" in err_detail:
                return {"error": str(err_detail["error"])}
            return {"error": str(err_detail)}

        if len(extracted_data) == 1:
            return extracted_data[0]
        return extracted_data
