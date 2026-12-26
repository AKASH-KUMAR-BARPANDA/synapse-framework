<p align="center">
  <img src="assets/logo.png" width="132" height="132" alt="Synapse Logo" style="border-radius: 26px; box-shadow: 0 16px 40px rgba(0,0,0,0.45);"/>
</p>

<h1 align="center">Synapse</h1>

<p align="center">
  <b>Modular Python Framework for Multi-MCP Tool Orchestration, Hybrid Vector + Knowledge Graph RAG, and Production AI Applications</b>
</p>

<p align="center">
  <a href="https://pypi.org/project/synapse-framework/"><img src="https://img.shields.io/pypi/v/synapse-framework.svg?color=3B82F6&label=PyPI%20v0.2.8" alt="PyPI version"/></a>
  <a href="https://pypi.org/project/synapse-framework/"><img src="https://img.shields.io/pypi/pyversions/synapse-framework.svg?color=0EA5E9" alt="Python Versions"/></a>
  <a href="https://github.com/AKASH-KUMAR-BARPANDA/synapse-framework/blob/main/LICENSE"><img src="https://img.shields.io/badge/License-MIT-gray.svg" alt="License: MIT"/></a>
  <a href="https://github.com/AKASH-KUMAR-BARPANDA/synapse-framework/actions"><img src="https://img.shields.io/badge/Tests-98%20Passed-10B981.svg" alt="Tests: 98 Passed"/></a>
  <a href="https://github.com/PyCQA/bandit"><img src="https://img.shields.io/badge/Security-Bandit%20Clean-10B981.svg" alt="Bandit Security"/></a>
  <a href="https://github.com/astral-sh/ruff"><img src="https://img.shields.io/badge/Linter-Ruff%20Clean-06B6D4.svg" alt="Ruff Clean"/></a>
</p>

<p align="center">
  <a href="#whats-new">What's New in 0.2.8</a> &bull;
  <a href="#architecture">Architecture</a> &bull;
  <a href="#installation">Installation</a> &bull;
  <a href="#turbo-engine">Python vs [turbo]</a> &bull;
  <a href="#benchmarks">Benchmarks</a> &bull;
  <a href="#examples">Examples</a> &bull;
  <a href="#inspector-ui">Workbench UI</a> &bull;
  <a href="#cli">CLI</a> &bull;
  <a href="#api-reference">API Reference</a> &bull;
  <a href="#verification">QA</a>
</p>

---

## Overview

**Synapse** is an open-source Python framework for shipping AI applications that combine **multi-step Model Context Protocol (MCP) tool calling**, **Dual-Channel Hybrid RAG (BM25 + dense vector similarity + multi-hop Knowledge Graphs)**, **SQLite WAL conversation memory**, and a built-in **Developer Workbench UI** (`/inspector`).

It gives you one cohesive runtime whether you are serving an interactive FastAPI/SSE backend, wiring external MCP servers into your agent, exposing Python tools to Claude Desktop / Cursor, or running offline local inference with Ollama alongside ChromaDB, Qdrant, PGVector, or NetworkX — with an optional Rust/PyO3 `[turbo]` accelerator delivering up to **194.9x faster** vector search and **39.6x faster** BM25 scoring at **100% output parity**.

---

<a id="whats-new"></a>
## What's New & Architecture Changes in `v0.2.8`

> **Release `v0.2.8`**: Eliminates version drift by single-sourcing `APP_VERSION` (`synapse/config.py`) across `synapse.__version__`, `BaseApp.version`, `pyproject.toml`, and `uv.lock`, building directly on the slim pure-Python core, security hardening, and optional Rust `[turbo]` accelerator overhaul.

### 1. Lean Pure-Python Core (`138 -> 36` Packages, `562.4 -> 41.0 MB`, `0` Base CVEs)

Base `synapse-framework` has been completely de-bloated to run out of the box on a minimal, zero-CVE pure-Python dependency graph (`fastapi`, `httpx`, `mcp`, `networkx`, `pydantic`, `python-multipart`, `pyyaml`, `uvicorn`) without forcing `matplotlib`, `langchain`, `langchain-core`, `langchain-community`, `langchain-ollama`, `chromadb`, `fastembed`, or `google-*` SDKs:

| Footprint Metric | Pre-v0.2.7 Legacy Base | `v0.2.8` Lean Core | Change |
| :--- | ---: | ---: | ---: |
| **Direct Dependencies** | `18` | `8` | **-56%** |
| **Total Installed Packages** | `138` | `36` | **-74%** |
| **`site-packages` Disk Usage** | `562.4 MB` | `41.0 MB` | **-93%** |
| **`pip-audit` Known CVEs** | `111` | `0` | **0 Base CVEs** |

Key architectural changes enabling the slim core:
- **`synapse/types.py`**: Lightweight pure-Python `Document` dataclass and `Embeddings` ABC (`embed_documents`, `embed_query`, async `aembed_*` via `asyncio.to_thread`) that transparently use `langchain_core` when installed and operate with zero LangChain weight otherwise.
- **`_PureRecursiveTextSplitter`** (`synapse/rag/chunker.py`): Zero-dependency recursive character splitter matching LangChain separator semantics without requiring `langchain-text-splitters`.
- **`PurePythonHashEmbeddings`** (`synapse/embeddings/base.py`): Built-in deterministic SHA-256 token + character-trigram feature hashing (`dim=384` default) so `InMemoryDB` and `HybridRAGEngine` run immediately with zero model downloads or ONNX runtimes.
- **PEP 562 Lazy Imports**: `synapse/__init__.py` (`__getattr__` over `_LAZY_SUBMODULES` and `BaseApp`) and `synapse/export/__init__.py` defer heavy submodules until accessed, alongside lazy optional driver imports in database, graph, embedding, OAuth, PDF, and telemetry adapters.
- **Optional Rust `[turbo]` Wheel (`815 KB`)**: Native PyO3 (`abi3-py310`) + Rayon accelerator with zero `unsafe` blocks (`synapse-turbo`), selected transparently via `synapse/_accel.py`.

### 2. Security Hardening

