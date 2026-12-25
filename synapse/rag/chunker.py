"""Text chunking utilities for RAG ingestion in Synapse."""

from __future__ import annotations

import hashlib
import json
import re
from collections import deque
from collections.abc import Callable
from typing import Any

from synapse.config import DEFAULT_CHUNK_OVERLAP, DEFAULT_CHUNK_SIZE
from synapse.types import Document

_DEFAULT_SEPARATORS: list[str] = ["\n\n", "\n", ". ", "? ", "! ", " ", ""]


def _get_turbo() -> Any | None:
    """Safely resolves the optional Rust accelerator module when available."""
    try:
        from synapse._accel import get_turbo

        return get_turbo()
    except ImportError:
        return None


def _split_text_with_regex(
    text: str,
    separator: str,
    *,
    keep_separator: bool | str,
) -> list[str]:
    """Splits text using a regex separator, mirroring LangChain RecursiveCharacterTextSplitter."""
    if separator:
        if keep_separator:
            splits_ = re.split(f"({separator})", text)
            splits = (
                [splits_[i] + splits_[i + 1] for i in range(0, len(splits_) - 1, 2)]
                if keep_separator == "end"
                else [splits_[i] + splits_[i + 1] for i in range(1, len(splits_), 2)]
            )
            if len(splits_) % 2 == 0:
                splits += splits_[-1:]
            splits = (
                [*splits, splits_[-1]]
                if keep_separator == "end"
                else [splits_[0], *splits]
            )
        else:
            splits = re.split(separator, text)
    else:
        splits = list(text)
    return [s for s in splits if s]


class _PureRecursiveTextSplitter:
    """Zero-dependency recursive character text splitter matching LangChain semantics."""

    def __init__(
        self,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
        separators: list[str] | None = None,
        keep_separator: bool | str = True,
        strip_whitespace: bool = True,
        length_function: Callable[[str], int] = len,
        is_separator_regex: bool = False,
    ) -> None:
        if chunk_size <= 0:
            raise ValueError(f"chunk_size must be positive, got {chunk_size}.")
        if chunk_overlap < 0:
            raise ValueError(f"chunk_overlap must be non-negative, got {chunk_overlap}.")
        if chunk_overlap > chunk_size:
            raise ValueError(
                f"Got a larger chunk overlap ({chunk_overlap}) than chunk size ({chunk_size}), should be smaller."
            )
        self._chunk_size = chunk_size
        self._chunk_overlap = chunk_overlap
        self._separators = list(separators) if separators is not None else list(_DEFAULT_SEPARATORS)
        self._keep_separator = keep_separator
        self._strip_whitespace = strip_whitespace
        self._length_function = length_function
        self._is_separator_regex = is_separator_regex

    def _join_docs(self, docs: list[str], separator: str) -> str | None:
        text = separator.join(docs)
        if self._strip_whitespace:
            text = text.strip()
        return text or None

    def _merge_splits(self, splits: list[str], separator: str) -> list[str]:
        separator_len = self._length_function(separator)
        docs: list[str] = []
        current_doc: deque[str] = deque()
        total = 0

        for piece in splits:
            len_ = self._length_function(piece)
            if total + len_ + (separator_len if current_doc else 0) > self._chunk_size:
                if current_doc:
                    doc = self._join_docs(list(current_doc), separator)
                    if doc is not None:
                        docs.append(doc)
                    while total > self._chunk_overlap or (
                        total + len_ + (separator_len if current_doc else 0) > self._chunk_size
                        and total > 0
                    ):
                        first = current_doc.popleft()
                        total -= self._length_function(first) + (
                            separator_len if current_doc else 0
                        )
            current_doc.append(piece)
            total += len_ + (separator_len if len(current_doc) > 1 else 0)

        doc = self._join_docs(list(current_doc), separator)
        if doc is not None:
            docs.append(doc)
        return docs

    def _split_text(self, text: str, separators: list[str]) -> list[str]:
        final_chunks: list[str] = []
        separator = separators[-1]
        new_separators: list[str] = []
        for idx, candidate in enumerate(separators):
            pat = candidate if self._is_separator_regex else re.escape(candidate)
            if not candidate:
                separator = candidate
                break
            if re.search(pat, text):
                separator = candidate
                new_separators = separators[idx + 1 :]
                break

        pat = separator if self._is_separator_regex else re.escape(separator)
        splits = _split_text_with_regex(text, pat, keep_separator=self._keep_separator)

        good_splits: list[str] = []
        join_sep = "" if self._keep_separator else separator
        for split in splits:
            if self._length_function(split) < self._chunk_size:
                good_splits.append(split)
            else:
                if good_splits:
                    final_chunks.extend(self._merge_splits(good_splits, join_sep))
                    good_splits = []
                if not new_separators:
                    final_chunks.append(split)
                else:
                    final_chunks.extend(self._split_text(split, new_separators))
        if good_splits:
            final_chunks.extend(self._merge_splits(good_splits, join_sep))
        return final_chunks

    def split_text(self, text: str) -> list[str]:
        """Splits a string into overlapping chunks."""
        return self._split_text(text, self._separators)


