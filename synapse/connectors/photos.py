"""Google Photos connector for the Synapse framework."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from synapse.connectors.base import BaseConnector
from synapse.oauth.google import GoogleOAuthService

logger = logging.getLogger("synapse.connectors.photos")

PHOTOS_READONLY_SCOPE = (
    "https://www.googleapis.com/auth/photoslibrary.readonly"
)

_PHOTOS_CONTENT_CATEGORIES: dict[str, str] = {
    "landscape": "LANDSCAPES",
    "landscapes": "LANDSCAPES",
    "scenery": "LANDSCAPES",
    "receipt": "RECEIPTS",
    "receipts": "RECEIPTS",
    "city": "CITYSCAPES",
    "cityscape": "CITYSCAPES",
    "cityscapes": "CITYSCAPES",
    "landmark": "LANDMARKS",
    "landmarks": "LANDMARKS",
    "selfie": "SELFIES",
    "selfies": "SELFIES",
    "people": "PEOPLE",
    "person": "PEOPLE",
    "pet": "PETS",
    "pets": "PETS",
    "dog": "PETS",
    "cat": "PETS",
    "wedding": "WEDDINGS",
    "weddings": "WEDDINGS",
    "birthday": "BIRTHDAYS",
    "birthdays": "BIRTHDAYS",
    "document": "DOCUMENTS",
    "documents": "DOCUMENTS",
    "travel": "TRAVEL",
    "animal": "ANIMALS",
    "animals": "ANIMALS",
    "food": "FOOD",
    "sport": "SPORT",
    "sports": "SPORT",
    "night": "NIGHT",
    "house": "HOUSES",
    "houses": "HOUSES",
    "garden": "GARDENS",
    "gardens": "GARDENS",
    "flower": "FLOWERS",
    "flowers": "FLOWERS",
}


class GooglePhotosConnector(BaseConnector):
    """Google Photos connector for searching and referencing photo media items.

    Attributes:
        oauth: Reusable GoogleOAuthService managing Google Photos scopes.
    """

    def __init__(
        self,
        credentials_path: str | Path = "credentials.json",
        token_path: str | Path = "token.json",  # nosec B107
        oauth_service: GoogleOAuthService | None = None,
        scopes: list[str] | None = None,
    ) -> None:
        """Initializes the GooglePhotosConnector.

        Args:
            credentials_path: Path to OAuth client secrets JSON.
            token_path: Path to cached token JSON.
            oauth_service: Optional pre-configured GoogleOAuthService instance.
            scopes: Optional list of OAuth scopes.
        """
        super().__init__(
            name="photos",
            description="Google Photos media library, photos, albums, and image metadata",
            intent_regex=(
                r"\b(photo|photos|image|images|picture|pictures|album|albums|"
                r"snapshot|snapshots|gallery|google\s+photos)\b"
            ),
            default_tool="search_photos",
        )

        active_scopes = list(scopes or [PHOTOS_READONLY_SCOPE])
        if oauth_service:
            self.oauth = oauth_service
            self.oauth.add_scopes(active_scopes)
        else:
            self.oauth = GoogleOAuthService(
                credentials_path=credentials_path,
                token_path=token_path,
                scopes=active_scopes,
            )

    def is_authenticated(self) -> bool:
        """Checks if a valid OAuth token exists for Google Photos."""
        return self.oauth.is_authenticated()

    async def list_tools(self) -> list[dict[str, Any]]:
        """Returns the Google Photos tool schemas."""
        return [
            {
                "server": self.name,
                "name": "search_photos",
                "description": "Search photos and media items in user's Google Photos library.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "default": "",
                            "description": "Optional search filter or category description.",
                        },
                        "max_results": {
                            "type": "integer",
                            "default": 10,
                            "description": "Maximum number of photos to return.",
                        },
                    },
                },
            }
        ]

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> Any:
        """Executes a Google Photos tool."""
        args = arguments or {}
        if tool_name == "search_photos":
            query = str(args.get("query", ""))
            max_results = int(args.get("max_results", 10))
            return await asyncio.to_thread(
                self.search_photos, query=query, max_results=max_results
            )
        raise ValueError(
            f"Unknown tool '{tool_name}' for connector '{self.name}'"
        )

    def search_photos(
        self,
        query: str = "",
        max_results: int = 10,
    ) -> list[dict[str, Any]]:
        """Searches media items via Google Photos Library API, honoring query filters."""
        if not self.is_authenticated():
            return []

        limit = max(1, min(int(max_results), 50))
        needle = (query or "").strip().lower()

        try:
            service = self.oauth.get_service(
                api_name="photoslibrary",
                version="v1",
                scopes=[PHOTOS_READONLY_SCOPE],
            )
            matched_categories = [
                cat
                for kw, cat in _PHOTOS_CONTENT_CATEGORIES.items()
                if needle and kw in needle.split()
            ]
            body: dict[str, Any] = {
                "pageSize": min(100, max(limit * 3, 25)) if needle else limit
            }
            if matched_categories:
                body["filters"] = {
                    "contentFilter": {
                        "includedContentCategories": list(
                            dict.fromkeys(matched_categories)
                        )
                    }
                }

            response = service.mediaItems().search(body=body).execute()
            items = response.get("mediaItems", []) or []

            results: list[dict[str, Any]] = []
            for item in items:
                filename = str(item.get("filename", "Photo") or "Photo")
                desc = str(item.get("description", "") or "")
                mime_type = str(item.get("mimeType", "") or "")
                creation_time = str(
                    (item.get("mediaMetadata") or {}).get("creationTime", "") or ""
                )
                if needle and not matched_categories:
                    searchable = f"{filename} {desc} {mime_type} {creation_time}".lower()
                    if needle not in searchable:
                        continue
                results.append({
                    "id": item.get("id", ""),
                    "title": filename,
                    "url": item.get("productUrl", ""),
                    "mime_type": mime_type,
                    "date": creation_time,
                    "description": desc,
                    "type": "Photo",
                })
                if len(results) >= limit:
                    break
            return results
        except Exception as exc:
            logger.warning("Google Photos search failed: %s", exc)
            raise RuntimeError(f"Google Photos search failed: {exc}") from exc


# Developer-friendly alias matching user request
GooglePhotosConnectors = GooglePhotosConnector
