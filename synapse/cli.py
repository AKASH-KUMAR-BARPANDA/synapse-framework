"""Command-line interface for running and diagnosing Synapse AI applications."""

from __future__ import annotations

import argparse
import importlib.metadata
import importlib.util
import logging
import os
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx

from synapse.config import DEFAULT_OLLAMA_BASE_URL

logger = logging.getLogger(__name__)

_OPTIONAL_PACKAGES: tuple[tuple[str, str, str], ...] = (
    ("chromadb", "chromadb", "chromadb"),
    ("fastembed", "fastembed", "fastembed"),
    ("qdrant-client", "qdrant_client", "qdrant-client"),
    ("mlflow", "mlflow", "mlflow"),
    ("pypdf", "pypdf", "pypdf"),
    ("neo4j", "neo4j", "neo4j"),
    ("yaml", "yaml", "PyYAML"),
    ("synapse-turbo", "synapse_turbo", "synapse-turbo"),
)

_API_KEYS: tuple[str, ...] = (
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "NOTION_API_KEY",
)

_STARTER_APP_PY = '''"""Starter Synapse AI application."""

from __future__ import annotations

from pathlib import Path

from synapse import BaseApp
from synapse.models import OllamaModel

app = BaseApp(
    name="Synapse Starter",
    data_dir=Path("data"),
    model=OllamaModel(),
    skills="skills",
    resources="docs",
    vector_store=True,
    graph_store=True,
)

if __name__ == "__main__":
    app.run()
'''

_STARTER_ENV_EXAMPLE = """# Synapse AI Environment Configuration
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=qwen2.5:0.5b

# Optional Cloud LLM & Connector Keys
OPENAI_API_KEY=
GEMINI_API_KEY=
NOTION_API_KEY=

# Optional Telemetry
MLFLOW_TRACKING_URI=
"""

_STARTER_SKILL_MD = """---
name: assistant_skill
description: Helpful general-purpose assistant grounded in local Synapse knowledge.
tags: [assistant, rag, starter]
---

# Assistant Skill

Use retrieved document chunks and knowledge graph facts to answer questions accurately.
When context is missing, state clearly what is unknown instead of guessing.
"""

_STARTER_DOCS_README = """# Synapse Starter Knowledge Base

Place markdown, text, or PDF documents in this `docs/` directory.
Synapse will automatically chunk and index them for Hybrid RAG retrieval.

## Quick Commands

- `synapse doctor` — verify Python, optional dependencies, Ollama, and storage.
- `python app.py` or `synapse serve` — launch the API server & interactive inspector.
- `synapse mcp --transport stdio` — start the MCP server for Claude Desktop or Cursor.
"""

_INIT_FILES: tuple[tuple[str, str], ...] = (
    ("app.py", _STARTER_APP_PY),
    (".env.example", _STARTER_ENV_EXAMPLE),
    ("skills/assistant_skill.md", _STARTER_SKILL_MD),
    ("docs/readme.md", _STARTER_DOCS_README),
)


def _resolve_oauth_paths(data_path: Path) -> tuple[Path, Path]:
    """Resolves Gmail OAuth credential/token paths, preferring data_dir with CWD fallback."""
    data_creds = data_path / "credentials.json"
    cwd_creds = Path("credentials.json")
    creds_path = data_creds if data_creds.exists() or not cwd_creds.exists() else cwd_creds

    data_token = data_path / "token.json"
    cwd_token = Path("token.json")
    token_path = data_token if data_token.exists() or not cwd_token.exists() else cwd_token

    return creds_path, token_path


def build_default_app(data_dir: str = "data") -> Any:
    """Constructs the default CLI Synapse application instance with lazy optional connectors."""
    from synapse.app import BaseApp
    from synapse.connectors.notion import NotionConnector
    from synapse.models.ollama import OllamaModel

    data_path = Path(data_dir)
    credentials_path, token_path = _resolve_oauth_paths(data_path)
    connectors_list: list[Any] = []
    try:
        from synapse.connectors.gmail import GmailConnector

        connectors_list.append(
            GmailConnector(
                credentials_path=credentials_path,
                token_path=token_path,
            )
        )
    except ImportError as exc:
        logger.warning(
            "GmailConnector unavailable (%s). Install Google extras with: "
            "pip install 'synapse-framework[google]'",
            exc,
        )

    connectors_list.append(NotionConnector())

    return BaseApp(
        title="Synapse AI",
        data_dir=data_path,
        model=OllamaModel(),
        connectors=connectors_list,
        persistent_storage=True,
        Visualize_graph=True,
    )