- **Default Loopback CORS** (`synapse/app.py`, `synapse/config.py`): Defaults to `DEFAULT_CORS_ORIGINS` (`localhost` / `127.0.0.1`) + `DEFAULT_CORS_ORIGIN_REGEX` with `allow_credentials=False` unless explicit non-wildcard `cors_origins` are configured.
- **Route-Wide `auth_deps` Enforcement**: `_require_api_key` (constant-time `hmac.compare_digest` over `X-API-Key` or `Authorization: Bearer`) protects every data, sync, auth, export, and preview route (`/chat`, `/sessions*`, `/connectors*`, `/sync/*`, `/auth/*`, `/graph/*`, `/mcp/export`, `/info`, `/skills`, `/resources`, `/preview/*`).
- **Sandboxed `/preview/{file_path}`**: Path-jailed to `app_ref.data_dir.resolve()`, restricted to an extension allowlist, and serves active content (`.html`, `.htm`, `.svg`, `.js`) with `Content-Security-Policy: sandbox; default-src 'none'`, `X-Content-Type-Options: nosniff`, and `Content-Disposition: attachment`.
- **SSRF DNS + `httpcore` IP Pinning** (`synapse/connectors/web_fetch.py`): Fail-closed async DNS validation (`_validate_url_async`), private/loopback/link-local/multicast/reserved IP blocking (`_is_blocked_ip`), `_PinnedSSRFNetworkBackend` defeating DNS-rebinding TOCTOU, `trust_env=False`, and `2 MiB` streaming byte limits.
- **Sanitized `stdio` Subprocess Env Allowlist** (`synapse/connectors/mcp_wrapper.py`): Child MCP processes inherit only `_SAFE_SUBPROCESS_ENV_KEYS` (`PATH`, `HOME`, `VIRTUAL_ENV`, `SSL_CERT_FILE`, etc.) plus explicit connector `env`, preventing accidental leaks of host API keys and cloud secrets.
- **`0o600` OAuth Secret Writes & Upload Caps** (`synapse/oauth/google.py`, `synapse/app.py`): `_write_secret_file` atomically writes OAuth tokens/credentials via `os.open(..., 0o600)` + `os.replace`, while `/auth/gmail/upload-credentials` enforces a streaming `256 KiB` (`DEFAULT_MAX_UPLOAD_BYTES`) HTTP `413` limit.
- **XSS-Safe & SRI-Verified `GraphExporter`** (`synapse/storage/graph_exporter.py`): `_safe_json_for_html` escapes `<`, `>`, `&`, `\u2028`, and `\u2029` to `\u003c` etc. inside inline `<script>` blocks, pins CDN Three.js / ForceGraph / SpriteText scripts with `sha384` Subresource Integrity tags, and falls back to an offline 2D canvas renderer when offline.

### 3. Concurrency, Reliability & Built-in Connectors

- **SQLite WAL Persistence**: `BaseApp._init_session_db()` enables `PRAGMA journal_mode=WAL;` and `PRAGMA synchronous=NORMAL;` for concurrent read/write safety, and `session_memory=False` skips creating `sessions.db` altogether.
- **Non-Blocking Async Offloading**: CPU-heavy and I/O-bound paths (`HybridRAGEngine.retrieve_context`, vector upserts, graph saves, `FilesystemConnector`, `MCPExporter` tool/RAG/graph execution, and Gmail OAuth login with `120s` timeout) run in `asyncio.to_thread` worker threads.
- **NetworkX `3.2+` Compatibility & Parallel Relations** (`synapse/graph/networkx_store.py`): `_node_link_kwargs` selects `link="links"` on NetworkX `3.2–3.3` and `edges="links"` on `3.4+`; parallel edge relations (`relations` lists and `nx.MultiDiGraph`) are preserved across queries and exports, with atomic `os.fsync` + `os.replace` saves.
- **MCP `isError` & Session Resilience** (`synapse/connectors/mcp_wrapper.py`): Checks upstream `getattr(result, "isError", False)` on `call_tool` responses so tool failures return structured errors instead of polluting RAG indexes; maintains persistent per-loop `AsyncExitStack` sessions across `stdio`, `sse`, and `streamable-http` with automatic tool-name deduplication.
- **Built-in Safe Connectors & Redesigned Workbench UI**: Includes `FilesystemConnector` (canonical path-jailed, symlink-safe `list_files`, `read_file`, `search_files`), `WebFetchConnector`, and the dark-graphite 3-column `/inspector` IDE workbench.

---

<a id="architecture"></a>
## Architecture

### Core Runtime & Multi-MCP Pipeline

```mermaid
flowchart TB
    subgraph Clients ["Clients & Agent Hosts"]
        UI["Developer Workbench UI (/inspector)"]
        SSE["REST / SSE Clients (POST /chat)"]
        IDE["Claude Desktop / Cursor (MCP stdio | sse | streamable-http)"]
    end

    subgraph Core ["Synapse Core (BaseApp / FastAPI)"]
        Auth["Auth & Session Middleware (X-API-Key + WAL SQLite /sessions)"]
        Loop["Multi-Step Agent Loop (Tool Routing, Dedup, SSE Stream)"]
        Sync["Background Sync & Incremental Resource Indexing"]
        Telemetry["MLflow Experiment & Latency Tracker"]
    end

    subgraph RAG ["Dual-Channel Hybrid RAG Engine"]
        Vec["Vector Channel (Dense Cosine + Lexical BM25 RRF)"]
        KG["Knowledge Graph Channel (Multi-Hop BFS + Entity Extraction)"]
        Emb["PurePythonHashEmbeddings / FastEmbed / Custom"]
    end

    subgraph Providers ["Pluggable Models"]
        OLL["Ollama (Local / Open-Weights)"]
        GEM["Google Gemini (x-goog-api-key + Native Tools)"]
        OAI["OpenAI / Compatible APIs (vLLM, Groq, Together)"]
    end

    subgraph Tools ["MCP & Connector Ecosystem"]
        Custom["makeconnectors() (Typed Functions + Schema Gen)"]
        BuiltIn["FilesystemConnector & WebFetchConnector"]
        ExtMCP["MCPConnector (stdio | sse | streamable-http)"]
        OAuth["OAuth Connectors (Gmail, Notion, Google Photos)"]
    end

    UI --> Auth
    SSE --> Auth
    Auth --> Loop
    IDE <-->|MCPExporter| Custom
    Loop <--> Providers
    Loop <--> RAG
    Loop <--> Tools
    Sync --> RAG
    Vec --- Emb
    Core --> Telemetry
```

### Transparent Acceleration Dispatcher (`synapse/_accel.py`)

