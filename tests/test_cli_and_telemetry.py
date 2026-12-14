"""Tests for Synapse CLI subcommands (`doctor`, `init`, `mcp`, `export`) and MLflow telemetry."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest

from synapse.cli import build_default_app, main
from synapse.telemetry import MLflowTracker


def test_cli_doctor_outputs_report_and_exits_zero(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verifies `synapse doctor` checks environment and exits cleanly with 0."""
    data_dir = tmp_path / "synapse_data"
    data_dir.mkdir()
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-do-not-print")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"models": [{"name": "qwen2.5:0.5b"}]}

    with patch("synapse.cli.httpx.get", return_value=mock_resp) as mock_get:
        exit_code = main(["doctor", "--data-dir", str(data_dir)])

    assert exit_code == 0
    mock_get.assert_called_once()
    assert mock_get.call_args.kwargs["timeout"] == 0.5

    out = capsys.readouterr().out
    assert "Synapse Doctor" in out
    assert "Python" in out
    for pkg in ("qdrant-client", "mlflow", "pypdf", "neo4j", "yaml"):
        assert pkg in out
    assert "Ollama reachable" in out
    assert "OPENAI_API_KEY: configured" in out
    assert "sk-secret-do-not-print" not in out
    assert "GEMINI_API_KEY: not set" in out
    assert "NOTION_API_KEY" in out
    assert "FastEmbed cache" in out
    assert "writable" in out


