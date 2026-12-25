"""Hybrid vector and knowledge graph context retriever."""

from __future__ import annotations

import json
import math
import re
import threading
from collections import Counter
from typing import Any

from synapse.config import DEFAULT_TOP_K
from synapse.types import Document


def _get_turbo() -> Any | None:
    """Safely resolves the optional Rust accelerator module when available."""
    try:
        from synapse._accel import get_turbo

        return get_turbo()
    except ImportError:
        return None


def _tokenize_lexical_py(text: str) -> list[str]:
    """Pure-Python lexical tokenizer preserving compound IDs and their sub-parts."""
    tokens: list[str] = []
    for raw in re.findall(r"[a-z0-9]+(?:[_-][a-z0-9]+)*", (text or "").lower()):
        tokens.append(raw)
        if "_" in raw or "-" in raw:
            tokens.extend(part for part in re.split(r"[_-]+", raw) if part)
    return tokens


def _tokenize_lexical(text: str) -> list[str]:
    """Tokenizes text into lowercase terms while preserving compound IDs and their parts."""
    turbo = _get_turbo()
    if turbo is not None and hasattr(turbo, "tokenize_lexical"):
        try:
            return list(turbo.tokenize_lexical(text or ""))
        except (UnicodeEncodeError, ValueError):
            pass
    return _tokenize_lexical_py(text)


def _doc_dedup_key(doc: Document) -> str:
    """Builds a stable deduplication key for a Document."""
    chunk_id = doc.metadata.get("chunk_id")
    if chunk_id:
        return f"cid:{chunk_id}"
    meta_key = json.dumps(doc.metadata, sort_keys=True, default=str)
    return f"txt:{doc.page_content}\x00{meta_key}"


def _unwrap_in_memory_db(vector_store: Any) -> Any | None:
    """Returns underlying InMemoryDB instance when exposed by vector_store."""
    if vector_store is None:
        return None
    if isinstance(getattr(vector_store, "_entries", None), dict):
        return vector_store
    inner = getattr(vector_store, "database", None)
    if inner is not None and isinstance(getattr(inner, "_entries", None), dict):
        return inner
    return None


def _get_in_memory_docs(
    vector_store: Any,
    filter_dict: dict[str, Any] | None = None,
) -> list[Document]:
    """Extracts stored Documents from an InMemoryDB-backed vector store if exposed."""
    db = _unwrap_in_memory_db(vector_store)
    if db is None:
        return []
    entries = db._entries
    if not entries:
        return []

    lock = getattr(db, "_lock", None)
    if lock is not None:
        with lock:
            items = list(entries.values())
    else:
        items = list(entries.values())

    docs: list[Document] = []
    for item in items:
        doc = item[1] if isinstance(item, tuple) and len(item) >= 2 else None
        if doc is None or not hasattr(doc, "page_content") or not hasattr(doc, "metadata"):
            continue
        if filter_dict and not all(
            doc.metadata.get(kf) == vf for kf, vf in filter_dict.items()
        ):
            continue
        docs.append(doc)
    return docs


def _bm25_scores_from_term_freqs(
    query_tokens: list[str],
    doc_lengths: list[int],
    term_freqs: list[Counter[str]],
    k1: float = 1.5,
    b: float = 0.75,
) -> list[float]:
    num_docs = len(doc_lengths)
    if not query_tokens or num_docs == 0:
        return [0.0] * num_docs

    avgdl = sum(doc_lengths) / num_docs
    if avgdl == 0.0:
        return [0.0] * num_docs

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
    for dl, tf in zip(doc_lengths, term_freqs):
        score = 0.0
        for qt in query_tokens:
            freq = tf.get(qt, 0)
            if freq == 0 or qt not in idf_map:
                continue
            denom = freq + k1 * (1.0 - b + b * (dl / avgdl))
            score += idf_map[qt] * (freq * (k1 + 1.0)) / denom
        scores.append(score)
    return scores


def _bm25_scores(
    query: str,
    docs: list[Document],
    k1: float = 1.5,
    b: float = 0.75,
) -> list[float]:
    """Computes Okapi BM25 lexical relevance scores over `docs` for `query`."""
    if not query or not docs:
        return [0.0] * len(docs)

    turbo = _get_turbo()
    if turbo is not None and hasattr(turbo, "bm25_scores"):
        try:
            texts = [doc.page_content for doc in docs]
            return [float(s) for s in turbo.bm25_scores(query, texts, k1, b)]
        except (UnicodeEncodeError, ValueError):
            pass

    query_tokens = _tokenize_lexical_py(query)
    if not query_tokens:
        return [0.0] * len(docs)

    doc_tokens_list = [_tokenize_lexical_py(doc.page_content) for doc in docs]
    doc_lengths = [len(toks) for toks in doc_tokens_list]
    term_freqs = [Counter(toks) for toks in doc_tokens_list]
    return _bm25_scores_from_term_freqs(query_tokens, doc_lengths, term_freqs, k1=k1, b=b)