`synapse/_accel.py` checks `SYNAPSE_TURBO` (`auto`, `0`, or `1`) and validates `TURBO_ABI_VERSION == 1` once per process, transparently routing hot engines to either the pure-Python baseline or the Rust `synapse_turbo` extension with **100% behavioral parity**:

```mermaid
flowchart LR
    Callers["Synapse Public APIs"] --> InMem["InMemoryDB"]
    Callers --> Chunker["DocumentChunker"]
    Callers --> Hybrid["HybridRAGEngine"]
    Callers --> Graph["NetworkXGraph"]

    InMem --> Accel
    Chunker --> Accel
    Hybrid --> Accel
    Graph --> Accel

    Accel{"synapse/_accel.py :: get_turbo()<br/>SYNAPSE_TURBO = auto | 0 | 1<br/>ABI Check == 1"}

    Accel -->|"SYNAPSE_TURBO=0 or wheel absent"| PyPath["Pure-Python Engines<br/>(heapq cosine, _PureRecursiveTextSplitter,<br/>Counter BM25 + RRF, NetworkX DiGraph/MultiDiGraph)"]
    Accel -->|"SYNAPSE_TURBO=1 or auto + wheel present"| RustPath["Rust synapse_turbo (PyO3 + Rayon)<br/>(TurboVectorIndex, TurboChunker,<br/>bm25_scores / rrf_fuse_indices / TurboBM25Index, TurboGraph)"]
```

---

<a id="installation"></a>
## Installation

Synapse `v0.2.8` ships a slim pure-Python core (`36` total distributions / `41.0 MB` `site-packages`, **0 CVEs** in `pip-audit`) powered by `fastapi`, `httpx`, `mcp`, `networkx`, `pydantic`, `python-multipart`, `pyyaml`, and `uvicorn` — with zero heavy ML, database, or cloud SDKs installed unless requested:

```bash
pip install synapse-framework
```

Or with `uv`:

```bash
uv add synapse-framework
```

> Out of the box, the bare base install runs `BaseApp`, `InMemoryDB`, `PurePythonHashEmbeddings`, `_PureRecursiveTextSplitter`, `HybridRAGEngine`, `NetworkXGraph`, `FilesystemConnector`, `WebFetchConnector`, and `MCPExporter` with zero optional extras.

### Optional Extras

| Extra | Install Command | Adds |
| :--- | :--- | :--- |
| `[turbo]` | `pip install "synapse-framework[turbo]"` | Native Rust + PyO3 (`abi3-py310`) vector, chunker, BM25/RRF, and graph accelerator |
| `[chroma]` | `pip install "synapse-framework[chroma]"` | Persistent `ChromaDB` vector storage (`chromadb`, `langchain-chroma`) |
| `[fastembed]` | `pip install "synapse-framework[fastembed]"` | Local ONNX embeddings (`fastembed`) |
| `[google]` | `pip install "synapse-framework[google]"` | `GmailConnector`, `GooglePhotosConnector`, and Google OAuth 2.0 |
| `[qdrant]` | `pip install "synapse-framework[qdrant]"` | Qdrant vector database client (`qdrant-client`) |
| `[pgvector]` | `pip install "synapse-framework[pgvector]"` | PostgreSQL + `pgvector` backend (`psycopg2-binary`, `sqlalchemy`) |
| `[neo4j]` | `pip install "synapse-framework[neo4j]"` | Neo4j graph database driver (`neo4j`) |
| `[pdf]` | `pip install "synapse-framework[pdf]"` | PDF ingestion in `Resource` (`pypdf`) |
| `[mlflow]` | `pip install "synapse-framework[mlflow]"` | Experiment tracking & RAG evaluation (`mlflow`) |
| `[langchain]` | `pip install "synapse-framework[langchain]"` | LangChain interoperability packages |
| `[all]` | `pip install "synapse-framework[all]"` | All Python integrations (`chroma`, `fastembed`, `google`, `qdrant`, `pgvector`, `neo4j`, `pdf`, `mlflow`, `langchain`) |

---

<a id="turbo-engine"></a>
## Pure-Python `synapse-framework` vs Rust `synapse-framework[turbo]`

Choosing between the pure-Python core and `[turbo]` requires **zero code changes** in application logic — every wrapper falls back cleanly when `synapse-turbo` is absent or disabled:

| Aspect | Pure Python (`synapse-framework`) | Rust Accelerated (`synapse-framework[turbo]`) |
| :--- | :--- | :--- |
| **Install Footprint** | `36` pkgs, `41.0 MB`, **0 CVEs** | Adds `synapse-turbo` (`815 KB` `abi3-py310` wheel, zero `unsafe` blocks) |
| **Build / Platform Constraints** | Pure Python everywhere (no native binaries) | Prebuilt `abi3` wheels (or Rust toolchain for source builds) |
| **Best Workload Fit** | Small in-memory stores (`<500` items), external DBs (Chroma, Qdrant, PGVector, Neo4j), tight serverless packages | High-QPS `InMemoryDB` cosine search (`1k–25k+`), large `HybridRAGEngine` corpora, batch ingestion (`chunk_batch`), multi-hop `NetworkXGraph` / `TurboGraph` traversal |
| **Direct Batch / Rust APIs** | Uses pure-Python wrappers transparently | Exposes `TurboVectorIndex`, `TurboChunker.chunk_batch`, `TurboBM25Index`, and `TurboGraph` for zero-sync overhead |

### Runtime Control (`SYNAPSE_TURBO`)

Control acceleration via the `SYNAPSE_TURBO` environment variable and inspect active diagnostics via `synapse doctor`, `GET /health`, `GET /info`, or `synapse._accel.accel_status()`:

| `SYNAPSE_TURBO` Value | Behavior |
| :--- | :--- |
| `auto` *(default)* | Uses `synapse_turbo` automatically when installed (`backend: "rust"`), otherwise falls back cleanly to pure Python (`backend: "python"`) |
| `0` / `false` / `off` | Forces pure-Python execution (`get_turbo()` returns `None`) |
| `1` / `true` / `require` | Requires `synapse_turbo` (`ImportError` with install hint if missing or ABI-mismatched) |

```python
from synapse._accel import accel_status, has_turbo

print(has_turbo())       # True when Rust extension is active
print(accel_status())    # {'available': True, 'enabled': True, 'backend': 'rust', 'version': '0.1.0', ...}
```

### Calling Direct Turbo Primitives for Batch Ingestion & Sub-Millisecond Graph Lookups

