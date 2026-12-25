"""Resource management and document collection ingestion for Synapse."""

from __future__ import annotations

import asyncio
import concurrent.futures
import csv
import hashlib
import inspect
import json
import logging
import weakref
from collections.abc import Sequence
from pathlib import Path
from typing import Any

try:
    from synapse.types import Document
except ImportError:
    from langchain_core.documents import Document  # type: ignore[assignment,no-redef]

from synapse.rag.chunker import DocumentChunker

logger = logging.getLogger(__name__)

_PATH_EXTENSIONS: tuple[str, ...] = (
    ".md",
    ".txt",
    ".json",
    ".csv",
    ".pdf",
    ".py",
    ".yaml",
    ".yml",
    ".html",
    ".log",
)


def _looks_like_file_path(value: str) -> bool:
    """Returns True if `value` appears to be a filesystem path rather than raw text."""
    if not value or "\n" in value or len(value) > 512:
        return False
    return value.startswith(("/", "./")) or value.lower().endswith(_PATH_EXTENSIONS)


def _format_csv_content(file_path: Path) -> str:
    """Formats a CSV file into row-aware key-value lines for RAG chunking."""
    try:
        with file_path.open("r", encoding="utf-8", errors="ignore", newline="") as handle:
            rows = list(csv.reader(handle))
    except Exception as exc:
        return f"Error reading file {file_path.name}: {exc}"

    if not rows:
        return ""

    headers = [cell.strip() for cell in rows[0]]
    if len(rows) == 1:
        return ", ".join(h for h in headers if h)

    formatted_rows: list[str] = []
    for row_idx, row in enumerate(rows[1:], 1):
        if not any(cell.strip() for cell in row):
            continue
        pairs: list[str] = []
        for col_idx, cell in enumerate(row):
            val = cell.strip()
            if not val:
                continue
            col_name = (
                headers[col_idx]
                if col_idx < len(headers) and headers[col_idx]
                else f"col_{col_idx + 1}"
            )
            pairs.append(f"{col_name}: {val}")
        if pairs:
            formatted_rows.append(f"Row {row_idx}: " + " | ".join(pairs))

    return "\n".join(formatted_rows) if formatted_rows else ", ".join(h for h in headers if h)


def _format_json_content(file_path: Path) -> str:
    """Reads and pretty-formats a JSON file, falling back to raw text on parse error."""
    raw = file_path.read_text(encoding="utf-8", errors="ignore")
    try:
        parsed = json.loads(raw)
        return json.dumps(parsed, indent=2, ensure_ascii=False)
    except (json.JSONDecodeError, TypeError, ValueError):
        return raw


async def _await_value(awaitable: Any) -> Any:
    return await awaitable


def _resolve_maybe_async(
    value: Any,
    executor: concurrent.futures.ThreadPoolExecutor | None = None,
) -> Any:
    """Resolves a value that may be synchronous or awaitable."""
    if not inspect.isawaitable(value):
        return value
    coro = value if inspect.iscoroutine(value) else _await_value(value)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    if executor is not None:
        return executor.submit(asyncio.run, coro).result()
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as local_executor:
        return local_executor.submit(asyncio.run, coro).result()


def _chunk_content_hash(doc: Document) -> str:
    """Computes a deterministic SHA-256 content hash for a document chunk."""
    return hashlib.sha256(doc.page_content.encode("utf-8")).hexdigest()


