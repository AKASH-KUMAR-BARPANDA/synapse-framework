"""Notion connector for searching and indexing workspace documents."""

from __future__ import annotations

import asyncio
import re
from contextlib import asynccontextmanager
from typing import Any

import httpx

from synapse.connectors.base import BaseConnector
from synapse.oauth.notion import NotionAuthService

_REAL_ASYNC_CLIENT = httpx.AsyncClient


class NotionConnector(BaseConnector):
    """Notion workspace connector for querying pages, databases, and notes.

    Attributes:
        auth: NotionAuthService managing API authentication headers.
    """

    def __init__(
        self,
        api_key: str | None = None,
        auth_service: NotionAuthService | None = None,
    ) -> None:
        """Initializes the NotionConnector.

        Args:
            api_key: Optional Notion API integration token.
            auth_service: Optional pre-configured NotionAuthService instance.
        """
        super().__init__(
            name="notion",
            description="Notion workspace pages, notes, wiki docs, and databases",
            intent_regex=(
                r"\b(notion|wiki|workspace\s+page|workspace\s+pages|notion\s+page|"
                r"notion\s+pages|notion\s+note|notion\s+notes|notion\s+database)\b"
            ),
            default_tool="search_notion_pages",
        )
        self.auth = auth_service or NotionAuthService(api_key=api_key)
        self._http_client: httpx.AsyncClient | None = None
        self._http_client_loop: asyncio.AbstractEventLoop | None = None

    @asynccontextmanager
    async def _managed_client(self):
        if httpx.AsyncClient is not _REAL_ASYNC_CLIENT:
            async with httpx.AsyncClient(timeout=20.0) as client:
                yield client
            return
        loop = asyncio.get_running_loop()
        if self._http_client is not None:
            is_closed = bool(getattr(self._http_client, "is_closed", False))
            if self._http_client_loop is not loop or is_closed:
                old = self._http_client
                old_loop = self._http_client_loop
                self._http_client = None
                self._http_client_loop = None
                if old_loop is loop and not is_closed:
                    try:
                        await old.aclose()
                    except Exception:
                        pass  # nosec B110
        if self._http_client is None:
            self._http_client = _REAL_ASYNC_CLIENT(timeout=20.0)
            self._http_client_loop = loop
        yield self._http_client

    async def aclose(self) -> None:
        """Closes pooled Notion HTTP client connections."""
        client = self._http_client
        loop = self._http_client_loop
        self._http_client = None
        self._http_client_loop = None
        if client is None or getattr(client, "is_closed", False):
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if loop is None or loop is running:
            await client.aclose()
        elif not loop.is_closed() and loop.is_running():
            loop.call_soon_threadsafe(loop.create_task, client.aclose())

    def is_authenticated(self) -> bool:
        """Checks if a Notion API token is available."""
        return self.auth.is_authenticated()

    async def list_tools(self) -> list[dict[str, Any]]:
        """Returns the Notion tool schemas."""
        return [
            {
                "server": self.name,
                "name": "search_notion_pages",
                "description": "Search Notion workspace pages and databases matching a query.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "default": "",
                            "description": "Title or keyword substring to search.",
                        },
                        "max_results": {
                            "type": "integer",
                            "default": 5,
                            "description": "Maximum number of Notion items to return.",
                        },
                    },
                },
            }
        ]

    def default_args_builder(self, user_message: str) -> dict[str, Any]:
        """Strips conversational filler from user prompt while keeping search terms."""
        text = (user_message or "").strip()
        cleaned = re.sub(
            r"\b(check|find|search|show|list|get|my|in|on|from|for|about|notion|workspace)\b",
            " ",
            text,
            flags=re.IGNORECASE,
        )
        cleaned = " ".join(cleaned.split()).strip("?.!,")
        return {"query": cleaned[:80], "max_results": 5}

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> Any:
        """Executes a Notion tool."""
        args = arguments or {}
        if tool_name == "search_notion_pages":
            query = str(args.get("query", ""))
            max_results = int(args.get("max_results", 5))
            return await self.search_notion_pages(
                query=query, max_results=max_results
            )
        raise ValueError(
            f"Unknown tool '{tool_name}' for connector '{self.name}'"
        )

    async def search_notion_pages(
        self,
        query: str = "",
        max_results: int = 5,
    ) -> list[dict[str, Any]]:
        """Executes a live search against the Notion v1 REST API."""
        if not self.is_authenticated():
            return []

        payload: dict[str, Any] = {"page_size": max(1, min(max_results, 20))}
        if query.strip():
            payload["query"] = query.strip()

        async with self._managed_client() as client:
            res = await client.post(
                f"{self.auth.base_url}/search",
                headers=self.auth.get_headers(),
                json=payload,
            )
            res.raise_for_status()
            data = res.json()

        results: list[dict[str, Any]] = []
        for item in data.get("results", []):
            item_id = item.get("id", "")
            obj_type = item.get("object", "page")
            url = item.get("url", "")
            last_edited = item.get("last_edited_time", "")

            title = "Untitled Notion Page"
            # Support top-level database title list: item["title"]
            if "title" in item and isinstance(item["title"], list):
                db_title = "".join(t.get("plain_text", "") for t in item["title"] if isinstance(t, dict)).strip()
                if db_title:
                    title = db_title

            if title == "Untitled Notion Page":
                props = item.get("properties", {})
                for prop_val in props.values():
                    if (
                        isinstance(prop_val, dict)
                        and prop_val.get("type") == "title"
                    ):
                        title_arr = prop_val.get("title", [])
                        if title_arr:
                            title = (
                                "".join(
                                    t.get("plain_text", "") for t in title_arr if isinstance(t, dict)
                                ).strip()
                                or title
                            )
                        break

            results.append({
                "id": item_id,
                "title": title,
                "type": obj_type,
                "url": url,
                "date": last_edited,
                "content": f"Notion {obj_type}: {title} (URL: {url})",
            })

        return results


# Developer-friendly aliases matching different casing
NotionConnectors = NotionConnector
NotionsConnector = NotionConnector