def _check_optional_packages() -> list[str]:
    """Checks presence and versions of optional Synapse packages."""
    lines: list[str] = []
    for display_name, import_name, dist_name in _OPTIONAL_PACKAGES:
        spec = importlib.util.find_spec(import_name)
        if spec is None:
            lines.append(f"  [missing] {display_name} (not installed)")
            continue
        try:
            pkg_version = importlib.metadata.version(dist_name)
            lines.append(f"  [ok]      {display_name} ({pkg_version})")
        except importlib.metadata.PackageNotFoundError:
            lines.append(f"  [ok]      {display_name} (installed)")
    return lines


def _check_turbo() -> str:
    """Checks whether the optional `synapse-turbo` native Rust accelerator is active."""
    try:
        from synapse._accel import accel_status

        status = accel_status()
        if status.get("turbo_enabled") or status.get("active"):
            ver = status.get("turbo_version") or status.get("version") or "installed"
            return f"  [ok]      synapse-turbo active (version {ver})"
        if status.get("turbo_available") or status.get("available"):
            return "  [info]    synapse-turbo installed (disabled via SYNAPSE_TURBO env)"
        return (
            "  [info]    pure-Python mode (optional Rust speedup: "
            "pip install 'synapse-framework[turbo]')"
        )
    except ImportError:
        spec = importlib.util.find_spec("synapse_turbo")
        if spec is not None:
            return "  [ok]      synapse_turbo extension importable"
        return (
            "  [info]    pure-Python mode (optional Rust speedup: "
            "pip install 'synapse-framework[turbo]')"
        )
    except Exception as exc:
        return f"  [warn]    synapse-turbo check failed ({type(exc).__name__}: {exc})"


def _check_ollama() -> str:
    """Probes the configured Ollama server's /api/tags endpoint with a 0.5s timeout."""
    base_url = os.getenv("OLLAMA_BASE_URL", DEFAULT_OLLAMA_BASE_URL).rstrip("/")
    tags_url = f"{base_url}/api/tags"
    try:
        response = httpx.get(tags_url, timeout=0.5)
        if response.status_code == 200:
            payload = response.json()
            models = payload.get("models", []) if isinstance(payload, dict) else []
            return f"  [ok]      Ollama reachable at {base_url} ({len(models)} model(s))"
        return f"  [warn]    Ollama at {base_url} returned HTTP {response.status_code}"
    except Exception as exc:
        return f"  [warn]    Ollama unreachable at {base_url} ({type(exc).__name__})"


def _check_fastembed_cache() -> str:
    """Inspects local FastEmbed cache directories without downloading models."""
    candidate_dirs: list[Path] = []
    env_cache = os.getenv("FASTEMBED_CACHE_PATH")
    if env_cache:
        candidate_dirs.append(Path(env_cache))
    candidate_dirs.append(Path(tempfile.gettempdir()) / "fastembed_cache")
    candidate_dirs.append(Path.home() / ".cache" / "fastembed")

    for cache_dir in candidate_dirs:
        if cache_dir.exists() and cache_dir.is_dir():
            cached_models = [
                entry.name
                for entry in cache_dir.iterdir()
                if entry.is_dir() and entry.name.startswith("models--")
            ]
            return (
                f"  [ok]      FastEmbed cache: {cache_dir} "
                f"({len(cached_models)} cached model(s))"
            )

    return f"  [info]    FastEmbed cache not initialized yet (checked {candidate_dirs[0]})"


def _check_data_dir_writable(data_dir: str) -> str:
    """Verifies whether --data-dir (or its nearest existing ancestor) is writable."""
    data_path = Path(data_dir)
    if data_path.exists():
        if not data_path.is_dir():
            return f"  [fail]    --data-dir '{data_path}' exists and is not a directory"
        try:
            with tempfile.NamedTemporaryFile(dir=data_path, prefix=".synapse_doctor_", delete=True):
                pass
            return f"  [ok]      --data-dir '{data_path}' is writable"
        except OSError as exc:
            return f"  [fail]    --data-dir '{data_path}' is not writable ({exc})"

    ancestor = data_path.resolve()
    while not ancestor.exists() and ancestor != ancestor.parent:
        ancestor = ancestor.parent
    if ancestor.exists() and os.access(ancestor, os.W_OK):
        return f"  [ok]      --data-dir '{data_path}' can be created under '{ancestor}'"
    return f"  [fail]    --data-dir '{data_path}' parent '{ancestor}' is not writable"