def _rank_rrf_from_bm25_scores(
    all_keys: list[str],
    all_docs: list[Document],
    dense_ranks: dict[str, int],
    bm25_scores: list[float],
    k: int,
    rrf_k: int = 60,
) -> list[Document]:
    bm25_nonzero = sorted(
        ((key, score) for key, score in zip(all_keys, bm25_scores) if score > 0.0),
        key=lambda item: item[1],
        reverse=True,
    )
    bm25_ranks: dict[str, int] = {
        key: rank for rank, (key, _) in enumerate(bm25_nonzero, 1)
    }

    fused: list[tuple[float, int, int, int]] = []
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
            fused.append((score, has_lexical, -idx, idx))

    fused.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    return [all_docs[idx] for _, _, _, idx in fused[:k]]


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

    turbo = _get_turbo()
    if turbo is not None and hasattr(turbo, "rrf_fuse_indices"):
        try:
            texts = [doc.page_content for doc in all_docs]
            dense_rank_list = [dense_ranks.get(key) for key in all_keys]
            indices = turbo.rrf_fuse_indices(query, texts, dense_rank_list, k, rrf_k)
            return [all_docs[int(i)] for i in indices]
        except (UnicodeEncodeError, ValueError):
            pass

    bm25_scores = _bm25_scores(query, all_docs)
    return _rank_rrf_from_bm25_scores(
        all_keys=all_keys,
        all_docs=all_docs,
        dense_ranks=dense_ranks,
        bm25_scores=bm25_scores,
        k=k,
        rrf_k=rrf_k,
    )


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
        self._cache_lock = threading.RLock()
        self._bm25_cache_state: tuple[int, int, int, int] | None = None
        self._turbo_bm25_index: Any | None = None
        self._cached_doc_keys: set[str] = set()
        self._py_bm25_terms: dict[str, tuple[int, Counter[str]]] = {}

    def _sync_memory_bm25_cache(
        self,
        db: Any,
        memory_docs: list[Document],
        turbo: Any | None,
    ) -> tuple[bool, Any | None]:
        """Maintains an incremental BM25 index/cache for unchanged InMemoryDB state."""
        mutation_seq = int(getattr(db, "_mutation_seq", -1))
        turbo_id = id(turbo) if turbo is not None else 0
        state = (id(db), len(db._entries), mutation_seq, turbo_id)

        with self._cache_lock:
            if mutation_seq >= 0 and self._bm25_cache_state == state:
                return (turbo is not None and self._turbo_bm25_index is not None), self._turbo_bm25_index

            # Build full-corpus doc key map from current DB entries
            lock = getattr(db, "_lock", None)
            if lock is not None:
                with lock:
                    all_entries = list(db._entries.values())
            else:
                all_entries = list(db._entries.values())

            corpus_keys: list[str] = []
            corpus_texts: list[str] = []
            for item in all_entries:
                doc = item[1] if isinstance(item, tuple) and len(item) >= 2 else None
                if doc is not None and hasattr(doc, "page_content") and hasattr(doc, "metadata"):
                    corpus_keys.append(_doc_dedup_key(doc))
                    corpus_texts.append(doc.page_content)

            self._cached_doc_keys = set(corpus_keys)
            if turbo is not None and hasattr(turbo, "TurboBM25Index"):
                try:
                    idx = turbo.TurboBM25Index(1.5, 0.75)
                    if corpus_keys:
                        idx.upsert_batch(corpus_keys, corpus_texts)
                    self._turbo_bm25_index = idx
                    self._py_bm25_terms = {}
                    self._bm25_cache_state = state
                    return True, idx
                except (UnicodeEncodeError, ValueError):
                    pass

            self._turbo_bm25_index = None
            py_terms: dict[str, tuple[int, Counter[str]]] = {}
            for key, text in zip(corpus_keys, corpus_texts):
                toks = _tokenize_lexical_py(text)
                py_terms[key] = (len(toks), Counter(toks))
            self._py_bm25_terms = py_terms
            self._bm25_cache_state = state
            return False, None

    def _rrf_fuse_cached(
        self,
        query: str,
        dense_docs: list[Document],
        memory_docs: list[Document],
        k: int,
        rrf_k: int = 60,
    ) -> list[Document]:
        if k <= 0:
            return []

        db = _unwrap_in_memory_db(self.vector_store)
        if db is None or not memory_docs:
            return _rrf_fuse(query, dense_docs, memory_docs, k=k, rrf_k=rrf_k)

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
        turbo = _get_turbo()
        use_turbo_index, turbo_idx = self._sync_memory_bm25_cache(db, memory_docs, turbo)

        if use_turbo_index and turbo_idx is not None and set(all_keys).issubset(self._cached_doc_keys):
            try:
                scores = [float(s) for s in turbo_idx.score_subset(query, all_keys)]
                return _rank_rrf_from_bm25_scores(
                    all_keys=all_keys,
                    all_docs=all_docs,
                    dense_ranks=dense_ranks,
                    bm25_scores=scores,
                    k=k,
                    rrf_k=rrf_k,
                )
            except (UnicodeEncodeError, ValueError):
                pass

        if turbo is not None and hasattr(turbo, "rrf_fuse_indices"):
            try:
                texts = [doc.page_content for doc in all_docs]
                dense_rank_list = [dense_ranks.get(key) for key in all_keys]
                indices = turbo.rrf_fuse_indices(query, texts, dense_rank_list, k, rrf_k)
                return [all_docs[int(i)] for i in indices]
            except (UnicodeEncodeError, ValueError):
                pass

        # Pure-Python incremental cached BM25 scoring when all keys are in cache
        with self._cache_lock:
            if set(all_keys).issubset(self._py_bm25_terms):
                q_tokens = _tokenize_lexical_py(query)
                doc_lengths = [self._py_bm25_terms[key][0] for key in all_keys]
                term_freqs = [self._py_bm25_terms[key][1] for key in all_keys]
                scores = _bm25_scores_from_term_freqs(q_tokens, doc_lengths, term_freqs)
                return _rank_rrf_from_bm25_scores(
                    all_keys=all_keys,
                    all_docs=all_docs,
                    dense_ranks=dense_ranks,
                    bm25_scores=scores,
                    k=k,
                    rrf_k=rrf_k,
                )

        return _rrf_fuse(query, dense_docs, memory_docs, k=k, rrf_k=rrf_k)

    def _extract_candidate_entities(self, query: str) -> list[str]:
        if not self.graph_store:
            return []

        if hasattr(self.graph_store, "match_entities"):
            raw = list(self.graph_store.match_entities(query))
        else:
            candidates: list[str] = []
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
                            candidates.append(node_map[gram])

                for match in re.findall(r"\b[A-Z][a-zA-Z0-9_.@-]+\b", query):
                    if match in nodes:
                        candidates.append(match)
                    elif match.lower() in node_map:
                        candidates.append(node_map[match.lower()])
            raw = candidates

        # Deduplicate case-insensitively while preserving capitalized surface forms
        deduped: list[str] = []
        seen_idx: dict[str, int] = {}
        for ent in raw:
            s_ent = str(ent)
            norm = s_ent.strip().lower()
            if not norm:
                continue
            if norm not in seen_idx:
                seen_idx[norm] = len(deduped)
                deduped.append(s_ent)
            else:
                prev_idx = seen_idx[norm]
                prev_val = deduped[prev_idx]
                if prev_val == prev_val.lower() and s_ent != s_ent.lower():
                    deduped[prev_idx] = s_ent
        return deduped

    def retrieve_context(
        self,
        query: str,
        k: int = DEFAULT_TOP_K,
        filter_dict: dict[str, Any] | None = None,
        max_hops: int = 2,
        max_graph_facts: int = 50,
    ) -> dict[str, Any]:
        """Retrieves matching vector chunks (BM25+RRF fused) and multi-hop graph facts."""
        vector_docs: list[Document] = []
        if self.vector_store is not None and k > 0:
            candidate_k = max(k * 3, 10)
            dense_docs: list[Document] = []
            try:
                dense_docs = self.vector_store.similarity_search(
                    query=query, k=candidate_k, filter_dict=filter_dict
                )
            except Exception:
                dense_docs = []

            memory_docs = _get_in_memory_docs(self.vector_store, filter_dict=filter_dict)
            vector_docs = self._rrf_fuse_cached(query, dense_docs, memory_docs, k=k)

        candidate_entities: list[str] = []
        detected_entities: list[str] = []
        graph_facts: list[str] = []
        seen_facts: set[str] = set()
        fact_limit = max(0, int(max_graph_facts))

        if self.graph_store is not None and fact_limit > 0:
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
                    if len(graph_facts) >= fact_limit:
                        break
                    remaining = fact_limit - len(graph_facts)
                    if use_neighborhood:
                        facts = self.graph_store.find_neighborhood(
                            entity, max_hops=max_hops, max_facts=remaining
                        )
                    else:
                        facts = self.graph_store.find_relation_for(entity)
                    if facts:
                        for fact in facts:
                            if fact not in seen_facts:
                                seen_facts.add(fact)
                                graph_facts.append(fact)
                                if len(graph_facts) >= fact_limit:
                                    break
                        detected_entities.append(entity)
                    elif not uses_generic_terms:
                        detected_entities.append(entity)
            except Exception:
                pass  # nosec B110

        formatted_context = self._format_prompt_context(
            vector_docs, graph_facts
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
            "graph_facts": graph_facts,
            "graph_triples": graph_facts,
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
