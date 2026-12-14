"""Abstract base class for Synapse language model providers."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator
from typing import Any


class BaseModelProvider(ABC):
    """Abstract interface for LLM providers supported by the Synapse framework.

    Subclasses must implement streaming chat, single prompt completion,
    knowledge graph triple extraction, and multi-MCP tool routing.
    """

    def __init__(self, model_name: str, temperature: float = 0.1) -> None:
        """Initializes the base model provider.

        Args:
            model_name: Identifier of the target model (e.g. 'qwen2.5:0.5b', 'gpt-4o').
            temperature: Sampling temperature in the range [0.0, 1.0].
        """
        self.model_name = model_name
        self.temperature = temperature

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

    async def close(self) -> None:
        """Releases any client connections or background resources."""
        return

    @staticmethod
    def _strip_json_fences(raw_text: str) -> str:
        return re.sub(
            r"^```(?:json)?\s*|\s*```$",
            "",
            raw_text or "",
            flags=re.MULTILINE,
        ).strip()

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
            cleaned = cls._strip_json_fences(raw_text)
            match = re.search(r"(\[.*\]|\{.*\})", cleaned, re.DOTALL)
            if match:
                cleaned = match.group(0)
            parsed = json.loads(cleaned)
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
    def _build_tool_catalog_and_prompt(
        user_message: str,
        candidate_tools: list[dict[str, Any]],
    ) -> tuple[str, dict[tuple[str, str], dict[str, Any]]]:
        catalog_lines: list[str] = []
        valid_keys: dict[tuple[str, str], dict[str, Any]] = {}
        for idx, t in enumerate(candidate_tools, start=1):
            srv = str(t.get("server", "")).strip()
            name = str(t.get("name", "")).strip()
            desc = str(t.get("description", "")).strip()
            schema = json.dumps(t.get("inputSchema", {}).get("properties", {}))
            catalog_lines.append(
                f'{idx}. server="{srv}", tool="{name}" — {desc}\n   arguments schema: {schema}'
            )
            valid_keys[(srv, name)] = t
            valid_keys[("", name)] = t
            valid_keys[(srv.lower(), name.lower())] = t
            valid_keys[("", name.lower())] = t
            valid_keys[(srv.lower(), f"{srv.lower()}_{name.lower()}")] = t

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
        for tool in candidate_tools:
            t_name = str(tool.get("name") or "").strip()
            if not t_name:
                continue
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
                        "name": t_name,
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
        for tool in candidate_tools:
            t_name = str(tool.get("name") or "").strip()
            if not t_name:
                continue
            t_desc = str(tool.get("description") or "").strip()
            t_params = (
                tool.get("inputSchema")
                or tool.get("parameters")
                or {"type": "object", "properties": {}}
            )
            decl: dict[str, Any] = {
                "name": t_name,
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
        spec = (
            valid_keys.get((srv, tl))
            or valid_keys.get(("", tl))
            or valid_keys.get((srv.lower(), tl.lower()))
            or valid_keys.get(("", tl.lower()))
        )
        if spec:
            return spec
        tl_lower = tl.lower()
        for (_k_srv, k_name), s_val in valid_keys.items():
            if k_name.lower() == tl_lower:
                return s_val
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
            cleaned = cls._strip_json_fences(raw_text)
            match = re.search(r"\{\s*\"tool_calls\".*\}", cleaned, re.DOTALL) or re.search(
                r"\{.*\}", cleaned, re.DOTALL
            )
            if match:
                cleaned = match.group(0)
            parsed = json.loads(cleaned)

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
