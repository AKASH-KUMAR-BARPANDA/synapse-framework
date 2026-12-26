<p align="center">
  <img src="assets/logo.png" width="132" height="132" alt="Synapse Logo" style="border-radius: 26px; box-shadow: 0 16px 40px rgba(0,0,0,0.45);"/>
</p>

<h1 align="center">Synapse</h1>

<p align="center">
  <b>Modular Python Framework for Multi-MCP Tool Orchestration, Hybrid Vector + Knowledge Graph RAG, and Production AI Applications</b>
</p>

<p align="center">
  <a href="https://pypi.org/project/synapse-framework/"><img src="https://img.shields.io/pypi/v/synapse-framework.svg?color=3B82F6&label=PyPI%20v0.2.7" alt="PyPI version"/></a>
  <a href="https://pypi.org/project/synapse-framework/"><img src="https://img.shields.io/pypi/pyversions/synapse-framework.svg?color=0EA5E9" alt="Python Versions"/></a>
  <a href="https://github.com/AKASH-KUMAR-BARPANDA/synapse-framework/blob/main/LICENSE"><img src="https://img.shields.io/badge/License-MIT-gray.svg" alt="License: MIT"/></a>
  <a href="https://github.com/AKASH-KUMAR-BARPANDA/synapse-framework/actions"><img src="https://img.shields.io/badge/Tests-98%20Passed-10B981.svg" alt="Tests: 98 Passed"/></a>
  <a href="https://github.com/PyCQA/bandit"><img src="https://img.shields.io/badge/Security-Bandit%20Clean-10B981.svg" alt="Bandit Security"/></a>
  <a href="https://github.com/astral-sh/ruff"><img src="https://img.shields.io/badge/Linter-Ruff%20Clean-06B6D4.svg" alt="Ruff Clean"/></a>
</p>

<p align="center">
  <a href="#whats-new">What's New in 0.2.7</a> &bull;
  <a href="#architecture">Architecture</a> &bull;
  <a href="#installation">Installation</a> &bull;
  <a href="#turbo-engine">Rust Turbo Engine</a> &bull;
  <a href="#examples">Examples</a> &bull;
  <a href="#inspector-ui">Developer Workbench UI</a> &bull;
  <a href="#cli">CLI</a> &bull;
  <a href="#api-reference">API Reference</a> &bull;
  <a href="#verification">QA</a>
</p>

---

## Overview

**Synapse** is an open-source Python framework for shipping AI applications that combine **multi-step Model Context Protocol (MCP) tool calling**, **Dual-Channel Hybrid RAG (BM25 + dense vector similarity + multi-hop Knowledge Graphs)**, **SQLite conversation memory**, and a built-in **Developer Workbench UI** (`/inspector`).

It gives you one cohesive runtime whether you are serving an interactive FastAPI/SSE backend, wiring external MCP servers into your agent, exposing Python tools to Claude Desktop / Cursor, or running offline local inference with Ollama alongside ChromaDB and NetworkX.

---

<a id="whats-new"></a>
## What's New in `v0.2.7`

