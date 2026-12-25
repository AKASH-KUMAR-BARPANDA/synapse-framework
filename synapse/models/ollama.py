"""Local Ollama model provider for Synapse."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

import httpx

from synapse.config import (
    DEFAULT_OLLAMA_BASE_URL,
    DEFAULT_OLLAMA_MODEL,
    DEFAULT_TEMPERATURE,
)
from synapse.models.base import BaseModelProvider

_REAL_ASYNC_CLIENT = httpx.AsyncClient


class OllamaModel(BaseModelProvider):
    """Local Ollama LLM provider (e.g. Qwen 2.5, Llama 3, Mistral).

    Attributes:
        base_url: Base HTTP address of the running Ollama daemon.
        model_name: Target model tag (default: 'qwen2.5:0.5b').
        temperature: Default sampling temperature.
        num_ctx: Context window size configured for Ollama requests.
    """

    def __init__(
        self,
        model: str = DEFAULT_OLLAMA_MODEL,
        base_url: str = DEFAULT_OLLAMA_BASE_URL,
        temperature: float = DEFAULT_TEMPERATURE,
        num_ctx: int = 4096,
        timeout: float = 60.0,
        num_predict: int = 1024,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        """Initializes the Ollama model provider.

        Args:
            model: Model tag registered in Ollama. Defaults to 'qwen2.5:0.5b'.
            base_url: Base URL of the Ollama server. Defaults to 'http://localhost:11434'.
            temperature: Sampling temperature. Defaults to 0.1.
            num_ctx: Context window size. Defaults to 4096.
            timeout: HTTP request timeout in seconds. Defaults to 60.0.
            num_predict: Maximum tokens to generate per response turn. Defaults to 1024.
            http_client: Optional pre-configured httpx.AsyncClient to reuse.
        """
        super().__init__(
            model_name=model,
            temperature=temperature,
            http_client=http_client,
        )
        self.base_url = base_url.rstrip("/")
        self.num_ctx = num_ctx
        self.timeout = timeout
        self.num_predict = num_predict

    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
    ) -> AsyncGenerator[str, None]:
        """Streams response tokens from the local Ollama instance.

        Args:
            messages: List of chat messages with 'role' and 'content'.
            temperature: Optional temperature override.

        Yields:
            Token strings as they are generated.
        """
        temp = self.temperature if temperature is None else temperature
        payload: dict[str, Any] = {
            "model": self.model_name,
            "messages": messages,
            "stream": True,
            "options": {
                "temperature": temp,
                "num_ctx": self.num_ctx,
                "num_predict": self.num_predict,
            },
        }

        try:
            async with self._managed_http_client(
                httpx.AsyncClient, _REAL_ASYNC_CLIENT, timeout=self.timeout
            ) as client:
                async with client.stream(
                    "POST",
                    f"{self.base_url}/api/chat",
                    json=payload,
                ) as stream:
                    if stream.status_code != 200:
                        yield (
                            f"Ollama returned HTTP {stream.status_code}. "
                            f"Please verify that model '{self.model_name}' is downloaded (`ollama pull {self.model_name}`)."
                        )
                        return

                    async for chunk in stream.aiter_lines():
                        if not chunk:
                            continue
                        try:
                            data = json.loads(chunk)
                            msg = data.get("message") or {}
                            token = msg.get("content") or ""
                            if token:
                                yield token
                        except (json.JSONDecodeError, KeyError, AttributeError):
                            continue
        except (httpx.ConnectError, httpx.ConnectTimeout):
            yield (
                f"Cannot reach Ollama at {self.base_url}. "
                f"Please ensure the Ollama daemon is running (`ollama serve`), "
                f"or switch to an alternative model provider in Settings."
            )
        except Exception as e:
            yield f"Ollama generation error: {e}"

    async def generate(
        self,
        prompt: str,
        temperature: float | None = None,
        format: str | None = None,
        num_predict: int | None = None,
    ) -> str:
        """Generates a complete non-streaming response from Ollama.

        Args:
            prompt: Text prompt string.
            temperature: Optional temperature override.
            format: Optional output format (e.g. 'json').
            num_predict: Optional token generation limit override.

        Returns:
            The complete response text string.
        """
        temp = self.temperature if temperature is None else temperature
        pred = num_predict if num_predict is not None else self.num_predict
        payload: dict[str, Any] = {
            "model": self.model_name,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": temp,
                "num_ctx": self.num_ctx,
                "num_predict": pred,
            },
        }
        if format:
            payload["format"] = format

        try:
            async with self._managed_http_client(
                httpx.AsyncClient, _REAL_ASYNC_CLIENT, timeout=self.timeout
            ) as client:
                res = await client.post(
                    f"{self.base_url}/api/generate",
                    json=payload,
                )
                if res.status_code in (400, 501) and format:
                    # MLX runner or models that do not support format: json
                    payload.pop("format", None)
                    res = await client.post(
                        f"{self.base_url}/api/generate",
                        json=payload,
                    )
                res.raise_for_status()
                data = res.json()
                resp_text = str(data.get("response", "")).strip()
                if not resp_text and data.get("thinking"):
                    # Fallback for reasoning/thinking models if response is empty
                    resp_text = str(data.get("thinking", "")).strip()
                return resp_text
        except (httpx.ConnectError, httpx.ConnectTimeout):
            return f"[Error: Cannot reach Ollama at {self.base_url}. Ensure Ollama is running.]"
        except Exception as e:
            return f"[Error from Ollama: {e}]"

    async def extract_triples(self, text: str) -> list[dict[str, str]]:
        """Extracts typed knowledge graph triples from text using Ollama.

        Args:
            text: Unstructured text content.

        Returns:
            A list of dictionary triples.
        """
        clean_text = text.strip()
        if not clean_text:
            return []

        prompt = self._build_triple_extraction_prompt(clean_text)
        raw_text = await self.generate(prompt, temperature=0.0, format="json")
        return self._parse_triples_response(raw_text)

    async def decide_tool_calls(
        self,
        user_message: str,
        candidate_tools: list[dict[str, Any]],
        fallback_calls: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Determines which candidate MCP tool(s) to execute using Ollama.

        Args:
            user_message: Natural-language message from the user.
            candidate_tools: List of tool schema descriptors across connectors.
            fallback_calls: Fallback calls used if model outputs invalid JSON.

        Returns:
            A list of validated tool call dictionaries.
        """
        text = (user_message or "").strip()
        if not text or not candidate_tools:
            return []

        tool_prompt, valid_keys = self._build_tool_catalog_and_prompt(text, candidate_tools)

        # 1. Primary path: Attempt native Ollama function/tool calling via /api/chat
        formatted_tools = self._format_openai_tools(candidate_tools)
        if formatted_tools:
            try:
                async with self._managed_http_client(
                    httpx.AsyncClient, _REAL_ASYNC_CLIENT, timeout=self.timeout
                ) as client:
                    chat_res = await client.post(
                        f"{self.base_url}/api/chat",
                        json={
                            "model": self.model_name,
                            "messages": [{"role": "user", "content": text}],
                            "tools": formatted_tools,
                            "stream": False,
                            "options": {
                                "temperature": 0.0,
                                "num_ctx": self.num_ctx,
                            },
                        },
                    )
                    if chat_res.status_code == 200:
                        chat_data = chat_res.json()
                        msg = chat_data.get("message") or {}
                        native_calls = msg.get("tool_calls") or []
                        if isinstance(native_calls, list) and len(native_calls) > 0:
                            pairs = [
                                (
                                    (call.get("function") or {}).get("name", ""),
                                    (call.get("function") or {}).get("arguments"),
                                )
                                for call in native_calls
                                if isinstance(call, dict)
                            ]
                            validated_native = self._validate_native_tool_calls(
                                pairs, valid_keys
                            )
                            if validated_native:
                                return validated_native
                        else:
                            content_text = str(msg.get("content") or "").strip()
                            if '"tool_calls"' in content_text:
                                return self._parse_tool_calls_response(
                                    content_text, valid_keys, fallback_calls
                                )
            except Exception:
                pass  # nosec B110

        raw_text = await self.generate(
            tool_prompt,
            temperature=0.0,
            format="json",
            num_predict=max(self.num_predict, 1024),
        )
        return self._parse_tool_calls_response(raw_text, valid_keys, fallback_calls)