class Resource:
    """Manages collections of static or dynamic documents for Synapse RAG retrieval.

    Supports ingesting raw strings, local files (.txt, .md, .pdf, .json, .csv),
    directories, and LangChain Document instances. Automatically chunks and embeds
    content for instant vector search and knowledge graph indexing.

    Example:
        ```python
        from synapse.resource import Resource

        # Ingest files or text
        res = Resource("knowledge_base")
        res.add("README.md")
        res.add("Quick note about architecture", title="Architecture")
        res.add(["docs/guide.md", "data/faq.txt"])

        # Pass to BaseApp:
        app = BaseApp(resource=res)
        ```
    """

    def __init__(
        self,
        name: str = "resource",
        documents: Document | str | Path | Sequence[Any] | None = None,
        chunker: DocumentChunker | None = None,
        metadata: dict[str, Any] | None = None,
        strict: bool = False,
    ) -> None:
        """Initializes a Resource container.

        Args:
            name: Logical identifier for this resource collection.
            documents: Optional initial document, file path, or sequence of documents.
            chunker: Optional custom DocumentChunker instance.
            metadata: Arbitrary metadata associated with this resource.
            strict: When True, path-like strings that do not exist raise FileNotFoundError.
        """
        self.name = name
        self.chunker = chunker or DocumentChunker()
        self.metadata = dict(metadata or {})
        self.strict = strict
        self._raw_documents: list[Document] = []
        self._is_indexed: bool = False
        self._cached_chunks: list[Document] | None = None
        self._indexed_hashes: set[str] = set()
        self._store_indexed_hashes: weakref.WeakKeyDictionary[Any, set[str]] = (
            weakref.WeakKeyDictionary()
        )
        self._fallback_store_hashes: dict[int, set[str]] = {}

        if documents is not None:
            self.add(documents)

    @property
    def documents(self) -> list[Document]:
        """Returns the list of raw Document objects in this resource."""
        return list(self._raw_documents)

    def load_documents(self) -> list[Document]:
        """Returns the list of loaded documents (alias for .documents)."""
        return self.documents

    @property
    def files(self) -> list[str]:
        """Returns the list of unique file source paths ingested."""
        seen = set()
        out = []
        for d in self._raw_documents:
            src = d.metadata.get("source") or d.metadata.get("path")
            if src and src not in seen:
                seen.add(src)
                out.append(src)
        return out

    def __len__(self) -> int:
        return len(self._raw_documents)

    def __repr__(self) -> str:
        return f"<Resource name='{self.name}' documents={len(self._raw_documents)}>"

    def add(
        self,
        *items: Any,
        strict: bool | None = None,
        **extra_metadata: Any,
    ) -> Resource:
        """Adds one or more documents, text strings, files, or directories to this resource.

        Args:
            *items: Variadic items to add. Each item can be a LangChain Document,
                raw text string, file Path, directory Path, or a list/tuple of them.
            strict: Optional override for strict path validation on this call.
            **extra_metadata: Metadata merged into all items added during this call.

        Returns:
            The current Resource instance for fluent method chaining.
        """
        effective_strict = self.strict if strict is None else strict
        for item in items:
            self._ingest_item(item, extra_metadata, strict=effective_strict)
        self._is_indexed = False
        self._cached_chunks = None
        return self

    def _ingest_item(
        self,
        item: Any,
        extra_metadata: dict[str, Any],
        *,
        strict: bool = False,
    ) -> None:
        """Internal dispatcher for handling diverse input types."""
        if item is None:
            return

        if isinstance(item, (list, tuple, set)):
            for sub_item in item:
                self._ingest_item(sub_item, extra_metadata, strict=strict)
            return

        if isinstance(item, Document):
            merged_meta = {**item.metadata, **extra_metadata, "resource": self.name}
            self._raw_documents.append(
                Document(page_content=item.page_content, metadata=merged_meta)
            )
            return

        if isinstance(item, Path):
            self._ingest_path(item, extra_metadata)
            return

        if isinstance(item, str):
            clean_str = item.strip()
            if not clean_str:
                return
            # Check if this string points to an existing file or directory (guard against long text / OSError)
            if "\n" not in clean_str and len(clean_str) <= 512:
                try:
                    candidate = Path(clean_str)
                    if candidate.exists():
                        self._ingest_path(candidate, extra_metadata)
                        return
                except OSError:
                    pass

            if strict and _looks_like_file_path(clean_str):
                raise FileNotFoundError(f"Resource path does not exist: {clean_str}")

            # Treat as raw text
            doc_id = hashlib.sha256(clean_str.encode("utf-8")).hexdigest()[:12]
            meta = {
                "source": "resource_text",
                "resource": self.name,
                "record_id": doc_id,
                **extra_metadata,
            }
            self._raw_documents.append(
                Document(page_content=clean_str, metadata=meta)
            )
            return

        if isinstance(item, dict):
            content = str(
                item.get("content")
                or item.get("text")
                or item.get("body")
                or item.get("page_content")
                or json.dumps(item)
            )
            meta = {
                "source": "resource_dict",
                "resource": self.name,
                **item.get("metadata", {}),
                **extra_metadata,
            }
            self._raw_documents.append(Document(page_content=content, metadata=meta))
            return

        # Fallback for any other object: convert to string
        self._raw_documents.append(
            Document(
                page_content=str(item),
                metadata={"source": "resource_object", "resource": self.name, **extra_metadata},
            )
        )

    def _ingest_path(self, path: Path, extra_metadata: dict[str, Any]) -> None:
        """Reads a file or directory from disk."""
        resolved = path.resolve()
        if not resolved.exists():
            raise FileNotFoundError(f"Resource path does not exist: {resolved}")

        if resolved.is_dir():
            # Ingest all supported files in directory without following escaping symlinks
            extensions = {
                ".md",
                ".txt",
                ".json",
                ".csv",
                ".pdf",
                ".py",
                ".html",
                ".log",
                ".yaml",
                ".yml",
            }
            for child in sorted(resolved.rglob("*")):
                if not child.is_file():
                    continue
                try:
                    if not child.resolve().is_relative_to(resolved):
                        continue
                except OSError:
                    continue
                if child.suffix.lower() in extensions:
                    self._ingest_file(child, extra_metadata)
            return

        if resolved.is_file():
            self._ingest_file(resolved, extra_metadata)

    def _ingest_file(self, file_path: Path, extra_metadata: dict[str, Any]) -> None:
        """Reads a single file into a Document."""
        suffix = file_path.suffix.lower()
        title = file_path.stem.replace("_", " ").replace("-", " ").title()

        if suffix == ".pdf":
            try:
                from pypdf import PdfReader

                reader = PdfReader(str(file_path))
                content = "\n\n".join(page.extract_text() or "" for page in reader.pages).strip()
            except ImportError as exc:
                raise ImportError(
                    f"Cannot read PDF '{file_path.name}': install 'pypdf' "
                    "(e.g. pip install 'synapse-framework[pdf]') to ingest PDF files."
                ) from exc
        elif suffix == ".csv":
            content = _format_csv_content(file_path)
        elif suffix == ".json":
            try:
                content = _format_json_content(file_path)
            except Exception as e:
                content = f"Error reading file {file_path.name}: {e}"
        else:
            try:
                content = file_path.read_text(encoding="utf-8", errors="ignore")
            except Exception as e:
                content = f"Error reading file {file_path.name}: {e}"

        meta = {
            "source": str(file_path),
            "filename": file_path.name,
            "title": title,
            "subject": title,
            "resource": self.name,
            "file_type": suffix.lstrip("."),
            **extra_metadata,
        }

        self._raw_documents.append(Document(page_content=content, metadata=meta))

    def add_text(
        self,
        text: str,
        title: str | None = None,
        source: str = "text",
        **metadata: Any,
    ) -> Resource:
        """Convenience helper to add raw text with a title."""
        meta = {"source": source, **metadata}
        if title:
            meta["title"] = title
            meta["subject"] = title
        return self.add(text, **meta)

    def add_file(
        self,
        file_path: str | Path,
        **metadata: Any,
    ) -> Resource:
        """Convenience helper to add a single file."""
        return self.add(Path(file_path), **metadata)

    def add_directory(
        self,
        dir_path: str | Path,
        **metadata: Any,
    ) -> Resource:
        """Convenience helper to ingest an entire directory."""
        return self.add(Path(dir_path), **metadata)

    def get_chunks(self) -> list[Document]:
        """Splits all ingested raw documents into indexable chunks using DocumentChunker."""
        if self._cached_chunks is not None:
            return self._cached_chunks

        all_chunks: list[Document] = []
        for doc_idx, doc in enumerate(self._raw_documents):
            src = doc.metadata.get("source", self.name)
            base_rec_id = doc.metadata.get("record_id") or hashlib.sha256(
                doc.page_content.encode("utf-8")
            ).hexdigest()[:12]
            rec_id = f"{base_rec_id}_{doc_idx}"
            chunks = self.chunker.chunk_text(
                text=doc.page_content,
                source=src,
                metadata=doc.metadata,
                parent_id=rec_id,
            )
            all_chunks.extend(chunks)
        self._cached_chunks = all_chunks
        return all_chunks

    def _get_store_hashes(self, target_store: Any) -> set[str]:
        try:
            store_hashes = self._store_indexed_hashes.setdefault(target_store, set())
        except TypeError:
            store_hashes = self._fallback_store_hashes.setdefault(id(target_store), set())
        if store_hashes and hasattr(target_store, "count"):
            try:
                if target_store.count() == 0:
                    store_hashes.clear()
            except Exception:
                pass  # nosec B110
        return store_hashes

    def _filter_unindexed_chunks(
        self,
        chunks: list[Document],
        target_store: Any,
    ) -> tuple[list[Document], list[str]]:
        """Filters out chunks whose content hash was already indexed into `target_store`."""
        store_hashes = self._get_store_hashes(target_store)
        new_chunks: list[Document] = []
        new_hashes: list[str] = []
        for chunk in chunks:
            ch = _chunk_content_hash(chunk)
            if ch in store_hashes:
                continue
            new_chunks.append(chunk)
            new_hashes.append(ch)
        return new_chunks, new_hashes

    @staticmethod
    def _extract_graph_triples(
        model: Any,
        graph_store: Any,
        chunks: list[Document],
    ) -> None:
        """Extracts relational triples from chunks via `model.extract_triples`."""
        in_running_loop = False
        try:
            asyncio.get_running_loop()
            in_running_loop = True
        except RuntimeError:
            in_running_loop = False

        executor: concurrent.futures.ThreadPoolExecutor | None = (
            concurrent.futures.ThreadPoolExecutor(max_workers=1) if in_running_loop else None
        )
        try:
            for chunk in chunks:
                text = chunk.page_content.strip()
                if not text:
                    continue
                try:
                    triples = _resolve_maybe_async(model.extract_triples(text), executor=executor)
                except Exception as exc:
                    logger.debug("Triple extraction failed for chunk: %s", exc)
                    triples = None
                if not triples:
                    continue
                for triple in triples:
                    if isinstance(triple, dict):
                        src = str(triple.get("source", "")).strip()
                        rel = str(triple.get("relation", "RELATED_TO")).strip() or "RELATED_TO"
                        tgt = str(triple.get("target", "")).strip()
                        src_type = str(triple.get("source_type", "Default"))
                        tgt_type = str(triple.get("target_type", "Default"))
                        if src and tgt and hasattr(graph_store, "add_relation"):
                            graph_store.add_relation(
                                source=src,
                                relation=rel,
                                target=tgt,
                                source_type=src_type,
                                target_type=tgt_type,
                                auto_save=False,
                            )
                    elif isinstance(triple, (tuple, list)) and len(triple) >= 3:
                        src = str(triple[0]).strip()
                        rel = str(triple[1]).strip() or "RELATED_TO"
                        tgt = str(triple[2]).strip()
                        if src and tgt and hasattr(graph_store, "add_relation"):
                            graph_store.add_relation(
                                source=src,
                                relation=rel,
                                target=tgt,
                                auto_save=False,
                            )
        finally:
            if executor is not None:
                executor.shutdown(wait=True)

    def index_into(
        self,
        vector_store: Any | None = None,
        graph_store: Any | None = None,
        extract_graph: bool = False,
        model: Any | None = None,
    ) -> int:
        """Chunks and indexes this resource into vector store and knowledge graph.

        Args:
            vector_store: Optional vector store instance (LocalVectorStore, VectorStorage, BaseVectorDB).
            graph_store: Optional graph store instance (PersistentGraphStore, BaseGraphStore).
            extract_graph: When True and both `model` and `graph_store` are provided,
                extracts relational triples from new chunks using `model.extract_triples()`.
            model: Optional LLM model instance exposing `extract_triples(text)`.

        Returns:
            The total number of new chunks successfully processed.
        """
        chunks = self.get_chunks()
        if not chunks:
            return 0

        indexed_count = 0
        if vector_store is not None:
            new_v_chunks, new_v_hashes = self._filter_unindexed_chunks(chunks, vector_store)
            if new_v_chunks:
                vector_store.add_documents(new_v_chunks)
                self._get_store_hashes(vector_store).update(new_v_hashes)
                self._indexed_hashes.update(new_v_hashes)
            indexed_count = len(new_v_chunks)

        if graph_store is not None:
            new_g_chunks, new_g_hashes = self._filter_unindexed_chunks(chunks, graph_store)
            if new_g_chunks:
                # Register resource node and links in knowledge graph with single atomic save
                if hasattr(graph_store, "add_node_entity"):
                    graph_store.add_node_entity(
                        name=self.name,
                        entity_type="Resource",
                        attributes={"total_docs": len(self._raw_documents), "chunks": len(chunks)},
                        auto_save=False,
                    )
                for doc in self._raw_documents:
                    title = (
                        doc.metadata.get("title")
                        or doc.metadata.get("filename")
                        or doc.metadata.get("subject")
                        or (doc.page_content[:35].strip() + "...")
                    )
                    if title:
                        graph_store.add_relation(
                            source=self.name,
                            relation="CONTAINS",
                            target=str(title),
                            source_type="Resource",
                            target_type="Document",
                            auto_save=False,
                        )
                if extract_graph and model is not None and hasattr(model, "extract_triples"):
                    self._extract_graph_triples(model, graph_store, new_g_chunks)
                self._get_store_hashes(graph_store).update(new_g_hashes)
                self._indexed_hashes.update(new_g_hashes)
                if hasattr(graph_store, "save"):
                    try:
                        graph_store.save()
                    except Exception:
                        pass  # nosec B110
            if vector_store is None:
                indexed_count = len(new_g_chunks)

        self._is_indexed = True
        return indexed_count

    def to_dict(self) -> dict[str, Any]:
        """Serializes resource statistics into a dictionary."""
        return {
            "name": self.name,
            "document_count": len(self._raw_documents),
            "chunk_count": len(self.get_chunks()),
            "is_indexed": self._is_indexed,
            "metadata": self.metadata,
        }


__all__ = ["Resource"]