- **Lean Pure-Python Base & Optional `synapse-turbo` Rust Accelerator**: Slimmed base install to **8 direct pure-Python dependencies** (**36 total packages**, **~41 MB** `site-packages`, **0 CVEs** in `pip-audit`) with lazy PEP 562 imports — zero forced `chromadb`, `fastembed`, `google*`, or `langchain*` weight. Add `synapse-framework[turbo]` for an optional Rust/PyO3 (`abi3-py310`) SIMD/Rayon engine delivering up to **199x faster** vector search and **16.8x faster** BM25+RRF fusion with identical behavioral parity.
- **Redesigned Developer Workbench UI (`/inspector`)**: Overhauled into a dark-graphite 3-column IDE workbench with a `Sessions` & `Pipeline` left rail, live streaming Markdown + inline tool cards in the center, an `Execution Trace` right drawer (`Runtime`, `Tool Calls`, `Retrieved Chunks`, `Entities`, `Graph Triples`), `⌘K` composer focus, `X-API-Key` bar, and 4 navigation tabs (`Chat Playground`, `Connectors & Sync`, `Skills & Resources`, `3D Knowledge Graph`).
- **Built-in Safe Connectors**: Added `FilesystemConnector` (canonical path-jailed, symlink-safe `list_files`, `read_file`, `search_files`) and `WebFetchConnector` (fail-closed DNS, `httpcore` IP-pinning against DNS-rebinding SSRF, `trust_env=False`, and `max_bytes` streaming cap via `fetch_url`).
- **Hardened `MCPConnector` & `MCPExporter`**: Persistent per-event-loop `AsyncExitStack` sessions across `stdio`, `sse`, and `streamable-http`; sanitized `_SAFE_SUBPROCESS_ENV_KEYS` stdio env allowlist preventing host secret leaks; checks upstream `isError` flags so tool errors are never indexed into RAG; automatic tool-name deduplication across colliding servers; and async offloading (`asyncio.to_thread`) on retrieval tools.
- **Hybrid BM25 + Dense Vector + Multi-Hop Graph RAG**: Reciprocal Rank Fusion (`RRF`) combining incremental lexical BM25 scores over identifiers with dense vector similarity, paired with `max_hops` breadth-first graph traversal, `MultiDiGraph` / parallel-edge preservation, atomic JSON graph persistence, and incremental SHA-256 `Resource` ingestion for Markdown, JSON, CSV, and PDFs.
- **Security Hardening & Reliability**: Strict localhost/loopback default CORS (`allow_credentials=False` unless explicit origins provided); `X-API-Key` & `Bearer` auth enforced across all data routes (`/chat`, `/sessions*`, `/connectors*`, `/sync/*`, `/auth/*`, `/graph/*`, `/mcp/export`, `/info`, `/skills`, `/resources`, `/preview/*`); sandboxed CSP + `attachment` headers on `/preview/*.html`; HTTP `413` (`256 KiB`) cap on `/auth/gmail/upload-credentials` + `0o600` OAuth writes; `GraphExporter` `\u003c` JSON escaping, SRI `sha384` CDN integrity tags, and offline 2D canvas fallback; SQLite WAL-mode sessions (`session_memory=False` skips DB creation); and clean `BaseApp.aclose()` shutdown.

---

<a id="architecture"></a>
## Architecture

