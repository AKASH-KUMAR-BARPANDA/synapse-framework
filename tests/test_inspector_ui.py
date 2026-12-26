"""Tests for the Developer Inspector UI template and 3D GraphExporter polish."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from synapse import BaseApp
from synapse.graph import in_memory_graph
from synapse.inspector.template import render_inspector_html
from synapse.models import OllamaModel
from synapse.storage.graph_exporter import GraphExporter


def test_render_inspector_html_escapes_xss_in_model_display() -> None:
    malicious = '<script>alert("xss")</script>'
    rendered = render_inspector_html(model_display=malicious)

    assert malicious not in rendered
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in rendered


def test_render_inspector_html_contains_required_tabs_and_features() -> None:
    rendered = render_inspector_html("Ollama (qwen2.5:0.5b)")

    # 4 Navigation tabs
    assert "Chat Playground" in rendered
    assert "Connectors" in rendered
    assert "Skills" in rendered
    assert "3D Knowledge Graph" in rendered

    # Tab handlers pass (tabName, this) explicitly with no implicit event.target
    assert "switchTab('chat', this)" in rendered
    assert "switchTab('connectors', this)" in rendered
    assert "switchTab('skills', this)" in rendered
    assert "switchTab('graph', this)" in rendered
    assert "event.target" not in rendered

    # Core streaming, safety, session, and API contracts
    assert "AbortController" in rendered
    assert "escapeHtml" in rendered
    assert "use_rag" in rendered
    assert "use_tools" in rendered
    assert "session_id" in rendered
    assert "tool_start" in rendered
    assert "tool_result" in rendered
    assert "/health" in rendered
    assert "/sessions" in rendered
    assert "/connectors/" in rendered
    assert "/skills" in rendered
    assert "/resources" in rendered
    assert 'id="graph-iframe"' in rendered
    assert 'src="/graph/export"' in rendered


def test_inspector_route_renders_with_tmp_data_dir(tmp_path: Path) -> None:
    app = BaseApp(
        model=OllamaModel(model="qwen2.5:0.5b"),
        data_dir=tmp_path / "synapse_data",
    )
    client = TestClient(app.fastapi_app)
    res = client.get("/inspector")
    assert res.status_code == 200
    assert "Ollama (qwen2.5:0.5b)" in res.text
    assert "AbortController" in res.text


def test_graph_exporter_empty_state_refresh_and_script_escaping(tmp_path: Path) -> None:
    empty_graph = in_memory_graph()
    html_empty = GraphExporter.render_html(empty_graph)

    assert "empty-state-hud" in html_empty
    assert (
        "Knowledge graph is empty — index a Resource or sync a connector to visualize entities."
        in html_empty
    )
    assert "gData.nodes.length === 0" in html_empty
    assert "btn-refresh" in html_empty
    assert "window.location.reload()" in html_empty
    assert "zoomToFit" in html_empty
    assert "palette-select" in html_empty
    assert "legend-bar" in html_empty
    assert "node-card" in html_empty

    # Verify </script> breakout protection via \u003c / \u003e escaping
    xss_graph = in_memory_graph()
    xss_graph.add_relation("Evil</script><script>alert(1)</script>", "LINKS_TO", "SafeNode")
    html_xss = GraphExporter.render_html(xss_graph)
    assert "</script><script>alert(1)</script>" not in html_xss
    assert r"\u003c/script\u003e\u003cscript\u003ealert(1)\u003c/script\u003e" in html_xss

    # Verify export_to_html contract using tmp_path
    out_path = GraphExporter.export_to_html(xss_graph, tmp_path / "graph_preview.html")
    assert out_path.exists()
    assert "Evil" in out_path.read_text(encoding="utf-8")
