"""Persistent directed knowledge graph storage backed by NetworkX and JSON."""

from __future__ import annotations

from pathlib import Path

from synapse.config import DEFAULT_GRAPH_FILE, DESIGN_TOKENS
from synapse.graph.networkx_store import NetworkXGraph

PALETTE: dict[str, str] = DESIGN_TOKENS["palettes"]["zinc"]


class PersistentGraphStore(NetworkXGraph):
    """Manages a persistent directed graph of entities and relations."""

    def __init__(
        self,
        filepath: str | Path | None = None,
        palette: dict[str, str] | None = None,
    ) -> None:
        """Initializes the graph store from a persistent JSON file."""
        super().__init__(filepath=filepath or DEFAULT_GRAPH_FILE, palette=palette)


__all__ = ["PALETTE", "PersistentGraphStore"]
