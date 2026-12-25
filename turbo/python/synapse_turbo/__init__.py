"""Native Rust/PyO3 acceleration module for ``synapse-framework[turbo]``."""

from __future__ import annotations

from .synapse_turbo import (
    TURBO_ABI_VERSION,
    TURBO_FEATURES,
    TurboBM25Index,
    TurboChunker,
    TurboGraph,
    TurboVectorIndex,
    __version__,
    bm25_scores,
    cosine_top_k,
    extract_query_terms,
    rrf_fuse_indices,
    sha256_prefix,
    tokenize_lexical,
)

__all__ = [
    "TURBO_ABI_VERSION",
    "TURBO_FEATURES",
    "TurboBM25Index",
    "TurboChunker",
    "TurboGraph",
    "TurboVectorIndex",
    "__version__",
    "bm25_scores",
    "cosine_top_k",
    "extract_query_terms",
    "rrf_fuse_indices",
    "sha256_prefix",
    "tokenize_lexical",
]