The transparent Python wrappers (`InMemoryDB`, `DocumentChunker`, `HybridRAGEngine`, `NetworkXGraph`) automatically accelerate hot operations while preserving full Python compatibility (including dict metadata lookups and external mutations to `NetworkXGraph.graph`). For peak throughput on high-frequency hot paths, you can call the underlying Rust objects directly:

```python
import synapse_turbo

# 1. Batch chunk thousands of documents in parallel across CPU cores (~248k docs/s)
chunker = synapse_turbo.TurboChunker(chunk_size=280, chunk_overlap=30)
batch_records = chunker.chunk_batch([
    (doc_text, "clinical_notes", f"doc_{i}") for i, doc_text in enumerate(corpus)
])

# 2. Sub-millisecond graph lookups & 3D payload extraction without Python edge-sync checks
tg = synapse_turbo.TurboGraph()
tg.add_edges_batch([("api-gateway", "CALLS", "auth-svc"), ("auth-svc", "READS", "redis-0")])
facts = tg.find_neighborhood("api-gateway", max_hops=4, max_facts=2000)
```

---

<a id="benchmarks"></a>
## Multi-Domain Python vs `[turbo]` Benchmarks

All benchmarks run isolated subprocesses (`SYNAPSE_TURBO=0` vs `SYNAPSE_TURBO=1`) via [benchmarks/benchmark_turbo_vs_python.py](benchmarks/benchmark_turbo_vs_python.py), strictly asserting **100% functional parity** across **19/19 suites** (`max_score_diff: 0.0 <= 1e-9`) before writing [benchmarks/results.json](benchmarks/results.json) and rendering both dark-theme overview and scaling charts.

### Multi-Domain Overview & Package Footprint

<p align="center">
  <img src="assets/turbo_benchmarks_overview.png" width="100%" alt="Synapse v0.2.8 Rust [turbo] vs Pure Python Multi-Domain Benchmarks"/>
</p>

### Scaling Curves Across All 4 Core Engines

<p align="center">
  <img src="assets/turbo_scaling_curves.png" width="100%" alt="Synapse v0.2.8 Scaling Curves Across Vector, Hybrid RAG, Chunking, and Knowledge Graph Engines"/>
</p>

### Test Environment, Parity Verification & Reproducibility

- **Hardware & OS**: `Apple M1` (`8` cores), `8.0 GB` RAM, `macOS 27.3 (arm64)`
- **Runtime & Packages**: Python `3.13.15`, `synapse-framework 0.2.8`, `synapse_turbo 0.1.0` (`TURBO_ABI_VERSION=1`, features: `vector`, `chunker`, `bm25`, `rrf`, `graph`)
- **Output Parity (`parity_all_passed: true`)**: **19 / 19** benchmark suites verified identical before timing — `max_score_diff: 0.0 <= 1e-9` across all Domain 1 cosine and Domain 2 BM25 scores, plus exact equality of top-k IDs/ranks, chunk text/indices/SHA-256 IDs, ordered graph facts, 3D node/link payloads, and E2E `formatted_context`.
- **Reproduce Locally**:

```bash
# Run full 5-domain benchmark suite (parity checks + JSON + PNG charts)
python benchmarks/benchmark_turbo_vs_python.py

# Regenerate plots from existing benchmarks/results.json
python benchmarks/benchmark_turbo_vs_python.py --plot-only
```

---

### Domain 1 — FinTech Vector Search (`InMemoryDB`, `384d`, `k=10`)

Dense similarity search over `1,000 -> 25,000` 384-dimensional FinTech embeddings (`79.90x–194.89x` search speedup via Rayon SIMD dot-products in `TurboVectorIndex`):

| Operation / Scale | Pure Py `p50` (`p95`) | Pure Py Tput | `[turbo]` `p50` (`p95`) | `[turbo]` Tput | Speedup |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `similarity_search` (`1,000`) | `12.36 ms` (`12.66`) | `80.9 q/s` | `0.15 ms` (`0.16`) | `6,463.8 q/s` | **79.9x** |
| `similarity_search` (`5,000`) | `61.82 ms` (`62.41`) | `16.2 q/s` | `0.34 ms` (`0.42`) | `2,947.7 q/s` | **182.2x** |
| `similarity_search` (`10,000`) | `124.40 ms` (`124.91`) | `8.0 q/s` | `0.65 ms` (`0.77`) | `1,542.8 q/s` | **191.9x** |
| `similarity_search` (`25,000`) | `309.72 ms` (`313.51`) | `3.2 q/s` | `1.59 ms` (`2.09`) | `629.2 q/s` | **194.9x** |
| `add_documents` (`1k` / `5k` / `10k` / `25k`) | `19.22` / `102.50` / `210.76` / `558.78 ms` | `44.7k–52.0k vecs/s` | `18.77` / `103.09` / `215.37` / `558.68 ms` | `44.7k–53.3k vecs/s` | **0.98x–1.02x** |
| `upsert_batch_1000` (warm `1k` / `5k` / `10k` / `25k`) | `18.58` / `18.45` / `18.64` / `18.85 ms` | `53,060–54,192 vecs/s` | `22.09` / `22.14` / `22.39` / `22.71 ms` | `44,033–45,276 vecs/s` | **0.83x–0.84x** |

> **Engineering Note (`upsert_batch` sync at `0.83x`)**: On warm `upsert_batch_1000` (`5k`, `10k`, and `25k` indices), `[turbo]` measures **0.83x** (`22.14–22.71 ms` vs `18.45–18.85 ms`) because `InMemoryDB` updates both its Python `self._entries` dictionary (for O(1) metadata access) and the mirrored `TurboVectorIndex` slot table during writes. This minor write sync cost pays off heavily on reads (`194.9x` at 25k vectors).

---

### Domain 2 — SRE & Cloud Incident Hybrid RAG (`500 -> 10k` Chunks, `k=10`, `384d`)

Lexical Okapi BM25 over incident error codes (`ERR_REDIS_OOM_8842`, cluster IDs) fused with dense similarity via Reciprocal Rank Fusion (`_bm25_scores`, `_rrf_fuse`, and cached `HybridRAGEngine.retrieve_context` backed by `TurboBM25Index`):