class DocumentChunker:
    """Splits arbitrary text and connector payloads into deterministic Document chunks."""

    def __init__(
        self,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
    ) -> None:
        """Initializes the document chunker.

        Args:
            chunk_size: Maximum character length per chunk. Defaults to 280.
            chunk_overlap: Character overlap between consecutive chunks. Defaults to 30.
        """
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.splitter = _PureRecursiveTextSplitter(
            chunk_size=self.chunk_size,
            chunk_overlap=self.chunk_overlap,
            separators=_DEFAULT_SEPARATORS,
            length_function=len,
        )
        self._turbo_cache_key: tuple[int, int, int] | None = None
        self._turbo_chunker: Any | None = None

    def _can_use_turbo(self) -> bool:
        return (
            type(self.splitter) is _PureRecursiveTextSplitter
            and self.splitter._length_function is len
            and self.splitter._separators == _DEFAULT_SEPARATORS
            and self.splitter._chunk_size == self.chunk_size
            and self.splitter._chunk_overlap == self.chunk_overlap
            and self.splitter._keep_separator is True
            and self.splitter._strip_whitespace is True
            and not self.splitter._is_separator_regex
        )

    def _get_turbo_chunker(self, turbo: Any) -> Any | None:
        if not self._can_use_turbo():
            return None
        key = (id(turbo), self.chunk_size, self.chunk_overlap)
        if self._turbo_cache_key != key or self._turbo_chunker is None:
            self._turbo_chunker = turbo.TurboChunker(
                chunk_size=self.chunk_size,
                chunk_overlap=self.chunk_overlap,
                separators=_DEFAULT_SEPARATORS,
                keep_separator=True,
                strip_whitespace=True,
            )
            self._turbo_cache_key = key
        return self._turbo_chunker

    def _split_text_fast(self, text: str) -> list[str]:
        turbo = _get_turbo()
        if turbo is not None:
            tc = self._get_turbo_chunker(turbo)
            if tc is not None:
                try:
                    return list(tc.split_text(text))
                except (UnicodeEncodeError, ValueError):
                    pass
        return self.splitter.split_text(text)

    @staticmethod
    def _generate_chunk_id(source: str, parent_id: str, index: int) -> str:
        seed = f"{source}:{parent_id}:{index}"
        turbo = _get_turbo()
        if turbo is not None and hasattr(turbo, "sha256_prefix"):
            try:
                return str(turbo.sha256_prefix(seed, 16))
            except (UnicodeEncodeError, ValueError):
                pass
        return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]

    def chunk_text(
        self,
        text: str,
        source: str = "text",
        metadata: dict[str, Any] | None = None,
        parent_id: str | None = None,
    ) -> list[Document]:
        """Splits raw text into indexed Document chunks."""
        clean_text = text.strip()
        if not clean_text:
            return []

        base_meta = metadata.copy() if metadata else {}
        base_meta["source"] = source

        turbo = _get_turbo()
        if turbo is not None:
            tc = self._get_turbo_chunker(turbo)
            if tc is not None:
                try:
                    doc_id, raw_records = tc.chunk_text_records(
                        clean_text,
                        source,
                        parent_id if parent_id else None,
                    )
                    return [
                        Document(
                            page_content=chunk,
                            metadata={
                                **base_meta,
                                "parent_id": doc_id,
                                "chunk_index": idx,
                                "chunk_id": cid,
                            },
                        )
                        for chunk, idx, cid in raw_records
                    ]
                except (UnicodeEncodeError, ValueError):
                    pass

        doc_id = (
            parent_id
            or hashlib.sha256(clean_text.encode("utf-8")).hexdigest()[:12]
        )

        raw_chunks = self.splitter.split_text(clean_text)
        documents: list[Document] = []
        for idx, chunk in enumerate(raw_chunks):
            chunk_meta = {
                **base_meta,
                "parent_id": doc_id,
                "chunk_index": idx,
                "chunk_id": self._generate_chunk_id(source, doc_id, idx),
            }
            documents.append(Document(page_content=chunk, metadata=chunk_meta))

        return documents

    def chunk_email(self, email_data: dict[str, Any]) -> list[Document]:
        """Formats and splits an email dictionary into Document chunks."""
        raw_id = email_data.get("id")
        if raw_id is not None and str(raw_id).strip():
            email_id = str(raw_id).strip()
        else:
            canonical = json.dumps(email_data, sort_keys=True, default=str, ensure_ascii=False)
            email_id = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]

        subject = str(email_data.get("subject", "No Subject")).strip()
        sender = str(
            email_data.get("from") or email_data.get("sender") or "Unknown Sender"
        ).strip()
        recipients = str(email_data.get("to", "Me")).strip()
        date_str = str(email_data.get("date", "")).strip()
        body = str(email_data.get("body", "")).strip()
        is_unread = bool(email_data.get("is_unread", False))
        read_tag = "UNREAD" if is_unread else "READ"

        if not body and not subject:
            return []

        header_context = (
            f"[EMAIL | {read_tag}] Subject: {subject} | From: {sender} | To: {recipients}"
        )
        full_text = f"{header_context}\nDate: {date_str}\n\n{body}"

        base_meta: dict[str, Any] = {
            "source": "gmail",
            "email_id": email_id,
            "subject": subject,
            "sender": sender,
            "recipients": recipients,
            "date": date_str,
            "is_unread": is_unread,
            "type": "Email",
        }

        raw_chunks = self._split_text_fast(full_text)
        documents: list[Document] = []
        for idx, chunk in enumerate(raw_chunks):
            chunk_meta = {
                **base_meta,
                "chunk_index": idx,
                "chunk_id": self._generate_chunk_id("gmail", email_id, idx),
            }
            documents.append(Document(page_content=chunk, metadata=chunk_meta))

        return documents

    def chunk_chat_turn(
        self,
        user_message: str,
        assistant_response: str,
        session_id: str,
        turn_index: int,
    ) -> list[Document]:
        """Splits a single conversation turn into Document chunks."""
        content = (
            f"User: {user_message.strip()}\nAssistant: {assistant_response.strip()}"
        )
        base_meta: dict[str, Any] = {
            "source": "chat_history",
            "session_id": session_id,
            "turn_index": turn_index,
            "type": "Conversation",
        }
        return self.chunk_text(
            text=content,
            source="chat_history",
            metadata=base_meta,
            parent_id=f"{session_id}_{turn_index}",
        )

    def chunk_mcp_record(
        self,
        server_name: str,
        tool_name: str,
        record: dict[str, Any],
    ) -> list[Document]:
        """Normalizes and splits a record from any connector/MCP tool."""
        if server_name == "gmail":
            return self.chunk_email(record)

        raw_rec_id = (
            record.get("id")
            or record.get("page_id")
            or record.get("path")
            or record.get("url")
        )
        if raw_rec_id is not None and str(raw_rec_id).strip():
            rec_id = str(raw_rec_id).strip()
        else:
            canonical = json.dumps(record, sort_keys=True, default=str, ensure_ascii=False)
            rec_id = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]

        title = str(
            record.get("title")
            or record.get("subject")
            or record.get("name")
            or record.get("summary")
            or f"{server_name.upper()} Record"
        ).strip()
        author = str(
            record.get("sender")
            or record.get("from")
            or record.get("author")
            or record.get("owner")
            or record.get("creator")
            or server_name
        ).strip()
        date_str = str(
            record.get("date")
            or record.get("last_edited_time")
            or record.get("created_at")
            or record.get("updated_at")
            or ""
        ).strip()
        body = str(
            record.get("body")
            or record.get("content")
            or record.get("text")
            or record.get("description")
            or record.get("snippet")
            or ""
        ).strip()
        url = str(record.get("url") or "").strip()

        if not body and not title:
            return []

        header = f"[{server_name.upper()} | {tool_name}] Title: {title} | Source: {author}"
        if url:
            header += f" | URL: {url}"
        full_text = f"{header}\nDate: {date_str}\n\n{body}".strip()

        base_meta: dict[str, Any] = {
            "source": server_name,
            "tool": tool_name,
            "record_id": rec_id,
            "subject": title,
            "sender": author,
            "date": date_str,
            "url": url,
            "type": str(record.get("type") or server_name.capitalize()),
        }

        raw_chunks = self._split_text_fast(full_text)
        documents: list[Document] = []
        for idx, chunk in enumerate(raw_chunks):
            chunk_meta = {
                **base_meta,
                "chunk_index": idx,
                "chunk_id": self._generate_chunk_id(server_name, rec_id, idx),
            }
            documents.append(Document(page_content=chunk, metadata=chunk_meta))

        return documents

    def split_text(
        self,
        text: str,
        metadata: dict[str, Any] | None = None,
        source: str | None = None,
    ) -> list[Document]:
        """Convenience method splitting text into Document chunks with metadata."""
        src = source or (metadata.get("source") if metadata else None) or "text"
        return self.chunk_text(text=text, source=src, metadata=metadata)
