"""Neo4j graph database adapter for Synapse."""

from __future__ import annotations

import logging
import re
import warnings
from typing import Any

from synapse.config import DESIGN_TOKENS
from synapse.graph.base import BaseGraphStore

logger = logging.getLogger("synapse.graph.neo4j")


def _sanitize_cypher_rel_type(relation: str) -> str:
    """Sanitizes a relation label into a safe Neo4j relationship type identifier."""
    cleaned = re.sub(r"[^A-Z0-9_]", "_", (relation or "").strip().upper())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned:
        return "RELATED_TO"
    if cleaned[0].isdigit():
        return f"REL_{cleaned}"
    return cleaned


class Neo4jGraph(BaseGraphStore):
    """Neo4j graph database adapter connecting to enterprise or AuraDB clusters."""

    def __init__(
        self,
        uri: str = "bolt://localhost:7687",
        auth: tuple[str, str] | Any | None = None,
        database: str = "neo4j",
        palette: dict[str, str] | None = None,
        allow_fallback: bool | None = None,
    ) -> None:
        self.uri = uri
        self.auth = auth
        self.database = database
        self.palette = palette or DESIGN_TOKENS["palettes"]["zinc"]
        self.driver: Any = None
        self._fallback: Any = None

        can_fallback = (
            allow_fallback
            if allow_fallback is not None
            else (uri == "bolt://localhost:7687" and auth is None)
        )

        try:
            from neo4j import GraphDatabase  # type: ignore[import-not-found]

            self.driver = GraphDatabase.driver(uri, auth=auth)
        except ImportError as exc:
            if not can_fallback:
                raise ImportError(
                    "neo4j driver is required for Neo4jGraph. Install it with: pip install neo4j"
                ) from exc
            warnings.warn(
                "neo4j driver is not installed; Neo4jGraph is falling back to InMemoryGraph.",
                RuntimeWarning,
                stacklevel=2,
            )
            logger.warning("neo4j driver missing; falling back to InMemoryGraph.")
            from synapse.graph.memory import InMemoryGraph

            self._fallback = InMemoryGraph(palette=self.palette)

    def add_node_entity(
        self,
        name: str,
        entity_type: str = "Default",
        color: str | None = None,
        attributes: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        if not self.driver:
            if self._fallback is not None:
                self._fallback.add_node_entity(name, entity_type, color, attributes, **kwargs)
            return

        assigned_color = color or self.palette.get(
            entity_type, self.palette.get("Default", "#71717a")
        )
        props: dict[str, Any] = {"name": name}
        if attributes:
            props.update(attributes)

        if entity_type == "Default" and color is None:
            query = """
            MERGE (n:Entity {name: $name})
            ON CREATE SET n.type = $entity_type, n.color = $color
            SET n += $props
            """
        else:
            props["type"] = entity_type
            props["color"] = assigned_color
            query = """
            MERGE (n:Entity {name: $name})
            SET n += $props
            """
        with self.driver.session(database=self.database) as session:
            session.run(
                query,
                name=name,
                entity_type=entity_type,
                color=assigned_color,
                props=props,
            )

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
        if not self.driver:
            if self._fallback is not None:
                self._fallback.add_relation(
                    source, relation, target, source_type, target_type, metadata, **kwargs
                )
            return

        clean_source = source.strip()
        clean_target = target.strip()
        if not clean_source or not clean_target:
            return

        src_color = self.palette.get(source_type, self.palette.get("Default", "#71717a"))
        tgt_color = self.palette.get(target_type, self.palette.get("Default", "#71717a"))
        clean_rel = _sanitize_cypher_rel_type(relation)

        src_set = (
            "ON CREATE SET s.type = $source_type, s.color = $src_color"
            if source_type == "Default"
            else "SET s.type = $source_type, s.color = $src_color"
        )
        tgt_set = (
            "ON CREATE SET t.type = $target_type, t.color = $tgt_color"
            if target_type == "Default"
            else "SET t.type = $target_type, t.color = $tgt_color"
        )

        query = f"""
        MERGE (s:Entity {{name: $source}})
        {src_set}
        MERGE (t:Entity {{name: $target}})
        {tgt_set}
        MERGE (s)-[r:{clean_rel}]->(t)
        SET r += $props
        """
        with self.driver.session(database=self.database) as session:
            session.run(
                query,
                source=clean_source,
                target=clean_target,
                source_type=source_type,
                target_type=target_type,
                src_color=src_color,
                tgt_color=tgt_color,
                props=metadata or {},
            )

    def match_entities(self, query: str) -> list[str]:
        if not self.driver:
            return self._fallback.match_entities(query) if self._fallback is not None else []
        terms = [t.lower() for t in self.extract_query_terms(query)]
        if not terms:
            return []
        cypher = """
        MATCH (n:Entity)
        WHERE toLower(n.name) IN $terms
        RETURN n.name AS name
        """
        with self.driver.session(database=self.database) as session:
            result = session.run(cypher, terms=terms)
            return [str(rec["name"]) for rec in result if rec.get("name")]

    def find_relation_for(self, entity: str) -> list[str]:
        if not self.driver:
            return self._fallback.find_relation_for(entity) if self._fallback is not None else []

        facts: list[str] = []
        query = """
        MATCH (s:Entity)-[r]->(t:Entity)
        WHERE toLower(s.name) = toLower($entity) OR toLower(t.name) = toLower($entity)
        RETURN s.name as source, type(r) as relation, t.name as target
        """
        with self.driver.session(database=self.database) as session:
            result = session.run(query, entity=entity)
            for record in result:
                facts.append(
                    f"{record['source']} -> {record['relation']} -> {record['target']}"
                )
        return facts

    def find_neighborhood(
        self,
        entity: str,
        max_hops: int = 2,
        max_facts: int = 30,
    ) -> list[str]:
        """Finds multi-hop relational facts around an entity using a bounded Cypher path query."""
        if not self.driver:
            if self._fallback is not None:
                return self._fallback.find_neighborhood(
                    entity, max_hops=max_hops, max_facts=max_facts
                )
            return []

        clean_entity = (entity or "").strip()
        if not clean_entity or max_hops < 1 or max_facts < 1:
            return []

        hops = max(1, min(int(max_hops), 4))
        limit = max(1, int(max_facts))
        query = (
            f"MATCH p=(n:Entity)-[*1..{hops}]-(m:Entity) "
            "WHERE toLower(n.name) = toLower($entity) "
            "UNWIND relationships(p) AS rel "
            "RETURN DISTINCT startNode(rel).name AS source, type(rel) AS relation, "
            "endNode(rel).name AS target "
            "LIMIT $limit"
        )
        facts: list[str] = []
        seen: set[str] = set()
        with self.driver.session(database=self.database) as session:
            result = session.run(query, entity=clean_entity, limit=limit)
            for record in result:
                fact = f"{record['source']} -> {record['relation']} -> {record['target']}"
                if fact not in seen:
                    seen.add(fact)
                    facts.append(fact)
        return facts

    def get_3d_payload(self) -> dict[str, Any]:
        if not self.driver:
            return (
                self._fallback.get_3d_payload()
                if self._fallback is not None
                else {"nodes": [], "links": []}
            )

        nodes: list[dict[str, Any]] = []
        links: list[dict[str, Any]] = []

        query = """
        MATCH (s:Entity)-[r]->(t:Entity)
        RETURN s, r, t LIMIT 500
        """
        with self.driver.session(database=self.database) as session:
            res = session.run(query)
            seen_nodes = set()
            for record in res:
                s_node = record["s"]
                t_node = record["t"]
                r_rel = record["r"]

                for n in (s_node, t_node):
                    nid = n["name"]
                    if nid not in seen_nodes:
                        seen_nodes.add(nid)
                        ntype = n.get("type", "Default")
                        color = n.get("color", self.palette.get(ntype, "#71717a"))
                        nodes.append({
                            "id": nid,
                            "name": nid,
                            "label": nid,
                            "type": ntype,
                            "color": color,
                            "val": 5.0,
                        })

                links.append({
                    "source": s_node["name"],
                    "target": t_node["name"],
                    "relation": r_rel.type,
                    "label": r_rel.type,
                })

        return {"nodes": nodes, "links": links}

    def get_stats(self) -> dict[str, Any]:
        if not self.driver:
            return (
                self._fallback.get_stats()
                if self._fallback is not None
                else {"total_nodes": 0, "total_edges": 0}
            )

        query = """
        CALL { MATCH (n:Entity) RETURN count(n) as nodes }
        CALL { MATCH ()-[r]->() RETURN count(r) as edges }
        RETURN nodes, edges
        """
        with self.driver.session(database=self.database) as session:
            res = session.run(query).single()
            if res:
                return {"total_nodes": res["nodes"], "total_edges": res["edges"]}
        return {"total_nodes": 0, "total_edges": 0}

    def clear(self) -> None:
        """Removes all Entity nodes and relationships from Neo4j."""
        if not self.driver:
            if self._fallback is not None:
                self._fallback.clear()
            return
        with self.driver.session(database=self.database) as session:
            session.run("MATCH (n:Entity) DETACH DELETE n")

    def close(self) -> None:
        """Closes the underlying Neo4j driver connection pool."""
        if self.driver is not None:
            try:
                self.driver.close()
            except Exception:
                pass  # nosec B110
            self.driver = None


def neo4j(
    uri: str = "bolt://localhost:7687",
    auth: tuple[str, str] | Any | None = None,
    database: str = "neo4j",
    palette: dict[str, str] | None = None,
    allow_fallback: bool | None = None,
) -> Neo4jGraph:
    """Factory helper to configure a Neo4j graph database adapter."""
    return Neo4jGraph(
        uri=uri,
        auth=auth,
        database=database,
        palette=palette,
        allow_fallback=allow_fallback,
    )


__all__ = ["Neo4jGraph", "neo4j"]