| Chunks | Metric | Pure Py `p50` (`p95`) | `[turbo]` `p50` (`p95`) | `[turbo]` Tput | Speedup |
| ---: | :--- | ---: | ---: | ---: | ---: |
| `500` | `_bm25_scores` (stateless) | `4.65 ms` (`4.74`) | `0.23 ms` (`0.30`) | `2.13M chunks/s` | **19.83x** |
| `2,000` | `_bm25_scores` (stateless) | `18.89 ms` (`19.14`) | `0.60 ms` (`0.65`) | `3.33M chunks/s` | **31.48x** |
| `5,000` | `_bm25_scores` (stateless) | `48.36 ms` (`48.50`) | `1.24 ms` (`1.39`) | `4.04M chunks/s` | **39.08x** |
| `10,000` | `_bm25_scores` (stateless) | `98.19 ms` (`117.27`) | `2.48 ms` (`2.82`) | `4.03M chunks/s` | **39.55x** |
| `500` | `_rrf_fuse` (stateless) | `5.03 ms` (`5.13`) | `0.35 ms` (`0.40`) | `2,858.8 q/s` | **14.39x** |
| `2,000` | `_rrf_fuse` (stateless) | `20.28 ms` (`20.51`) | `1.01 ms` (`1.05`) | `989.3 q/s` | **20.07x** |
| `5,000` | `_rrf_fuse` (stateless) | `52.35 ms` (`55.04`) | `2.40 ms` (`2.67`) | `416.4 q/s` | **21.80x** |
| `10,000` | `_rrf_fuse` (stateless) | `106.94 ms` (`148.83`) | `4.92 ms` (`5.44`) | `203.3 q/s` | **21.74x** |
| `500` | `retrieve_context` (cached) | `7.89 ms` (`8.03`) | `0.75 ms` (`0.86`) | `1,334.9 q/s` | **10.53x** |
| `2,000` | `retrieve_context` (cached) | `31.76 ms` (`31.92`) | `3.08 ms` (`3.63`) | `324.5 q/s` | **10.31x** |
| `5,000` | `retrieve_context` (cached) | `80.66 ms` (`81.97`) | `8.40 ms` (`8.58`) | `119.0 q/s` | **9.60x** |
| `10,000` | `retrieve_context` (cached) | `160.07 ms` (`161.23`) | `17.24 ms` (`17.63`) | `58.0 q/s` | **9.29x** |

> **Technical Analysis**: Stateless BM25 scoring scales up to **39.55x** (`4.03M–4.04M chunks/s` at 5k–10k chunks) and stateless RRF fusion reaches **21.80x**. End-to-end cached `retrieve_context` achieves **9.29x–10.53x** acceleration (`160.07 ms -> 17.24 ms` at 10k chunks) because Python object serialization (`serialized_chunks` dicts and `Document` deduplication) accounts for the remaining fixed floor.

---

### Domain 3 — Clinical & Code Document Chunking (`DocumentChunker(280, 30)`)

Recursive splitting + deterministic SHA-256 `chunk_id` generation across `100`, `500`, and `1,000` mixed Markdown/Unicode/JSON clinical & code documents plus a single `1 MiB` (`1,062,099` bytes / `5,160` chunks) payload:

| Workload | Pure Py `p50` (`p95`) | `[turbo]` Wrapper `p50` (`p95`) | `[turbo]` Batch/Direct `p50` (`p95`) | Direct/Batch Tput | Speedup (`Wrap` / `Batch`) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `100` docs (`700` chunks) | `3.63 ms` (`3.87`) | `1.99 ms` (`2.16`) | `0.47 ms` (`0.61`) | `212,371 docs/s` | **1.83x** / **7.71x** |
| `500` docs (`3,500` chunks) | `18.72 ms` (`19.11`) | `10.61 ms` (`10.87`) | `2.01 ms` (`2.49`) | `248,334 docs/s` | **1.76x** / **9.30x** |
| `1,000` docs (`7,000` chunks) | `37.62 ms` (`38.25`) | `21.08 ms` (`21.40`) | `4.21 ms` (`4.49`) | `237,288 docs/s` | **1.78x** / **8.93x** |
| Single `1 MiB` (`1,062,099 B`, `5,160` chunks) | `27.68 ms` (`28.16`) | `15.79 ms` (`16.04`) | `7.33 ms` (`7.91`) | `138.15 MB/s` | **1.75x** / **3.78x** |

> **Technical Analysis**: Calling `DocumentChunker.chunk_text` in a Python loop improves **1.75x–1.83x** via Rust recursive splitting and `sha256_prefix`, bounded mainly by allocating `Document` objects in Python per chunk. Calling `TurboChunker.chunk_batch` amortizes the FFI boundary and executes across threads with Rayon, hitting **7.71x–9.30x** speedup and up to **248,334 docs/s** (`138.15 MB/s` on single `1 MiB` `chunk_text_records`).

---

### Domain 4 — Microservice Topology Knowledge Graph (`4` Edges/Node)

Graph traversal and 3D WebGL payload construction across `1,000 / 4,000`, `5,000 / 20,000`, and `10,000 / 40,000` nodes/edges:

| Nodes / Edges | Operation | Pure Py `p50` | Wrapper `[turbo]` `p50` | Direct `TurboGraph` `p50` (`p95`) | Direct Tput | Speedup (`Wrap` / `Direct`) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| `1k / 4k` | `find_relation_for` | `0.0059 ms` | `0.1018 ms` | `0.0014 ms` (`0.0033`) | `706,220 ops/s` | `0.06x` / **4.21x** |
| `1k / 4k` | `find_neighborhood(3, 50)` | `0.0476 ms` | `0.1117 ms` | `0.0124 ms` (`0.0186`) | `80,808 ops/s` | `0.43x` / **3.84x** |
| `1k / 4k` | `find_neighborhood(4, 2000)` | `1.8424 ms` | `0.4937 ms` | `0.4059 ms` (`0.4448`) | `2,464 ops/s` | **3.73x** / **4.54x** |
| `1k / 4k` | `get_3d_payload` | `2.5796 ms` | `2.5177 ms` | `0.6740 ms` (`0.8371`) | `1,484 payloads/s` | `1.02x` / **3.83x** |
| `5k / 20k` | `find_relation_for` | `0.0060 ms` | `0.5137 ms` | `0.0015 ms` (`0.0056`) | `685,878 ops/s` | `0.01x` / **4.00x** |
| `5k / 20k` | `find_neighborhood(3, 50)` | `0.0490 ms` | `0.5307 ms` | `0.0125 ms` (`0.0204`) | `79,732 ops/s` | `0.09x` / **3.92x** |
| `5k / 20k` | `find_neighborhood(4, 2000)` | `1.9687 ms` | `0.9859 ms` | `0.5104 ms` (`0.6490`) | `1,959 ops/s` | **2.00x** / **3.86x** |
| `5k / 20k` | `get_3d_payload` | `14.9459 ms` | `15.4172 ms` | `4.5725 ms` (`4.8116`) | `219 payloads/s` | `0.97x` / **3.27x** |
| `10k / 40k` | `find_relation_for` | `0.0059 ms` | `1.0216 ms` | `0.0014 ms` (`0.0041`) | `727,267 ops/s` | `0.01x` / **4.21x** |
| `10k / 40k` | `find_neighborhood(3, 50)` | `0.0478 ms` | `1.0385 ms` | `0.0120 ms` (`0.0216`) | `83,480 ops/s` | `0.05x` / **3.98x** |
| `10k / 40k` | `find_neighborhood(4, 2000)` | `2.1229 ms` | `1.5442 ms` | `0.4705 ms` (`0.5914`) | `2,125 ops/s` | **1.37x** / **4.51x** |
| `10k / 40k` | `get_3d_payload` | `33.5289 ms` | `33.7050 ms` | `10.3398 ms` (`10.9070`) | `97 payloads/s` | `0.99x` / **3.24x** |

