"""Abstract base class for Synapse language model providers."""

from __future__ import annotations

import asyncio
import json
import re
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import httpx


class BaseModelProvider(ABC):
    """Abstract interface for LLM providers supported by the Synapse framework.

    Subclasses must implement streaming chat, single prompt completion,
    knowledge graph triple extraction, and multi-MCP tool routing.
    """

    def __init__(
        self,
        model_name: str,
        temperature: float = 0.1,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        """Initializes the base model provider.

        Args:
            model_name: Identifier of the target model (e.g. 'qwen2.5:0.5b', 'gpt-4o').
            temperature: Sampling temperature in the range [0.0, 1.0].
            http_client: Optional pre-configured httpx.AsyncClient to reuse across calls.
        """
        self.model_name = model_name
        self.temperature = temperature
        self._injected_http_client: httpx.AsyncClient | None = http_client
        self._http_client: httpx.AsyncClient | None = None
        self._http_client_loop: asyncio.AbstractEventLoop | None = None

    @abstractmethod
    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
    ) -> AsyncGenerator[str, None]:
        """Streams response tokens for a multi-turn chat sequence.

        Args:
            messages: List of message dictionaries with 'role' and 'content' keys.
            temperature: Optional per-request temperature override.

        Yields:
            Incremental string tokens as they are produced by the model.
        """
        ...

    async def stream_chat(
        self,
        prompt: str | None = None,
        messages: list[dict[str, str]] | None = None,
        temperature: float | None = None,
    ) -> AsyncGenerator[str, None]:
        """Convenience streaming generator accepting either a single prompt string or messages list."""
        if messages is None:
            messages = [{"role": "user", "content": str(prompt or "")}]
        async for token in self.chat_stream(messages=messages, temperature=temperature):
            yield token

    @abstractmethod
    async def generate(
        self,
        prompt: str,
        temperature: float | None = None,
    ) -> str:
        """Generates a complete non-streaming response for a single prompt.

        Args:
            prompt: Text prompt string.
            temperature: Optional per-request temperature override.

        Returns:
            The complete response text string.
        """
        ...

    @abstractmethod
    async def extract_triples(self, text: str) -> list[dict[str, str]]:
        """Extracts relational entity triples from unstructured text.

        Args:
            text: Unstructured text content.

        Returns:
            A list of dictionary triples containing 'source', 'relation', 'target',
            'source_type', and 'target_type'.
        """
        ...

    @abstractmethod
    async def decide_tool_calls(
        self,
        user_message: str,
        candidate_tools: list[dict[str, Any]],
        fallback_calls: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Selects which candidate tool(s) to execute for a user message.

        Args:
            user_message: Natural language prompt submitted by the user.
            candidate_tools: List of tool schemas across registered connectors.
            fallback_calls: Optional fallback tool calls if the model fails or times out.

        Returns:
            A list of validated tool calls: [{'server': '...', 'tool': '...', 'arguments': {...}}].
        """
        ...

    @asynccontextmanager
    async def _managed_http_client(
        self,
        client_cls: Any,
        real_client_cls: Any,
        timeout: float | None = None,
    ) -> AsyncGenerator[Any, None]:
        """Yields a reusable pooled AsyncClient in production, or a per-call patched client in tests."""
        if self._injected_http_client is not None:
            yield self._injected_http_client
            return

        if client_cls is not real_client_cls:
            async with client_cls(timeout=timeout) as client:
                yield client
            return

        loop = asyncio.get_running_loop()
        if self._http_client is not None:
            is_closed = bool(getattr(self._http_client, "is_closed", False))
            if self._http_client_loop is not loop or is_closed:
                old_client = self._http_client
                old_loop = self._http_client_loop
                self._http_client = None
                self._http_client_loop = None
                if old_loop is loop and not is_closed:
                    try:
                        await old_client.aclose()
                    except Exception:
                        pass  # nosec B110

        if self._http_client is None:
            self._http_client = real_client_cls(timeout=timeout)
            self._http_client_loop = loop

        yield self._http_client

    async def close(self) -> None:
        """Releases any pooled HTTP client connections or background resources."""
        client = self._http_client
        loop = self._http_client_loop
        self._http_client = None
        self._http_client_loop = None
        if client is None or getattr(client, "is_closed", False):
            return
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None
        if loop is None or loop is running_loop:
            await client.aclose()
        elif not loop.is_closed() and loop.is_running():
            loop.call_soon_threadsafe(loop.create_task, client.aclose())

    async def aclose(self) -> None:
        """Async alias for close()."""
        await self.close()

    async def __aenter__(self) -> BaseModelProvider:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()

    @staticmethod
    def _strip_json_fences(raw_text: str) -> str:
        return re.sub(
            r"^```(?:json)?\s*|\s*```$",
            "",
            raw_text or "",
            flags=re.MULTILINE,
        ).strip()

    @staticmethod
    def _extract_first_json_value(raw_text: str, *, expect_object: bool = False) -> Any:
        """Extracts the first balanced JSON object or array using JSONDecoder.raw_decode."""
        cleaned = BaseModelProvider._strip_json_fences(raw_text)
        if not cleaned:
            raise ValueError("Empty JSON response.")

        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            pass

        decoder = json.JSONDecoder()
        start_chars = ("{",) if expect_object else ("[", "{")
        idx = 0
        length = len(cleaned)
        while idx < length:
            next_positions = [cleaned.find(ch, idx) for ch in start_chars]
            valid_positions = [pos for pos in next_positions if pos != -1]
            if not valid_positions:
                break
            pos = min(valid_positions)
            try:
                value, _ = decoder.raw_decode(cleaned, pos)
                return value
            except json.JSONDecodeError:
                idx = pos + 1

        raise ValueError("No valid JSON payload found.")

    @staticmethod
    def _build_triple_extraction_prompt(clean_text: str) -> str:
        return (
            "You are an information extraction system. Extract key relational triples from the text.\n"
            "Valid types: Person, Email, Project, Tool, Topic, Default.\n"
            "Return ONLY a valid JSON list of objects without explanations or markdown backticks.\n\n"
            "Example format:\n"
            '[{"source": "Sarah", "source_type": "Person", "relation": "DISCUSSES", "target": "Synapse", "target_type": "Project"}]\n\n'
            f"TEXT:\n{clean_text}\n\n"
            "JSON:"
        )

    @classmethod
    def _parse_triples_response(cls, raw_text: str) -> list[dict[str, str]]:
        if not raw_text or raw_text.startswith("[Error"):
            return []
        try:
            parsed = cls._extract_first_json_value(raw_text, expect_object=False)
            if isinstance(parsed, dict):
                parsed = (
                    parsed.get("triples")
                    or parsed.get("data")
                    or (
                        list(parsed.values())[0]
                        if parsed.values() and isinstance(list(parsed.values())[0], list)
                        else []
                    )
                )
            if not isinstance(parsed, list):
                return []

            valid_triples: list[dict[str, str]] = []
            for item in parsed:
                if (
                    isinstance(item, dict)
                    and "source" in item
                    and "relation" in item
                    and "target" in item
                ):
                    valid_triples.append(
                        {
                            "source": str(item["source"]).strip(),
                            "relation": str(item["relation"]).strip().upper().replace(" ", "_"),
                            "target": str(item["target"]).strip(),
                            "source_type": str(item.get("source_type", "Default")).strip().title(),
                            "target_type": str(item.get("target_type", "Default")).strip().title(),
                        }
                    )
            return valid_triples
        except Exception:
            return []

    @staticmethod
    def _colliding_tool_names(candidate_tools: list[dict[str, Any]]) -> set[str]:
        """Returns lowercase tool names shared by more than one distinct candidate tool."""
        counts: Counter[str] = Counter()
        seen_pairs: set[tuple[str, str]] = set()
        for t in candidate_tools:
            srv = str(t.get("server", "")).strip().lower()
            name = str(t.get("name", "")).strip().lower()
            if not name:
                continue
            pair = (srv, name)
            if pair not in seen_pairs:
                seen_pairs.add(pair)
                counts[name] += 1
        return {name for name, count in counts.items() if count > 1}

    @staticmethod
    def _safe_function_name(server: str, name: str, colliding: set[str]) -> str:
        """Disambiguates colliding tool names across servers for native function calling."""
        if server and name.lower() in colliding:
            return re.sub(r"[^a-zA-Z0-9_-]", "_", f"{server}__{name}")
        return name

    @staticmethod
    def _build_tool_catalog_and_prompt(
        user_message: str,
        candidate_tools: list[dict[str, Any]],
    ) -> tuple[str, dict[tuple[str, str], dict[str, Any]]]:
        catalog_lines: list[str] = []
        valid_keys: dict[tuple[str, str], dict[str, Any]] = {}
        colliding = BaseModelProvider._colliding_tool_names(candidate_tools)

        for idx, t in enumerate(candidate_tools, start=1):
            srv = str(t.get("server", "")).strip()
            name = str(t.get("name", "")).strip()
            desc = str(t.get("description", "")).strip()
            raw_schema = t.get("inputSchema")
            props = raw_schema.get("properties", {}) if isinstance(raw_schema, dict) else {}
            schema = json.dumps(props)
            catalog_lines.append(
                f'{idx}. server="{srv}", tool="{name}" — {desc}\n   arguments schema: {schema}'
            )
            valid_keys[(srv, name)] = t
            valid_keys[(srv.lower(), name.lower())] = t
            if srv:
                disambig = re.sub(r"[^a-zA-Z0-9_-]", "_", f"{srv}__{name}")
                valid_keys[(srv.lower(), disambig.lower())] = t
                valid_keys[("", disambig.lower())] = t
                valid_keys[(srv.lower(), f"{srv.lower()}_{name.lower()}")] = t
                valid_keys[("", f"{srv.lower()}_{name.lower()}")] = t
            if name.lower() not in colliding:
                valid_keys.setdefault(("", name), t)
                valid_keys.setdefault(("", name.lower()), t)

        catalog_text = "\n".join(catalog_lines)
        tool_prompt = (
            "You are a multi-tool router for a personal AI assistant.\n"
            "Available Tools:\n"
            f"{catalog_text}\n\n"
            "Decide which tool(s) must be called to answer the user's message.\n"
            "- Only call a tool if the user's message actually requires fetching data from that service.\n"
            "- For Gmail unread queries, include 'is:unread' in the Gmail query (e.g. 'label:INBOX is:unread').\n"
            "Return ONLY valid JSON without markdown backticks in this exact format:\n"
            '{"tool_calls": [{"server": "gmail", "tool": "search_emails", "arguments": {"query": "label:INBOX is:unread", "max_results": 5}}]}\n'
            "or if no tool is needed:\n"
            '{"tool_calls": []}\n\n'
            f"USER MESSAGE: {user_message}\n"
            "JSON:"
        )
        return tool_prompt, valid_keys

    @staticmethod
    def _format_openai_tools(candidate_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Formats candidate tool descriptors into OpenAI/Ollama function tool schemas."""
        formatted_tools: list[dict[str, Any]] = []
        colliding = BaseModelProvider._colliding_tool_names(candidate_tools)
        for tool in candidate_tools:
            t_name = str(tool.get("name") or "").strip()
            if not t_name:
                continue
            srv = str(tool.get("server") or "").strip()
            exposed_name = BaseModelProvider._safe_function_name(srv, t_name, colliding)
            t_desc = str(tool.get("description") or "").strip()
            t_params = (
                tool.get("inputSchema")
                or tool.get("parameters")
                or {"type": "object", "properties": {}}
            )
            if not isinstance(t_params, dict):
                t_params = {"type": "object", "properties": {}}
            if "type" not in t_params:
                t_params = {"type": "object", **t_params}
            formatted_tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": exposed_name,
                        "description": t_desc,
                        "parameters": t_params,
                    },
                }
            )
        return formatted_tools

    @staticmethod
    def _format_gemini_tools(candidate_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Formats candidate tool descriptors into Gemini functionDeclarations payloads."""
        declarations: list[dict[str, Any]] = []
        colliding = BaseModelProvider._colliding_tool_names(candidate_tools)
        for tool in candidate_tools:
            t_name = str(tool.get("name") or "").strip()
            if not t_name:
                continue
            srv = str(tool.get("server") or "").strip()
            exposed_name = BaseModelProvider._safe_function_name(srv, t_name, colliding)
            t_desc = str(tool.get("description") or "").strip()
            t_params = (
                tool.get("inputSchema")
                or tool.get("parameters")
                or {"type": "object", "properties": {}}
            )
            decl: dict[str, Any] = {
                "name": exposed_name,
                "description": t_desc,
            }
            if isinstance(t_params, dict):
                cleaned_params: dict[str, Any] = {
                    "type": t_params.get("type", "object"),
                    "properties": t_params.get("properties", {}),
                }
                if t_params.get("required"):
                    cleaned_params["required"] = t_params["required"]
                decl["parameters"] = cleaned_params
            declarations.append(decl)
        return [{"functionDeclarations": declarations}] if declarations else []

    @staticmethod
    def _resolve_tool_spec(
        server: str,
        tool: str,
        valid_keys: dict[tuple[str, str], dict[str, Any]],
    ) -> dict[str, Any] | None:
        """Resolves a model-emitted server/tool pair to a canonical candidate tool spec."""
        srv = (server or "").strip()
        tl = (tool or "").strip()
        if not tl:
            return None

        srv_lower = srv.lower()
        tl_lower = tl.lower()

        if srv:
            spec = valid_keys.get((srv, tl)) or valid_keys.get((srv_lower, tl_lower))
            if spec:
                return spec
            if "__" in tl_lower:
                prefix, bare = tl_lower.split("__", 1)
                spec = valid_keys.get((srv_lower, bare)) or valid_keys.get((prefix, bare))
                if spec:
                    return spec

        spec = valid_keys.get(("", tl)) or valid_keys.get(("", tl_lower))
        if spec:
            return spec

        if not srv and "__" in tl_lower:
            prefix, bare = tl_lower.split("__", 1)
            spec = valid_keys.get((prefix, bare))
            if spec:
                return spec

        if not srv:
            matches = [
                s_val
                for (k_srv, k_name), s_val in valid_keys.items()
                if k_srv and k_name.lower() == tl_lower
            ]
            if len(matches) == 1:
                return matches[0]
        return None

    @classmethod
    def _validate_native_tool_calls(
        cls,
        raw_calls: list[tuple[str, Any]],
        valid_keys: dict[tuple[str, str], dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Validates and normalizes native function calls from (tool_name, raw_args) pairs."""
        validated: list[dict[str, Any]] = []
        for tl_name, raw_args in raw_calls:
            spec = cls._resolve_tool_spec("", str(tl_name or ""), valid_keys)
            if not spec:
                continue
            args: dict[str, Any] = {}
            if isinstance(raw_args, dict):
                args = raw_args
            elif isinstance(raw_args, str) and raw_args.strip():
                try:
                    parsed_args = json.loads(raw_args)
                    if isinstance(parsed_args, dict):
                        args = parsed_args
                except json.JSONDecodeError:
                    args = {}
            validated.append(
                {
                    "server": str(spec.get("server") or ""),
                    "tool": str(spec.get("name") or tl_name),
                    "arguments": args,
                }
            )
        return validated

    @classmethod
    def _parse_tool_calls_response(
        cls,
        raw_text: str,
        valid_keys: dict[tuple[str, str], dict[str, Any]],
        fallback_calls: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        if not raw_text or raw_text.startswith("[Error"):
            return list(fallback_calls or [])

        try:
            parsed = cls._extract_first_json_value(raw_text, expect_object=True)

            if isinstance(parsed, dict):
                if parsed.get("call_tool") is False:
                    return []
                raw_calls = parsed.get("tool_calls")
                if isinstance(raw_calls, list):
                    if len(raw_calls) == 0:
                        return []
                    validated: list[dict[str, Any]] = []
                    for item in raw_calls:
                        if not isinstance(item, dict):
                            continue
                        srv = str(item.get("server") or "").strip()
                        tl = str(item.get("tool") or item.get("name") or "").strip()
                        spec = cls._resolve_tool_spec(srv, tl, valid_keys)
                        if not spec:
                            continue
                        resolved_srv = str(spec.get("server") or srv)
                        resolved_tl = str(spec.get("name") or tl)
                        args = item.get("arguments")
                        if not isinstance(args, dict):
                            args = {}
                        validated.append(
                            {
                                "server": resolved_srv,
                                "tool": resolved_tl,
                                "arguments": args,
                            }
                        )
                    return validated
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            pass

        return list(fallback_calls or [])
