"""Persistent directed knowledge graph storage backed by NetworkX and JSON."""

from __future__ import annotations

import json
from pathlib import Path

import networkx as nx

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

    def load(self) -> None:
        """Loads graph data from JSON file on disk, supporting legacy 'edges' key."""
        if not self.filepath or not self.filepath.exists():
            return
        try:
            content = self.filepath.read_text(encoding="utf-8")
            if not content.strip():
                return
            data = json.loads(content)
            if "edges" in data and "links" not in data:
                data["links"] = data.pop("edges")
            self.graph = nx.node_link_graph(data, edges="links")
            self._lower_node_map = {str(n).lower(): str(n) for n in self.graph.nodes}
        except Exception:
            self.graph = nx.DiGraph()
            self._lower_node_map = {}
