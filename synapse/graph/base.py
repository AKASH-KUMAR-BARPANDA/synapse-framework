"""Abstract base interface for pluggable knowledge graph stores in Synapse."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections import deque
from typing import Any


def _get_turbo() -> Any | None:
    """Safely resolves the optional Rust accelerator module when available."""
    try:
        from synapse._accel import get_turbo

        return get_turbo()
    except ImportError:
        return None


class BaseGraphStore(ABC):
    """Abstract interface that all Synapse knowledge graph backends must implement.

    Ensures interchangeability between NetworkX, in-memory graphs, Neo4j,
    or other graph databases.
    """

    @abstractmethod
    def add_node_entity(
        self,
        name: str,
        entity_type: str = "Default",
        color: str | None = None,
        attributes: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        """Adds or updates an entity node in the graph."""

    @abstractmethod
    def add_relation(
        self,
        source: str,
        relation: str,
        target: str,
        source_type: str = "Default",
        target_type: str = "Default",
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        """Adds a directed relation edge between source and target entities."""

    def add_node(
        self,
        name: str,
        entity_type: str = "Default",
        color: str | None = None,
        attributes: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        """Convenience alias for add_node_entity."""
        attrs = dict(attributes or {})
        attrs.update(kwargs)
        self.add_node_entity(name=name, entity_type=entity_type, color=color, attributes=attrs)

    def add_edge(
        self,
        source: str,
        target_or_rel: str,
        target: str | None = None,
        relation: str = "CONNECTED_TO",
        source_type: str = "Default",
        target_type: str = "Default",
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        """Convenience alias for add_relation.

        Supports both:
          add_edge(u, v, relation="CONNECTED_TO")
          add_edge(u, "RELATION", v)
        """
        meta = dict(metadata or {})
        meta.update(kwargs)
        if target is not None:
            if target_or_rel.isupper() and not target.isupper():
                actual_rel = target_or_rel
                actual_target = target
            else:
                actual_target = target_or_rel
                actual_rel = target
            self.add_relation(
                source=source,
                relation=actual_rel,
                target=actual_target,
                source_type=source_type,
                target_type=target_type,
                metadata=meta,
            )
        else:
            self.add_relation(
                source=source,
                relation=relation,
                target=target_or_rel,
                source_type=source_type,
                target_type=target_type,
                metadata=meta,
            )

    @abstractmethod
    def find_relation_for(self, entity: str) -> list[str]:
        """Finds all incoming and outgoing relational facts for a given entity."""

    def find_neighborhood(
        self,
        entity: str,
        max_hops: int = 2,
        max_facts: int = 30,
    ) -> list[str]:
        """Performs BFS across relations up to `max_hops` hops from `entity`."""
        clean_entity = (entity or "").strip()
        if not clean_entity or max_hops < 1 or max_facts < 1:
            return []

        visited_entities: set[str] = {clean_entity.lower()}
        queue: deque[tuple[str, int]] = deque([(clean_entity, 0)])
        facts: list[str] = []
        seen_facts: set[str] = set()

        while queue:
            current, depth = queue.popleft()
            if depth >= max_hops:
                continue

            for fact in self.find_relation_for(current):
                if fact not in seen_facts:
                    seen_facts.add(fact)
                    facts.append(fact)
                    if len(facts) >= max_facts:
                        return facts

                parts = fact.split(" -> ")
                if len(parts) == 3:
                    for neighbor in (parts[0].strip(), parts[2].strip()):
                        if neighbor and neighbor.lower() not in visited_entities:
                            visited_entities.add(neighbor.lower())
                            if depth + 1 < max_hops:
                                queue.append((neighbor, depth + 1))

        return facts

    @staticmethod
    def extract_query_terms(query: str) -> list[str]:
        """Extracts candidate 1-to-3-gram and capitalized terms from a query string."""
        q = (query or "").strip()
        if not q:
            return []

        turbo = _get_turbo()
        if turbo is not None and hasattr(turbo, "extract_query_terms"):
            try:
                return list(turbo.extract_query_terms(q))
            except (UnicodeEncodeError, ValueError):
                pass

        terms: list[str] = []
        seen: set[str] = set()
        tokens = re.findall(r"\b[a-zA-Z0-9_.@-]+\b", q.lower())
        for n_gram_size in range(1, 4):
            for i in range(len(tokens) - n_gram_size + 1):
                gram = " ".join(tokens[i : i + n_gram_size])
                if gram not in seen:
                    seen.add(gram)
                    terms.append(gram)
        for match in re.findall(r"\b[A-Z][a-zA-Z0-9_.@-]+\b", q):
            if match not in seen:
                seen.add(match)
                terms.append(match)
        return terms

    def match_entities(self, query: str) -> list[str]:
        """Returns entity names in this graph store relevant to `query`."""
        return self.extract_query_terms(query)

    def get_relations(self, entity: str) -> list[dict[str, str]]:
        """Returns structured relation dictionaries matching entity."""
        triples = self.find_relation_for(entity)
        results = []
        for t in triples:
            parts = t.split(" -> ")
            if len(parts) == 3:
                results.append(
                    {"source": parts[0].strip(), "relation": parts[1].strip(), "target": parts[2].strip()}
                )
            else:
                results.append({"triple": t, "relation": t, "target": t})
        return results

    def export_dict(self) -> dict[str, Any]:
        """Returns node and link data dictionary (alias for get_3d_payload)."""
        return self.get_3d_payload()

    @abstractmethod
    def get_3d_payload(self) -> dict[str, Any]:
        """Returns node and link data formatted for 3D force-directed visualization."""

    @abstractmethod
    def get_stats(self) -> dict[str, Any]:
        """Returns summary node and edge counts."""

    def count_nodes(self) -> int:
        """Returns the total number of nodes in the graph."""
        return int(self.get_stats().get("total_nodes", 0))

    def count_edges(self) -> int:
        """Returns the total number of edges in the graph."""
        return int(self.get_stats().get("total_edges", 0))

    def clear(self) -> None:
        """Clears all nodes and edges from the graph."""

    def load(self) -> None:
        """Loads state from persistent storage if applicable."""

    def save(self) -> None:
        """Persists state to storage if applicable."""

    def close(self) -> None:
        """Releases any database connections or file handles."""
        return


__all__ = ["BaseGraphStore"]