> **Wrapper Sync vs Direct `TurboGraph` Trade-off**: Because callers can mutate `NetworkXGraph.graph` directly outside `add_relation()`, `NetworkXGraph._ensure_turbo_synced()` runs `_sync_indices_if_mutated(check_edges=True)` on every wrapper lookup. On sub-millisecond `find_relation_for` (`~0.006 ms` pure Python) and `3-hop, cap=50` queries, that edge-count consistency check adds `0.10–1.02 ms` (`0.01x–0.43x`), while deeper `find_neighborhood(4, 2000)` traversals still win **1.37x–3.73x** through the wrapper. Using `TurboGraph` directly removes the consistency scan and delivers **3.24x–4.54x** speedups (`0.0014 ms` / up to `727,267 ops/s` on `find_relation_for`).

---

### Domain 5 — Multi-Domain E2E Retrieval Scenarios

Full context assembly pipeline (`DocumentChunker(280, 30)` + `InMemoryDB.upsert` + `HybridRAGEngine.retrieve_context` with `k=10` and `3`-hop BFS over `627` chunks and `1,506` nodes / `6,005` edges):

| Scenario | Full Turn (`chunk+upsert+retrieve`) Py `p50` (`p95`) | Full Turn `[turbo]` `p50` (`p95`) | Full Turn Speedup | Warm `retrieve_context` Py `p50` (`p95`) | Warm `[turbo]` `p50` (`p95`) | Warm Speedup |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **SRE Incident Triage** | `14.96 ms` (`15.02`) | `2.97 ms` (`3.21`) | **5.04x** | `10.14 ms` (`10.29`) | `1.43 ms` (`1.59`) | **7.10x** |
| **Legal Clause Audit** | `13.89 ms` (`14.10`) | `2.80 ms` (`2.97`) | **4.96x** | `9.51 ms` (`9.66`) | `1.34 ms` (`1.65`) | **7.09x** |
| **E-Commerce Catalog Search** | `14.90 ms` (`15.06`) | `2.91 ms` (`3.10`) | **5.13x** | `9.85 ms` (`10.20`) | `1.42 ms` (`1.55`) | **6.95x** |
| **Clinical Paper QA** | `14.95 ms` (`15.03`) | `3.14 ms` (`3.53`) | **4.75x** | `9.47 ms` (`9.71`) | `1.59 ms` (`1.78`) | **5.95x** |

---

<a id="examples"></a>
## Examples

### 1. 10-Line Assistant with Custom Python Tools

Turn any typed Python function into a schema-validated MCP tool and launch the REST API + Web Inspector:

```python
from synapse import BaseApp
from synapse.connectors import makeconnectors
from synapse.models import ollama

def get_market_quote(ticker: str) -> dict:
    """Fetches real-time price and trading volume for a stock ticker."""
    return {"ticker": ticker.upper(), "price": 182.45, "volume": "54.2M", "currency": "USD"}

market = makeconnectors(
    name="market_data",
    description="Real-time market quote tools",
    tools=get_market_quote,
)

app = BaseApp(
    name="MarketAssistant",
    model=ollama(model="qwen2.5:0.5b"),
    connectors=[market],
)

if __name__ == "__main__":
    app.run(port=8000)
```

Query the SSE chat stream directly:

```bash
curl -N -X POST http://127.0.0.1:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"message": "What is the current quote for AAPL?", "session_id": "desk-1"}'
```

---

### 2. Workspace File & Web Research Agent (Sessions + API Auth)

Combine the built-in path-sandboxed `FilesystemConnector` and SSRF-protected `WebFetchConnector` with SQLite conversation persistence and API-key protection:

```python
from synapse import BaseApp
from synapse.connectors import FilesystemConnector, WebFetchConnector
from synapse.database import chromadb
from synapse.graph import networkx
from synapse.models import openai

app = BaseApp(
    name="ResearchWorkbench",
    model=openai(api_key="sk-...", model="gpt-4o-mini"),
    connectors=[
        FilesystemConnector(root_dir="./workspace", allowed_extensions=[".md", ".py", ".json"]),
        WebFetchConnector(timeout=15.0, max_chars=20000),
    ],
    vector_store=chromadb(path="./data/chroma", embedding="bge-small"),
    graph_store=networkx("./data/graph.json"),
    data_dir="./data",
    session_memory=True,
    max_tool_steps=4,
    api_key="dev-secret-key",
    cors_origins=["http://localhost:3000"],
)

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8000)
```

---

### 3. Hybrid BM25 + Vector + Multi-Hop Knowledge Graph RAG

Pair incremental `Resource` document loading (`.md`, `.txt`, `.csv`, `.json`, `.pdf`) with a directed property graph (`max_hops=2`) so queries resolve both unstructured documents and relational dependencies:

