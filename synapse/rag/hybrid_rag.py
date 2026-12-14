"""Hybrid vector and knowledge graph context retriever."""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from typing import Any

from langchain_core.documents import Document

from synapse.config import DEFAULT_TOP_K


def _tokenize_lexical(text: str) -> list[str]:
    """Tokenizes text into lowercase terms while preserving compound IDs and their parts."""
    tokens: list[str] = []
    for raw in re.findall(r"[a-z0-9]+(?:[_-][a-z0-9]+)*", (text or "").lower()):
        tokens.append(raw)
        if "_" in raw or "-" in raw:
            tokens.extend(part for part in re.split(r"[_-]+", raw) if part)
    return tokens


def _doc_dedup_key(doc: Document) -> str:
    """Builds a stable deduplication key for a LangChain Document."""
    chunk_id = doc.metadata.get("chunk_id")
    if chunk_id:
        return f"cid:{chunk_id}"
    meta_key = json.dumps(doc.metadata, sort_keys=True, default=str)
    return f"txt:{doc.page_content}\x00{meta_key}"


def _get_in_memory_docs(
    vector_store: Any,
    filter_dict: dict[str, Any] | None = None,
) -> list[Document]:
    """Extracts stored Documents from an InMemoryDB-backed vector store if exposed."""
    entries = getattr(vector_store, "_entries", None)
    if entries is None and hasattr(vector_store, "database"):
        entries = getattr(vector_store.database, "_entries", None)
    if not isinstance(entries, dict) or not entries:
        return []

    docs: list[Document] = []
    for item in entries.values():
        doc = item[1] if isinstance(item, tuple) and len(item) >= 2 else None
        if not isinstance(doc, Document):
            continue
        if filter_dict and not all(
            doc.metadata.get(kf) == vf for kf, vf in filter_dict.items()
        ):
            continue
        docs.append(doc)
    return docs


def _bm25_scores(
    query: str,
    docs: list[Document],
    k1: float = 1.5,
    b: float = 0.75,
) -> list[float]:
    """Computes Okapi BM25 lexical relevance scores over `docs` for `query`."""
    query_tokens = _tokenize_lexical(query)
    if not query_tokens or not docs:
        return [0.0] * len(docs)

    doc_tokens_list = [_tokenize_lexical(doc.page_content) for doc in docs]
    num_docs = len(docs)
    avgdl = sum(len(toks) for toks in doc_tokens_list) / num_docs
    if avgdl == 0.0:
        return [0.0] * len(docs)

    term_freqs: list[Counter[str]] = [Counter(toks) for toks in doc_tokens_list]
    unique_query_tokens = set(query_tokens)
    df: Counter[str] = Counter()
    for tf in term_freqs:
        for qt in unique_query_tokens:
            if tf.get(qt, 0) > 0:
                df[qt] += 1

    idf_map: dict[str, float] = {
        qt: math.log(1.0 + (num_docs - df[qt] + 0.5) / (df[qt] + 0.5))
        for qt in unique_query_tokens
        if df[qt] > 0
    }

    scores: list[float] = []
    for toks, tf in zip(doc_tokens_list, term_freqs):
        dl = len(toks)
        score = 0.0
        for qt in query_tokens:
            freq = tf.get(qt, 0)
            if freq == 0 or qt not in idf_map:
                continue
            denom = freq + k1 * (1.0 - b + b * (dl / avgdl))
            score += idf_map[qt] * (freq * (k1 + 1.0)) / denom
        scores.append(score)
    return scores


def _rrf_fuse(
    query: str,
    dense_docs: list[Document],
    memory_docs: list[Document],
    k: int,
    rrf_k: int = 60,
) -> list[Document]:
    """Fuses dense similarity ranking with BM25 lexical ranking via Reciprocal Rank Fusion."""
    if k <= 0:
        return []

    doc_by_key: dict[str, Document] = {}
    dense_ranks: dict[str, int] = {}
    for rank, doc in enumerate(dense_docs, 1):
        key = _doc_dedup_key(doc)
        if key not in doc_by_key:
            doc_by_key[key] = doc
            dense_ranks[key] = rank

    for doc in memory_docs:
        key = _doc_dedup_key(doc)
        if key not in doc_by_key:
            doc_by_key[key] = doc

    if not doc_by_key:
        return []

    all_keys = list(doc_by_key.keys())
    all_docs = [doc_by_key[key] for key in all_keys]
    bm25_scores = _bm25_scores(query, all_docs)

    bm25_nonzero = sorted(
        ((key, score) for key, score in zip(all_keys, bm25_scores) if score > 0.0),
        key=lambda item: item[1],
        reverse=True,
    )
    bm25_ranks: dict[str, int] = {
        key: rank for rank, (key, _) in enumerate(bm25_nonzero, 1)
    }

    fused: list[tuple[float, int, int, str]] = []
    for idx, key in enumerate(all_keys):
        d_rank = dense_ranks.get(key)
        b_rank = bm25_ranks.get(key)
        score = 0.0
        if d_rank is not None:
            score += 1.0 / (rrf_k + d_rank)
        if b_rank is not None:
            score += 1.0 / (rrf_k + b_rank)
        if score > 0.0:
            has_lexical = 1 if b_rank is not None else 0
            fused.append((score, has_lexical, -idx, key))

    fused.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    return [doc_by_key[key] for _, _, _, key in fused[:k]]


