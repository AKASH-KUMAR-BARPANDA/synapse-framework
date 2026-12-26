"""Synapse — Modular Multi-MCP & Hybrid RAG Application Framework.

Clean, modular package organization:
- `from synapse import BaseApp`
- `from synapse.connectors import makeconnectors, GmailConnector, NotionConnector, ...`
- `from synapse.models import ollama, gemini, openai, OllamaModel, ...`
- `from synapse.database import chromadb, in_memory, qdrant, ChromaDB, ...`
- `from synapse.embeddings import fastembed, minilm, resolve_embedding, ...`
- `from synapse.graph import networkx, neo4j, NetworkXGraph, ...`
- `from synapse.skills import makeskills, Skill, load_premade_skill, ...`
- `from synapse.resource import Resource`
- `from synapse.storage import vectorStorage, VectorStorage`
- `from synapse.telemetry import MLflowTracker, track_run`
- `from synapse.export import MCPExporter, GraphExporter`
- `from synapse.oauth import GoogleOAuthService, NotionAuthService`
- `from synapse.rag import HybridRAGEngine, DocumentChunker`
"""

from __future__ import annotations

import importlib
from typing import Any

from synapse.config import APP_VERSION

__version__ = APP_VERSION

_LAZY_SUBMODULES: dict[str, str] = {
    "connectors": "synapse.connectors",
    "database": "synapse.database",
    "embeddings": "synapse.embeddings",
    "export": "synapse.export",
    "graph": "synapse.graph",
    "mlflow": "synapse.telemetry",
    "models": "synapse.models",
    "oauth": "synapse.oauth",
    "rag": "synapse.rag",
    "resource": "synapse.resource",
    "resources": "synapse.resources",
    "skills": "synapse.skills",
    "storage": "synapse.storage",
    "telemetry": "synapse.telemetry",
}

__all__ = [
    "BaseApp",
    "SynapseApp",
    "__version__",
    "connectors",
    "database",
    "embeddings",
    "export",
    "graph",
    "mlflow",
    "models",
    "oauth",
    "rag",
    "resource",
    "skills",
    "storage",
    "telemetry",
]


def __getattr__(name: str) -> Any:
    if name in ("BaseApp", "SynapseApp"):
        app_mod = importlib.import_module("synapse.app")
        val = getattr(app_mod, name)
        globals()[name] = val
        return val
    target = _LAZY_SUBMODULES.get(name)
    if target is not None:
        mod = importlib.import_module(target)
        globals()[name] = mod
        return mod
    raise AttributeError(f"module 'synapse' has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
