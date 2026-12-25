"""Synapse exporters for Model Context Protocol (MCP) schemas and 3D knowledge graphs."""

from __future__ import annotations

from typing import Any

from synapse.export.mcp_exporter import MCPExporter, mcpexporter

# Developer-friendly alias
mcp_exporter = mcpexporter

__all__ = [
    "GraphExporter",
    "MCPExporter",
    "graphexporter",
    "mcp_exporter",
    "mcpexporter",
]


def __getattr__(name: str) -> Any:
    """Lazily resolves GraphExporter to avoid pulling storage/vector deps when unneeded."""
    if name in {"GraphExporter", "graphexporter"}:
        from synapse.storage.graph_exporter import GraphExporter

        return GraphExporter
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