class HybridRAGEngine:
    """Combines dense semantic similarity search with knowledge graph multi-hop relations."""

    def __init__(
        self,
        vector_store: Any | None = None,
        graph_store: Any | None = None,
    ) -> None:
        """Initializes the Hybrid RAG engine."""
        self.vector_store = vector_store
        self.graph_store = graph_store

    def _extract_candidate_entities(self, query: str) -> list[str]:
        if not self.graph_store:
            return []

        if hasattr(self.graph_store, "match_entities"):
            return list(self.graph_store.match_entities(query))

        candidates: set[str] = set()
        if hasattr(self.graph_store, "graph") and hasattr(self.graph_store.graph, "nodes"):
            query_lower = query.lower()
            nodes = self.graph_store.graph.nodes
            node_map = getattr(self.graph_store, "_lower_node_map", None)
            if node_map is None:
                node_map = {str(n).lower(): str(n) for n in nodes}

            tokens = re.findall(r"\b[a-zA-Z0-9_.@-]+\b", query_lower)
            for n_gram_size in range(1, 4):
                for i in range(len(tokens) - n_gram_size + 1):
                    gram = " ".join(tokens[i : i + n_gram_size])
                    if gram in node_map:
                        candidates.add(node_map[gram])

            matches = re.findall(r"\b[A-Z][a-zA-Z0-9_.@-]+\b", query)
            for match in matches:
                if match in nodes:
                    candidates.add(match)
                elif match.lower() in node_map:
                    candidates.add(node_map[match.lower()])

        return list(candidates)

    def retrieve_context(
        self,
        query: str,
        k: int = DEFAULT_TOP_K,
        filter_dict: dict[str, Any] | None = None,
        max_hops: int = 2,
    ) -> dict[str, Any]:
        """Retrieves matching vector chunks (BM25+RRF fused) and multi-hop graph facts."""
        vector_docs: list[Document] = []
        if self.vector_store is not None:
            candidate_k = max(k * 3, 10)
            dense_docs: list[Document] = []
            try:
                dense_docs = self.vector_store.similarity_search(
                    query=query, k=candidate_k, filter_dict=filter_dict
                )
            except Exception:
                dense_docs = []

            memory_docs = _get_in_memory_docs(self.vector_store, filter_dict=filter_dict)
            vector_docs = _rrf_fuse(query, dense_docs, memory_docs, k=k)

        candidate_entities: list[str] = []
        detected_entities: list[str] = []
        graph_facts: list[str] = []
        if self.graph_store is not None:
            try:
                from synapse.graph.base import BaseGraphStore

                candidate_entities = self._extract_candidate_entities(query)
                uses_generic_terms = (
                    isinstance(self.graph_store, BaseGraphStore)
                    and type(self.graph_store).match_entities is BaseGraphStore.match_entities
                )
                use_neighborhood = max_hops > 1 and hasattr(
                    self.graph_store, "find_neighborhood"
                )
                for entity in candidate_entities:
                    if use_neighborhood:
                        facts = self.graph_store.find_neighborhood(
                            entity, max_hops=max_hops
                        )
                    else:
                        facts = self.graph_store.find_relation_for(entity)
                    if facts:
                        graph_facts.extend(facts)
                        detected_entities.append(entity)
                    elif not uses_generic_terms:
                        detected_entities.append(entity)
            except Exception:
                pass  # nosec B110

        unique_facts = list(dict.fromkeys(graph_facts))
        formatted_context = self._format_prompt_context(
            vector_docs, unique_facts
        )

        serialized_chunks = [
            {
                "page_content": doc.page_content,
                "metadata": doc.metadata,
                "source": doc.metadata.get("source", "chroma_db"),
                "subject": doc.metadata.get("subject", ""),
                "chunk_id": doc.metadata.get("chunk_id", ""),
            }
            for doc in vector_docs
        ]

        return {
            "query": query,
            "vector_documents": vector_docs,
            "chunks": serialized_chunks,
            "graph_facts": unique_facts,
            "graph_triples": unique_facts,
            "entities_detected": detected_entities,
            "formatted_context": formatted_context,
        }

    @staticmethod
    def _format_prompt_context(
        vector_docs: list[Document],
        graph_facts: list[str],
    ) -> str:
        sections: list[str] = []

        if graph_facts:
            facts_block = "\n".join(f"- {fact}" for fact in graph_facts)
            sections.append(
                f"### RELATIONAL KNOWLEDGE GRAPH FACTS:\n{facts_block}"
            )

        if vector_docs:
            doc_chunks: list[str] = []
            for idx, doc in enumerate(vector_docs, 1):
                src = doc.metadata.get("source", "unknown")
                subj = doc.metadata.get("subject", "")
                header = f"[{src.upper()}" + (f" - {subj}" if subj else "") + "]"
                doc_chunks.append(
                    f"{idx}. {header}\n{doc.page_content.strip()}"
                )
            sections.append(
                "### RELEVANT DOCUMENT EXCERPTS:\n" + "\n\n".join(doc_chunks)
            )

        if not sections:
            return "No relevant past context or graph facts found."

        return "\n\n".join(sections)
