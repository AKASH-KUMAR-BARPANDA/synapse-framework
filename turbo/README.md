# synapse-turbo

Native Rust + PyO3 acceleration kernel for [`synapse-framework`](https://github.com/AKASH-KUMAR-BARPANDA/synapse-framework).

Install via the optional extra:

```bash
pip install "synapse-framework[turbo]"
```

Or build from source inside this repository:

```bash
maturin develop --release -m turbo/Cargo.toml
```

`synapse-turbo` exposes ABI-stable (`abi3-py310`) native engines with 100% behavioral parity to Synapse's pure-Python defaults:

- `TurboVectorIndex` & `cosine_top_k`: contiguous `f64` SIMD cosine similarity with pre-norm caching and deterministic heap top-k.
- `TurboChunker` & `sha256_prefix`: Unicode-scalar recursive text chunking with SHA-256 deterministic parent/chunk IDs.
- `TurboBM25Index`, `tokenize_lexical`, `bm25_scores`, & `rrf_fuse_indices`: high-throughput lexical tokenization, Okapi BM25, and Reciprocal Rank Fusion.
- `TurboGraph` & `extract_query_terms`: multi-hop BFS traversal, case-insensitive entity matching, and 3D payload extraction.

Control runtime selection with `SYNAPSE_TURBO=auto|0|1|require`.
