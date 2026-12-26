"""Core application orchestrator and framework runner for Synapse."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import inspect
import json
import logging
import os
import sqlite3
import threading
import time
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import BackgroundTasks, Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field

try:
    from synapse.types import Document
except ImportError:
    from langchain_core.documents import Document  # type: ignore[assignment,no-redef]

from synapse.config import (
    APP_VERSION,
    DEFAULT_CORS_ORIGIN_REGEX,
    DEFAULT_CORS_ORIGINS,
    DEFAULT_DATA_DIR,
    DEFAULT_MAX_UPLOAD_BYTES,
)
from synapse.models.base import BaseModelProvider
from synapse.models.ollama import OllamaModel
from synapse.rag.hybrid_rag import HybridRAGEngine
from synapse.resource.resource import Resource
from synapse.skills.skill import Skill, SkillRegistry, load_premade_skill, makeskills
from synapse.telemetry.mlflow_tracker import MLflowTracker

if TYPE_CHECKING:
    from synapse.connectors.base import BaseConnector
    from synapse.database.base import BaseVectorDB
    from synapse.graph.base import BaseGraphStore
    from synapse.storage.vector_store import VectorStorage

logger = logging.getLogger(__name__)


def _get_accel_status() -> dict[str, Any]:
    """Returns native `synapse-turbo` acceleration status safely."""
    try:
        from synapse._accel import accel_status

        return dict(accel_status())
    except ImportError:
        return {"turbo_available": False, "turbo_enabled": False, "mode": "pure_python"}
    except Exception as exc:
        return {
            "turbo_available": False,
            "turbo_enabled": False,
            "mode": "pure_python",
            "error": str(exc),
        }


class ChatMessagePayload(BaseModel):
    """Schema for individual conversation turns."""

    role: str = Field(..., description="Role: 'user', 'assistant', or 'system'.")
    content: str = Field(..., description="Message text content.")


class ChatRequestPayload(BaseModel):
    """Schema for POST /chat request bodies."""

    message: str = Field(..., description="User prompt string.")
    history: list[ChatMessagePayload] | None = Field(
        default_factory=list, description="Conversation history."
    )
    use_rag: bool = Field(default=True, description="Enable Hybrid RAG and Multi-MCP tool calls.")
    session_id: str | None = Field(
        default=None, description="Optional session identifier for persistent multi-turn memory."
    )
    use_tools: bool = Field(
        default=True, description="Enable automated multi-step MCP connector tool routing."
    )


class SyncRequestPayload(BaseModel):
    """Schema for manual connector synchronization."""

    query: str | None = Field(default=None, description="Optional search query filter.")
    max_results: int = Field(default=5, description="Maximum items to index.")
    extract_graph: bool = Field(
        default=True, description="Extract semantic knowledge graph triples."
    )
    tool_name: str | None = Field(default=None, description="Optional explicit tool name.")
    arguments: dict[str, Any] | None = Field(default=None, description="Optional tool arguments.")


class BaseApp:
    """The primary Synapse Application class.

    Configures models, connectors, local vector storage, knowledge graphs,
    and mounts the interactive inspector web dashboard.

    Example:
        ```python
        from synapse import BaseApp
        from synapse.models import OllamaModel
        from synapse.connectors import GmailConnector, NotionConnector

        app = BaseApp(
            model=OllamaModel(),
            connectors=[
                GmailConnector(credentials_path="credentials.json"),
                NotionConnector(),
            ],
        )

        if __name__ == "__main__":
            app.run()
        ```
    """

    def __init__(
        self,
        name: str = "Synapse AI",
        description: str = "Multi-MCP & Hybrid RAG Framework",
        version: str = APP_VERSION,
        model: BaseModelProvider | None = None,
        connectors: list[BaseConnector] | BaseConnector | None = None,
        skills: Skill | Sequence[Skill] | str | Path | None = None,
        resources: Resource | Sequence[Resource] | str | Path | Any | None = None,
        vector_store: VectorStorage | BaseVectorDB | bool | None = None,
        graph_store: BaseGraphStore | bool | None = None,
        data_dir: str | Path | None = None,
        mlflow_tracking: bool = False,
        mlflow_experiment: str | None = None,
        mlflow_tracking_uri: str | None = None,
        max_tool_steps: int = 3,
        session_memory: bool = False,
        cors_origins: list[str] | None = None,
        api_key: str | None = None,
        max_hops: int = 2,
        auto_extract_graph: bool = False,
        *,
        title: str | None = None,
        app_name: str | None = None,
        connector: list[BaseConnector] | BaseConnector | None = None,
        resource: Resource | Sequence[Resource] | str | Path | Any | None = None,
        persistent_storage: VectorStorage | BaseVectorDB | bool | None = None,
        Visualize_graph: BaseGraphStore | bool | None = None,
        visualize_graph: BaseGraphStore | bool | None = None,
    ) -> None:
        """Initializes the BaseApp instance.

        Args:
            name: Application name displayed in API docs and inspector.
            description: Application summary string.
            version: Semantic version string.
            model: BaseModelProvider instance (defaults to OllamaModel).
            connectors: List of BaseConnector instances (e.g. GmailConnector, NotionConnector).
            skills: Skill, list of Skills, or path(s) to markdown skill files.
            resources: Resource instance, document(s), or file path(s) to index.
            vector_store: Optional vector storage instance or True for default ChromaDB.
            graph_store: Optional knowledge graph store or True for default NetworkX graph.
            data_dir: Optional custom storage directory.
            mlflow_tracking: Enables automated MLflow experiment and latency tracking.
            mlflow_experiment: Custom MLflow experiment name.
            mlflow_tracking_uri: Optional remote or local MLflow tracking server URI.
        """
        self.name = app_name or title or name
        self.description = description
        self.version = version
        self.max_hops = max(1, int(max_hops))
        self.auto_extract_graph = bool(auto_extract_graph)

        resolved_data_dir = Path(data_dir or DEFAULT_DATA_DIR)
        self.data_dir = resolved_data_dir

        self.model = model or OllamaModel()

        # Resolve vector store lazily (supports persistent_storage or vector_store)
        storage_arg = persistent_storage if persistent_storage is not None else vector_store
        self.vector_store: VectorStorage | None = None
        if storage_arg is True:
            resolved_data_dir.mkdir(parents=True, exist_ok=True)
            try:
                from synapse.storage.vector_store import VectorStorage
                from synapse.database.chroma import chromadb as _chromadb

                self.vector_store = VectorStorage(
                    database=_chromadb(path=self.data_dir / "chroma_db")
                )
            except ImportError:
                logger.warning(
                    "ChromaDB optional extra is not installed (install with: "
                    "pip install 'synapse-framework[chroma]'); falling back to InMemoryDB."
                )
                try:
                    from synapse.storage.vector_store import VectorStorage
                    from synapse.database.memory import in_memory as _in_memory

                    self.vector_store = VectorStorage(database=_in_memory())
                except ImportError as exc:
                    logger.warning(
                        "InMemoryDB unavailable (%s); disabling vector_store.", exc
                    )
                    self.vector_store = None
        elif storage_arg is not None and not isinstance(storage_arg, bool):
            from synapse.database.base import BaseVectorDB

            try:
                from synapse.storage.vector_store import VectorStorage
            except ImportError:
                VectorStorage = None  # type: ignore[assignment,misc]

            if VectorStorage is not None and isinstance(storage_arg, VectorStorage):
                self.vector_store = storage_arg
            elif isinstance(storage_arg, BaseVectorDB):
                if VectorStorage is not None:
                    self.vector_store = VectorStorage(database=storage_arg)
                else:
                    self.vector_store = storage_arg  # type: ignore[assignment]

        # Resolve graph store lazily (supports Visualize_graph, visualize_graph, or graph_store)
        graph_arg = (
            Visualize_graph
            if Visualize_graph is not None
            else (visualize_graph if visualize_graph is not None else graph_store)
        )
        self.graph_store: BaseGraphStore | None = None
        if graph_arg is True:
            resolved_data_dir.mkdir(parents=True, exist_ok=True)
            try:
                from synapse.graph.networkx_store import networkx as _networkx

                self.graph_store = _networkx(filepath=self.data_dir / "graph.json")
            except ImportError:
                logger.warning(
                    "NetworkX is not installed (install with: pip install networkx); "
                    "disabling graph_store."
                )
                self.graph_store = None
        elif graph_arg is not None and not isinstance(graph_arg, bool):
            from synapse.graph.base import BaseGraphStore

            if isinstance(graph_arg, BaseGraphStore):
                self.graph_store = graph_arg

        if data_dir is not None:
            resolved_data_dir.mkdir(parents=True, exist_ok=True)

        self._sync_state_lock = threading.RLock()
        self._sync_locks: dict[str, asyncio.Lock] = {}
        self._active_sync_count = 0
        self._session_lock = threading.RLock()
        self._graph_lock = threading.RLock()

        self.rag_engine = HybridRAGEngine(
            vector_store=self.vector_store,
            graph_store=self.graph_store,
        )

        self._connectors: dict[str, BaseConnector] = {}
        active_connectors = connectors if connectors is not None else connector
        if active_connectors is not None:
            from synapse.connectors.base import BaseConnector

            if isinstance(active_connectors, BaseConnector):
                self.add_connector(active_connectors)
            elif isinstance(active_connectors, (list, tuple, set)):
                for conn in active_connectors:
                    self.add_connector(conn)
            else:
                try:
                    for conn in active_connectors:
                        self.add_connector(conn)
                except TypeError:
                    self.add_connector(active_connectors)

        self.sync_state: dict[str, Any] = {
            "is_syncing": False,
            "source": None,
            "progress": "",
            "items_synced": 0,
            "last_synced_at": None,
            "error": None,
        }

        self._skills: list[Skill] = []
        if skills is not None:
            if callable(skills) and not isinstance(skills, Skill):
                for sk_name in ("rag-analyst", "knowledge-graph", "mcp-orchestrator"):
                    try:
                        self.add_skill(load_premade_skill(sk_name))
                    except Exception as exc:
                        logger.debug("Skipping premade skill '%s': %s", sk_name, exc)
            elif isinstance(skills, (list, tuple)):
                for s in skills:
                    self.add_skill(s)
            else:
                self.add_skill(skills)
        else:
            # Auto-attach premade core skills for instant readiness
            for sk_name in ("rag-analyst", "knowledge-graph", "mcp-orchestrator"):
                try:
                    self.add_skill(load_premade_skill(sk_name))
                except Exception as exc:
                    logger.debug("Skipping premade skill '%s': %s", sk_name, exc)

        self._resources: list[Resource] = []
        active_resources = resources if resources is not None else resource
        if active_resources is not None:
            if isinstance(active_resources, (list, tuple)):
                for r in active_resources:
                    self.add_resource(r)
            else:
                self.add_resource(active_resources)

        # Initialize MLflow experiment tracker
        clean_exp = (mlflow_experiment or f"{self.name.lower().replace(' ', '_')}_eval").strip()
        self.mlflow_tracker = MLflowTracker(
            experiment_name=clean_exp,
            tracking_uri=mlflow_tracking_uri,
            enabled=mlflow_tracking or bool(os.getenv("MLFLOW_TRACKING_URI")),
        )

        self._fastapi_app: FastAPI | None = None
        self.max_tool_steps = max(1, int(max_tool_steps))
        self.session_memory = bool(session_memory)
        self.cors_origins = list(cors_origins) if cors_origins is not None else None
        self.api_key = api_key
        self._sessions: dict[str, list[dict[str, str]]] = {}
        self._session_db_path: Path | None = None

        if self.session_memory:
            resolved_data_dir.mkdir(parents=True, exist_ok=True)
            self._session_db_path = resolved_data_dir / "sessions.db"
            self._init_session_db()

    def _init_session_db(self) -> None:
        """Initializes SQLite session persistence with WAL mode and loads saved sessions."""
        if self._session_db_path is None:
            return
        with self._session_lock:
            conn = sqlite3.connect(self._session_db_path, timeout=10.0)
            try:
                with conn:
                    conn.execute("PRAGMA journal_mode=WAL;")
                    conn.execute("PRAGMA synchronous=NORMAL;")
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS sessions (
                            session_id TEXT PRIMARY KEY,
                            messages_json TEXT NOT NULL,
                            updated_at TEXT NOT NULL
                        )
                        """
                    )
                    rows = conn.execute(
                        "SELECT session_id, messages_json FROM sessions ORDER BY updated_at ASC"
                    ).fetchall()
                for sid, msgs_json in rows:
                    try:
                        loaded = json.loads(msgs_json)
                        if isinstance(loaded, list):
                            self._sessions[str(sid)] = [
                                {
                                    "role": str(m.get("role", "user")),
                                    "content": str(m.get("content", "")),
                                }
                                for m in loaded
                                if isinstance(m, dict)
                            ]
                    except json.JSONDecodeError:
                        continue
            finally:
                conn.close()

    def _save_session_to_db(self, session_id: str, messages: list[dict[str, str]]) -> None:
        if self._session_db_path is None:
            return
        with self._session_lock:
            conn = sqlite3.connect(self._session_db_path, timeout=10.0)
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO sessions (session_id, messages_json, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(session_id) DO UPDATE SET
                            messages_json = excluded.messages_json,
                            updated_at = excluded.updated_at
                        """,
                        (
                            session_id,
                            json.dumps(messages),
                            datetime.now(timezone.utc).isoformat(),
                        ),
                    )
            finally:
                conn.close()

    def _delete_session_from_db(self, session_id: str) -> None:
        if self._session_db_path is None:
            return
        with self._session_lock:
            conn = sqlite3.connect(self._session_db_path, timeout=10.0)
            try:
                with conn:
                    conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
            finally:
                conn.close()

    def get_session(self, session_id: str) -> list[dict[str, str]]:
        """Returns stored conversation turns for a session ID."""
        with self._session_lock:
            return [dict(m) for m in self._sessions.get(session_id, [])]

    def list_sessions(self) -> list[dict[str, Any]]:
        """Returns metadata summaries for all active conversation sessions."""
        with self._session_lock:
            return [
                {"session_id": sid, "message_count": len(msgs)}
                for sid, msgs in self._sessions.items()
            ]

    def append_session_turns(
        self, session_id: str, turns: list[dict[str, str]]
    ) -> list[dict[str, str]]:
        """Appends message turns to a session and persists to SQLite if enabled."""
        with self._session_lock:
            history = self._sessions.setdefault(session_id, [])
            for turn in turns:
                history.append(
                    {
                        "role": str(turn.get("role", "user")),
                        "content": str(turn.get("content", "")),
                    }
                )
            snapshot = [dict(m) for m in history]
            self._save_session_to_db(session_id, snapshot)
            return snapshot

    def delete_session(self, session_id: str) -> bool:
        """Deletes a session from memory and SQLite storage if present."""
        with self._session_lock:
            existed = session_id in self._sessions
            self._sessions.pop(session_id, None)
            self._delete_session_from_db(session_id)
            return existed

    @property
    def title(self) -> str:
        """Application title (backwards-compatible alias of name)."""
        return self.name

    @title.setter
    def title(self, value: str) -> None:
        self.name = value

    @property
    def app_name(self) -> str:
        """Application name (backwards-compatible alias of name)."""
        return self.name

    @app_name.setter
    def app_name(self, value: str) -> None:
        self.name = value

    def add_connector(self, connector: BaseConnector) -> None:
        """Registers a connector into this application."""
        self._connectors[connector.name] = connector

    def get_connector(self, name: str) -> BaseConnector | None:
        """Retrieves a registered connector by name."""
        return self._connectors.get(name)

    def list_connectors(self) -> list[BaseConnector]:
        """Returns all registered connector instances."""
        return list(self._connectors.values())

    @property
    def connectors(self) -> list[BaseConnector]:
        """Returns all registered connector instances."""
        return self.list_connectors()

    @property
    def tools(self) -> list[dict[str, Any]]:
        """Returns registered tools across all connectors."""
        collected: list[dict[str, Any]] = []
        for conn in self._connectors.values():
            cached_schemas = getattr(conn, "_cached_schemas", None)
            tools_cache = getattr(conn, "_tools_cache", None)
            static_tools = getattr(conn, "static_tools", None)
            if isinstance(cached_schemas, list) and cached_schemas:
                for item in cached_schemas:
                    if isinstance(item, dict):
                        collected.append(
                            {
                                "server": conn.name,
                                "connector": conn.name,
                                **item,
                            }
                        )
            elif isinstance(tools_cache, list) and tools_cache:
                for item in tools_cache:
                    if isinstance(item, dict):
                        collected.append(
                            {
                                "server": conn.name,
                                "connector": conn.name,
                                **item,
                            }
                        )
            elif isinstance(static_tools, list) and static_tools:
                for item in static_tools:
                    if isinstance(item, dict):
                        collected.append(
                            {
                                "server": conn.name,
                                "connector": conn.name,
                                **item,
                            }
                        )
            elif hasattr(conn, "tools_dict") and isinstance(conn.tools_dict, dict):
                for tname in conn.tools_dict.keys():
                    collected.append(
                        {
                            "server": conn.name,
                            "name": tname,
                            "connector": conn.name,
                        }
                    )
            elif getattr(conn, "default_tool", None):
                collected.append(
                    {
                        "server": conn.name,
                        "name": conn.default_tool,
                        "description": conn.description,
                        "connector": conn.name,
                    }
                )
        return collected

    async def list_tools(self) -> list[dict[str, Any]]:
        """Asynchronously discovers all tool schemas across registered connectors."""
        if not self._connectors:
            return []
        tool_lists = await asyncio.gather(
            *(conn.list_tools() for conn in self._connectors.values()),
            return_exceptions=True,
        )
        collected: list[dict[str, Any]] = []
        for conn, tools in zip(self._connectors.values(), tool_lists):
            if isinstance(tools, list):
                collected.extend(tools)
            elif getattr(conn, "default_tool", None):
                collected.append(
                    {
                        "server": conn.name,
                        "name": conn.default_tool,
                        "description": conn.description,
                        "connector": conn.name,
                    }
                )
        return collected

    def add_skill(self, skill: Skill | str | Path | list[Any] | tuple[Any, ...]) -> Any:
        """Registers a Skill, directory of skill markdown files, or sequence of skills."""
        if isinstance(skill, (list, tuple)):
            return [self.add_skill(s) for s in skill]
        if callable(skill) and not isinstance(skill, Skill):
            return None
        if isinstance(skill, (str, Path)):
            raw_s = str(skill).strip()
            if raw_s and "\n" not in raw_s and len(raw_s) <= 512:
                try:
                    cand = Path(raw_s)
                    if cand.exists() and cand.is_dir():
                        discovered = SkillRegistry.discover(
                            cand, include_all_markdown=True
                        ).list()
                        for item in discovered:
                            self._skills.append(item)
                        return discovered
                except OSError:
                    pass
        sk = skill if isinstance(skill, Skill) else makeskills(skill)
        if isinstance(sk, list):
            for item in sk:
                self._skills.append(item)
            return sk
        self._skills.append(sk)
        return sk

    def list_skills(self) -> list[Skill]:
        """Returns all registered skills."""
        return list(self._skills)

    @property
    def skills(self) -> list[Skill]:
        """Returns all registered skills."""
        return self.list_skills()

    def get_skill(self, name: str) -> Skill | None:
        """Retrieves a registered skill by name."""
        for s in self._skills:
            if s.name.lower() == name.lower():
                return s
        return None

    def _derive_resource_name(self, raw_resource: Any) -> str:
        """Derives a descriptive, collision-free resource name for string/Path/dict inputs."""
        base = ""
        if isinstance(raw_resource, Path):
            base = raw_resource.stem or raw_resource.name or "resource"
        elif isinstance(raw_resource, str):
            clean = raw_resource.strip()
            if clean and "\n" not in clean and len(clean) <= 512:
                try:
                    cand = Path(clean)
                    if cand.exists():
                        base = cand.stem or cand.name or "resource"
                except OSError:
                    pass
            if not base:
                base = f"text_{hashlib.sha256(clean.encode('utf-8')).hexdigest()[:8]}"
        elif isinstance(raw_resource, dict):
            base = str(
                raw_resource.get("name")
                or raw_resource.get("title")
                or f"resource_{len(self._resources) + 1}"
            ).strip()
        else:
            base = f"resource_{len(self._resources) + 1}"

        base = base or "resource"
        existing = {r.name.lower() for r in self._resources}
        if base.lower() not in existing:
            return base
        idx = 2
        while f"{base}_{idx}".lower() in existing:
            idx += 1
        return f"{base}_{idx}"

    def add_resource(
        self,
        resource: Resource | str | Path | Any,
        extract_graph: bool | None = None,
    ) -> Any:
        """Registers and indexes a Resource or list of resources into vector storage and knowledge graph."""
        if isinstance(resource, (list, tuple)) and not isinstance(resource, (str, Path)):
            return [self.add_resource(r, extract_graph=extract_graph) for r in resource]
        if isinstance(resource, Resource):
            res = resource
        else:
            res = Resource(
                name=self._derive_resource_name(resource),
                documents=resource,
            )
        self._resources.append(res)
        should_extract = self.auto_extract_graph if extract_graph is None else bool(extract_graph)
        with self._graph_lock:
            res.index_into(
                self.vector_store,
                self.graph_store,
                extract_graph=should_extract,
                model=self.model,
            )
        if self.vector_store is not None:
            try:
                count = self.vector_store.count()
                with self._sync_state_lock:
                    self.sync_state["items_synced"] = max(
                        self.sync_state.get("items_synced", 0), count
                    )
            except Exception as exc:
                logger.debug("Failed to refresh vector_store count: %s", exc)
        return res

    def list_resources(self) -> list[Resource]:
        """Returns all registered resource collections."""
        return list(self._resources)

    @property
    def resources(self) -> list[Resource]:
        """Returns all registered resource collections."""
        return self.list_resources()

    def get_resource(self, name: str) -> Resource | None:
        """Retrieves a resource collection by name."""
        for r in self._resources:
            if r.name.lower() == name.lower():
                return r
        return None

    def _save_graph_safe(self) -> None:
        if self.graph_store is not None and hasattr(self.graph_store, "save"):
            with self._graph_lock:
                try:
                    self.graph_store.save()
                except Exception as exc:
                    logger.debug("Failed to persist graph store: %s", exc)

    async def execute_tool_and_index(
        self,
        connector_name: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        extract_graph: bool = False,
    ) -> dict[str, Any]:
        """Executes a connector tool and indexes its results into vector and graph stores if enabled."""
        conn = self.get_connector(connector_name)
        if not conn:
            raise KeyError(f"Connector '{connector_name}' is not registered.")

        args = arguments or {}
        raw_result = await conn.call_tool(tool_name, args)

        is_tool_error = (
            isinstance(raw_result, dict)
            and "error" in raw_result
            and bool(raw_result.get("error"))
            and set(raw_result.keys()) <= {"error", "detail", "code", "status", "message"}
        )

        records: list[dict[str, Any]] = []
        if is_tool_error:
            records = []
        elif isinstance(raw_result, list):
            records = [r if isinstance(r, dict) else {"result": r} for r in raw_result]
        elif isinstance(raw_result, dict):
            records = [raw_result]
        elif raw_result is not None:
            records = [{"result": raw_result}]

        formatted_items: list[str] = []
        live_chunks: list[dict[str, Any]] = []
        live_triples: list[str] = []

        all_docs: list[Document] = []
        pending_relations: list[dict[str, Any]] = []
        for idx, rec in enumerate(records, start=1):
            # 1. Collect chunks for batch vector upsert
            if self.vector_store is not None:
                docs = conn.chunk_record(tool_name, rec)
                if docs:
                    all_docs.extend(docs)

            # 2. Format context and graph triple
            summary_line, chunk_meta, triple = conn.format_record(tool_name, rec, index=idx)
            formatted_items.append(summary_line)
            live_chunks.append(chunk_meta)
            live_triples.append(triple)

            # 3. Collect triple for atomic knowledge graph update
            if self.graph_store is not None:
                parts = [p.strip() for p in triple.split("->")]
                if len(parts) == 3:
                    src, rel, tgt = parts
                    pending_relations.append(
                        {
                            "source": src,
                            "relation": rel,
                            "target": tgt,
                            "metadata": {"source": connector_name},
                        }
                    )

            # 4. Optional deep LLM triple extraction
            if extract_graph and self.graph_store is not None:
                body = str(
                    rec.get("body")
                    or rec.get("content")
                    or rec.get("text")
                    or rec.get("description")
                    or rec.get("snippet")
                    or ""
                )
                if body:
                    deep_triples = await self.model.extract_triples(body[:1200])
                    for t in deep_triples:
                        pending_relations.append(
                            {
                                "source": t["source"],
                                "relation": t["relation"],
                                "target": t["target"],
                                "source_type": t.get("source_type", "Default"),
                                "target_type": t.get("target_type", "Default"),
                            }
                        )

        # Single atomic batch upsert to vector store off the event loop
        if self.vector_store is not None and all_docs:
            await asyncio.to_thread(self.vector_store.add_documents, all_docs)

        # Single atomic graph update & save off the event loop
        if self.graph_store is not None and (pending_relations or hasattr(self.graph_store, "save")):
            def _update_and_save_graph() -> None:
                with self._graph_lock:
                    for rel_item in pending_relations:
                        self.graph_store.add_relation(
                            **rel_item,
                            auto_save=False,
                        )
                    if hasattr(self.graph_store, "save"):
                        try:
                            self.graph_store.save()
                        except Exception as exc:
                            logger.debug("Failed to persist graph store: %s", exc)

            await asyncio.to_thread(_update_and_save_graph)

        try:
            if self.vector_store is not None:
                vs_count = await asyncio.to_thread(self.vector_store.count)
                with self._sync_state_lock:
                    self.sync_state["items_synced"] = max(
                        self.sync_state.get("items_synced", 0), vs_count
                    )
            else:
                with self._sync_state_lock:
                    self.sync_state["items_synced"] = self.sync_state.get("items_synced", 0) + len(
                        records
                    )
        except Exception:
            with self._sync_state_lock:
                self.sync_state["items_synced"] = self.sync_state.get("items_synced", 0) + len(
                    records
                )

        arg_str = ", ".join(f"{k}='{v}'" for k, v in args.items())
        err_msg: str | None = None
        if is_tool_error:
            err_msg = str(raw_result.get("error", "Unknown tool error"))
            section_text = (
                f"### LIVE {connector_name.upper()} TOOL ERROR "
                f"({tool_name}, {arg_str}):\n{err_msg}"
            )
        elif formatted_items:
            section_text = (
                f"### LIVE {connector_name.upper()} TOOL RESULTS "
                f"({tool_name}, {arg_str}, {len(records)} item(s)):\n"
                + "\n\n".join(formatted_items)
            )
        else:
            section_text = (
                f"### LIVE {connector_name.upper()} TOOL RESULTS "
                f"({tool_name}, {arg_str}):\n0 matching items found."
            )

        return {
            "connector": connector_name,
            "tool": tool_name,
            "arguments": args,
            "records": records,
            "section_text": section_text,
            "live_chunks": live_chunks,
            "live_triples": live_triples,
            "error": err_msg,
        }

    @staticmethod
    def _tool_call_key(server: str, tool: str, arguments: dict[str, Any]) -> tuple[str, str, str]:
        """Builds a canonical deduplication key for a (server, tool, sorted_args) call."""
        try:
            args_key = json.dumps(arguments, sort_keys=True, default=str)
        except Exception:
            args_key = repr(sorted((str(k), str(v)) for k, v in arguments.items()))
        return (server, tool, args_key)

    async def _iter_tool_steps(
        self,
        user_message: str,
        max_tool_steps: int | None = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Runs multi-step tool routing and execution, yielding tool_start/tool_result events."""
        clean_msg = (user_message or "").strip().lower()
        conversational_greetings = {
            "hi",
            "hello",
            "hey",
            "hola",
            "greetings",
            "good morning",
            "good afternoon",
            "good evening",
            "how are you",
            "who are you",
            "what can you do",
            "which model is this",
            "which model is getting used",
            "what model is this",
            "what model is being used",
            "help",
            "thanks",
            "thank you",
            "bye",
            "goodbye",
            "test",
            "ping",
        }
        if clean_msg in conversational_greetings:
            yield {
                "type": "_batch_summary",
                "data": {
                    "tool_calls": [],
                    "context_sections": [],
                    "live_chunks": [],
                    "live_triples": [],
                },
            }
            return

        candidate_tools: list[dict[str, Any]] = []
        fallback_calls: list[dict[str, Any]] = []
        unauthenticated_connectors: list[str] = []
        matching_active_conns: list[BaseConnector] = []

        for conn in self._connectors.values():
            try:
                if not conn.matches_intent(user_message):
                    continue
                if not conn.is_authenticated():
                    unauthenticated_connectors.append(conn.name)
                    continue
                matching_active_conns.append(conn)
            except Exception as exc:
                logger.debug("Connector intent/auth check failed for '%s': %s", conn.name, exc)

        if matching_active_conns:
            tool_lists = await asyncio.gather(
                *(conn.list_tools() for conn in matching_active_conns),
                return_exceptions=True,
            )
            for conn, tools in zip(matching_active_conns, tool_lists):
                if isinstance(tools, list):
                    for t in tools:
                        candidate_tools.append(
                            {
                                "server": conn.name,
                                "name": t.get("name", conn.default_tool),
                                "description": t.get("description", conn.description),
                                "inputSchema": t.get("inputSchema", {}),
                            }
                        )
                if conn.default_tool and conn.intent_regex:
                    fallback_calls.append(
                        {
                            "server": conn.name,
                            "tool": conn.default_tool,
                            "arguments": conn.default_args_builder(user_message),
                        }
                    )

        unauth_notes: list[str] = []
        for c_name in unauthenticated_connectors:
            unauth_notes.append(
                f"### CONNECTOR STATUS NOTE ({c_name.upper()}):\n"
                f"The user's query relates to '{c_name}', but this connector is not currently authenticated. "
                f"Instruct the user to log in or configure credentials in the application Settings."
            )

        if not candidate_tools:
            yield {
                "type": "_batch_summary",
                "data": {
                    "tool_calls": [],
                    "context_sections": unauth_notes,
                    "live_chunks": [],
                    "live_triples": [],
                },
            }
            return

        effective_max_steps = max(
            1, int(max_tool_steps if max_tool_steps is not None else self.max_tool_steps)
        )
        context_sections: list[str] = list(unauth_notes)
        live_chunks: list[dict[str, Any]] = []
        live_triples: list[str] = []
        executed: list[dict[str, Any]] = []
        seen_calls: set[tuple[str, str, str]] = set()
        step_summaries: list[str] = []

        for step in range(1, effective_max_steps + 1):
            if step == 1:
                prompt_for_model = user_message
                step_fallbacks: list[dict[str, Any]] | None = fallback_calls
            else:
                summary_snippet = "\n".join(step_summaries)[-2000:]
                prompt_for_model = (
                    f"Original user request: {user_message}\n\n"
                    f"Tool results fetched so far:\n{summary_snippet}\n\n"
                    "If additional follow-up tool calls are needed to answer the request, return them. "
                    "Otherwise return an empty tool_calls list."
                )
                step_fallbacks = None

            decided = await self.model.decide_tool_calls(
                user_message=prompt_for_model,
                candidate_tools=candidate_tools,
                fallback_calls=step_fallbacks,
            )
            if not decided:
                break

            step_calls: list[tuple[str, str, dict[str, Any]]] = []
            for call in decided:
                srv = str(call.get("server") or "")
                tl = str(call.get("tool") or "")
                args = dict(call.get("arguments") or {})

                conn = self.get_connector(srv)
                if conn and (not args or tl == conn.default_tool):
                    defaults = conn.default_args_builder(user_message)
                    for k, v in defaults.items():
                        if k not in args or args[k] in (None, ""):
                            args[k] = v

                call_key = self._tool_call_key(srv, tl, args)
                if call_key in seen_calls:
                    continue
                seen_calls.add(call_key)
                step_calls.append((srv, tl, args))

            if not step_calls:
                break

            for srv, tl, args in step_calls:
                yield {
                    "type": "tool_start",
                    "data": {
                        "step": step,
                        "server": srv,
                        "tool": tl,
                        "arguments": args,
                    },
                }
                try:
                    res = await self.execute_tool_and_index(
                        connector_name=srv,
                        tool_name=tl,
                        arguments=args,
                        extract_graph=False,
                    )
                    context_sections.append(res["section_text"])
                    live_chunks.extend(res["live_chunks"])
                    live_triples.extend(res["live_triples"])
                    items_count = len(res["records"])
                    err_val = res.get("error")
                    executed.append(
                        {
                            "server": srv,
                            "tool": tl,
                            "arguments": args,
                            "items_fetched": items_count,
                            **({"error": err_val} if err_val else {}),
                        }
                    )
                    step_summaries.append(res["section_text"][:800])
                    yield {
                        "type": "tool_result",
                        "data": {
                            "step": step,
                            "server": srv,
                            "tool": tl,
                            "items_fetched": items_count,
                            "error": err_val,
                        },
                    }
                except Exception as err:
                    err_str = str(err)
                    context_sections.append(
                        f"### {srv.upper()} NOTE:\nLive fetch ({tl}) error: {err_str}."
                    )
                    step_summaries.append(f"[{srv}.{tl}] Error: {err_str}")
                    yield {
                        "type": "tool_result",
                        "data": {
                            "step": step,
                            "server": srv,
                            "tool": tl,
                            "items_fetched": 0,
                            "error": err_str,
                        },
                    }

        yield {
            "type": "_batch_summary",
            "data": {
                "tool_calls": executed,
                "context_sections": context_sections,
                "live_chunks": live_chunks,
                "live_triples": live_triples,
            },
        }

    async def route_and_execute(
        self,
        user_message: str,
        max_tool_steps: int | None = None,
    ) -> dict[str, Any]:
        """Routes a prompt to appropriate connector tools and executes them across up to max_tool_steps."""
        summary: dict[str, Any] = {
            "tool_calls": [],
            "context_sections": [],
            "live_chunks": [],
            "live_triples": [],
        }
        async for ev in self._iter_tool_steps(user_message, max_tool_steps=max_tool_steps):
            if ev["type"] == "_batch_summary":
                summary = ev["data"]
        return summary

    async def chat_stream(
        self,
        message: str,
        history: list[ChatMessagePayload] | list[dict[str, str]] | None = None,
        use_rag: bool = True,
        session_id: str | None = None,
        use_tools: bool = True,
        max_tool_steps: int | None = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Streams a chat response token-by-token with live RAG, session memory, and tool events."""
        context_sections: list[str] = []
        live_tool_chunks: list[dict[str, Any]] = []
        live_tool_triples: list[str] = []
        executed_tools: list[dict[str, Any]] = []

        # 1. On-demand multi-step tool calling
        if use_tools:
            try:
                batch: dict[str, Any] = {}
                async for ev in self._iter_tool_steps(message, max_tool_steps=max_tool_steps):
                    if ev["type"] in ("tool_start", "tool_result"):
                        yield ev
                    elif ev["type"] == "_batch_summary":
                        batch = ev["data"]
                executed_tools = batch.get("tool_calls", [])
                context_sections.extend(batch.get("context_sections", []))
                live_tool_chunks.extend(batch.get("live_chunks", []))
                live_tool_triples.extend(batch.get("live_triples", []))
            except Exception as e:
                context_sections.append(f"### TOOL ROUTER NOTE:\nError: {e}")

        # 2. Local Hybrid RAG retrieval (run off-thread to keep asyncio event loop responsive)
        if use_rag:
            retrieval = await asyncio.to_thread(
                self.rag_engine.retrieve_context,
                message,
                max_hops=self.max_hops,
            )
            rag_str = retrieval.get("formatted_context", "")
            if rag_str and rag_str != "No relevant past context or graph facts found.":
                context_sections.append(rag_str)
        else:
            retrieval = {"chunks": [], "graph_triples": [], "entities_detected": []}

        merged_chunks = list(live_tool_chunks)
        for c in retrieval.get("chunks", []):
            merged_chunks.append(c)

        merged_triples = list(
            dict.fromkeys(live_tool_triples + retrieval.get("graph_triples", []))
        )

        if use_rag or live_tool_chunks or executed_tools:
            first_call = executed_tools[0] if executed_tools else None
            context_data = {
                "chunks": merged_chunks[:6],
                "graph_triples": merged_triples[:8],
                "entities_detected": retrieval.get("entities_detected", []),
                "tool_called": first_call.get("tool") if first_call else None,
                "tool_calls": executed_tools,
            }
            yield {"type": "context", "data": context_data}

        context_str = (
            "\n\n".join(context_sections) if context_sections else "No external context required."
        )

        skills_section = ""
        if self._skills:
            skills_block = "\n\n".join(s.format_prompt() for s in self._skills)
            skills_section = (
                f"\n\n=== SPECIALIZED SKILLS & GUIDELINES ===\n"
                f"{skills_block}\n"
                f"========================================"
            )

        system_prompt = (
            f"You are {self.name}, an AI assistant with access to connected tools and knowledge.\n"
            "Use the live tool results, specialized skills, and context below to answer accurately and concisely. "
            "If tools were executed in the context above, confirm their execution and report the results to the user.\n\n"
            f"=== CONTEXT ===\n{context_str}\n==============="
            f"{skills_section}"
        )

        # Load prior session turns automatically when history is empty and session_id is given
        effective_history: list[Any]
        if history:
            effective_history = list(history)
        elif session_id:
            effective_history = self.get_session(session_id)
        else:
            effective_history = []

        messages = [{"role": "system", "content": system_prompt}]
        for turn in effective_history:
            if isinstance(turn, dict):
                messages.append(
                    {"role": str(turn.get("role", "user")), "content": str(turn.get("content", ""))}
                )
            else:
                messages.append({"role": turn.role, "content": turn.content})
        messages.append({"role": "user", "content": message})

        t_start = time.perf_counter()
        full_tokens: list[str] = []
        async for token in self.model.chat_stream(messages):
            full_tokens.append(token)
            yield {"type": "token", "data": token}

        latency_ms = (time.perf_counter() - t_start) * 1000.0
        assistant_response = "".join(full_tokens)

        if session_id:
            await asyncio.to_thread(
                self.append_session_turns,
                session_id,
                [
                    {"role": "user", "content": message},
                    {"role": "assistant", "content": assistant_response},
                ],
            )

        if getattr(self, "mlflow_tracker", None) and self.mlflow_tracker.is_available():
            await asyncio.to_thread(
                self.mlflow_tracker.log_chat_turn,
                message=message,
                response=assistant_response,
                latency_ms=latency_ms,
                model=getattr(self.model, "model_name", "custom"),
                chunks_retrieved=len(merged_chunks)
                if "merged_chunks" in locals()
                else len(live_tool_chunks),
                graph_triples=len(merged_triples)
                if "merged_triples" in locals()
                else len(live_tool_triples),
                tools_executed=executed_tools,
                session_id=session_id,
            )

        yield {
            "type": "done",
            "data": {"latency_ms": round(latency_ms, 2), "session_id": session_id},
        }

    async def chat(
        self,
        message: str,
        history: list[ChatMessagePayload] | list[dict[str, str]] | None = None,
        use_rag: bool = True,
        session_id: str | None = None,
        use_tools: bool = True,
        max_tool_steps: int | None = None,
    ) -> str:
        """Executes a complete non-streaming chat turn and returns the response string."""
        buf = []
        async for event in self.chat_stream(
            message,
            history,
            use_rag,
            session_id=session_id,
            use_tools=use_tools,
            max_tool_steps=max_tool_steps,
        ):
            if event["type"] == "token":
                buf.append(event["data"])
        return "".join(buf)

    @staticmethod
    async def _build_sync_args(
        conn: BaseConnector,
        tool_name: str,
        query: str | None,
        max_results: int,
    ) -> dict[str, Any]:
        """Builds tool-schema-aware default arguments for `/sync/{connector_name}`."""
        props: dict[str, Any] = {}
        try:
            tools = await conn.list_tools()
            for t in tools or []:
                if isinstance(t, dict) and t.get("name") == tool_name:
                    schema = t.get("inputSchema") or t.get("parameters") or {}
                    if isinstance(schema, dict) and isinstance(schema.get("properties"), dict):
                        props = schema["properties"]
                    break
        except Exception as exc:
            logger.debug("Could not inspect tool schema for '%s.%s': %s", conn.name, tool_name, exc)

        args: dict[str, Any] = {}
        if props:
            if query:
                if "url" in props and "query" not in props:
                    args["url"] = query
                elif "subpath" in props and "query" not in props:
                    args["subpath"] = query
                elif "path" in props and "query" not in props:
                    args["path"] = query
                else:
                    args["query"] = query
            elif conn.name == "gmail" and "query" in props:
                args["query"] = "label:INBOX"
            if "max_results" in props:
                args["max_results"] = max_results
            return args

        if query:
            args["query"] = query
        elif conn.name == "gmail":
            args["query"] = "label:INBOX"
        if conn.name != "web_fetch":
            args["max_results"] = max_results
        return args

    @property
    def fastapi_app(self) -> FastAPI:
        """Builds and returns the configured FastAPI server."""
        if self._fastapi_app is not None:
            return self._fastapi_app

        app_ref = self

        @asynccontextmanager
        async def lifespan(_app: FastAPI):
            yield
            await app_ref.aclose()

        api = FastAPI(
            title=self.name,
            description=self.description,
            version=self.version,
            lifespan=lifespan,
        )

        if app_ref.cors_origins is None:
            resolved_origins = list(DEFAULT_CORS_ORIGINS)
            origin_regex: str | None = DEFAULT_CORS_ORIGIN_REGEX
            allow_creds = False
        else:
            resolved_origins = list(app_ref.cors_origins)
            origin_regex = None
            allow_creds = "*" not in resolved_origins
        api.add_middleware(
            CORSMiddleware,
            allow_origins=resolved_origins,
            allow_origin_regex=origin_regex,
            allow_credentials=allow_creds,
            allow_methods=["*"],
            allow_headers=["*"],
        )

        async def _require_api_key(request: Request) -> None:
            if not app_ref.api_key:
                return
            expected = app_ref.api_key
            provided: str | None = request.headers.get("X-API-Key")
            if not provided:
                auth_header = request.headers.get("Authorization", "")
                if auth_header.lower().startswith("bearer "):
                    provided = auth_header[7:].strip()
            if not provided or not hmac.compare_digest(provided, expected):
                raise HTTPException(status_code=401, detail="Invalid or missing API key.")

        auth_deps = [Depends(_require_api_key)]

        # ---------------- Chat Route ----------------
        @api.post("/chat", tags=["Chat"], dependencies=auth_deps)
        async def chat_route(req: ChatRequestPayload):
            async def event_generator():
                try:
                    async for ev in app_ref.chat_stream(
                        req.message,
                        req.history,
                        req.use_rag,
                        session_id=req.session_id,
                        use_tools=req.use_tools,
                    ):
                        ev_type = ev["type"]
                        if ev_type == "tool_start":
                            yield f"event: tool_start\ndata: {json.dumps(ev['data'])}\n\n"
                        elif ev_type == "tool_result":
                            yield f"event: tool_result\ndata: {json.dumps(ev['data'])}\n\n"
                        elif ev_type == "context":
                            yield f"event: context\ndata: {json.dumps(ev['data'])}\n\n"
                        elif ev_type == "token":
                            yield f"event: delta\ndata: {json.dumps({'token': ev['data']})}\n\n"
                        elif ev_type == "done":
                            yield f"event: done\ndata: {json.dumps(ev['data'])}\n\n"
                except Exception as err:
                    yield f"event: error\ndata: {json.dumps({'stage': 'chat', 'detail': str(err)})}\n\n"

            return StreamingResponse(
                event_generator(),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "Connection": "keep-alive",
                    "X-Accel-Buffering": "no",
                },
            )

        # ---------------- Session Memory Routes ----------------
        @api.get("/sessions", tags=["Sessions"], dependencies=auth_deps)
        def list_sessions_route():
            return {"sessions": app_ref.list_sessions()}

        @api.get("/sessions/{session_id}", tags=["Sessions"], dependencies=auth_deps)
        def get_session_route(session_id: str):
            with app_ref._session_lock:
                if session_id not in app_ref._sessions:
                    raise HTTPException(
                        status_code=404, detail=f"Session '{session_id}' not found."
                    )
                return {"session_id": session_id, "messages": app_ref.get_session(session_id)}

        @api.delete("/sessions/{session_id}", tags=["Sessions"], dependencies=auth_deps)
        def delete_session_route(session_id: str):
            if not app_ref.delete_session(session_id):
                raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found.")
            return {"status": "deleted", "session_id": session_id}

        # ---------------- Connectors & Sync Routes ----------------
        def _servers_payload() -> dict[str, Any]:
            return {
                "servers": [
                    {
                        "name": c.name,
                        "description": c.description,
                        "is_ready": c.is_authenticated(),
                        "default_tool": c.default_tool,
                    }
                    for c in app_ref.list_connectors()
                ]
            }

        @api.get("/sync/servers", tags=["Sync"], dependencies=auth_deps)
        def list_sync_servers():
            return _servers_payload()

        @api.get("/connectors", tags=["Sync"], dependencies=auth_deps)
        def list_servers():
            return _servers_payload()

        @api.get("/connectors/{name}/tools", tags=["Sync"], dependencies=auth_deps)
        async def connector_tools_route(name: str):
            conn = app_ref.get_connector(name)
            if not conn:
                raise HTTPException(status_code=404, detail=f"Connector '{name}' not found.")
            tools = await conn.list_tools()
            return {"connector": name, "tools": tools}

        @api.get("/sync/status", tags=["Sync"], dependencies=auth_deps)
        def sync_status():
            with app_ref._sync_state_lock:
                return dict(app_ref.sync_state)

        @api.post("/sync/{connector_name}", tags=["Sync"], dependencies=auth_deps)
        async def sync_endpoint(
            connector_name: str,
            req: SyncRequestPayload,
            background_tasks: BackgroundTasks,
        ):
            conn = app_ref.get_connector(connector_name)
            if not conn:
                raise HTTPException(
                    status_code=404, detail=f"Connector '{connector_name}' not found."
                )

            tool = req.tool_name or conn.default_tool
            if req.arguments:
                args = dict(req.arguments)
            else:
                args = await app_ref._build_sync_args(
                    conn=conn,
                    tool_name=tool,
                    query=req.query,
                    max_results=req.max_results,
                )

            sync_lock = app_ref._sync_locks.setdefault(connector_name, asyncio.Lock())

            async def _bg_task():
                async with sync_lock:
                    with app_ref._sync_state_lock:
                        app_ref._active_sync_count += 1
                        app_ref.sync_state["is_syncing"] = True
                        app_ref.sync_state["source"] = connector_name
                        app_ref.sync_state["error"] = None
                        app_ref.sync_state["progress"] = f"Syncing {connector_name}..."
                    try:
                        await app_ref.execute_tool_and_index(
                            connector_name=connector_name,
                            tool_name=tool,
                            arguments=args,
                            extract_graph=req.extract_graph,
                        )
                        with app_ref._sync_state_lock:
                            app_ref.sync_state["progress"] = "Sync completed successfully."
                            app_ref.sync_state["last_synced_at"] = (
                                datetime.now(timezone.utc).isoformat()
                            )
                    except Exception as err:
                        with app_ref._sync_state_lock:
                            app_ref.sync_state["error"] = str(err)
                            app_ref.sync_state["progress"] = "Sync failed."
                    finally:
                        with app_ref._sync_state_lock:
                            app_ref._active_sync_count = max(
                                0, app_ref._active_sync_count - 1
                            )
                            if app_ref._active_sync_count == 0:
                                app_ref.sync_state["is_syncing"] = False

            background_tasks.add_task(_bg_task)
            return {
                "status": "started",
                "message": f"Background sync initiated for '{connector_name}'.",
            }

        # ---------------- Auth Routes ----------------
        @api.get("/auth/status", tags=["Auth"], dependencies=auth_deps)
        def auth_status():
            out = {}
            for c in app_ref.list_connectors():
                has_creds = False
                if hasattr(c, "oauth") and hasattr(c.oauth, "has_credentials"):
                    has_creds = c.oauth.has_credentials()
                elif hasattr(c, "has_credentials"):
                    has_creds = (
                        c.has_credentials()
                        if callable(c.has_credentials)
                        else bool(c.has_credentials)
                    )
                else:
                    has_creds = c.is_authenticated()

                is_auth = c.is_authenticated()
                if is_auth:
                    status_str = "connected"
                elif has_creds:
                    status_str = "needs_login"
                else:
                    status_str = "unconfigured"

                out[c.name] = {
                    "status": status_str,
                    "has_credentials": bool(has_creds),
                    "is_authenticated": bool(is_auth),
                }
            return out

        @api.post("/auth/gmail/upload-credentials", tags=["Auth"], dependencies=auth_deps)
        async def upload_creds(file: UploadFile = File(...)):
            chunks: list[bytes] = []
            total_bytes = 0
            chunk_size = 64 * 1024
            while True:
                piece = await file.read(chunk_size)
                if not piece:
                    break
                total_bytes += len(piece)
                if total_bytes > DEFAULT_MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=(
                            f"Credentials file exceeds maximum allowed size "
                            f"({DEFAULT_MAX_UPLOAD_BYTES // 1024} KiB)."
                        ),
                    )
                chunks.append(piece)
            content = b"".join(chunks)

            gmail_conn = app_ref.get_connector("gmail")
            if gmail_conn is not None and hasattr(gmail_conn, "oauth"):
                try:
                    saved_path = gmail_conn.oauth.save_credentials(content)
                except (ValueError, json.JSONDecodeError) as err:
                    raise HTTPException(status_code=400, detail=str(err)) from err
                return {"status": "saved", "path": str(saved_path)}
            return {"status": "error", "message": "Gmail connector not registered."}

        @api.post("/auth/gmail/login", tags=["Auth"], dependencies=auth_deps)
        async def login_gmail_route():
            gmail_conn = app_ref.get_connector("gmail")
            if gmail_conn is None or not hasattr(gmail_conn, "oauth"):
                return {"status": "error", "message": "Gmail connector not registered."}

            auth_fn = gmail_conn.oauth.authenticate

            def _run_auth() -> Any:
                try:
                    sig = inspect.signature(auth_fn)
                    if "timeout" in sig.parameters:
                        return auth_fn(timeout=120)
                except (TypeError, ValueError):
                    pass
                return auth_fn()

            try:
                creds = await asyncio.wait_for(asyncio.to_thread(_run_auth), timeout=120.0)
                return {"status": "success", "authenticated": bool(getattr(creds, "valid", True))}
            except FileNotFoundError as err:
                raise HTTPException(status_code=400, detail=str(err)) from err
            except ImportError as err:
                raise HTTPException(
                    status_code=501,
                    detail=f"Google OAuth extras not installed: {err}",
                ) from err
            except (TimeoutError, asyncio.TimeoutError) as err:
                raise HTTPException(
                    status_code=504,
                    detail="OAuth login timed out waiting for browser authorization.",
                ) from err

        @api.post("/auth/gmail/disconnect", tags=["Auth"], dependencies=auth_deps)
        def disconnect_gmail_route():
            gmail_conn = app_ref.get_connector("gmail")
            if gmail_conn is not None and hasattr(gmail_conn, "oauth"):
                gmail_conn.oauth.disconnect()
            return {"status": "disconnected"}

        # ---------------- Graph Routes ----------------
        @api.get("/graph/data", tags=["Graph"], dependencies=auth_deps)
        def graph_data_route():
            palette = {
                "Person": "#a1a1aa",
                "Email": "#e4e4e7",
                "Topic": "#71717a",
                "Organization": "#d4d4d8",
                "Date": "#52525b",
                "Default": "#71717a",
            }
            if app_ref.graph_store is None:
                return {
                    "nodes": [],
                    "links": [],
                    "stats": {"total_nodes": 0, "total_edges": 0},
                    "tokens": {
                        "canvas": "#09090b",
                        "palette": palette,
                    },
                }

            with app_ref._graph_lock:
                if hasattr(app_ref.graph_store, "load"):
                    app_ref.graph_store.load()
                payload = app_ref.graph_store.get_3d_payload()
                stats = (
                    app_ref.graph_store.get_stats()
                    if hasattr(app_ref.graph_store, "get_stats")
                    else {
                        "total_nodes": len(payload.get("nodes", [])),
                        "total_edges": len(payload.get("links", [])),
                    }
                )
            return {
                "nodes": payload["nodes"],
                "links": payload["links"],
                "stats": stats,
                "tokens": {
                    "canvas": "#09090b",
                    "palette": palette,
                },
            }

        @api.get(
            "/graph/export",
            response_class=HTMLResponse,
            tags=["Graph"],
            dependencies=auth_deps,
        )
        def graph_export_route():
            if app_ref.graph_store is None:
                return HTMLResponse(
                    content=(
                        "<html><body style='background:#09090b;color:#e4e4e7;font-family:sans-serif;padding:40px;'>"
                        "<h2>Knowledge Graph Not Configured</h2>"
                        "<p>Provide <code>Visualize_graph=networkx(...)</code> or <code>in_memory_graph()</code> to BaseApp to enable graph visualization.</p>"
                        "</body></html>"
                    )
                )
            from synapse.storage.graph_exporter import GraphExporter

            with app_ref._graph_lock:
                html_content = GraphExporter.render_html(app_ref.graph_store)
            try:
                if app_ref.data_dir.exists():
                    export_path = app_ref.data_dir / "graph_preview.html"
                    export_path.write_text(html_content, encoding="utf-8")
            except Exception as exc:
                logger.debug("Failed to cache graph_preview.html: %s", exc)
            return HTMLResponse(content=html_content)

        # ---------------- MCP Export Route ----------------
        @api.get("/mcp/export", tags=["MCP"], dependencies=auth_deps)
        def mcp_export_route():
            from synapse.export.mcp_exporter import MCPExporter

            return {
                "mcpServers": MCPExporter.to_claude_desktop_config(app_ref)["mcpServers"],
                "tools": MCPExporter.to_tools_list(app_ref),
            }

        # ---------------- Inspector Dashboard Route ----------------
        @api.get("/info", tags=["Inspector"], dependencies=auth_deps)
        def app_info():
            provider = type(app_ref.model).__name__.replace("Model", "")
            m_name = getattr(app_ref.model, "model_name", "Unknown")
            return {
                "title": app_ref.name,
                "version": app_ref.version,
                "model_provider": provider,
                "model_name": m_name,
                "model_display": f"{provider} ({m_name})",
                "connectors_count": len(app_ref._connectors),
                "skills_count": len(app_ref._skills),
                "resources_count": len(app_ref._resources),
                "auth_required": bool(app_ref.api_key),
                "turbo": _get_accel_status(),
            }

        @api.get("/", response_class=HTMLResponse, tags=["Inspector"])
        @api.get("/inspector", response_class=HTMLResponse, tags=["Inspector"])
        def inspector_dashboard():
            from synapse.inspector.template import render_inspector_html

            provider = type(app_ref.model).__name__.replace("Model", "")
            m_name = getattr(app_ref.model, "model_name", "Unknown")
            model_display = f"{provider} ({m_name})"
            return HTMLResponse(content=render_inspector_html(model_display=model_display))

        # ---------------- Skills & Resources Routes ----------------
        @api.get("/skills", tags=["Skills"], dependencies=auth_deps)
        def list_skills_route():
            return {"skills": [s.to_dict() for s in app_ref.list_skills()]}

        @api.get("/resources", tags=["Resources"], dependencies=auth_deps)
        def list_resources_route():
            return {"resources": [r.to_dict() for r in app_ref.list_resources()]}

        # ---------------- Static Previews (Sandboxed Active Content) ----------------
        sandboxed_preview_suffixes = {".html", ".htm", ".svg", ".js"}
        inline_preview_suffixes = {".png", ".jpg", ".jpeg", ".css"}
        allowed_preview_suffixes = sandboxed_preview_suffixes | inline_preview_suffixes

        @api.get("/preview/{file_path:path}", tags=["System"], dependencies=auth_deps)
        def safe_preview_file(file_path: str):
            base_dir = app_ref.data_dir.resolve()
            if not base_dir.exists():
                raise HTTPException(status_code=404, detail="Preview directory not found.")
            target = (base_dir / (file_path or "graph_preview.html")).resolve()
            if not target.is_relative_to(base_dir) or not target.is_file():
                raise HTTPException(status_code=404, detail="Preview file not found.")
            suffix = target.suffix.lower()
            if suffix not in allowed_preview_suffixes:
                raise HTTPException(status_code=403, detail="File type is not permitted via /preview.")
            if suffix in sandboxed_preview_suffixes:
                safe_fname = target.name.replace('"', "_")
                return FileResponse(
                    target,
                    headers={
                        "Content-Security-Policy": "sandbox; default-src 'none'",
                        "X-Content-Type-Options": "nosniff",
                        "Content-Disposition": f'attachment; filename="{safe_fname}"',
                    },
                )
            return FileResponse(target, headers={"X-Content-Type-Options": "nosniff"})

        @api.get("/health", tags=["System"])
        async def health_probe():
            provider_type = type(app_ref.model).__name__.replace("Model", "").lower()
            model_status = "unconfigured"

            if provider_type == "ollama":
                base_url = getattr(app_ref.model, "base_url", "http://localhost:11434")
                try:
                    import httpx

                    async with httpx.AsyncClient(timeout=0.4) as client:
                        res = await client.get(f"{base_url}/api/tags")
                        model_status = "ready" if res.status_code == 200 else "unreachable"
                except Exception:
                    model_status = "unreachable"
            elif provider_type in ("openai", "gemini"):
                api_key = getattr(app_ref.model, "api_key", None)
                model_status = "ready" if bool(api_key) else "needs_api_key"
            else:
                model_status = "ready"

            gmail_conn = app_ref.get_connector("gmail")
            gmail_ready = gmail_conn.is_authenticated() if gmail_conn else False
            chroma_path = app_ref.data_dir / "chroma_db"

            v_count = 0
            if app_ref.vector_store is not None:
                try:
                    v_count = app_ref.vector_store.count()
                except Exception:
                    v_count = 0

            g_count = 0
            if app_ref.graph_store is not None:
                try:
                    with app_ref._graph_lock:
                        if hasattr(app_ref.graph_store, "graph"):
                            g_count = app_ref.graph_store.graph.number_of_nodes()
                        elif hasattr(app_ref.graph_store, "count_nodes"):
                            g_count = app_ref.graph_store.count_nodes()
                        else:
                            g_count = len(app_ref.graph_store.get_3d_payload().get("nodes", []))
                except Exception:
                    g_count = 0

            storage_status = "disabled"
            vector_backend_key = "chroma_db"
            if app_ref.vector_store is not None:
                db_obj = getattr(app_ref.vector_store, "database", app_ref.vector_store)
                db_cls = type(db_obj).__name__.lower()
                if "qdrant" in db_cls:
                    vector_backend_key = "qdrant"
                    storage_status = "ready"
                elif "pgvector" in db_cls:
                    vector_backend_key = "pgvector"
                    storage_status = "ready"
                elif "inmemory" in db_cls:
                    vector_backend_key = "in_memory"
                    storage_status = "ready"
                else:
                    storage_status = (
                        "ready"
                        if (chroma_path.exists() or getattr(db_obj, "client", None) is not None)
                        else "initialized"
                    )

            services_dict: dict[str, str] = {
                provider_type: model_status,
                vector_backend_key: storage_status,
            }
            if vector_backend_key != "chroma_db" and app_ref.vector_store is None:
                services_dict["chroma_db"] = "disabled"
            if gmail_conn is not None or not app_ref._connectors:
                services_dict["gmail_connector"] = "connected" if gmail_ready else "disconnected"
            for conn in app_ref.list_connectors():
                if conn.name != "gmail":
                    services_dict[f"{conn.name}_connector"] = (
                        "connected" if conn.is_authenticated() else "disconnected"
                    )

            return {
                "status": "online",
                "app": app_ref.name,
                "version": app_ref.version,
                "model": getattr(app_ref.model, "model_name", "unknown"),
                "model_provider": provider_type,
                "services": services_dict,
                "connectors": [c.name for c in app_ref.list_connectors()],
                "skills": [s.name for s in app_ref.list_skills()],
                "resources": [r.name for r in app_ref.list_resources()],
                "resource_items": sum(len(r.documents) for r in app_ref.list_resources()),
                "mcp_servers": [
                    {"name": c.name, "is_ready": c.is_authenticated()}
                    for c in app_ref.list_connectors()
                ],
                "vector_items": v_count,
                "graph_nodes": g_count,
                "turbo": _get_accel_status(),
            }

        self._fastapi_app = api
        return self._fastapi_app

    def create_app(self) -> FastAPI:
        """Returns the configured FastAPI application instance."""
        return self.fastapi_app

    @property
    def app(self) -> FastAPI:
        """Alias property for `fastapi_app`."""
        return self.fastapi_app

    @staticmethod
    async def _close_resource(
        obj: Any,
        seen_ids: set[int],
        method_order: tuple[str, ...] = ("aclose", "close"),
    ) -> None:
        if obj is None or id(obj) in seen_ids:
            return
        seen_ids.add(id(obj))
        for method_name in method_order:
            fn = getattr(obj, method_name, None)
            if callable(fn):
                try:
                    res = fn()
                    if inspect.isawaitable(res):
                        await res
                    return
                except Exception as exc:
                    logger.debug("Error closing %s via %s: %s", type(obj).__name__, method_name, exc)

    async def aclose(self) -> None:
        """Asynchronously cleans up model, connector, vector database, and graph store resources."""
        seen_ids: set[int] = set()
        await self._close_resource(self.model, seen_ids, method_order=("close", "aclose"))

        for conn in self._connectors.values():
            await self._close_resource(conn, seen_ids)

        if self.vector_store is not None:
            db_obj = getattr(self.vector_store, "database", None)
            client_obj = getattr(db_obj, "client", None) if db_obj is not None else None
            await self._close_resource(self.vector_store, seen_ids)
            await self._close_resource(db_obj, seen_ids)
            await self._close_resource(client_obj, seen_ids, method_order=("close", "aclose"))

        if self.graph_store is not None:
            driver_obj = getattr(self.graph_store, "driver", None)
            await self._close_resource(self.graph_store, seen_ids)
            await self._close_resource(driver_obj, seen_ids, method_order=("close", "aclose"))

    def close(self) -> None:
        """Synchronously closes all application resources."""
        try:
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self.aclose())
            except RuntimeError:
                asyncio.run(self.aclose())
        except Exception as exc:
            logger.debug("Error during synchronous BaseApp.close(): %s", exc)

    def to_mcp_server(self, name: str | None = None) -> Any:
        """Converts all registered connectors into an official MCP Server instance."""
        from synapse.export.mcp_exporter import MCPExporter

        return MCPExporter.create_mcp_server(self, name=name or self.name)

    def run_mcp(self, transport: str = "stdio", **kwargs: Any) -> None:
        """Runs all app connectors as an official MCP server over stdio, SSE, or HTTP."""
        server = self.to_mcp_server()
        server.run(transport=transport, **kwargs)

    def run(
        self,
        host: str = "127.0.0.1",
        port: int = 8000,
        reload: bool = False,
    ) -> None:
        """Launches the Synapse server and interactive web inspector."""
        import uvicorn

        print(f"\n🚀 Synapse [{self.name}] online at http://{host}:{port}")
        print(f"📊 Interactive Inspector: http://{host}:{port}/inspector")
        print(f"📖 OpenAPI Docs: http://{host}:{port}/docs\n")
        uvicorn.run(self.fastapi_app, host=host, port=port, reload=reload)


# Developer-friendly alias
SynapseApp = BaseApp
