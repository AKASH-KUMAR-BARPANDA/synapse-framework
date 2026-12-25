"""OpenAI and OpenAI-compatible API model provider for Synapse."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncGenerator
from typing import Any

import httpx

from synapse.config import DEFAULT_OPENAI_MODEL, DEFAULT_TEMPERATURE
from synapse.models.base import BaseModelProvider

_REAL_ASYNC_CLIENT = httpx.AsyncClient


class OpenAIModel(BaseModelProvider):
    """OpenAI API and compatible endpoints (Groq, OpenRouter, DeepSeek, vLLM).

    Attributes:
        api_key: OpenAI API key (reads from OPENAI_API_KEY if omitted).
        base_url: API endpoint URL (default: 'https://api.openai.com/v1').
        model_name: Model identifier (default: 'gpt-4o-mini').
        organization: Optional organization header.
    """

    def __init__(
        self,
        api_key: str | None = None,
        model: str = DEFAULT_OPENAI_MODEL,
        base_url: str = "https://api.openai.com/v1",
        temperature: float = DEFAULT_TEMPERATURE,
        organization: str | None = None,
        timeout: float = 60.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        """Initializes the OpenAI model provider.

        Args:
            api_key: Secret API key. If None, reads from OPENAI_API_KEY environment variable.
            model: Model name string. Defaults to 'gpt-4o-mini'.
            base_url: Base endpoint URL. Defaults to 'https://api.openai.com/v1'.
            temperature: Sampling temperature. Defaults to 0.1.
            organization: Optional OpenAI organization ID.
            timeout: HTTP request timeout in seconds. Defaults to 60.0.
            http_client: Optional pre-configured httpx.AsyncClient to reuse.
        """
        super().__init__(
            model_name=model,
            temperature=temperature,
            http_client=http_client,
        )
        self.api_key = api_key or os.getenv("OPENAI_API_KEY", "")
        self.base_url = base_url.rstrip("/")
        self.organization = organization
        self.timeout = timeout

    def _get_headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        if self.organization:
            headers["OpenAI-Organization"] = self.organization
        return headers

    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
    ) -> AsyncGenerator[str, None]:
        """Streams response tokens from the OpenAI chat completions endpoint."""
        temp = self.temperature if temperature is None else temperature
        payload: dict[str, Any] = {
            "model": self.model_name,
            "messages": messages,
            "stream": True,
            "temperature": temp,
        }

        for attempt in range(3):
            try:
                async with self._managed_http_client(
                    httpx.AsyncClient, _REAL_ASYNC_CLIENT, timeout=self.timeout
                ) as client:
                    async with client.stream(
                        "POST",
                        f"{self.base_url}/chat/completions",
                        headers=self._get_headers(),
                        json=payload,
                    ) as stream:
                        if stream.status_code in (401, 403):
                            yield "OpenAI authentication failed: Please verify your OpenAI API key in Settings."
                            return
                        if stream.status_code in (429, 503) and attempt < 2:
                            await asyncio.sleep(1.0 * (attempt + 1))
                            continue
                        if stream.status_code != 200:
                            err_msg = ""
                            try:
                                err_body = await stream.aread()
                                err_data = json.loads(err_body.decode("utf-8", errors="replace"))
                                err_msg = (err_data.get("error") or {}).get("message", "")
                            except Exception:
                                pass  # nosec B110
                            detail = f": {err_msg}" if err_msg else "."
                            yield f"OpenAI API returned HTTP {stream.status_code}{detail}"
                            return

                        async for chunk in stream.aiter_lines():
                            if not chunk or not chunk.startswith("data: "):
                                continue
                            data_str = chunk[6:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                data = json.loads(data_str)
                                choices = data.get("choices") or []
                                if choices and isinstance(choices[0], dict):
                                    delta = choices[0].get("delta") or {}
                                    token = delta.get("content") or ""
                                    if token:
                                        yield token
                            except json.JSONDecodeError:
                                continue
                        return
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if attempt < 2:
                    await asyncio.sleep(0.5)
                    continue
                yield f"Cannot reach OpenAI API at {self.base_url}. Please check your network connection."
                return
            except Exception as e:
                yield f"OpenAI error: {e}"
                return

    async def generate(
        self,
        prompt: str,
        temperature: float | None = None,
    ) -> str:
        """Generates a non-streaming response for a prompt string."""
        temp = self.temperature if temperature is None else temperature
        payload: dict[str, Any] = {
            "model": self.model_name,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "temperature": temp,
        }

        try:
            async with self._managed_http_client(
                httpx.AsyncClient, _REAL_ASYNC_CLIENT, timeout=self.timeout
            ) as client:
                res = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers=self._get_headers(),
                    json=payload,
                )
                res.raise_for_status()
                data = res.json()
                choices = data.get("choices") or []
                if choices and isinstance(choices[0], dict):
                    msg = choices[0].get("message") or {}
                    return str(msg.get("content") or "").strip()
                return ""
        except (httpx.ConnectError, httpx.ConnectTimeout):
            return f"[Error: Cannot connect to OpenAI API at {self.base_url}. Check your internet connection.]"
        except Exception as e:
            return f"[Error from OpenAI: {e}]"

    async def extract_triples(self, text: str) -> list[dict[str, str]]:
        """Extracts relational triples using OpenAI structured prompt."""
        clean_text = text.strip()
        if not clean_text:
            return []

        prompt = self._build_triple_extraction_prompt(clean_text)
        raw_text = await self.generate(prompt, temperature=0.0)
        return self._parse_triples_response(raw_text)

    async def decide_tool_calls(
        self,
        user_message: str,
        candidate_tools: list[dict[str, Any]],
        fallback_calls: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Decides tool calls via native OpenAI function calling with JSON-prompt fallback."""
        text = (user_message or "").strip()
        if not text or not candidate_tools:
            return []

        tool_prompt, valid_keys = self._build_tool_catalog_and_prompt(text, candidate_tools)
        formatted_tools = self._format_openai_tools(candidate_tools)

        # 1. Primary path: Native OpenAI function calling via /chat/completions
        if formatted_tools:
            try:
                payload: dict[str, Any] = {
                    "model": self.model_name,
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "You are a multi-tool router. Call the appropriate tool(s) only when "
                                "external data is required to answer the user's message."
                            ),
                        },
                        {"role": "user", "content": text},
                    ],
                    "tools": formatted_tools,
                    "tool_choice": "auto",
                    "temperature": 0.0,
                    "stream": False,
                }
                async with self._managed_http_client(
                    httpx.AsyncClient, _REAL_ASYNC_CLIENT, timeout=self.timeout
                ) as client:
                    res = await client.post(
                        f"{self.base_url}/chat/completions",
                        headers=self._get_headers(),
                        json=payload,
                    )
                    if res.status_code == 200:
                        data = res.json()
                        choices = data.get("choices") or []
                        if choices and isinstance(choices[0], dict):
                            msg = choices[0].get("message") or {}
                            native_calls = msg.get("tool_calls")
                            if isinstance(native_calls, list) and len(native_calls) > 0:
                                pairs = [
                                    (
                                        (call.get("function") or {}).get("name", ""),
                                        (call.get("function") or {}).get("arguments"),
                                    )
                                    for call in native_calls
                                    if isinstance(call, dict)
                                ]
                                validated = self._validate_native_tool_calls(pairs, valid_keys)
                                if validated:
                                    return validated
                            elif not native_calls:
                                content_text = str(msg.get("content") or "").strip()
                                if '"tool_calls"' in content_text:
                                    return self._parse_tool_calls_response(
                                        content_text, valid_keys, fallback_calls
                                    )
                                return []
            except Exception:
                pass  # nosec B110

        # 2. Fallback: Structured JSON prompt via generate()
        raw_text = await self.generate(tool_prompt, temperature=0.0)
        return self._parse_tool_calls_response(raw_text, valid_keys, fallback_calls)
