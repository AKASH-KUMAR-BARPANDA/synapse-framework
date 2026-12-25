"""Pluggable embedding providers and model resolution engine for Synapse."""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import logging
import math
import os
import re
import threading
import warnings
from typing import Any

from synapse.config import DEFAULT_EMBEDDING_MODEL
from synapse.types import Embeddings

logger = logging.getLogger("synapse.embeddings")

_SUPPORTED_FASTEMBED_MODELS: set[str] | None = None
_SUPPORTED_MODELS_LOCK = threading.Lock()


def _has_module(module_name: str) -> bool:
    """Returns True if a Python module can be located without importing it."""
    return importlib.util.find_spec(module_name) is not None


class PurePythonHashEmbeddings(Embeddings):
    """Zero-dependency deterministic token-hashed unit embeddings (384-d by default)."""

    def __init__(self, dim: int = 384) -> None:
        if dim <= 0:
            raise ValueError(f"Embedding dimension must be positive, got {dim}.")
        self.dim = int(dim)

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        clean = (text or "").lower()
        tokens = re.findall(r"[a-z0-9]+(?:[_-][a-z0-9]+)*", clean) or ([clean] if clean else [])
        if not tokens:
            return vec

        for token in tokens:
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % self.dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign

        # Add character trigrams for subword/fuzzy matching resilience
        if len(clean) >= 3:
            for i in range(len(clean) - 2):
                trigram = clean[i : i + 3]
                digest = hashlib.sha256(trigram.encode("utf-8")).digest()
                idx = int.from_bytes(digest[:4], "big") % self.dim
                sign = 0.25 if (digest[4] & 1) == 0 else -0.25
                vec[idx] += sign

        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0.0:
            return vec
        inv = 1.0 / norm
        return [v * inv for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embeds a list of documents using pure-Python feature hashing."""
        return [self._embed_one(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        """Embeds a query string using pure-Python feature hashing."""
        return self._embed_one(text)


class _DirectFastEmbedAdapter(Embeddings):
    """Direct adapter over `fastembed.TextEmbedding` without LangChain wrappers."""

    def __init__(
        self,
        model_name: str,
        max_length: int | None = None,
        cache_dir: str | None = None,
        threads: int | None = None,
        providers: list[Any] | None = None,
        doc_embed_type: str = "default",
        batch_size: int = 256,
        parallel: int | None = None,
        **extra_kwargs: Any,
    ) -> None:
        from fastembed import TextEmbedding

        init_kwargs: dict[str, Any] = dict(extra_kwargs)
        if max_length is not None:
            init_kwargs["max_length"] = max_length
        if cache_dir is not None:
            init_kwargs["cache_dir"] = cache_dir
        if threads is not None:
            init_kwargs["threads"] = threads
        if providers is not None:
            init_kwargs["providers"] = providers

        self._model = TextEmbedding(model_name=model_name, **init_kwargs)
        self._doc_embed_type = doc_embed_type
        self._batch_size = batch_size
        self._parallel = parallel

    @staticmethod
    def _to_float_list(vec: Any) -> list[float]:
        if hasattr(vec, "tolist"):
            return [float(x) for x in vec.tolist()]
        return [float(x) for x in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if self._doc_embed_type == "passage" and hasattr(self._model, "passage_embed"):
            raw = self._model.passage_embed(
                texts, batch_size=self._batch_size, parallel=self._parallel
            )
        else:
            raw = self._model.embed(
                texts, batch_size=self._batch_size, parallel=self._parallel
            )
        return [self._to_float_list(vec) for vec in raw]

    def embed_query(self, text: str) -> list[float]:
        if hasattr(self._model, "query_embed"):
            first = next(iter(self._model.query_embed(text)))
        else:
            first = next(iter(self._model.embed([text])))
        return self._to_float_list(first)


class _DirectOpenAIEmbeddings(Embeddings):
    """Minimal httpx-based OpenAI embeddings fallback when langchain-openai is absent."""

    def __init__(
        self,
        model: str = "text-embedding-3-small",
        api_key: str | None = None,
        base_url: str = "https://api.openai.com/v1",
        timeout: float = 60.0,
    ) -> None:
        self.model = model
        self.api_key = api_key or os.getenv("OPENAI_API_KEY", "")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _embed_batch(self, inputs: list[str]) -> list[list[float]]:
        if not inputs:
            return []
        if not self.api_key:
            raise ValueError("OPENAI_API_KEY is required for OpenAI embeddings.")
        import httpx

        with httpx.Client(timeout=self.timeout) as client:
            res = client.post(
                f"{self.base_url}/embeddings",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                json={"model": self.model, "input": inputs},
            )
            res.raise_for_status()
            payload = res.json()
        data = sorted(payload.get("data", []), key=lambda item: int(item.get("index", 0)))
        return [[float(x) for x in item["embedding"]] for item in data]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._embed_batch(texts)

    def embed_query(self, text: str) -> list[float]:
        vecs = self._embed_batch([text])
        return vecs[0] if vecs else []


class _DirectOllamaEmbeddings(Embeddings):
    """Minimal httpx-based Ollama embeddings fallback when langchain-ollama is absent."""

    def __init__(
        self,
        model: str = "nomic-embed-text",
        base_url: str = "http://localhost:11434",
        timeout: float = 60.0,
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        import httpx

        with httpx.Client(timeout=self.timeout) as client:
            res = client.post(
                f"{self.base_url}/api/embed",
                json={"model": self.model, "input": texts},
            )
            if res.status_code == 404:
                out: list[list[float]] = []
                for t in texts:
                    legacy = client.post(
                        f"{self.base_url}/api/embeddings",
                        json={"model": self.model, "prompt": t},
                    )
                    legacy.raise_for_status()
                    out.append([float(x) for x in legacy.json().get("embedding", [])])
                return out
            res.raise_for_status()
            embs = res.json().get("embeddings", [])
            return [[float(x) for x in vec] for vec in embs]

    def embed_query(self, text: str) -> list[float]:
        vecs = self.embed_documents([text])
        return vecs[0] if vecs else []


class LazyFastEmbedEmbeddings(Embeddings):
    """Zero-overhead lazy wrapper for FastEmbed ONNX local embeddings.

    Defers model download and ONNX runtime initialization until the first
    `embed_documents` or `embed_query` call. This prevents app startup freezes
    and keeps stdout completely clean for MCP stdio protocol communication.
    """

    def __init__(
        self,
        model_name: str = DEFAULT_EMBEDDING_MODEL,
        max_length: int | None = None,
        **kwargs: Any,
    ) -> None:
        self.model_name = model_name
        self.max_length = max_length
        self.kwargs = kwargs
        self._inner: Embeddings | None = None
        self._lock = threading.Lock()

    def _get_inner(self) -> Embeddings:
        if self._inner is None:
            with self._lock:
                if self._inner is None:
                    # Suppress progress bars that corrupt MCP stdio JSON-RPC frames
                    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
                    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
                    try:
                        self._inner = _DirectFastEmbedAdapter(
                            model_name=self.model_name,
                            max_length=self.max_length,
                            **self.kwargs,
                        )
                    except ImportError as exc:
                        raise ImportError(
                            f"FastEmbed is required to load '{self.model_name}'. "
                            "Install it with: pip install 'synapse-framework[fastembed]' "
                            "or use embedding='hash' for zero-dependency mode."
                        ) from exc
                    except Exception as exc:
                        raise RuntimeError(
                            f"Failed to load FastEmbed model '{self.model_name}': {exc}."
                        ) from exc
        return self._inner

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embeds a list of documents."""
        return self._get_inner().embed_documents(texts)

    def embed_query(self, text: str) -> list[float]:
        """Embeds a query string."""
        return self._get_inner().embed_query(text)

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        """Asynchronously embeds documents off the event loop (including lazy model load)."""
        return await asyncio.to_thread(self.embed_documents, texts)

    async def aembed_query(self, text: str) -> list[float]:
        """Asynchronously embeds a query off the event loop (including lazy model load)."""
        return await asyncio.to_thread(self.embed_query, text)


class EmbeddingModelRegistry:
    """Friendly shorthand aliases for popular embedding models."""

    ALIASES: dict[str, str] = {
        # MiniLM variants
        "minilm": "sentence-transformers/all-MiniLM-L6-v2",
        "all-minilm": "sentence-transformers/all-MiniLM-L6-v2",
        "all-minilm-l6-v2": "sentence-transformers/all-MiniLM-L6-v2",
        "minilm-l6": "sentence-transformers/all-MiniLM-L6-v2",
        "paraphrase-minilm": "sentence-transformers/paraphrase-MiniLM-L6-v2",
        # BGE variants (Default FastEmbed models)
        "fastembed": DEFAULT_EMBEDDING_MODEL,
        "bge": DEFAULT_EMBEDDING_MODEL,
        "bge-small": "BAAI/bge-small-en-v1.5",
        "bge-base": "BAAI/bge-base-en-v1.5",
        "bge-large": "BAAI/bge-large-en-v1.5",
        # Nomic
        "nomic": "nomic-ai/nomic-embed-text-v1.5",
        "nomic-embed": "nomic-ai/nomic-embed-text-v1.5",
        # Multilingual E5
        "e5": "intfloat/multilingual-e5-large",
        "multilingual-e5": "intfloat/multilingual-e5-large",
        # OpenAI models
        "openai": "text-embedding-3-small",
        "text-embedding-3-small": "text-embedding-3-small",
        "text-embedding-3-large": "text-embedding-3-large",
        "ada": "text-embedding-ada-002",
        "text-embedding-ada-002": "text-embedding-ada-002",
    }


def _is_fastembed_supported_model(model_name: str) -> bool:
    """Checks whether `model_name` is in FastEmbed's static supported model registry."""
    if not _has_module("fastembed"):
        return False
    global _SUPPORTED_FASTEMBED_MODELS
    if _SUPPORTED_FASTEMBED_MODELS is None:
        with _SUPPORTED_MODELS_LOCK:
            if _SUPPORTED_FASTEMBED_MODELS is None:
                try:
                    from fastembed import TextEmbedding

                    models = TextEmbedding.list_supported_models()
                    _SUPPORTED_FASTEMBED_MODELS = {
                        str(entry.get("model", "")).lower()
                        for entry in models
                        if isinstance(entry, dict) and entry.get("model")
                    }
                except Exception:
                    _SUPPORTED_FASTEMBED_MODELS = set()
    return model_name.strip().lower() in _SUPPORTED_FASTEMBED_MODELS


def hash_embeddings(dim: int = 384) -> PurePythonHashEmbeddings:
    """Initializes zero-dependency pure-Python deterministic hash embeddings."""
    return PurePythonHashEmbeddings(dim=dim)


def fastembed(
    model_name: str = DEFAULT_EMBEDDING_MODEL,
    max_length: int | None = None,
    **kwargs: Any,
) -> LazyFastEmbedEmbeddings:
    """Initializes FastEmbed ONNX local embeddings (ultra-fast, zero-PyTorch, lazy-loaded)."""
    resolved_model = EmbeddingModelRegistry.ALIASES.get(model_name.lower(), model_name)
    return LazyFastEmbedEmbeddings(
        model_name=resolved_model,
        max_length=max_length,
        **kwargs,
    )


def minilm(
    model_name: str = "sentence-transformers/all-MiniLM-L6-v2",
    **kwargs: Any,
) -> LazyFastEmbedEmbeddings:
    """Convenience factory for MiniLM embeddings via FastEmbed ONNX runtime."""
    return fastembed(model_name=model_name, **kwargs)


def openai_embeddings(
    model: str = "text-embedding-3-small",
    api_key: str | None = None,
    **kwargs: Any,
) -> Embeddings:
    """Initializes OpenAI cloud vector embeddings (with pure-httpx fallback)."""
    try:
        from langchain_openai import OpenAIEmbeddings  # type: ignore[import-not-found]

        return OpenAIEmbeddings(model=model, api_key=api_key, **kwargs)
    except ImportError:
        return _DirectOpenAIEmbeddings(model=model, api_key=api_key, **kwargs)


def ollama_embeddings(
    model: str = "nomic-embed-text",
    base_url: str = "http://localhost:11434",
    **kwargs: Any,
) -> Embeddings:
    """Initializes Ollama local embeddings via langchain-ollama or pure httpx."""
    try:
        from langchain_ollama import OllamaEmbeddings  # type: ignore[import-not-found]

        return OllamaEmbeddings(model=model, base_url=base_url, **kwargs)
    except ImportError:
        try:
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", category=DeprecationWarning)
                from langchain_community.embeddings import (
                    OllamaEmbeddings as CommunityOllamaEmbeddings,
                )

            return CommunityOllamaEmbeddings(model=model, base_url=base_url, **kwargs)
        except ImportError:
            return _DirectOllamaEmbeddings(model=model, base_url=base_url, **kwargs)


def huggingface_embeddings(
    model_name: str = "sentence-transformers/all-MiniLM-L6-v2",
    **kwargs: Any,
) -> Embeddings:
    """Initializes HuggingFace sentence-transformers embeddings with FastEmbed fallback."""
    try:
        from langchain_huggingface import HuggingFaceEmbeddings  # type: ignore[import-not-found]

        return HuggingFaceEmbeddings(model_name=model_name, **kwargs)
    except ImportError:
        try:
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", category=DeprecationWarning)
                from langchain_community.embeddings import (
                    HuggingFaceEmbeddings as CommunityHFEmbeddings,
                )

            return CommunityHFEmbeddings(model_name=model_name, **kwargs)
        except ImportError:
            if _has_module("fastembed") and _is_fastembed_supported_model(model_name):
                return fastembed(model_name=model_name, **kwargs)
            raise ImportError(
                f"Cannot load HuggingFace embedding model '{model_name}': install "
                "'langchain-huggingface' / 'sentence-transformers' or 'fastembed'."
            ) from None


def resolve_embedding(
    embedding: str | Any | None = None,
    embedding_model: str | None = None,
    embedding_function: Any | None = None,
    **kwargs: Any,
) -> Any:
    """Flexible resolver converting strings, aliases, or objects into an embedding instance."""
    target = embedding if embedding is not None else (embedding_function or embedding_model)

    if target is None:
        if _has_module("fastembed"):
            return fastembed(DEFAULT_EMBEDDING_MODEL, **kwargs)
        warnings.warn(
            "fastembed is not installed; defaulting to PurePythonHashEmbeddings. "
            "Install semantic embeddings with: pip install 'synapse-framework[fastembed]'",
            RuntimeWarning,
            stacklevel=2,
        )
        logger.warning("fastembed not installed; using PurePythonHashEmbeddings.")
        return PurePythonHashEmbeddings()

    if hasattr(target, "embed_documents") and hasattr(target, "embed_query"):
        return target

    if callable(target) and not isinstance(target, str):
        return target

    if isinstance(target, str):
        clean_str = target.strip()
        lower_str = clean_str.lower()

        if lower_str in ("hash", "pure", "pure-python", "deterministic"):
            return PurePythonHashEmbeddings(**kwargs)

        if lower_str in (
            "minilm",
            "all-minilm",
            "all-minilm-l6-v2",
            "minilm-l6",
            "sentence-transformers/all-minilm-l6-v2",
        ):
            return minilm(**kwargs)

        if lower_str in ("fastembed", "bge", "bge-small", "baai/bge-small-en-v1.5"):
            return fastembed("BAAI/bge-small-en-v1.5", **kwargs)

        if lower_str in ("bge-base", "baai/bge-base-en-v1.5"):
            return fastembed("BAAI/bge-base-en-v1.5", **kwargs)

        if lower_str in ("bge-large", "baai/bge-large-en-v1.5"):
            return fastembed("BAAI/bge-large-en-v1.5", **kwargs)

        if lower_str in ("nomic", "nomic-embed", "nomic-ai/nomic-embed-text-v1.5"):
            return fastembed("nomic-ai/nomic-embed-text-v1.5", **kwargs)

        if lower_str in ("e5", "multilingual-e5", "intfloat/multilingual-e5-large"):
            return fastembed("intfloat/multilingual-e5-large", **kwargs)

        if lower_str in (
            "openai",
            "text-embedding-3-small",
            "text-embedding-3-large",
            "ada",
            "text-embedding-ada-002",
        ):
            model_name = "text-embedding-3-small" if lower_str == "openai" else clean_str
            return openai_embeddings(model=model_name, **kwargs)

        if lower_str.startswith("ollama:"):
            ollama_m = clean_str.split(":", 1)[1]
            return ollama_embeddings(model=ollama_m, **kwargs)

        if lower_str == "ollama":
            return ollama_embeddings(**kwargs)

        # Arbitrary model string: route to FastEmbed only if supported; else HuggingFace
        if _is_fastembed_supported_model(clean_str):
            return fastembed(clean_str, **kwargs)
        try:
            return huggingface_embeddings(clean_str, **kwargs)
        except ImportError:
            if _has_module("fastembed"):
                return fastembed(clean_str, **kwargs)
            raise

    raise ValueError(f"Unsupported embedding specification: {target!r}")


__all__ = [
    "EmbeddingModelRegistry",
    "LazyFastEmbedEmbeddings",
    "PurePythonHashEmbeddings",
    "fastembed",
    "hash_embeddings",
    "huggingface_embeddings",
    "minilm",
    "ollama_embeddings",
    "openai_embeddings",
    "resolve_embedding",
]