```python
from synapse import BaseApp
from synapse.database import chromadb
from synapse.graph import networkx
from synapse.models import ollama
from synapse.rag import HybridRAGEngine
from synapse.resource import Resource
from synapse.storage import vectorStorage

# 1. Ingest Markdown / CSV / JSON documents incrementally (content-hash deduplicated)
docs = Resource(name="infra_runbooks", strict=True)
docs.add(["docs/payment_service.md", "docs/redis_cluster.md"])

# 2. Configure Vector + Graph backends
vector_store = vectorStorage(database=chromadb(path="./data/chroma", embedding="minilm"))
graph_store = networkx("./data/infra_graph.json")

graph_store.add_relation("PaymentService", "DEPENDS_ON", "RedisCluster", source_type="Service", target_type="Cache")
graph_store.add_relation("PaymentService", "OWNED_BY", "CheckoutTeam", source_type="Service", target_type="Team")
graph_store.add_relation("RedisCluster", "RUNS_ON", "K8s-East", source_type="Cache", target_type="Cluster")

# 3. Query Hybrid RAG directly (combines dense vector search + BM25 RRF + 2-hop graph facts)
rag = HybridRAGEngine(vector_store=vector_store, graph_store=graph_store)
context = rag.retrieve_context("Which cluster runs the cache that PaymentService depends on?", max_hops=2)
print(context["entities_detected"])
print(context["graph_triples"])

# 4. Or mount directly on BaseApp
app = BaseApp(
    name="InfraCopilot",
    model=ollama("qwen2.5:0.5b"),
    resources=docs,
    vector_store=vector_store,
    graph_store=graph_store,
    max_hops=2,
)
```

---

### 4. MCP Client + Exporting Tools to Claude Desktop & Cursor

Consume external MCP servers via `MCPConnector` (`stdio`, `sse`, or `streamable-http`), OR export Synapse tools as an MCP server:

```python
from synapse import BaseApp
from synapse.connectors import MCPConnector, makeconnectors
from synapse.export import MCPExporter
from synapse.models import gemini

# Consume an external MCP server over stdio alongside custom Python tools
git_mcp = MCPConnector(
    name="git_tools",
    command="uvx",
    args=["mcp-server-git", "--repository", "."],
)

def calculate_mrr(active_users: int, arpu: float) -> dict:
    """Computes Monthly Recurring Revenue (MRR) and Annual Run Rate (ARR)."""
    mrr = round(active_users * arpu, 2)
    return {"mrr": mrr, "arr": round(mrr * 12, 2)}

billing = makeconnectors(
    name="billing_metrics",
    description="Subscription revenue metrics",
    tools=[calculate_mrr],
)

# Option A: Export standalone connector directly for Claude Desktop / Cursor
# billing.run_mcp(transport="stdio")

# Option B: Export an entire BaseApp (tools + Hybrid RAG + Knowledge Graph + Skills prompts)
app = BaseApp(
    name="OpsMCP",
    model=gemini(api_key="AIzaSy...", model="gemini-2.0-flash"),
    connectors=[git_mcp, billing],
)

if __name__ == "__main__":
    MCPExporter.save_claude_desktop_config(app, "claude_desktop_config.json")
    app.run_mcp(transport="stdio")
```

Example `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "synapse-ops": {
      "command": "python",
      "args": ["ops_mcp_server.py"]
    }
  }
}
```

---

### 5. Pluggable Models & Storage Backends

Switch inference providers and storage tiers without changing application logic:

```python
from synapse.models import ollama, gemini, openai, get_model
from synapse.database import in_memory, chromadb, qdrant, pgvector
from synapse.graph import in_memory_graph, networkx, neo4j
from synapse.storage import vectorStorage

# Models
local_model = ollama(model="qwen2.5:0.5b", base_url="http://127.0.0.1:11434")
gemini_model = gemini(api_key="AIzaSy...", model="gemini-2.0-flash")
openai_model = openai(api_key="sk-...", model="gpt-4o-mini", base_url="https://api.openai.com/v1")
dynamic_model = get_model("openai", api_key="sk-...", model="gpt-4o")

# Storage Tier 1: Ephemeral In-Memory (RAM-only tests & prototypes)
ram_vec = vectorStorage(database=in_memory(embedding="minilm"))
ram_graph = in_memory_graph()

# Storage Tier 2: Persistent Local Disk (ChromaDB + NetworkX JSON)
disk_vec = vectorStorage(database=chromadb(path="./data/chroma", embedding="bge-small"))
disk_graph = networkx("./data/graph.json")

# Storage Tier 3: Distributed Enterprise Cluster (Qdrant / PGVector + Neo4j)
qdrant_vec = vectorStorage(database=qdrant(url="https://qdrant.example.com", api_key="..."))
pg_vec = vectorStorage(database=pgvector(connection_string="postgresql+psycopg2://user:pass@host:5432/db"))
neo_graph = neo4j(uri="bolt://localhost:7687", auth=("neo4j", "password"))
```

---

### 6. Agent Skills & OAuth Connectors

Load bundled skills (`rag-analyst`, `knowledge-graph`, `mcp-orchestrator`, `mlflow-evaluator`), create custom Markdown skills with `makeskills`, and attach OAuth productivity connectors:

```python
from synapse import BaseApp
from synapse.connectors import GmailConnector, NotionConnector
from synapse.skills import list_premade_skills, load_premade_skill, makeskills

print(list_premade_skills())
# ['rag-analyst', 'knowledge-graph', 'mcp-orchestrator', 'mlflow-evaluator', 'template']

security_auditor = makeskills(
    name="Security Auditor",
    description="Audits endpoints, auth headers, and SQL safety.",
    prompt="Verify API key enforcement, path sandboxing, and SSRF protections.",
    tags=["security", "audit"],
)

app = BaseApp(
    name="ExecutiveAssistant",
    connectors=[
        GmailConnector(credentials_path="credentials.json"),
        NotionConnector(),
    ],
    skills=[
        load_premade_skill("rag-analyst"),
        load_premade_skill("knowledge-graph"),
        security_auditor,
    ],
)
```

---

### 7. MLflow Telemetry & RAG Evaluation

Enable automatic per-turn telemetry or instrument offline evaluations:

```python
from synapse import BaseApp
from synapse.telemetry import MLflowTracker

app = BaseApp(
    name="SupportCopilot",
    mlflow_tracking=True,
    mlflow_experiment="support_copilot_eval",
)

tracker = MLflowTracker(experiment_name="rag_ablation")
with tracker.start_run(run_name="minilm_top4"):
    tracker.log_params({"embedding": "minilm", "max_hops": 2})
    tracker.log_metrics({"latency_ms": 28.4, "chunks_retrieved": 4, "graph_triples": 3})
```

---

<a id="inspector-ui"></a>
## Developer Workbench UI (`/inspector` & `/graph/export`)