```mermaid
flowchart TB
    subgraph Clients ["Clients & Agent Hosts"]
        UI["Developer Workbench UI (/inspector)"]
        SSE["REST / SSE Clients (POST /chat)"]
        IDE["Claude Desktop / Cursor (MCP stdio | sse | streamable-http)"]
    end

    subgraph Core ["Synapse Core (BaseApp / FastAPI)"]
        Auth["Auth & Session Middleware (X-API-Key + SQLite /sessions)"]
        Loop["Multi-Step Agent Loop (Tool Routing, Dedup, SSE Stream)"]
        Sync["Background Sync & Incremental Resource Indexing"]
        Telemetry["MLflow Experiment & Latency Tracker"]
    end

    subgraph RAG ["Dual-Channel Hybrid RAG Engine"]
        Vec["Vector Channel (Dense Cosine + Lexical BM25 RRF)"]
        KG["Knowledge Graph Channel (Multi-Hop BFS + Entity Extraction)"]
        Emb["Lazy FastEmbed ONNX / Custom Embeddings"]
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

---

<a id="installation"></a>
## Installation

Synapse `v0.2.7` ships a slim pure-Python core (`~36` total distributions / `~41 MB` `site-packages`, **0 CVEs** in `pip-audit`) powered by `fastapi`, `httpx`, `mcp`, `networkx`, `pydantic`, `python-multipart`, `pyyaml`, and `uvicorn` — with zero heavy ML, database, or cloud SDKs installed unless requested:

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
## Rust Turbo Acceleration (`synapse-framework[turbo]`)

Install the optional native Rust extension (`synapse-turbo`, built with PyO3 `abi3-py310` and `rayon` without `unsafe` blocks) for high-throughput retrieval, chunking, and graph traversal with **100% behavioral parity** to the pure-Python engine:

```bash
pip install "synapse-framework[turbo]"
```

Control acceleration at runtime with the `SYNAPSE_TURBO` environment variable and inspect active status via `synapse doctor`, `/health`, `/info`, or `synapse._accel.accel_status()`:

| `SYNAPSE_TURBO` Value | Behavior |
| :--- | :--- |
| `auto` *(default)* | Uses `synapse_turbo` automatically when installed, otherwise falls back cleanly to pure Python |
| `0` / `false` / `off` | Forces pure-Python execution (`get_turbo()` returns `None`) |
| `1` / `true` / `require` | Requires `synapse_turbo` (`ImportError` with install hint if missing or ABI-mismatched) |

### Measured Benchmarks (`SYNAPSE_TURBO=0` vs `SYNAPSE_TURBO=1`)

Measured on Apple Silicon (Python 3.13.15, release `synapse-turbo 0.1.0` wheel, median timings):

| Operation | Pure Python (`SYNAPSE_TURBO=0`) | Rust Turbo (`SYNAPSE_TURBO=1`) | Speedup |
| :--- | ---: | ---: | ---: |
| **Vector Cosine Search** (`InMemoryDB`, 10k × 384d, `k=5`) | `123.88 ms` | `0.62 ms` | **199.4x** |
| **Document Chunking** (500 docs, `280/30`, `DocumentChunker` / `chunk_batch`) | `7.52 ms` | `3.65 ms` *(wrapper)* / `0.56 ms` *(batch)* | **2.1x** / **13.5x** |
| **BM25 + RRF Fusion** (5,000 chunks, `k=5`, stateless `_rrf_fuse`) | `27.07 ms` | `1.62 ms` | **16.8x** |
| **Hybrid RAG Cached** (`HybridRAGEngine.retrieve_context`, 5,000 chunks) | `10.95 ms` | `8.14 ms` | **1.35x** |
| **Graph BFS 3-hop** (`cap=50`, 5k nodes / 20k edges, direct `TurboGraph`) | `0.052 ms` | `0.010 ms` | **5.1x** |
| **Graph BFS 4-hop** (`cap=2000`, 5k nodes / 20k edges, wrapper / direct) | `1.55 ms` | `0.83 ms` *(wrapper)* / `0.32 ms` *(direct)* | **1.9x** / **4.9x** |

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
  <img src="assets/inspector_preview.png" width="100%" alt="Synapse v0.2.7 Developer Workbench Inspector" style="border-radius: 10px; border: 1px solid #22262e; box-shadow: 0 12px 32px rgba(0,0,0,0.45);"/>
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

- **Security Hardening Highlights**: Loopback-only default CORS (`localhost` / `127.0.0.1`), constant-time `X-API-Key` / `Bearer` checks across every data/export/preview endpoint, sandboxed CSP + `attachment` headers on `/preview/*.html|htm|svg|js`, HTTP `413` (`256 KiB`) upload limit on OAuth credentials, fail-closed SSRF DNS + `httpcore` IP pinning in `WebFetchConnector`, sanitized `stdio` MCP subprocess environment allowlists, and XSS-safe `\u003c` JSON escaping + SRI `sha384` CDN integrity tags in `GraphExporter`.
- **Clean-Install & CVE Audit**: Verified isolated Python 3.13 bare install (`36` distributions, `~41 MB`, **0 CVEs** in `pip-audit`) runs `BaseApp`, `InMemoryDB`, `DocumentChunker`, `HybridRAGEngine`, `NetworkXGraph`, `FilesystemConnector`, `WebFetchConnector`, and `MCPExporter` without `chromadb`, `fastembed`, `google*`, or `langchain*`.

```bash
# Run full test suite in pure-Python mode (98 passed)
SYNAPSE_TURBO=0 python -m pytest -v

# Run full test suite with Rust Turbo enabled (98 passed)
SYNAPSE_TURBO=1 python -m pytest -v

# Linter & formatting check (synapse/, tests/, turbo/python/)
ruff check synapse/ tests/ turbo/python/

# Static security scan (0 issues)
bandit -q -r synapse

# Dependency vulnerability audit on lean base
pip-audit --skip-editable

# Build & validate wheel / sdist
uv build && twine check dist/*
```

---

## License

Synapse is open-source software released under the [MIT License](LICENSE).
