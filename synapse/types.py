"""Lightweight core types (`Document`, `Embeddings`) with optional LangChain compatibility."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

try:
    from langchain_core.documents import Document  # type: ignore[import-not-found]
except ImportError:

    @dataclass
    class Document:  # type: ignore[no-redef]
        """Pure-Python document container compatible with LangChain's Document interface."""

        page_content: str
        metadata: dict[str, Any] = field(default_factory=dict)
        id: str | None = None
        type: str = "Document"

        def __post_init__(self) -> None:
            if self.metadata is None:
                self.metadata = {}

        def __str__(self) -> str:
            if self.metadata:
                return f"page_content='{self.page_content}' metadata={self.metadata}"
            return f"page_content='{self.page_content}'"


try:
    from langchain_core.embeddings import Embeddings  # type: ignore[import-not-found]
except ImportError:

    class Embeddings(ABC):  # type: ignore[no-redef]
        """Pure-Python abstract embeddings interface compatible with LangChain Embeddings."""

        @abstractmethod
        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            """Embed search documents."""

        @abstractmethod
        def embed_query(self, text: str) -> list[float]:
            """Embed a query string."""

        async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
            """Asynchronously embed search documents."""
            return await asyncio.to_thread(self.embed_documents, texts)

        async def aembed_query(self, text: str) -> list[float]:
            """Asynchronously embed a query string."""
            return await asyncio.to_thread(self.embed_query, text)


__all__ = ["Document", "Embeddings"]