def run_doctor(data_dir: str = "data") -> int:
    """Runs environment and configuration diagnostics and prints a summary report."""
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    py_status = "ok" if sys.version_info >= (3, 10) else "warn"

    print("Synapse Doctor")
    print("==============")
    print("Python:")
    print(f"  [{py_status}]      Python {py_ver} (requires >=3.10)")

    print("Optional Packages:")
    for line in _check_optional_packages():
        print(line)

    print("Turbo Engine:")
    print(_check_turbo())

    print("Ollama:")
    print(_check_ollama())

    print("API Keys:")
    for key_name in _API_KEYS:
        state = "configured" if os.getenv(key_name) else "not set"
        tag = "ok" if state == "configured" else "info"
        print(f"  [{tag}]    {key_name}: {state}")

    print("Embeddings Cache:")
    print(_check_fastembed_cache())

    print("Storage:")
    print(_check_data_dir_writable(data_dir))
    return 0


def run_init(project_dir: str | Path = ".", force: bool = False) -> int:
    """Scaffolds a starter Synapse project directory without clobbering existing files."""
    target_dir = Path(project_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    print(f"Initializing Synapse project in: {target_dir}")

    for rel_path, content in _INIT_FILES:
        dest = target_dir / rel_path
        if dest.exists() and not force:
            print(f"  - Skipped (already exists): {dest}")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
        print(f"  + Created: {dest}")

    return 0


def _build_parser() -> argparse.ArgumentParser:
    """Constructs the Synapse CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Synapse — Multi-MCP & Hybrid RAG Framework",
    )
    parser.add_argument(
        "subcommand",
        nargs="?",
        default=None,
        choices=["serve", "mcp", "export", "doctor", "init"],
        help=(
            "Action to run: 'serve' (web inspector/API), 'mcp' (MCP server), "
            "'export' (generate config), 'doctor' (diagnostics), or 'init' (scaffold project)"
        ),
    )
    parser.add_argument(
        "project_dir",
        nargs="?",
        default=None,
        help="Target directory for 'init' subcommand (default: current directory)",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host interface to bind (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Port number to listen on (default: 8000)",
    )
    parser.add_argument(
        "--reload",
        action="store_true",
        help="Enable uvicorn hot-reloading",
    )
    parser.add_argument(
        "--data-dir",
        default="data",
        help="Storage directory for ChromaDB and NetworkX graph (default: data)",
    )
    parser.add_argument(
        "--mcp",
        action="store_true",
        help="Shortcut to run in stdio MCP mode",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "sse", "streamable-http"],
        default="stdio",
        help="Transport protocol for 'mcp' subcommand (default: stdio)",
    )
    parser.add_argument(
        "--output",
        default="claude_desktop_config.json",
        help="Destination path for 'export' subcommand",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing starter files when running 'init'",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint: `synapse`, `synapse mcp`, `synapse serve`, `synapse doctor`, or `synapse init`."""
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    # Intelligent Auto-Detection:
    # If subcommand is not specified and stdin is a pipe (e.g. Claude Desktop, Cursor,
    # or MCP Registry Validator invoking `uvx synapse-framework`), default to 'mcp' stdio.
    # Otherwise, default to interactive 'serve'.
    subcmd = args.subcommand
    if subcmd is None:
        if args.mcp:
            subcmd = "mcp"
        elif not sys.stdin.isatty():
            subcmd = "mcp"
        else:
            subcmd = "serve"

    if subcmd != "init" and args.project_dir is not None:
        parser.error(f"unrecognized arguments: {args.project_dir}")

    if subcmd == "doctor":
        return run_doctor(data_dir=args.data_dir)

    if subcmd == "init":
        return run_init(project_dir=args.project_dir or ".", force=args.force)

    if subcmd == "mcp" or args.mcp:
        # Guarantee 100% clean stdout for JSON-RPC MCP frames
        os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
        os.environ["TOKENIZERS_PARALLELISM"] = "false"
        app = build_default_app(data_dir=args.data_dir)
        mcp_kwargs: dict[str, object] = {}
        if args.transport != "stdio" and (args.host != "127.0.0.1" or args.port != 8000):
            mcp_kwargs = {"host": args.host, "port": args.port}
        app.run_mcp(transport=args.transport, **mcp_kwargs)
        return 0

    if subcmd == "export":
        from synapse.export.mcp_exporter import MCPExporter

        app = build_default_app(data_dir=args.data_dir)
        cfg_path = MCPExporter.save_claude_desktop_config(app, filepath=args.output)
        print(f"✓ Claude Desktop config saved to: {cfg_path}")
        return 0

    app = build_default_app(data_dir=args.data_dir)
    app.run(host=args.host, port=args.port, reload=args.reload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
