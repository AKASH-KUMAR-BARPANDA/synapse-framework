"""Sandboxed local filesystem connector for the Synapse framework."""

from __future__ import annotations

import asyncio
import inspect
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from synapse.connectors.base import BaseConnector
from synapse.connectors.factory import build_tool_input_schema


class FilesystemConnector(BaseConnector):
    """Sandboxed local filesystem connector restricted strictly within ``root_dir``.

    Exposes ``list_files``, ``read_file``, and ``search_files`` tools while preventing
    directory traversal (``..``) and symlink escapes outside ``root_dir``.

    Attributes:
        root_dir: Resolved absolute root directory path forming the sandbox boundary.
        tools_dict: Mapping of exposed tool names to bound methods.
    """

    def __init__(
        self,
        root_dir: str | Path = ".",
        name: str = "filesystem",
        description: str = "",
        intent_regex: str | None = None,
        default_tool: str = "list_files",
    ) -> None:
        """Initializes the sandboxed filesystem connector.

        Args:
            root_dir: Directory path that all operations are strictly confined to.
            name: Connector identifier.
            description: Domain description.
            intent_regex: Optional regex for matching user prompts.
            default_tool: Default tool name.
        """
        self.root_dir = Path(root_dir).resolve()
        super().__init__(
            name=name,
            description=description
            or f"Sandboxed local filesystem access under {self.root_dir}",
            intent_regex=intent_regex
            or r"\b(file|files|folder|directory|read|cat|ls|find|search\s+files|workspace)\b",
            default_tool=default_tool,
        )
        self.tools_dict: dict[str, Callable[..., Any]] = {
            "list_files": self.list_files,
            "read_file": self.read_file,
            "search_files": self.search_files,
        }
        self.tools = self.tools_dict
        self._cached_schemas: list[dict[str, Any]] | None = None

    def is_authenticated(self) -> bool:
        """Returns True when the configured sandbox root directory exists."""
        return self.root_dir.exists() and self.root_dir.is_dir()

    def _safe_resolve(self, rel_path: str | Path) -> Path:
        """Resolves a path inside ``root_dir``, raising ``ValueError`` on escape."""
        raw = str(rel_path) if rel_path is not None else "."
        if "\x00" in raw:
            raise ValueError("Invalid path: null bytes are not permitted.")
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = self.root_dir / candidate
        resolved = candidate.resolve()
        if not resolved.is_relative_to(self.root_dir):
            raise ValueError(
                f"Access denied: path '{rel_path}' escapes sandbox root '{self.root_dir}'."
            )
        return resolved

    def list_files(
        self,
        subpath: str = ".",
        pattern: str = "*",
    ) -> list[dict[str, Any]]:
        """Lists files and directories within a sandboxed subpath matching a glob pattern."""
        clean_pattern = (pattern or "*").strip() or "*"
        if ".." in Path(clean_pattern).parts or Path(clean_pattern).is_absolute():
            raise ValueError(
                f"Invalid glob pattern '{pattern}': path traversal is not allowed."
            )

        target = self._safe_resolve(subpath)
        if not target.exists():
            raise FileNotFoundError(f"Directory '{subpath}' does not exist.")
        if not target.is_dir():
            raise NotADirectoryError(f"Path '{subpath}' is not a directory.")

        entries: list[dict[str, Any]] = []
        for entry in sorted(target.glob(clean_pattern), key=lambda p: p.name):
            resolved_entry = entry.resolve()
            if not resolved_entry.is_relative_to(self.root_dir):
                continue
            if not resolved_entry.exists():
                continue
            rel = resolved_entry.relative_to(self.root_dir).as_posix()
            is_dir = resolved_entry.is_dir()
            size = resolved_entry.stat().st_size if resolved_entry.is_file() else 0
            entries.append(
                {
                    "name": resolved_entry.name,
                    "path": rel,
                    "title": rel,
                    "is_dir": is_dir,
                    "size": size,
                    "type": "directory" if is_dir else "file",
                }
            )
        return entries

    def read_file(
        self,
        path: str,
        max_chars: int = 8000,
    ) -> dict[str, Any]:
        """Reads a UTF-8 text file within ``root_dir`` up to ``max_chars`` characters."""
        target = self._safe_resolve(path)
        if not target.exists():
            raise FileNotFoundError(f"File '{path}' does not exist.")
        if not target.is_file():
            raise IsADirectoryError(f"Path '{path}' is not a regular file.")

        limit = max(1, int(max_chars))
        raw_text = target.read_text(encoding="utf-8", errors="replace")
        truncated = len(raw_text) > limit
        rel = target.relative_to(self.root_dir).as_posix()
        return {
            "path": rel,
            "name": target.name,
            "title": rel,
            "content": raw_text[:limit],
            "truncated": truncated,
            "total_chars": len(raw_text),
            "size": target.stat().st_size,
            "type": "file",
        }

    def search_files(
        self,
        query: str,
        max_results: int = 10,
    ) -> list[dict[str, Any]]:
        """Searches filenames and text file contents inside ``root_dir``."""
        needle = (query or "").strip().lower()
        limit = max(1, int(max_results))
        matches: list[dict[str, Any]] = []

        for dirpath, dirnames, filenames in os.walk(self.root_dir, followlinks=False):
            # Prune symlinks or directories escaping root_dir
            safe_dirs: list[str] = []
            for dname in sorted(dirnames):
                dpath = Path(dirpath) / dname
                if not dpath.is_symlink() and dpath.resolve().is_relative_to(
                    self.root_dir
                ):
                    safe_dirs.append(dname)
            dirnames[:] = safe_dirs

            for fname in sorted(filenames):
                fpath = Path(dirpath) / fname
                resolved_file = fpath.resolve()
                if not resolved_file.is_relative_to(self.root_dir):
                    continue
                if not resolved_file.is_file():
                    continue

                rel = resolved_file.relative_to(self.root_dir).as_posix()
                try:
                    raw_bytes = resolved_file.read_bytes()
                except OSError:
                    continue
                if b"\x00" in raw_bytes[:2048]:
                    # Skip binary files when searching text
                    if needle and needle in rel.lower():
                        matches.append(
                            {
                                "path": rel,
                                "name": resolved_file.name,
                                "title": rel,
                                "snippet": "(binary file matched by filename)",
                                "match_type": "filename",
                                "type": "file",
                            }
                        )
                        if len(matches) >= limit:
                            return matches
                    continue

                text = raw_bytes.decode("utf-8", errors="replace")
                text_lower = text.lower()
                name_match = not needle or needle in rel.lower()
                content_idx = text_lower.find(needle) if needle else 0

                if name_match or content_idx != -1:
                    if content_idx != -1 and needle:
                        start = max(0, content_idx - 80)
                        end = min(len(text), content_idx + len(needle) + 220)
                        snippet = text[start:end].strip()
                        match_type = "content"
                    else:
                        snippet = text[:300].strip()
                        match_type = "filename"

                    matches.append(
                        {
                            "path": rel,
                            "name": resolved_file.name,
                            "title": rel,
                            "snippet": snippet,
                            "match_type": match_type,
                            "type": "file",
                        }
                    )
                    if len(matches) >= limit:
                        return matches

        return matches

    async def list_tools(self) -> list[dict[str, Any]]:
        """Returns tool schemas generated from bound filesystem methods."""
        if self._cached_schemas is not None:
            return self._cached_schemas

        schemas: list[dict[str, Any]] = []
        for tool_name, func in self.tools_dict.items():
            doc = inspect.getdoc(func) or f"Execute {tool_name}."
            schema_obj = build_tool_input_schema(func)
            schemas.append(
                {
                    "server": self.name,
                    "name": tool_name,
                    "description": doc,
                    "inputSchema": schema_obj,
                    "parameters": schema_obj,
                }
            )
        self._cached_schemas = schemas
        return schemas

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> Any:
        """Executes a filesystem tool in a worker thread."""
        if tool_name not in self.tools_dict:
            raise ValueError(
                f"Unknown tool '{tool_name}' for connector '{self.name}'."
            )
        func = self.tools_dict[tool_name]
        args = dict(arguments or {})
        try:
            sig = inspect.signature(func)
            has_var_kw = any(
                p.kind == inspect.Parameter.VAR_KEYWORD
                for p in sig.parameters.values()
            )
            if not has_var_kw:
                args = {k: v for k, v in args.items() if k in sig.parameters}
        except Exception:
            pass  # nosec B110

        return await asyncio.to_thread(func, **args)


FileSystemConnector = FilesystemConnector

__all__ = ["FileSystemConnector", "FilesystemConnector"]
