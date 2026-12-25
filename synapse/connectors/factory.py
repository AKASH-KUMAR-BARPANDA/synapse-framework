"""Connector factory functions for dynamically constructing BaseConnector instances."""

from __future__ import annotations

import asyncio
import copy
import inspect
import logging
import types
import typing
from collections.abc import Callable
from pathlib import Path
from typing import Any, Union, get_args, get_origin

from synapse.connectors.base import BaseConnector
from synapse.connectors.mcp_wrapper import MCPConnector

logger = logging.getLogger("synapse.connectors.factory")


def _annotation_to_json_type(annotation: Any) -> str:
    """Maps a Python type annotation (including stringified annotations) to a JSON Schema type."""
    if annotation is inspect.Parameter.empty or annotation is Any:
        return "string"

    if isinstance(annotation, str):
        clean = annotation.strip().lower()
        # Handle 'int | None' or 'Optional[int]'
        if "|" in clean:
            parts = [p.strip() for p in clean.split("|") if p.strip() != "none"]
            clean = parts[0] if parts else "string"
        if clean.startswith("optional[") and clean.endswith("]"):
            clean = clean[9:-1].strip()
        if clean.startswith("list") or clean.startswith("sequence"):
            return "array"
        if clean.startswith("dict") or clean.startswith("mapping"):
            return "object"
        return {
            "int": "integer",
            "integer": "integer",
            "float": "number",
            "number": "number",
            "bool": "boolean",
            "boolean": "boolean",
            "list": "array",
            "tuple": "array",
            "set": "array",
            "dict": "object",
            "str": "string",
            "string": "string",
        }.get(clean, "string")

    origin = get_origin(annotation)
    if origin is Union or origin is types.UnionType:
        non_none = [arg for arg in get_args(annotation) if arg is not type(None)]
        if non_none:
            return _annotation_to_json_type(non_none[0])
        return "string"
    if origin in (list, tuple, set):
        return "array"
    if origin is dict:
        return "object"

    if annotation is int:
        return "integer"
    if annotation is float:
        return "number"
    if annotation is bool:
        return "boolean"
    if annotation in (list, tuple, set):
        return "array"
    if annotation is dict:
        return "object"
    return "string"


def build_tool_input_schema(func: Callable[..., Any]) -> dict[str, Any]:
    """Builds a JSON Schema inputSchema dictionary for a Python callable."""
    props: dict[str, Any] = {}
    required: list[str] = []
    try:
        try:
            type_hints = typing.get_type_hints(func)
        except Exception:
            type_hints = {}
        sig = inspect.signature(func)
        for param_name, param in sig.parameters.items():
            if param_name in ("self", "cls") or param.kind in (
                inspect.Parameter.VAR_POSITIONAL,
                inspect.Parameter.VAR_KEYWORD,
            ):
                continue
            resolved_ann = type_hints.get(param_name, param.annotation)
            prop_info: dict[str, Any] = {"type": _annotation_to_json_type(resolved_ann)}
            if param.default is inspect.Parameter.empty:
                required.append(param_name)
            else:
                prop_info["default"] = copy.deepcopy(param.default)
            props[param_name] = prop_info
    except Exception:
        pass  # nosec B110

    schema_obj: dict[str, Any] = {
        "type": "object",
        "properties": props,
    }
    if required:
        schema_obj["required"] = required
    return schema_obj


