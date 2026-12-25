"""NetworkX knowledge graph implementation for Synapse."""

from __future__ import annotations

import inspect
import json
import logging
import os
import tempfile
import threading
from collections import deque
from pathlib import Path
from typing import Any

from synapse.config import DESIGN_TOKENS
from synapse.graph.base import BaseGraphStore

logger = logging.getLogger("synapse.graph.networkx")

PALETTE: dict[str, str] = DESIGN_TOKENS["palettes"]["zinc"]


def _get_turbo() -> Any | None:
    """Safely resolves the optional Rust accelerator module when available."""
    try:
        from synapse._accel import get_turbo

        return get_turbo()
    except ImportError:
        return None


def _node_link_kwargs(fn: Any) -> dict[str, str]:
    """Selects `edges='links'` (NetworkX >=3.4) or `link='links'` (NetworkX 3.2-3.3)."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return {}
    if "edges" in params:
        return {"edges": "links"}
    if "link" in params:
        return {"link": "links"}
    return {}


class NetworkXGraph(BaseGraphStore):
    """NetworkX directed knowledge graph supporting file persistence or ephemeral RAM."""

    def __init__(
        self,
        filepath: str | Path | None = None,
        palette: dict[str, str] | None = None,
    ) -> None:
        """Initializes NetworkX knowledge graph.

        Args:
            filepath: Optional persistent JSON file path. If None, operates purely in RAM.
            palette: Optional dictionary mapping entity types to hex color strings.
        """
        try:
            import networkx as nx
        except ImportError as exc:
            raise ImportError(
                "networkx is required for NetworkXGraph. Install it with: pip install networkx>=3.2"
            ) from exc

        self._nx = nx
        self.filepath = Path(filepath).resolve() if filepath else None
        self.palette = palette or PALETTE
        self.graph: Any = nx.DiGraph()
        self._lower_node_map: dict[str, str] = {}
        self._indexed_node_count: int = 0
        self._indexed_edge_count: int = 0
        self._lock = threading.RLock()
        self._mutation_seq: int = 0
        self._has_multi_relations: bool = False
        self._turbo_graph: Any | None = None
        self._turbo_synced_state: tuple[int, int, int, int, int] = (-1, -1, -1, -1, -1)

        if self.filepath:
            self.load()

    def _invalidate_turbo(self) -> None:
        """Clears cached TurboGraph state so the next query rebuilds from `self.graph`."""
        self._turbo_graph = None
        self._turbo_synced_state = (-1, -1, -1, -1, -1)

    def _rebuild_indices(self) -> None:
        """Rebuilds lowercase lookup and multi-relation tracking from `self.graph`."""
        lower_map: dict[str, str] = {}
        for n in self.graph.nodes:
            name = str(n)
            lower_map.setdefault(name.lower(), name)
        self._lower_node_map = lower_map
        self._indexed_node_count = int(self.graph.number_of_nodes())
        self._indexed_edge_count = int(self.graph.number_of_edges())
        self._has_multi_relations = self.graph.is_multigraph() or any(
            isinstance(data.get("relations"), list) and len(data["relations"]) > 1
            for _, _, data in self.graph.edges(data=True)
        )

    def _sync_indices_if_mutated(self, check_edges: bool = False) -> bool:
        """Rebuilds indices if direct mutations changed node (or optionally edge) counts."""
        if int(self.graph.number_of_nodes()) != self._indexed_node_count:
            self._rebuild_indices()
            return True
        if check_edges and int(self.graph.number_of_edges()) != self._indexed_edge_count:
            self._rebuild_indices()
            return True
        return False

    def _edge_relations(self, data: dict[str, Any]) -> list[str]:
        rels = data.get("relations")
        if isinstance(rels, list) and rels:
            return [str(r) for r in rels]
        return [str(data.get("relation", "RELATION"))]

    def _populate_turbo_fallback(self, tg: Any, default_col: str) -> bool:
        """Fallback rebuild for older `TurboGraph` builds without `load_directed`."""
        num_nodes = self.graph.number_of_nodes()
        if len(self._lower_node_map) != num_nodes:
            return False

        seen_names: set[str] = set()
        for node_id, data in self.graph.nodes(data=True):
            name = str(node_id)
            if not name or name != name.strip() or name in seen_names:
                return False
            seen_names.add(name)
            ntype = str(data.get("type", "Default"))
            color = str(data.get("color", self.palette.get(ntype, default_col)))
            tg.add_node(name, ntype, color)

        edge_list: list[tuple[Any, Any, str]] = []
        edge_to_eid: dict[tuple[Any, Any], int] = {}
        next_out: list[int] = []
        indeg: list[int] = []

        for u in self.graph.nodes:
            prev_eid = -1
            for _, v, data in self.graph.out_edges(u, data=True):
                rels = self._edge_relations(data)
                if len(rels) > 1:
                    self._has_multi_relations = True
                    return False
                rel = rels[0]
                if rel != rel.strip().upper().replace(" ", "_"):
                    return False
                eid = len(edge_list)
                edge_list.append((u, v, rel))
                edge_to_eid[(u, v)] = eid
                next_out.append(-1)
                indeg.append(0)
                if prev_eid != -1:
                    next_out[prev_eid] = eid
                    indeg[eid] += 1
                prev_eid = eid

        next_in = [-1] * len(edge_list)
        for v in self.graph.nodes:
            prev_eid = -1
            for u, _, _ in self.graph.in_edges(v, data=True):
                eid = edge_to_eid.get((u, v))
                if eid is None:
                    return False
                if prev_eid != -1:
                    next_in[prev_eid] = eid
                    indeg[eid] += 1
                prev_eid = eid

        queue: deque[int] = deque(eid for eid, d in enumerate(indeg) if d == 0)
        ordered = 0
        while queue:
            eid = queue.popleft()
            u, v, rel = edge_list[eid]
            tg.add_edge(str(u), rel, str(v))
            ordered += 1
            nxt_out = next_out[eid]
            if nxt_out != -1:
                indeg[nxt_out] -= 1
                if indeg[nxt_out] == 0:
                    queue.append(nxt_out)
            nxt_in = next_in[eid]
            if nxt_in != -1:
                indeg[nxt_in] -= 1
                if indeg[nxt_in] == 0:
                    queue.append(nxt_in)

        return ordered == len(edge_list)

    def _ensure_turbo_synced(self, turbo: Any) -> bool:
        """Synchronizes Rust `TurboGraph` with `self.graph`, catching external direct mutations."""
        if not hasattr(turbo, "TurboGraph"):
            return False
        if self.graph.is_multigraph() or not self.graph.is_directed():
            self._has_multi_relations = True
            self._invalidate_turbo()
            return False

        self._sync_indices_if_mutated(check_edges=True)
        if self._has_multi_relations:
            self._invalidate_turbo()
            return False

        state = (
            id(turbo),
            self._mutation_seq,
            self._indexed_node_count,
            self._indexed_edge_count,
            id(self.graph),
        )
        if self._turbo_graph is not None and self._turbo_synced_state == state:
            return True

        try:
            tg = turbo.TurboGraph()
            default_col = self.palette.get("Default", "#71717a")
            if hasattr(tg, "load_directed"):
                nodes_payload: list[tuple[str, str, str]] = []
                node_to_idx: dict[Any, int] = {}
                for idx, (node_id, data) in enumerate(self.graph.nodes(data=True)):
                    node_to_idx[node_id] = idx
                    ntype = str(data.get("type", "Default"))
                    color = str(data.get("color", self.palette.get(ntype, default_col)))
                    nodes_payload.append((str(node_id), ntype, color))

                out_edges_payload: list[tuple[int, str, int]] = []
                for u in self.graph.nodes:
                    u_idx = node_to_idx[u]
                    for _, v, data in self.graph.out_edges(u, data=True):
                        rels = self._edge_relations(data)
                        if len(rels) > 1:
                            self._has_multi_relations = True
                            self._invalidate_turbo()
                            return False
                        out_edges_payload.append((u_idx, rels[0], node_to_idx[v]))

                in_edges_payload: list[tuple[int, int]] = []
                for v in self.graph.nodes:
                    v_idx = node_to_idx[v]
                    for u, _, _ in self.graph.in_edges(v, data=True):
                        in_edges_payload.append((node_to_idx[u], v_idx))

                tg.load_directed(nodes_payload, out_edges_payload, in_edges_payload)
            elif not self._populate_turbo_fallback(tg, default_col):
                self._invalidate_turbo()
                return False

            self._turbo_graph = tg
            self._turbo_synced_state = state
            return True
        except (UnicodeEncodeError, ValueError):
            self._invalidate_turbo()
            return False

    def add_node_entity(
        self,
        name: str,
        entity_type: str = "Default",
        color: str | None = None,
        attributes: dict[str, Any] | None = None,
        auto_save: bool = True,
    ) -> None:
        """Adds or updates an entity node in the graph without clobbering richer existing types."""
        clean_name = name.strip()
        if not clean_name:
            return

        with self._lock:
            self._sync_indices_if_mutated(check_edges=False)
            prev_nodes = self._indexed_node_count
            prev_edges = self._indexed_edge_count
            can_inc = (
                self._turbo_graph is not None
                and not self._has_multi_relations
                and not self.graph.is_multigraph()
                and self._turbo_synced_state[1:]
                == (self._mutation_seq, prev_nodes, prev_edges, id(self.graph))
            )

            existing_data = (
                self.graph.nodes[clean_name] if clean_name in self.graph else None
            )
            resolved_type = entity_type
            if (
                existing_data is not None
                and resolved_type == "Default"
                and existing_data.get("type", "Default") != "Default"
            ):
                resolved_type = str(existing_data["type"])

            if color is not None:
                assigned_color = color
            elif (
                existing_data is not None
                and resolved_type == existing_data.get("type")
                and existing_data.get("color")
            ):
                assigned_color = str(existing_data["color"])
            else:
                assigned_color = self.palette.get(
                    resolved_type, self.palette.get("Default", "#71717a")
                )

            node_data: dict[str, Any] = {
                "name": clean_name,
                "type": resolved_type,
                "color": assigned_color,
            }
            if attributes:
                node_data.update(attributes)

            if clean_name in self.graph:
                self.graph.nodes[clean_name].update(node_data)
            else:
                self.graph.add_node(clean_name, **node_data)
            self._lower_node_map.setdefault(clean_name.lower(), clean_name)
            self._indexed_node_count = int(self.graph.number_of_nodes())
            self._mutation_seq += 1

            if can_inc and self._turbo_graph is not None:
                # Older TurboGraph wheels overwrite lower_to_id on case collisions; rebuild instead
                if (
                    not hasattr(self._turbo_graph, "load_directed")
                    and self._lower_node_map.get(clean_name.lower()) != clean_name
                ):
                    self._invalidate_turbo()
                else:
                    try:
                        self._turbo_graph.add_node(clean_name, resolved_type, assigned_color)
                        self._turbo_synced_state = (
                            self._turbo_synced_state[0],
                            self._mutation_seq,
                            self._indexed_node_count,
                            self._indexed_edge_count,
                            id(self.graph),
                        )
                    except (UnicodeEncodeError, ValueError):
                        self._invalidate_turbo()
            elif self._turbo_graph is not None:
                self._invalidate_turbo()

            if auto_save:
                self.save()

    def add_relation(
        self,
        source: str,
        relation: str,
        target: str,
        source_type: str = "Default",
        target_type: str = "Default",
        metadata: dict[str, Any] | None = None,
        auto_save: bool = True,
    ) -> None:
        """Adds a directed relation edge between source and target entities."""
        s = source.strip()
        t = target.strip()
        r = relation.strip().upper().replace(" ", "_") or "CONNECTED_TO"

        if not s or not t:
            return

        with self._lock:
            self.add_node_entity(s, entity_type=source_type, auto_save=False)
            self.add_node_entity(t, entity_type=target_type, auto_save=False)

            prev_edges = self._indexed_edge_count
            can_inc = (
                self._turbo_graph is not None
                and not self._has_multi_relations
                and not self.graph.is_multigraph()
                and self._turbo_synced_state[1:]
                == (
                    self._mutation_seq,
                    self._indexed_node_count,
                    prev_edges,
                    id(self.graph),
                )
            )

            if self.graph.has_edge(s, t):
                existing = self.graph[s][t]
                rels = self._edge_relations(existing)
                if r not in rels:
                    rels.append(r)
                if len(rels) > 1:
                    self._has_multi_relations = True
                existing["relation"] = rels[-1]
                existing["relations"] = rels
                if metadata:
                    existing.update(metadata)
            else:
                edge_data: dict[str, Any] = {"relation": r, "relations": [r]}
                if metadata:
                    edge_data.update(metadata)
                self.graph.add_edge(s, t, **edge_data)
                self._indexed_edge_count += 1

            self._mutation_seq += 1

            if self._has_multi_relations:
                self._invalidate_turbo()
            elif can_inc and self._turbo_graph is not None:
                try:
                    self._turbo_graph.add_edge(s, r, t)
                    self._turbo_synced_state = (
                        self._turbo_synced_state[0],
                        self._mutation_seq,
                        self._indexed_node_count,
                        self._indexed_edge_count,
                        id(self.graph),
                    )
                except (UnicodeEncodeError, ValueError):
                    self._invalidate_turbo()
            elif self._turbo_graph is not None:
                self._invalidate_turbo()

            if auto_save:
                self.save()

    def add_relations(
        self,
        relations: list[dict[str, Any] | tuple[str, str, str]],
    ) -> None:
        """Batch-adds multiple relation triples with a single atomic disk save."""
        with self._lock:
            for item in relations:
                if isinstance(item, (tuple, list)) and len(item) >= 3:
                    s, r, t = str(item[0]), str(item[1]), str(item[2])
                    self.add_relation(s, r, t, auto_save=False)
                elif isinstance(item, dict):
                    s = str(item.get("source", ""))
                    r = str(item.get("relation", "CONNECTED_TO"))
                    t = str(item.get("target", ""))
                    st = str(item.get("source_type", "Default"))
                    tt = str(item.get("target_type", "Default"))
                    meta = item.get("metadata")
                    self.add_relation(
                        s, r, t, source_type=st, target_type=tt, metadata=meta, auto_save=False
                    )
            self.save()

    def match_entities(self, query: str) -> list[str]:
        """Matches query n-grams and capitalized tokens against indexed graph nodes."""
        with self._lock:
            turbo = _get_turbo()
            if turbo is not None and self._ensure_turbo_synced(turbo) and self._turbo_graph is not None:
                try:
                    return list(self._turbo_graph.match_entities(query or ""))
                except (UnicodeEncodeError, ValueError):
                    pass

            self._sync_indices_if_mutated()

            candidates: list[str] = []
            seen: set[str] = set()
            for term in self.extract_query_terms(query):
                resolved = None
                if term in self.graph:
                    resolved = term
                else:
                    resolved = self._lower_node_map.get(term.lower())
                    if resolved and resolved not in self.graph:
                        resolved = None
                if resolved and resolved not in seen:
                    seen.add(resolved)
                    candidates.append(resolved)
            return candidates

    def _resolve_node(self, entity: str) -> str | None:
        """Resolves an entity name against the graph using case-insensitive fallback."""
        clean = (entity or "").strip()
        if not clean:
            return None
        if clean in self.graph:
            return clean
        self._sync_indices_if_mutated()
        found = self._lower_node_map.get(clean.lower())
        if found and found in self.graph:
            return str(found)
        for n in self.graph.nodes:
            if str(n).lower() == clean.lower():
                return str(n)
        return None

    def find_relation_for(self, entity: str) -> list[str]:
        """Finds all relational facts directly connected to an entity."""
        with self._lock:
            turbo = _get_turbo()
            if turbo is not None and self._ensure_turbo_synced(turbo) and self._turbo_graph is not None:
                try:
                    return list(self._turbo_graph.find_relation_for(entity or ""))
                except (UnicodeEncodeError, ValueError):
                    pass

            clean = self._resolve_node(entity)
            if not clean:
                return []

            facts: list[str] = []
            for _, target, data in self.graph.out_edges(clean, data=True):
                for rel in self._edge_relations(data):
                    facts.append(f"{clean} -> {rel} -> {target}")

            for source, _, data in self.graph.in_edges(clean, data=True):
                for rel in self._edge_relations(data):
                    facts.append(f"{source} -> {rel} -> {clean}")

            return facts

    def find_neighborhood(
        self,
        entity: str,
        max_hops: int = 2,
        max_facts: int = 30,
    ) -> list[str]:
        """Performs direct BFS over NetworkX out_edges and in_edges up to `max_hops`."""
        if max_hops < 1 or max_facts < 1:
            return []

        with self._lock:
            turbo = _get_turbo()
            if turbo is not None and self._ensure_turbo_synced(turbo) and self._turbo_graph is not None:
                try:
                    return list(
                        self._turbo_graph.find_neighborhood(
                            entity or "", int(max_hops), int(max_facts)
                        )
                    )
                except (UnicodeEncodeError, ValueError):
                    pass

            start = self._resolve_node(entity)
            if not start:
                return []

            visited: set[str] = {start}
            queue: deque[tuple[str, int]] = deque([(start, 0)])
            facts: list[str] = []
            seen_facts: set[str] = set()

            while queue:
                current, depth = queue.popleft()
                if depth >= max_hops:
                    continue

                neighbors_and_facts: list[tuple[str, str]] = []
                for _, target, data in self.graph.out_edges(current, data=True):
                    for rel in self._edge_relations(data):
                        neighbors_and_facts.append((str(target), f"{current} -> {rel} -> {target}"))
                for source, _, data in self.graph.in_edges(current, data=True):
                    for rel in self._edge_relations(data):
                        neighbors_and_facts.append((str(source), f"{source} -> {rel} -> {current}"))

                for neighbor, fact in neighbors_and_facts:
                    if fact not in seen_facts:
                        seen_facts.add(fact)
                        facts.append(fact)
                        if len(facts) >= max_facts:
                            return facts
                    if neighbor not in visited:
                        visited.add(neighbor)
                        if depth + 1 < max_hops:
                            queue.append((neighbor, depth + 1))

            return facts

    def get_3d_payload(self) -> dict[str, Any]:
        """Serializes nodes and edges into 3D force-directed layout format."""
        with self._lock:
            nodes: list[dict[str, Any]] = []
            for node_id, data in self.graph.nodes(data=True):
                node_type = data.get("type", "Default")
                color = data.get("color", self.palette.get(node_type, "#71717a"))
                degree = self.graph.degree(node_id)
                val = max(3.5, min(14.0, degree * 2.2))
                nodes.append({
                    "id": str(node_id),
                    "name": str(node_id),
                    "label": str(node_id),
                    "type": node_type,
                    "color": color,
                    "degree": degree,
                    "val": val,
                    "metadata": dict(data),
                })

            links: list[dict[str, Any]] = []
            for u, v, data in self.graph.edges(data=True):
                for rel in self._edge_relations(data):
                    links.append({
                        "source": str(u),
                        "target": str(v),
                        "relation": rel,
                        "label": rel,
                        "metadata": dict(data),
                    })

            return {"nodes": nodes, "links": links}

    def get_stats(self) -> dict[str, Any]:
        """Returns summary node and edge counts."""
        with self._lock:
            return {
                "total_nodes": self.graph.number_of_nodes(),
                "total_edges": self.graph.number_of_edges(),
            }

    def count_nodes(self) -> int:
        """Returns the total number of nodes in the graph."""
        with self._lock:
            return int(self.graph.number_of_nodes())

    def count_edges(self) -> int:
        """Returns the total number of edges in the graph."""
        with self._lock:
            return int(self.graph.number_of_edges())

    def clear(self) -> None:
        """Clears all nodes and edges from the graph."""
        with self._lock:
            self.graph.clear()
            self._lower_node_map.clear()
            self._indexed_node_count = 0
            self._indexed_edge_count = 0
            self._has_multi_relations = False
            self._mutation_seq += 1
            self._invalidate_turbo()
            self.save()

    def load(self) -> None:
        """Loads graph state from persistent JSON file (supports legacy 'edges' key)."""
        if not self.filepath or not self.filepath.exists():
            return
        with self._lock:
            try:
                content = self.filepath.read_text(encoding="utf-8")
                if not content.strip():
                    return
                data = json.loads(content)
                if isinstance(data, dict) and "edges" in data and "links" not in data:
                    data["links"] = data.pop("edges")
                kw = _node_link_kwargs(self._nx.node_link_graph)
                self.graph = self._nx.node_link_graph(data, **kw)
                self._rebuild_indices()
                self._mutation_seq += 1
                self._invalidate_turbo()
            except Exception as exc:
                logger.warning("Failed to load graph from '%s': %s", self.filepath, exc)
                self.graph = self._nx.DiGraph()
                self._lower_node_map.clear()
                self._indexed_node_count = 0
                self._indexed_edge_count = 0
                self._has_multi_relations = False
                self._mutation_seq += 1
                self._invalidate_turbo()

    def save(self) -> None:
        """Atomically persists graph state to JSON file via temp-file + os.replace."""
        if not self.filepath:
            return
        with self._lock:
            tmp_path: str | None = None
            try:
                self.filepath.parent.mkdir(parents=True, exist_ok=True)
                kw = _node_link_kwargs(self._nx.node_link_data)
                payload = self._nx.node_link_data(self.graph, **kw)
                serialized = json.dumps(payload, indent=2)
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    dir=self.filepath.parent,
                    prefix=f".{self.filepath.name}.",
                    suffix=".tmp",
                    delete=False,
                ) as tmp_file:
                    tmp_path = tmp_file.name
                    tmp_file.write(serialized)
                    tmp_file.flush()
                    os.fsync(tmp_file.fileno())
                os.replace(tmp_path, self.filepath)
                tmp_path = None
            except Exception as exc:
                logger.warning("Failed to save graph to '%s': %s", self.filepath, exc)
                if tmp_path is not None:
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass


def networkx(
    filepath: str | Path | None = None,
    palette: dict[str, str] | None = None,
) -> NetworkXGraph:
    """Factory helper creating a NetworkX knowledge graph."""
    return NetworkXGraph(filepath=filepath, palette=palette)


__all__ = ["PALETTE", "NetworkXGraph", "networkx"]
