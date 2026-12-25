"""Embedding model providers and resolution utilities for Synapse."""

from synapse.embeddings.base import (
    EmbeddingModelRegistry,
    LazyFastEmbedEmbeddings,
    PurePythonHashEmbeddings,
    fastembed,
    hash_embeddings,
    huggingface_embeddings,
    minilm,
    ollama_embeddings,
    openai_embeddings,
    resolve_embedding,
)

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
