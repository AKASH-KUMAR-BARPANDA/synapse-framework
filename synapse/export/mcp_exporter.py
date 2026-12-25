"""MCP (Model Context Protocol) tool schema, server runner, and configuration exporter."""

from __future__ import annotations

import asyncio
import concurrent.futures
import copy
import inspect
import json
import os
import re
import sys
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    MCPServer = None  # type: ignore


class MCPExporter:
    """Exports Synapse connectors and tools to standard MCP schemas, client configs, and stdio servers."""

    def __init__(self, source: Any = None) -> None:
        self.source = source

    def generate_claude_desktop_config(
        self,
        server_name: str = "synapse",
        python_path: str | None = None,
        args: list[str] | None = None,
        host: str = "127.0.0.1",
        port: int = 8000,
    ) -> dict[str, Any]:
        """Instance helper generating Claude Desktop configuration."""
        return self.to_claude_desktop_config(
            source=self.source,
            server_name=server_name,
            python_path=python_path,
            args=args,
            host=host,
            port=port,
        )

    @staticmethod
    def _get_cached_tool_defs(conn: Any) -> list[dict[str, Any]]:
        """Returns cached or static MCP tool schema definitions when present."""
        raw = getattr(conn, "_tools_cache", None)
        if not raw:
            raw = getattr(conn, "static_tools", None)
        if not isinstance(raw, list):
            return []
        return [item for item in raw if isinstance(item, dict) and item.get("name")]

    @classmethod
    async def _discover_tool_defs_async(cls, conn: Any) -> list[dict[str, Any]]:
        """Asynchronously discovers tool schemas from a connector if not already cached."""
        cached = cls._get_cached_tool_defs(conn)
        if cached:
            return cached
        list_fn = getattr(conn, "list_tools", None)
        if not callable(list_fn):
            return []
        try:
            res = list_fn()
            if inspect.isawaitable(res):
                res = await res
            if isinstance(res, list):
                return [item for item in res if isinstance(item, dict) and item.get("name")]
        except Exception:
            return []
        return []

    @classmethod
    def _discover_tool_defs_sync(cls, conn: Any) -> list[dict[str, Any]]:
        """Synchronously obtains tool schemas, awaiting async list_tools safely if needed."""
        cached = cls._get_cached_tool_defs(conn)
        if cached:
            return cached
        list_fn = getattr(conn, "list_tools", None)
        if not callable(list_fn):
            return []

        is_authenticated_fn = getattr(conn, "is_authenticated", None)
        if callable(is_authenticated_fn):
            try:
                if not is_authenticated_fn():
                    return []
            except Exception:
                return []

        async def _run_and_cleanup() -> list[dict[str, Any]]:
            had_sessions = bool(getattr(conn, "_sessions", None))
            try:
                return await cls._discover_tool_defs_async(conn)
            finally:
                # Close temporary session created inside this ephemeral asyncio.run loop
                if not had_sessions and getattr(conn, "_sessions", None):
                    aclose_fn = getattr(conn, "aclose", None)
                    if callable(aclose_fn):
                        try:
                            await aclose_fn()
                        except Exception:
                            pass  # nosec B110

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            try:
                return asyncio.run(_run_and_cleanup())
            except Exception:
                return []

        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(asyncio.run, _run_and_cleanup()).result(timeout=5.0)
        except Exception:
            return []

    @staticmethod
    def _extract_tool_schema(tool_def: dict[str, Any]) -> dict[str, Any]:
        """Extracts a normalized JSON Schema object from a tool definition dict."""
        schema = (
            tool_def.get("inputSchema")
            or tool_def.get("input_schema")
            or tool_def.get("parameters")
        )
        if isinstance(schema, dict) and schema:
            return schema
        return {"type": "object", "properties": {}}

    @staticmethod
    def _make_call_tool_proxy(
        c_instance: Any,
        t_action: str,
        doc_str: str,
        input_schema: dict[str, Any] | None = None,
    ) -> Callable[..., Any]:
        """Builds an async MCPServer tool wrapper forwarding calls to ``conn.call_tool``."""
        c_name = getattr(c_instance, "name", "tool")

        async def _invoke(args: dict[str, Any]) -> str:
            if inspect.iscoroutinefunction(c_instance.call_tool):
                res = await c_instance.call_tool(t_action, args)
            else:
                res = await asyncio.to_thread(c_instance.call_tool, t_action, args)
            if isinstance(res, (dict, list)):
                return json.dumps(res, indent=2)
            return str(res)

        if input_schema is None:
            async def dynamic_tool(query: str = "", max_results: int = 5) -> str:
                return await _invoke({"query": query, "max_results": max_results})

            dynamic_tool.__name__ = f"{c_name}_{t_action}"
            dynamic_tool.__doc__ = doc_str
            return dynamic_tool

        props = input_schema.get("properties") or {}
        required = set(input_schema.get("required") or [])
        json_to_py: dict[str, Any] = {
            "string": str,
            "integer": int,
            "number": float,
            "boolean": bool,
            "array": list,
            "object": dict,
        }
        params: list[inspect.Parameter] = []
        annotations: dict[str, Any] = {"return": str}
        explicit_defaults: set[str] = set()

        if isinstance(props, dict):
            for pname, pinfo in props.items():
                if not isinstance(pname, str) or not pname.isidentifier():
                    continue
                info = pinfo if isinstance(pinfo, dict) else {}
                raw_type = info.get("type", "string")
                if isinstance(raw_type, list):
                    raw_type = next((t for t in raw_type if t != "null"), "string")
                py_type = json_to_py.get(str(raw_type), Any)
                if pname in required:
                    default = inspect.Parameter.empty
                    annotations[pname] = py_type
                elif "default" in info:
                    default = copy.deepcopy(info["default"])
                    explicit_defaults.add(pname)
                    annotations[pname] = py_type
                else:
                    default = None
                    annotations[pname] = py_type | None
                params.append(
                    inspect.Parameter(
                        pname,
                        inspect.Parameter.KEYWORD_ONLY,
                        default=default,
                        annotation=annotations[pname],
                    )
                )

        async def schema_proxy(**kwargs: Any) -> str:
            filtered = {
                k: v
                for k, v in kwargs.items()
                if v is not None or k in explicit_defaults or k in required
            }
            return await _invoke(filtered)

        schema_proxy.__name__ = f"{c_name}_{t_action}"
        schema_proxy.__doc__ = doc_str
        schema_proxy.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
            parameters=params,
            return_annotation=str,
        )
        schema_proxy.__annotations__ = annotations
        return schema_proxy

    @staticmethod
    def _unique_tool_name(base_name: str, registered_tools: set[str]) -> str:
        """Returns a non-colliding tool name against ``registered_tools``."""
        if base_name not in registered_tools:
            return base_name
        idx = 2
        while f"{base_name}_{idx}" in registered_tools:
            idx += 1
        return f"{base_name}_{idx}"

    @classmethod
    def to_tools_list(cls, source: Any) -> list[dict[str, Any]]:
        """Extracts standard MCP tool definitions from BaseApp or list of connectors."""
        from synapse.connectors.factory import build_tool_input_schema

        connectors = cls._resolve_connectors(source)
        tools_list: list[dict[str, Any]] = []

        for conn in connectors:
            c_name = getattr(conn, "name", "custom_mcp")
            c_desc = getattr(conn, "description", "")
            raw_tools = (
                getattr(conn, "tools", None)
                or getattr(conn, "tools_dict", None)
                or {}
            )

            if isinstance(raw_tools, dict) and raw_tools:
                for t_name, t_func in raw_tools.items():
                    doc = inspect.getdoc(t_func) or f"{t_name} tool provided by {c_name}"
                    schema = build_tool_input_schema(t_func)
                    tools_list.append({
                        "name": f"{c_name}_{t_name}" if c_name not in t_name else t_name,
                        "description": doc.strip(),
                        "server": c_name,
                        "inputSchema": schema,
                    })
            else:
                cached_tools = cls._discover_tool_defs_sync(conn)
                if cached_tools:
                    for t_def in cached_tools:
                        t_name = str(t_def["name"])
                        t_doc = str(
                            t_def.get("description")
                            or c_desc
                            or f"{t_name} tool provided by {c_name}"
                        ).strip()
                        schema = cls._extract_tool_schema(t_def)
                        tools_list.append({
                            "name": f"{c_name}_{t_name}" if c_name not in t_name else t_name,
                            "description": t_doc,
                            "server": c_name,
                            "inputSchema": schema,
                        })
                elif hasattr(conn, "default_tool") and conn.default_tool:
                    tools_list.append({
                        "name": f"{c_name}_{conn.default_tool}",
                        "description": c_desc or f"Tool for {c_name}",
                        "server": c_name,
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "query": {
                                    "type": "string",
                                    "description": "Search query or input parameter",
                                }
                            },
                        },
                    })

        return tools_list

    @classmethod
    async def acreate_mcp_server(
        cls,
        source: Any,
        name: str | None = None,
    ) -> Any:
        """Async variant of create_mcp_server that awaits connector tool discovery first."""
        connectors = cls._resolve_connectors(source)
        discovered_by_id: dict[int, list[dict[str, Any]]] = {}
        for conn in connectors:
            raw_tools = (
                getattr(conn, "tools", None)
                or getattr(conn, "tools_dict", None)
                or {}
            )
            if not (isinstance(raw_tools, dict) and raw_tools):
                discovered_by_id[id(conn)] = await cls._discover_tool_defs_async(conn)
        return cls._build_mcp_server(source, name=name, prediscovered=discovered_by_id)

    @classmethod
    def create_mcp_server(
        cls,
        source: Any,
        name: str | None = None,
    ) -> Any:
        """Instantiates an official `mcp.server.mcpserver.MCPServer` wired with connector tools, prompts, and resources."""
        return cls._build_mcp_server(source, name=name, prediscovered=None)

    @classmethod
    def _build_mcp_server(
        cls,
        source: Any,
        name: str | None = None,
        prediscovered: dict[int, list[dict[str, Any]]] | None = None,
    ) -> Any:
        if MCPServer is None:
            raise ImportError(
                "The 'mcp' package is required to create an MCP server. "
                "Install it with: pip install 'mcp>=2.3.0'"
            )

        server_name = name or getattr(source, "title", getattr(source, "name", "synapse"))
        server_version = str(getattr(source, "version", "") or "")
        try:
            server = MCPServer(name=server_name, version=server_version)
        except TypeError:
            server = MCPServer(name=server_name)

        # ---------------- 1. Register Connector Tools ----------------
        connectors = cls._resolve_connectors(source)
        registered_tools: set[str] = set()
        for conn in connectors:
            c_name = getattr(conn, "name", "tool")
            raw_tools = (
                getattr(conn, "tools", None)
                or getattr(conn, "tools_dict", None)
                or {}
            )

            if isinstance(raw_tools, dict) and raw_tools:
                for t_name, t_func in raw_tools.items():
                    doc = (inspect.getdoc(t_func) or f"Execute {t_name} via {c_name}").strip()
                    t_alias = f"{c_name}_{t_name}" if c_name not in t_name else t_name
                    if t_name not in registered_tools:
                        server.add_tool(t_func, name=t_name, description=doc)
                        registered_tools.add(t_name)
                        if t_alias != t_name and t_alias not in registered_tools:
                            try:
                                server.add_tool(t_func, name=t_alias, description=doc)
                                registered_tools.add(t_alias)
                            except Exception:
                                pass  # nosec B110
                    else:
                        unique_alias = cls._unique_tool_name(t_alias, registered_tools)
                        server.add_tool(t_func, name=unique_alias, description=doc)
                        registered_tools.add(unique_alias)
            elif hasattr(conn, "call_tool"):
                if prediscovered is not None and id(conn) in prediscovered:
                    cached_tools = prediscovered[id(conn)]
                else:
                    cached_tools = cls._discover_tool_defs_sync(conn)
                if cached_tools:
                    for t_def in cached_tools:
                        t_name = str(t_def["name"])
                        t_doc = str(
                            t_def.get("description")
                            or getattr(conn, "description", "")
                            or f"Execute {t_name} via {c_name}"
                        ).strip()
                        schema = cls._extract_tool_schema(t_def)
                        proxy = cls._make_call_tool_proxy(
                            conn, t_name, t_doc, input_schema=schema
                        )
                        t_alias = f"{c_name}_{t_name}" if c_name not in t_name else t_name
                        preferred = t_name if t_name not in registered_tools else t_alias
                        reg_name = cls._unique_tool_name(preferred, registered_tools)
                        server.add_tool(proxy, name=reg_name, description=t_doc)
                        registered_tools.add(reg_name)
                        if t_alias != reg_name and t_alias not in registered_tools:
                            try:
                                server.add_tool(proxy, name=t_alias, description=t_doc)
                                registered_tools.add(t_alias)
                            except Exception:
                                pass  # nosec B110
                else:
                    default_t = getattr(conn, "default_tool", "") or "search"
                    doc = getattr(conn, "description", "") or f"Search {c_name}"
                    adapter = cls._make_call_tool_proxy(
                        conn, default_t, doc, input_schema=None
                    )
                    base_name = (
                        f"{c_name}_{default_t}"
                        if c_name not in default_t
                        else default_t
                    )
                    reg_name = cls._unique_tool_name(base_name, registered_tools)
                    server.add_tool(adapter, name=reg_name, description=doc)
                    registered_tools.add(reg_name)

        # ---------------- 2. Framework Core Tools ----------------
        if hasattr(source, "rag_engine") and source.rag_engine is not None:
            rag_ref = source.rag_engine

            async def synapse_rag_search(query: str, top_k: int = 4) -> str:
                """Retrieves relevant semantic document chunks and knowledge graph facts using Synapse Hybrid RAG."""
                ctx = await asyncio.to_thread(rag_ref.retrieve_context, query, k=top_k)
                return ctx.get("formatted_context", "No relevant context found.")

            rag_tool_name = cls._unique_tool_name("synapse_rag_search", registered_tools)
            server.add_tool(
                synapse_rag_search,
                name=rag_tool_name,
                description="Hybrid semantic RAG search across indexed documents and knowledge graph",
            )
            registered_tools.add(rag_tool_name)

        if hasattr(source, "graph_store") and source.graph_store is not None:
            graph_ref = source.graph_store

            async def synapse_graph_query(entity: str) -> str:
                """Queries semantic knowledge graph relations and relational facts connected to an entity."""
                facts = await asyncio.to_thread(graph_ref.find_relation_for, entity)
                return "\n".join(facts) if facts else f"No relations found for '{entity}'."

            graph_tool_name = cls._unique_tool_name("synapse_graph_query", registered_tools)
            server.add_tool(
                synapse_graph_query,
                name=graph_tool_name,
                description="Query relational knowledge graph facts and relations connected to an entity",
            )
            registered_tools.add(graph_tool_name)

        # ---------------- 3. Register MCP Prompts ----------------
        @server.prompt(
            name="rag_synthesis",
            description="Synthesize an answer using hybrid vector chunks and knowledge graph facts",
        )
        def prompt_rag_synthesis(query: str = "") -> str:
            return (
                f"You are an expert analyst. Research and answer the following question using "
                f"Synapse Hybrid RAG retrieval context and knowledge graph facts:\n\nQuestion: {query}"
            )

        @server.prompt(
            name="graph_reasoning",
            description="Explore multi-hop relationships and relational facts for an entity",
        )
        def prompt_graph_reasoning(entity: str = "") -> str:
            return (
                f"Explore multi-hop entity connections, relational triples, and cluster facts for "
                f"the entity '{entity}'. Formulate a structured knowledge synthesis."
            )

        @server.prompt(
            name="code_review",
            description="Review code changes for security, type safety, performance, and best practices",
        )
        def prompt_code_review(code: str = "") -> str:
            return (
                f"Perform a comprehensive code review focusing on: 1) Architecture, 2) Type Safety, "
                f"3) Security vulnerabilities, 4) Performance, and 5) PEP 8 clean code:\n\n```python\n{code}\n```"
            )

        @server.prompt(
            name="executive_summary",
            description="Extract bullet-pointed executive summaries with clear action items",
        )
        def prompt_executive_summary(content: str = "") -> str:
            return (
                f"Extract a structured executive summary with key takeaways and bullet points from:\n\n{content}"
            )

        # Wire loaded Skills as callable Prompts
        skills_list = []
        if hasattr(source, "list_skills"):
            skills_list = source.list_skills()
        elif hasattr(source, "_skills"):
            skills_list = source._skills
        else:
            try:
                from synapse.skills.skill import load_premade_skill
                skills_list = [
                    load_premade_skill("rag-analyst"),
                    load_premade_skill("knowledge-graph"),
                    load_premade_skill("mcp-orchestrator"),
                ]
            except Exception:
                pass  # nosec B110

        for sk in skills_list:
            clean_pname = re.sub(r"[^a-zA-Z0-9_]", "_", getattr(sk, "name", "skill").lower().strip())
            p_desc = getattr(sk, "description", "") or f"Agent Skill: {getattr(sk, 'name', 'skill')}"

            def _make_skill_prompt(skill_obj: Any) -> Callable[..., str]:
                def skill_prompt(context: str = "") -> str:
                    out = skill_obj.format_prompt()
                    if context.strip():
                        out += f"\n\nTask Context:\n{context.strip()}"
                    return out
                return skill_prompt

            try:
                server.prompt(name=clean_pname, description=p_desc)(_make_skill_prompt(sk))
            except Exception:
                pass  # nosec B110

        # ---------------- 4. Register MCP Resources ----------------
        @server.resource(
            "resource://synapse/knowledge_graph",
            name="knowledge_graph",
            description="Semantic knowledge graph entities and relations snapshot",
        )
        def res_knowledge_graph() -> str:
            graph_store = getattr(source, "graph_store", None)
            if graph_store is None:
                return json.dumps({"status": "no_graph_store_configured"}, indent=2)

            if hasattr(graph_store, "get_3d_payload"):
                payload = graph_store.get_3d_payload() or {}
                stats = (
                    graph_store.get_stats()
                    if hasattr(graph_store, "get_stats")
                    else {}
                )
                nodes_list = payload.get("nodes") or []
                links_list = payload.get("links") or []
                total_nodes = int(stats.get("total_nodes", len(nodes_list)))
                total_edges = int(stats.get("total_edges", len(links_list)))
                sample_entities = [
                    str(n.get("name") or n.get("id") or "")
                    for n in nodes_list[:25]
                    if isinstance(n, dict)
                ]
                sample_rel = [
                    f"{lnk.get('source', '')} -> {lnk.get('relation', lnk.get('label', 'REL'))} -> {lnk.get('target', '')}"
                    for lnk in links_list[:25]
                    if isinstance(lnk, dict)
                ]
                return json.dumps(
                    {
                        "total_nodes": total_nodes,
                        "total_relations": total_edges,
                        "sample_entities": sample_entities,
                        "sample_relations": sample_rel,
                    },
                    indent=2,
                )

            g = getattr(graph_store, "graph", None)
            if g is not None:
                nodes = list(g.nodes)
                edges = list(g.edges)
                sample_rel = [f"{u} -> {g[u][v].get('relation', 'REL')} -> {v}" for u, v in edges[:25]]
                return json.dumps({
                    "total_nodes": len(nodes),
                    "total_relations": len(edges),
                    "sample_entities": [str(n) for n in nodes[:25]],
                    "sample_relations": sample_rel,
                }, indent=2)
            return json.dumps({"status": "no_graph_store_configured"}, indent=2)

        @server.resource(
            "resource://synapse/skills",
            name="synapse_skills",
            description="Catalog of loaded Synapse agent skills and guidelines",
        )
        def res_skills() -> str:
            catalog = [s.to_dict() if hasattr(s, "to_dict") else {"name": getattr(s, "name", str(s))} for s in skills_list]
            return json.dumps({"skills_count": len(catalog), "skills": catalog}, indent=2)

        @server.resource(
            "resource://synapse/status",
            name="system_status",
            description="Synapse system health, active model, and connectors",
        )
        def res_status() -> str:
            v_count = 0
            if hasattr(source, "vector_store") and source.vector_store:
                try:
                    v_count = source.vector_store.count()
                except Exception:
                    pass  # nosec B110
            from synapse import __version__ as pkg_version
            status_info = {
                "title": getattr(source, "title", "Synapse"),
                "version": getattr(source, "version", pkg_version),
                "model": getattr(getattr(source, "model", None), "model_name", "unknown"),
                "connectors": [getattr(c, "name", str(c)) for c in cls._resolve_connectors(source)],
                "vector_chunks_indexed": v_count,
            }
            return json.dumps(status_info, indent=2)

        # Register custom Resource collections
        resources_list = getattr(source, "_resources", []) or []
        seen_resource_uris: set[str] = set()
        for r in resources_list:
            r_name = str(getattr(r, "name", "docs") or "docs")
            safe_slug = urllib.parse.quote(r_name.strip().replace(" ", "_"), safe="") or "docs"
            uri = f"resource://synapse/resources/{safe_slug}"
            if uri in seen_resource_uris:
                suffix = 2
                while f"{uri}_{suffix}" in seen_resource_uris:
                    suffix += 1
                uri = f"{uri}_{suffix}"
                r_name = f"{r_name}_{suffix}"
            seen_resource_uris.add(uri)

            def _make_resource_fn(res_obj: Any) -> Callable[..., str]:
                def get_res_text() -> str:
                    docs = getattr(res_obj, "documents", [])
                    return "\n\n---\n\n".join(d.page_content for d in docs) if docs else "Empty resource collection."
                return get_res_text

            try:
                server.resource(uri, name=r_name, description=f"Resource collection '{r_name}'")(_make_resource_fn(r))
            except Exception:
                pass  # nosec B110

        return server

    @classmethod
    def run_stdio(
        cls,
        source: Any,
        name: str | None = None,
    ) -> None:
        """Runs the MCP server over standard I/O (stdio) for Claude Desktop, Cursor, or MCP validators."""
        os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
        os.environ["TOKENIZERS_PARALLELISM"] = "false"
        server = cls.create_mcp_server(source, name=name)
        server.run(transport="stdio")

    @classmethod
    def to_claude_desktop_config(
        cls,
        source: Any,
        server_name: str = "synapse",
        python_path: str | None = None,
        args: list[str] | None = None,
        host: str = "127.0.0.1",
        port: int = 8000,
    ) -> dict[str, Any]:
        """Generates standard claude_desktop_config.json configuration for Claude Desktop."""
        cmd = python_path or sys.executable or "python3"
        run_args = list(args or ["-m", "synapse.cli", "mcp"])
        server_entry = {
            "command": cmd,
            "args": run_args,
            "env": {
                "SYNAPSE_HOST": host,
                "SYNAPSE_PORT": str(port),
            },
        }
        return {"mcpServers": {server_name: server_entry}}

    @classmethod
    def to_json(cls, source: Any, indent: int = 2) -> str:
        """Serializes all tool schemas and server definitions into a JSON string."""
        payload = {
            "mcpServers": cls.to_claude_desktop_config(source)["mcpServers"],
            "tools": cls.to_tools_list(source),
        }
        return json.dumps(payload, indent=indent)

    @classmethod
    def save_claude_desktop_config(
        cls,
        source: Any,
        filepath: str | Path = "claude_desktop_config.json",
        server_name: str = "synapse",
    ) -> Path:
        """Writes Claude Desktop configuration file to disk."""
        target = Path(filepath)
        target.parent.mkdir(parents=True, exist_ok=True)
        config = cls.to_claude_desktop_config(source, server_name=server_name)
        target.write_text(json.dumps(config, indent=2), encoding="utf-8")
        return target

    @staticmethod
    def _resolve_connectors(source: Any) -> list[Any]:
        """Extracts connector objects from BaseApp, lists, or single connector instances."""
        if hasattr(source, "list_connectors"):
            return source.list_connectors()
        if hasattr(source, "_connectors"):
            return list(source._connectors.values())
        if isinstance(source, (list, tuple)):
            return list(source)
        if isinstance(source, dict):
            return list(source.values())
        if (
            hasattr(source, "call_tool")
            or hasattr(source, "tools_dict")
            or hasattr(source, "default_tool")
        ):
            return [source]
        return []


# Developer-friendly alias
mcpexporter = MCPExporter

__all__ = ["MCPExporter", "mcpexporter"]