Synapse serves a zero-build developer workbench out of the box when you run `app.run()`:

- **Left Rail (`Sessions` & `Pipeline`)**: Create, switch, or delete persisted SQLite sessions (`/sessions`) and toggle `Hybrid RAG` or `Tool Router` per request.
- **Center Stream (`Chat Playground`)**: Editorial turn rows with collapsible real-time tool argument/result cards, formatted Markdown, code block copy actions, and a `⌘K`-focused prompt composer.
- **Right Drawer (`Execution Trace`)**: Live per-turn telemetry displaying `Runtime`, `Tool Calls`, `Retrieved Chunks` with expandable excerpts, `Entities`, and `Graph Triples`.
- **Topbar Tabs**:
  1. **Chat Playground** — interactive SSE workbench & trace drawer
  2. **Connectors & Sync** — inspect live tool parameter schemas, Gmail OAuth login status, `Extract Graph` sync options, and background indexing status
  3. **Skills & Resources** — browse attached `SKILL.md` prompts and indexed `Resource` chunk counts
  4. **3D Knowledge Graph** — embedded interactive WebGL graph explorer (`/graph/export`)

<p align="center">
  <img src="assets/inspector_preview.png" width="100%" alt="Synapse v0.2.8 Developer Workbench Inspector" style="border-radius: 10px; border: 1px solid #22262e; box-shadow: 0 12px 32px rgba(0,0,0,0.45);"/>
</p>

### 3D WebGL Knowledge Graph (`/graph/export`)

Inspect entity nodes, relationship types, search/filter nodes with `⌘K`, switch color palettes (`zinc`, `slate`, etc.), and fit camera bounds:

<p align="center">
  <img src="assets/graph_preview.png" width="100%" alt="Synapse 3D WebGL Knowledge Graph" style="border-radius: 10px; border: 1px solid #22262e; box-shadow: 0 12px 32px rgba(0,0,0,0.45);"/>
</p>

---

<a id="cli"></a>
## CLI Usage

Synapse installs the `synapse` command (`pyproject.toml`):

```bash
# 1. Scaffold a starter Synapse project in ./my_app
synapse init my_app

# 2. Run environment, Ollama, storage, and OAuth diagnostics
synapse doctor --data-dir ./data

# 3. Start the Web Inspector & FastAPI server
synapse serve --host 127.0.0.1 --port 8000 --data-dir ./data

# 4. Run as an MCP server (stdio, sse, or streamable-http)
synapse mcp --transport stdio --data-dir ./data
synapse mcp --transport sse --host 0.0.0.0 --port 9000

# 5. Export a Claude Desktop / Cursor MCP config
synapse export --output claude_desktop_config.json
```

---

<a id="api-reference"></a>
## API Reference (`BaseApp` Routes)

| Method | Endpoint | Category | Description |
| :--- | :--- | :--- | :--- |
| `GET` | **`/`** / **`/inspector`** | `Inspector` | Developer Workbench web UI |
| `GET` | **`/info`** | `Inspector` | Active model, connector summary, and version metadata |
| `POST` | **`/chat`** | `Chat` | Streaming SSE chat endpoint (`tool_start`, `tool_result`, `context`, `delta`, `done`) |
| `GET` | **`/sessions`** | `Sessions` | Lists persisted conversation sessions |
| `GET` | **`/sessions/{session_id}`** | `Sessions` | Retrieves turn history for a session |
| `DELETE` | **`/sessions/{session_id}`** | `Sessions` | Clears/deletes a conversation session |
| `GET` | **`/connectors`** | `Sync` | Lists registered connectors and readiness status |
| `GET` | **`/connectors/{name}/tools`** | `Sync` | Lists MCP tool schemas for a connector |
| `GET` | **`/sync/servers`** | `Sync` | Alias returning registered connector/server metadata |
| `POST` | **`/sync/{connector_name}`** | `Sync` | Triggers background sync into Vector + Graph stores |
| `GET` | **`/sync/status`** | `Sync` | Returns active/last sync progress and counts |
| `GET` | **`/auth/status`** | `Auth` | Returns authentication status per connector |
| `POST` | **`/auth/gmail/upload-credentials`** | `Auth` | Uploads Google OAuth `credentials.json` |
| `POST` | **`/auth/gmail/login`** / **`disconnect`** | `Auth` | Completes or revokes Gmail OAuth session |
| `GET` | **`/graph/data`** | `Graph` | JSON nodes, directed links, and totals |
| `GET` | **`/graph/export`** | `Graph` | Standalone interactive 3D WebGL graph HTML |
| `GET` | **`/mcp/export`** | `MCP` | Tool manifests and Claude Desktop config export |
| `GET` | **`/skills`** | `Skills` | Lists registered agent skills and instructions |
| `GET` | **`/resources`** | `Resources` | Lists attached `Resource` collections and chunk counts |
| `GET` | **`/preview/{file_path}`** | `System` | Path-jailed artifact preview inside `data_dir` |
| `GET` | **`/health`** | `System` | Runtime health check, model reachability, and store counts |
| `GET` | **`/docs`** | `Docs` | Interactive Swagger / OpenAPI documentation |

---

<a id="verification"></a>
## Quality Assurance & Security

Synapse's CI and release pipeline enforces pure-Python parity, Rust extension parity, static security analysis, and clean dependency auditing:

- **Clean-Install & CVE Audit**: Verified isolated Python 3.13 bare install (`36` distributions, `41.0 MB`, **0 CVEs** in `pip-audit`) runs `BaseApp`, `InMemoryDB`, `DocumentChunker`, `HybridRAGEngine`, `NetworkXGraph`, `FilesystemConnector`, `WebFetchConnector`, and `MCPExporter` without `chromadb`, `fastembed`, `google*`, or `langchain*`.

```bash
# Run full test suite in pure-Python mode
SYNAPSE_TURBO=0 python -m pytest -q

# Run full test suite with Rust Turbo enabled
SYNAPSE_TURBO=1 python -m pytest -q

# Run 5-domain Python vs [turbo] parity + benchmark suite
python benchmarks/benchmark_turbo_vs_python.py

# Linter & formatting check
ruff check synapse/ tests/ turbo/python/ benchmarks/

# Static security scan
bandit -q -r synapse

# Dependency vulnerability audit on lean base
pip-audit --skip-editable

# Build & validate wheel / sdist
uv build && twine check dist/*
```

---

## License

Synapse is open-source software released under the [MIT License](LICENSE).
