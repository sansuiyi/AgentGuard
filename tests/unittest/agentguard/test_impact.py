"""Tests for AST + call-chain change-impact analysis."""

from __future__ import annotations

from types import SimpleNamespace

from agentguard.analysis.impact import AnalyzeImpactTool, analyze_impact


def _repo(tmp_path):
    package = tmp_path / "companion"
    package.mkdir()
    (package / "memory.py").write_text(
        "def normalize(text):\n"
        "    return text.strip()\n\n"
        "def save_memory(text):\n"
        "    return normalize(text)\n",
        encoding="utf-8",
    )
    (package / "service.py").write_text(
        "from companion.memory import save_memory\n\n"
        "def handle_chat(message):\n"
        "    return save_memory(message)\n",
        encoding="utf-8",
    )
    return tmp_path


def test_impact_walks_callers_and_maps_capability(tmp_path) -> None:
    root = _repo(tmp_path)
    diff = [
        SimpleNamespace(
            filename="companion/memory.py",
            patch="@@ -1,2 +1,4 @@\n+def save_memory(text):\n+    \"\"\"Persist long-term memory.\"\"\"\n",
        )
    ]

    analysis = analyze_impact(diff, repository_root=root)

    assert "save_memory" in analysis.changed_symbols
    assert "handle_chat" in analysis.impacted_symbols
    assert "normalize" in analysis.impacted_symbols
    assert "long_term_memory" in analysis.capabilities
    assert analysis.categories == ["memory"]
    assert analysis.risk_level == "high"
    assert analysis.supported is True


def test_impact_without_repository_marks_call_graph_unsupported(tmp_path) -> None:
    diff = [SimpleNamespace(filename="memory.py", patch="+def save_memory():\n")]
    analysis = analyze_impact(diff)
    assert analysis.supported is False
    assert "long_term_memory" in analysis.capabilities


async def test_analyze_impact_tool_returns_structured_result(tmp_path) -> None:
    root = _repo(tmp_path)
    diff = [
        SimpleNamespace(
            filename="companion/memory.py",
            patch="+def save_memory(text):\n+    return text\n",
        )
    ]
    tool = AnalyzeImpactTool(diff, repository_root=root)
    result = await tool.execute({})

    assert result.success is True
    assert result.data["analysis"]["categories"] == ["memory"]