def test_cli_doctor_handles_unreachable_ollama(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verifies `synapse doctor` still exits 0 when Ollama is offline."""
    with patch("synapse.cli.httpx.get", side_effect=httpx.ConnectError("offline")):
        exit_code = main(["doctor", "--data-dir", str(tmp_path / "future_data")])

    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Ollama unreachable" in out
    assert "can be created" in out


def test_cli_init_scaffolds_and_respects_force(tmp_path: Path) -> None:
    """Verifies `synapse init` creates starter files and preserves existing files unless --force."""
    project_dir = tmp_path / "starter_proj"
    assert main(["init", str(project_dir)]) == 0

    expected_files = [
        project_dir / "app.py",
        project_dir / ".env.example",
        project_dir / "skills" / "assistant_skill.md",
        project_dir / "docs" / "readme.md",
    ]
    for path in expected_files:
        assert path.exists(), f"Expected starter file missing: {path}"
        assert path.read_text(encoding="utf-8").strip()

    # Modify app.py and re-run without --force -> must NOT overwrite
    app_file = project_dir / "app.py"
    app_file.write_text("# user customized app\n", encoding="utf-8")
    assert main(["init", str(project_dir)]) == 0
    assert app_file.read_text(encoding="utf-8") == "# user customized app\n"

    # Re-run with --force -> MUST overwrite
    assert main(["init", str(project_dir), "--force"]) == 0
    assert "BaseApp" in app_file.read_text(encoding="utf-8")


def test_cli_export_creates_valid_config(tmp_path: Path) -> None:
    """Verifies `synapse export --output <tmp>/cfg.json` writes valid Claude Desktop MCP config."""
    out_cfg = tmp_path / "cfg.json"
    data_dir = tmp_path / "data"
    exit_code = main(["export", "--data-dir", str(data_dir), "--output", str(out_cfg)])

    assert exit_code == 0
    assert out_cfg.exists()
    payload = json.loads(out_cfg.read_text(encoding="utf-8"))
    assert "mcpServers" in payload
    assert isinstance(payload["mcpServers"], dict)


def test_cli_mcp_transport_and_serve_backwards_compat(tmp_path: Path) -> None:
    """Verifies `synapse mcp --transport` and backwards-compatible `serve` routing."""
    mock_app = MagicMock()
    with patch("synapse.cli.build_default_app", return_value=mock_app) as mock_builder:
        assert main(["mcp", "--transport", "streamable-http", "--data-dir", str(tmp_path)]) == 0
        mock_builder.assert_called_once_with(data_dir=str(tmp_path))
        mock_app.run_mcp.assert_called_once_with(transport="streamable-http")

    mock_app.reset_mock()
    with patch("synapse.cli.build_default_app", return_value=mock_app):
        assert main(["serve", "--host", "127.0.0.2", "--port", "9001", "--data-dir", str(tmp_path)]) == 0
        mock_app.run.assert_called_once_with(host="127.0.0.2", port=9001, reload=False)


def test_build_default_app_oauth_path_resolution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies Gmail OAuth paths use data_dir by default, fallback to CWD, and prefer data_dir."""
    monkeypatch.chdir(tmp_path)
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    # 1. Neither CWD nor data_dir has credentials -> use data_dir
    app1 = build_default_app(data_dir=str(data_dir))
    gmail1 = next(c for c in app1.connectors if c.name == "gmail")
    assert Path(gmail1.oauth.credentials_path) == data_dir / "credentials.json"
    assert Path(gmail1.oauth.token_path) == data_dir / "token.json"

    # 2. CWD has credentials.json/token.json -> backward-compatible fallback to CWD
    (tmp_path / "credentials.json").write_text("{}", encoding="utf-8")
    (tmp_path / "token.json").write_text("{}", encoding="utf-8")
    app2 = build_default_app(data_dir=str(data_dir))
    gmail2 = next(c for c in app2.connectors if c.name == "gmail")
    assert Path(gmail2.oauth.credentials_path) == (tmp_path / "credentials.json").resolve()
    assert Path(gmail2.oauth.token_path) == (tmp_path / "token.json").resolve()

    # 3. data_dir also has credentials.json/token.json -> prefer data_dir
    (data_dir / "credentials.json").write_text("{}", encoding="utf-8")
    (data_dir / "token.json").write_text("{}", encoding="utf-8")
    app3 = build_default_app(data_dir=str(data_dir))
    gmail3 = next(c for c in app3.connectors if c.name == "gmail")
    assert Path(gmail3.oauth.credentials_path) == data_dir / "credentials.json"
    assert Path(gmail3.oauth.token_path) == data_dir / "token.json"


class _StubRAGEngine:
    """Deterministic stub RAG engine returning vector chunks and graph triples."""

    def retrieve_context(self, query: str, k: int = 3) -> dict[str, Any]:
        if "fastapi" in query.lower():
            return {
                "query": query,
                "chunks": [
                    {"page_content": "Synapse uses FastAPI and MCP servers."},
                    {"page_content": "Hybrid RAG fuses vector search with NetworkX."},
                ][:k],
                "graph_triples": ["Synapse --uses--> FastAPI"],
                "formatted_context": "Synapse uses FastAPI and MCP servers.\nSynapse --uses--> FastAPI",
            }
        return {
            "query": query,
            "chunks": [{"page_content": "ChromaDB stores dense embeddings."}][:k],
            "graph_triples": [],
            "formatted_context": "ChromaDB stores dense embeddings.",
        }


def test_mlflow_log_chat_turn_and_evaluate_rag_disabled() -> None:
    """Verifies token/cost logging and evaluate_rag work cleanly when MLflow is disabled."""
    tracker = MLflowTracker(experiment_name="disabled_eval", enabled=False)
    tracker.log_chat_turn(
        message="What is Synapse?",
        response="A Multi-MCP and Hybrid RAG framework.",
        latency_ms=42.5,
        model="qwen2.5:0.5b",
        chunks_retrieved=2,
        graph_triples=1,
        prompt_tokens=20,
        completion_tokens=15,
        total_tokens=35,
        estimated_cost_usd=0.0001,
    )

    dataset = [
        {"query": "How does Synapse serve FastAPI?", "expected_keywords": ["FastAPI", "MCP"]},
        {"query": "Where are embeddings stored?", "expected_keywords": ["ChromaDB", "missing_kw"]},
    ]
    report = tracker.evaluate_rag(dataset, _StubRAGEngine(), k=2)

    assert report["samples_evaluated"] == 2
    assert report["k"] == 2
    assert report["avg_latency_ms"] >= 0.0
    assert report["keyword_hit_rate"] == pytest.approx(0.75)
    assert report["avg_chunks"] == pytest.approx(1.5)
    assert report["avg_triples"] == pytest.approx(0.5)
    assert len(report["results"]) == 2

    empty_report = tracker.evaluate_rag([], _StubRAGEngine(), k=3)
    assert empty_report["samples_evaluated"] == 0
    assert empty_report["keyword_hit_rate"] == 0.0
    assert empty_report["avg_chunks"] == 0.0
    assert empty_report["avg_triples"] == 0.0


def test_mlflow_log_chat_turn_and_evaluate_rag_mocked_enabled() -> None:
    """Verifies token/cost metrics and RAG evaluation metrics are logged when MLflow is enabled."""
    with patch("synapse.telemetry.mlflow_tracker.mlflow") as mock_mlflow:
        mock_exp = MagicMock()
        mock_exp.experiment_id = "exp_eval"
        mock_mlflow.get_experiment_by_name.return_value = mock_exp

        tracker = MLflowTracker(experiment_name="mocked_eval", enabled=True)
        tracker.log_chat_turn(
            message="Hello",
            response="World",
            latency_ms=15.0,
            model="gpt-4o-mini",
            chunks_retrieved=1,
            graph_triples=2,
            prompt_tokens=10,
            completion_tokens=5,
            total_tokens=15,
            estimated_cost_usd=0.00025,
        )

        logged_metrics_calls = [call.args[0] for call in mock_mlflow.log_metrics.call_args_list]
        assert any(
            m.get("prompt_tokens") == 10.0
            and m.get("completion_tokens") == 5.0
            and m.get("total_tokens") == 15.0
            and m.get("estimated_cost_usd") == 0.00025
            for m in logged_metrics_calls
        )

        mock_mlflow.log_metrics.reset_mock()
        mock_mlflow.log_dict.reset_mock()

        dataset = [
            {"query": "FastAPI integration", "expected_keywords": ["FastAPI", "NetworkX"]},
        ]
        report = tracker.evaluate_rag(dataset, _StubRAGEngine(), k=3)
        assert report["keyword_hit_rate"] == pytest.approx(1.0)
        assert report["avg_chunks"] == pytest.approx(2.0)
        assert report["avg_triples"] == pytest.approx(1.0)

        eval_metrics = mock_mlflow.log_metrics.call_args.args[0]
        assert eval_metrics["keyword_hit_rate"] == pytest.approx(1.0)
        assert eval_metrics["avg_chunks"] == pytest.approx(2.0)
        assert eval_metrics["avg_triples"] == pytest.approx(1.0)
        assert "avg_latency_ms" in eval_metrics
        mock_mlflow.log_dict.assert_called_once()