class FunctionalConnector(BaseConnector):
    """Dynamic BaseConnector implementation created by `makeconnectors`."""

    def __init__(
        self,
        name: str,
        service_manager: Any = None,
        server: Any = None,
        description: str = "",
        intent_regex: str | None = None,
        tools: dict[str, Callable[..., Any]] | None = None,
        default_tool: str = "",
        is_authenticated_fn: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__(
            name=name,
            description=description or f"{name} custom connector",
            intent_regex=intent_regex,
            default_tool=default_tool,
        )
        self.service_manager = service_manager
        self.server = server
        self.tools_dict: dict[str, Callable[..., Any]] = tools or {}
        self.tools = self.tools_dict
        self.is_authenticated_fn = is_authenticated_fn
        self._cached_schemas: list[dict[str, Any]] | None = None

    def is_authenticated(self) -> bool:
        if self.is_authenticated_fn:
            try:
                return bool(self.is_authenticated_fn())
            except Exception:
                return False
        if self.service_manager and hasattr(
            self.service_manager, "is_authenticated"
        ):
            try:
                return bool(self.service_manager.is_authenticated())
            except Exception:
                return False
        return True

    async def list_tools(self) -> list[dict[str, Any]]:
        if self._cached_schemas is not None:
            return self._cached_schemas
        schemas: list[dict[str, Any]] = []
        for tool_name, func in self.tools_dict.items():
            doc = inspect.getdoc(func) or f"Execute {tool_name}."
            schema_obj = build_tool_input_schema(func)

            schemas.append({
                "server": self.name,
                "name": tool_name,
                "description": doc,
                "inputSchema": schema_obj,
                "parameters": schema_obj,
            })
        self._cached_schemas = schemas
        return schemas

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> Any:
        if tool_name not in self.tools_dict:
            raise KeyError(
                f"Tool '{tool_name}' not registered on connector '{self.name}'."
            )
        func = self.tools_dict[tool_name]
        args = dict(arguments or {})

        # Graceful parameter filtering: prune hallucinated LLM arguments if func doesn't accept **kwargs
        try:
            sig = inspect.signature(func)
            has_var_keyword = any(
                p.kind == inspect.Parameter.VAR_KEYWORD
                for p in sig.parameters.values()
            )
            if not has_var_keyword:
                args = {k: v for k, v in args.items() if k in sig.parameters}
        except Exception:
            pass  # nosec B110

        try:
            if inspect.iscoroutinefunction(func):
                return await func(**args)
            # Execute synchronous tool in worker thread to prevent event loop stalls
            return await asyncio.to_thread(func, **args)
        except Exception as e:
            logger.warning("Tool '%s.%s' failed: %s", self.name, tool_name, e)
            return {"error": f"Tool execution failed: {e}"}


def makeconnectors(
    name: str,
    service_manager: Any = None,
    server: Any = None,
    description: str = "",
    intent_regex: str | None = None,
    tools: list[Callable[..., Any]] | dict[str, Callable[..., Any]] | None = None,
    default_tool: str = "",
    is_authenticated_fn: Callable[[], bool] | None = None,
) -> BaseConnector:
    """Creates a Synapse `BaseConnector` from custom service managers, functions, or servers.

    Args:
        name: Unique connector name.
        service_manager: Optional auth/service manager (e.g. GoogleOAuthService, NotionAuthService).
        server: Optional FastMCP server script path, server instance, or Stdio command.
        description: Description of the connector's capabilities.
        intent_regex: Optional regex string matching relevant user messages.
        tools: Optional dictionary or list of callable functions exposed as tools.
        default_tool: Optional default tool identifier.
        is_authenticated_fn: Optional custom readiness check callable.

    Returns:
        A ready-to-use `BaseConnector` instance.

    Example:
        ```python
        from synapse.connectors import makeconnectors

        def search_docs(query: str = ""):
            return [{"title": "Quickstart", "content": "..."}]

        docs_connector = makeconnectors(
            name="docs",
            description="Documentation search",
            tools={"search_docs": search_docs},
            default_tool="search_docs",
        )
        ```
    """
    # If server is a script path or command, wrap via MCPConnector
    if isinstance(server, (str, Path)) and (
        str(server).endswith(".py") or Path(server).exists()
    ):
        return MCPConnector(
            name=name,
            script_path=server,
            description=description,
            intent_regex=intent_regex,
            default_tool=default_tool,
            is_ready_fn=is_authenticated_fn,
        )

    # Normalize tools into a dictionary
    normalized_tools: dict[str, Callable[..., Any]] = {}
    if isinstance(tools, dict):
        normalized_tools = tools
    elif callable(tools):
        fn_name = getattr(tools, "__name__", "tool")
        normalized_tools[fn_name] = tools
    elif isinstance(tools, (list, tuple, set)):
        for fn in tools:
            fn_name = getattr(fn, "__name__", str(fn))
            normalized_tools[fn_name] = fn

    # Automatically extract tools from FastMCP v2 / MCPServer or legacy _tools server
    if server is not None:
        raw_server_tools = getattr(server, "_tools", None)
        if isinstance(raw_server_tools, dict):
            for t_name, t_fn in raw_server_tools.items():
                if t_name not in normalized_tools and callable(t_fn):
                    normalized_tools[t_name] = t_fn

        tool_manager = getattr(server, "_tool_manager", None)
        mgr_tools = getattr(tool_manager, "_tools", None) if tool_manager is not None else None
        if isinstance(mgr_tools, dict):
            for t_name, tool_obj in mgr_tools.items():
                if t_name in normalized_tools:
                    continue
                fn = getattr(tool_obj, "fn", None)
                if callable(fn):
                    normalized_tools[t_name] = fn
                elif callable(tool_obj):
                    normalized_tools[t_name] = tool_obj

    chosen_default = default_tool or (next(iter(normalized_tools.keys())) if normalized_tools else "")

    return FunctionalConnector(
        name=name,
        service_manager=service_manager,
        server=server,
        description=description,
        intent_regex=intent_regex,
        tools=normalized_tools,
        default_tool=chosen_default,
        is_authenticated_fn=is_authenticated_fn,
    )
