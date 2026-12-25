"""Google Gemini API model provider for Synapse."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncGenerator
from typing import Any

import httpx

from synapse.config import DEFAULT_GEMINI_MODEL, DEFAULT_TEMPERATURE
from synapse.models.base import BaseModelProvider

_REAL_ASYNC_CLIENT = httpx.AsyncClient


class GeminiModel(BaseModelProvider):
    """Google Gemini language model provider (e.g. gemini-3.5-flash, gemini-flash-latest).

    Attributes:
        api_key: Google AI Studio API key (reads from GEMINI_API_KEY if omitted).
        model_name: Model identifier (default: 'gemini-3.5-flash').
        temperature: Default sampling temperature.
    """

    def __init__(
        self,
        api_key: str | None = None,
        model: str = DEFAULT_GEMINI_MODEL,
        temperature: float = DEFAULT_TEMPERATURE,
        timeout: float = 60.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        """Initializes the Gemini model provider.

        Args:
            api_key: Google Gemini API key. If None, reads from GEMINI_API_KEY.
            model: Gemini model identifier. Defaults to DEFAULT_GEMINI_MODEL ('gemini-3.5-flash').
            temperature: Sampling temperature. Defaults to 0.1.
            timeout: HTTP request timeout in seconds. Defaults to 60.0.
            http_client: Optional pre-configured httpx.AsyncClient to reuse.
        """
        super().__init__(
            model_name=model,
            temperature=temperature,
            http_client=http_client,
        )
        self.api_key = api_key or os.getenv("GEMINI_API_KEY", "")
        self.base_url = "https://generativelanguage.googleapis.com/v1beta/models"
        self.timeout = timeout

    def _convert_messages(
        self, messages: list[dict[str, str]]
    ) -> tuple[str | None, list[dict[str, Any]]]:
        system_parts: list[str] = []
        contents: list[dict[str, Any]] = []

        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if role == "system":
                if content:
                    system_parts.append(str(content))
            else:
                gemini_role = "model" if role == "assistant" else "user"
                if contents and contents[-1]["role"] == gemini_role:
                    contents[-1]["parts"].append({"text": content})
                else:
                    contents.append({
                        "role": gemini_role,
                        "parts": [{"text": content}],
                    })

        system_instruction = "\n\n".join(system_parts) if system_parts else None
        return system_instruction, contents

    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
    ) -> AsyncGenerator[str, None]:
        """Streams response tokens from Google Gemini via streamGenerateContent."""
        temp = self.temperature if temperature is None else temperature
        sys_inst, contents = self._convert_messages(messages)

        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {"temperature": temp},
        }
        if sys_inst:
            payload["systemInstruction"] = {"parts": [{"text": sys_inst}]}

        url = f"{self.base_url}/{self.model_name}:streamGenerateContent?alt=sse"
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}

        for attempt in range(4):
            try:
                async with self._managed_http_client(
                    httpx.AsyncClient, _REAL_ASYNC_CLIENT, timeout=self.timeout
                ) as client:
                    async with client.stream("POST", url, headers=headers, json=payload) as stream:
                        if stream.status_code in (401, 403):
                            yield "Gemini authentication failed: Please verify your Google Gemini API key."
                            return
                        if stream.status_code in (503, 429) and attempt < 3:
                            await asyncio.sleep(1.0 * (attempt + 1))
                            continue
                        if stream.status_code != 200:
                            err_body = await stream.aread()
                            err_msg = ""
                            try:
                                err_data = json.loads(err_body.decode("utf-8", errors="replace"))
                                err_msg = (err_data.get("error") or {}).get("message", "")
                            except Exception:
                                pass  # nosec B110
                            if stream.status_code == 429:
                                yield "⚠️ Google Gemini Rate Limit (HTTP 429): Free tier limit of 5 requests/minute reached. Please wait ~30 seconds for the quota window to reset, or check your quota at https://ai.google.dev."
                                return
                            yield f"Gemini API returned HTTP {stream.status_code}: {err_msg or 'Request failed'}."
                            return

                        async for line in stream.aiter_lines():
                            if not line or not line.startswith("data: "):
                                continue
                            data_str = line[6:].strip()
                            try:
                                data = json.loads(data_str)
                                candidates = data.get("candidates") or []
                                if candidates and isinstance(candidates[0], dict):
                                    content_obj = candidates[0].get("content") or {}
                                    parts = content_obj.get("parts") or []
                                    for part in parts:
                                        if not isinstance(part, dict):
                                            continue
                                        text = part.get("text", "")
                                        if text:
                                            yield text
                            except json.JSONDecodeError:
                                continue
                        return
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if attempt < 2:
                    await asyncio.sleep(0.6)
                    continue
                yield "Cannot connect to Gemini API endpoint. Please check your internet connection."
                return
            except Exception as e:
                if attempt < 2:
                    await asyncio.sleep(0.6)
                    continue
                yield f"Gemini error: {e}"
                return

    async def generate(
        self,
        prompt: str,
        temperature: float | None = None,
    ) -> str:
        """Generates a non-streaming response for a prompt string."""
        temp = self.temperature if temperature is None else temperature
        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temp},
        }

        url = f"{self.base_url}/{self.model_name}:generateContent"
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}

        for attempt in range(4):
            try:
                async with self._managed_http_client(
                    httpx.AsyncClient, _REAL_ASYNC_CLIENT, timeout=self.timeout
                ) as client:
                    res = await client.post(url, headers=headers, json=payload)
                    if res.status_code in (503, 429) and attempt < 3:
                        await asyncio.sleep(1.0 * (attempt + 1))
                        continue
                    res.raise_for_status()
                    data = res.json()
                    candidates = data.get("candidates") or []
                    if candidates and isinstance(candidates[0], dict):
                        content_obj = candidates[0].get("content") or {}
                        parts = content_obj.get("parts") or []
                        return "".join(
                            p.get("text", "") for p in parts if isinstance(p, dict)
                        ).strip()
                    return ""
            except Exception as e:
                if attempt < 3:
                    await asyncio.sleep(1.0)
                    continue
                return f"[Error from Gemini: {e}]"
        return ""


    async def extract_triples(self, text: str) -> list[dict[str, str]]:
        """Extracts relational triples using Gemini structured prompting."""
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
        """Decides multi-tool routing via native Gemini function calling with JSON-prompt fallback."""
        text = (user_message or "").strip()
        if not text or not candidate_tools:
            return []

        tool_prompt, valid_keys = self._build_tool_catalog_and_prompt(text, candidate_tools)
        gemini_tools = self._format_gemini_tools(candidate_tools)

        # 1. Primary path: Native Gemini functionCalling via :generateContent
        if gemini_tools:
            url = f"{self.base_url}/{self.model_name}:generateContent"
            headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}
            payload: dict[str, Any] = {
                "contents": [{"role": "user", "parts": [{"text": text}]}],
                "tools": gemini_tools,
                "generationConfig": {"temperature": 0.0},
            }
            try:
                async with self._managed_http_client(
                    httpx.AsyncClient, _REAL_ASYNC_CLIENT, timeout=self.timeout
                ) as client:
                    res = await client.post(url, headers=headers, json=payload)
                    if res.status_code == 200:
                        data = res.json()
                        candidates = data.get("candidates") or []
                        if candidates and isinstance(candidates[0], dict):
                            content_obj = candidates[0].get("content") or {}
                            parts = content_obj.get("parts") or []
                            fc_pairs: list[tuple[str, Any]] = []
                            has_fc = False
                            for part in parts:
                                if isinstance(part, dict) and isinstance(
                                    part.get("functionCall"), dict
                                ):
                                    has_fc = True
                                    fc = part["functionCall"]
                                    fc_pairs.append((fc.get("name", ""), fc.get("args")))
                            if has_fc:
                                validated = self._validate_native_tool_calls(
                                    fc_pairs, valid_keys
                                )
                                if validated:
                                    return validated
                            elif parts:
                                text_body = "".join(
                                    p.get("text", "") for p in parts if isinstance(p, dict)
                                ).strip()
                                if '"tool_calls"' in text_body:
                                    return self._parse_tool_calls_response(
                                        text_body, valid_keys, fallback_calls
                                    )
                                return []
            except Exception:
                pass  # nosec B110

        # 2. Fallback: Structured JSON prompt via generate()
        raw_text = await self.generate(tool_prompt, temperature=0.0)
        return self._parse_tool_calls_response(raw_text, valid_keys, fallback_calls)
