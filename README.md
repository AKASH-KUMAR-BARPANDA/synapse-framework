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
  <a href="https://github.com/AKASH-KUMAR-BARPANDA/synapse-framework/actions"><img src="https://img.shields.io/badge/Tests-83%20Passed-10B981.svg" alt="Tests: 83 Passed"/></a>
  <a href="https://github.com/PyCQA/bandit"><img src="https://img.shields.io/badge/Security-Bandit%20Clean-10B981.svg" alt="Bandit Security"/></a>
  <a href="https://github.com/astral-sh/ruff"><img src="https://img.shields.io/badge/Linter-Ruff%20Clean-06B6D4.svg" alt="Ruff Clean"/></a>
</p>

<p align="center">
  <a href="#whats-new">What's New in 0.2.7</a> &bull;
  <a href="#architecture">Architecture</a> &bull;
  <a href="#installation">Installation</a> &bull;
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

- **Redesigned Developer Workbench UI (`/inspector`)**: Overhauled into a dark-graphite 3-column IDE workbench with a `Sessions` & `Pipeline` left rail, live streaming Markdown + inline tool cards in the center, an `Execution Trace` right drawer (`Runtime`, `Tool Calls`, `Retrieved Chunks`, `Entities`, `Graph Triples`), `⌘K` composer focus, `X-API-Key` bar, and 4 navigation tabs (`Chat Playground`, `Connectors & Sync`, `Skills & Resources`, `3D Knowledge Graph`).
- **Built-in Safe Connectors**: Added `FilesystemConnector` (canonical path-jailed `list_files`, `read_file`, `search_files`) and `WebFetchConnector` (SSRF-guarded public HTTP/HTTPS HTML-to-text extraction via `fetch_url`).
- **Hardened `MCPConnector` & `MCPExporter`**: Persistent per-event-loop `AsyncExitStack` sessions across `stdio`, `sse`, and `streamable-http`; checks upstream `isError` flags so tool errors are never indexed into RAG; automatic tool-name deduplication across colliding servers; and async offloading (`asyncio.to_thread`) on retrieval tools.
- **Hybrid BM25 + Dense Vector + Multi-Hop Graph RAG**: Reciprocal Rank Fusion (`RRF`) combining lexical BM25 scores over identifiers with dense vector similarity, paired with `max_hops` breadth-first graph traversal and incremental SHA-256 `Resource` ingestion for Markdown, JSON, CSV, and PDFs.
- **Agent Loop, Persistence & Security**: Multi-step tool deduplication (`max_tool_steps`), SQLite-backed session history (`/sessions`), `X-API-Key` & `Bearer` endpoint protection, CORS configuration, Gemini `x-goog-api-key` header auth, OpenAI/Gemini JSON fallback tool-call parsing, and CLI `--host`/`--port` forwarding for MCP HTTP transports.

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

```bash
pip install synapse-framework
```

Or with `uv`:

```bash
uv add synapse-framework
```

### Optional Extras

```bash
# MLflow run tracking & RAG evaluation
pip install "synapse-framework[mlflow]"

# Qdrant vector database client
pip install "synapse-framework[qdrant]"

# All optional integrations
pip install "synapse-framework[all]"
```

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

```bash
# Run full offline test suite (83 tests)
python -m pytest -v

# Linter & formatting check
ruff check synapse/ tests/

# Static security scan
bandit -q -r synapse

# Build & validate wheel / sdist
uv build && twine check dist/*
```

---

## License

Synapse is open-source software released under the [MIT License](LICENSE).
